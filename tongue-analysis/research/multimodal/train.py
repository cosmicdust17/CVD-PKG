"""Single-GPU LoRA SFT with assistant-only labels and validation-selected adapters."""
import argparse
import gc
import hashlib
import json
import math
import subprocess
import sys
import time
import traceback
from pathlib import Path
from PIL import Image, ImageOps
from contracts import messages, Output, prompt_evidence, parse_output
from runtime import chat_batch, load_model, model_settings, QWEN35
from validate_sft import audit, attributes, read_manifest

RECOGNITION_PROMPT = '仅返回JSON，字段annotated_attributes和unknown_attributes为类别名称数组。识别舌照中的已标注舌象属性，未标注类别状态未知，不推断为不存在。类别：hongshe,zishe,liewenshe,chihenshe,baitaishe,huangtaishe,heitaishe。'
FISSURE_PROMPT = ('只看舌照，检查舌面和舌尖的细裂纹，区分反光和纹理。只输出JSON。'
    '确认有裂纹时，把liewenshe放入annotated_attributes；清晰可见且确认无裂纹时放入absent_attributes；'
    '看不清时放入unknown_attributes。三个字段都用数组。'
    '其余六个标签hongshe,zishe,chihenshe,baitaishe,huangtaishe,heitaishe固定放入unknown_attributes。')

def read_rows(path):
    return [json.loads(line) for line in Path(path).read_text(encoding='utf-8-sig').splitlines() if line.strip()]

def validate_rows(rows, task, split):
    if not rows:
        raise ValueError('Empty dataset')
    for r in rows:
        if r['split'] != split or r.get('is_simulated') or not Path(r['image']).is_file():
            raise ValueError('Require real cases from the declared train/val split')
        if task == 'joint':
            if not r.get('symptoms') or r.get('reference_kind') != 'paired_case':
                raise ValueError('Joint training requires same-case image, symptoms and reviewed reference')
            Output.model_validate(r['reference'])
        elif r.get('reference_kind') != 'detection_annotations':
            raise ValueError('Recognition requires detection annotations')
        if task == 'joint' and r['reference']['cited_chunk_ids']:
            raise ValueError('No retrieved evidence supplied in this joint-data format; citation IDs must be empty')

def conversation(row, task, mode):
    with Image.open(row['image']) as im:
        image = ImageOps.exif_transpose(im).convert('RGB')
    if task == 'recognition':
        if mode != 'image':
            raise ValueError('Detection-only data cannot train symptoms or fusion')
        instruction = FISSURE_PROMPT if row.get('reference_kind') == 'human_observations' else RECOGNITION_PROMPT
        return [{'role': 'system', 'content': [{'type': 'text', 'text': instruction}]},
                {'role': 'user', 'content': [{'type': 'image', 'image': image}]}]
    _, chunks = prompt_evidence(row.get('evidence', []))
    return messages(image, row['symptoms'], row.get('detections', []), chunks, mode,
                    explicit_citations=model_settings()['model_id'] == QWEN35)


def training_batch(processor, model, row, args):
    import torch
    prompt = conversation(row, args.task, args.mode)
    target = row['reference'].copy()
    if args.task == 'joint':
        aliases, _ = prompt_evidence(row.get('evidence', []))
        ids = {chunk_id: alias for alias, chunk_id in aliases.items()}
        target['cited_chunk_ids'] = [ids[i] for i in target['cited_chunk_ids']]
        if args.mode == 'visual_report' and not aliases and model_settings()['model_id'] == QWEN35:
            target.pop('cited_chunk_ids')
    full = prompt + [{'role': 'assistant', 'content': [{'type': 'text',
        'text': json.dumps(target, ensure_ascii=False, separators=(',', ':'))}]}]
    prefix = chat_batch(processor, prompt, generation=True)
    batch = chat_batch(processor, full, generation=False)
    prompt_length = prefix.input_ids.shape[1]
    if batch.input_ids.shape[1] > args.max_length:
        raise ValueError('Sequence exceeds max-length; lower pixels or shorten text')
    if not torch.equal(prefix.input_ids, batch.input_ids[:, :prompt_length]):
        raise ValueError('Assistant target does not start at the generation boundary')
    if batch.input_ids.shape[1] <= prompt_length:
        raise ValueError('No assistant supervision tokens')
    batch['labels'] = batch.input_ids.clone()
    batch['labels'][:, :prompt_length] = -100
    return batch.to(model.device)

def run(a):
    import torch
    from peft import get_peft_model, prepare_model_for_kbit_training, LoraConfig
    from transformers import set_seed
    out = Path(a.output)
    out.mkdir(parents=True, exist_ok=True)
    report = {'status': 'failed', 'stage': 'data_validation', 'parameters': vars(a),
              'command': subprocess.list2cmdline([sys.executable, *sys.argv]), 'steps_completed': 0}
    settings = model_settings()
    report['runtime'] = {**settings, 'seed': 42,
        'batch_size': 1, 'torch': torch.__version__, 'cuda': torch.version.cuda,
        'gpu': torch.cuda.get_device_name(0) if torch.cuda.is_available() else None}
    started = time.perf_counter()
    try:
        train, val = read_manifest(a.train), read_manifest(a.val)
        reviewed = settings['model_id'] == QWEN35 or a.task == 'joint'
        if reviewed:
            report['data'] = audit({'train': train, 'val': val}, a.task, a.reserved_test_yaml,
                                   smoke=a.smoke, mode=a.mode)
        else:
            validate_rows(train, a.task, 'train')
            validate_rows(val, a.task, 'val')
            if {r['case_id'] for r in train} & {r['case_id'] for r in val}:
                raise ValueError('Train/val case_id leakage')
            train_hashes = {hashlib.sha256(Path(r['image']).read_bytes()).digest() for r in train}
            if any(hashlib.sha256(Path(r['image']).read_bytes()).digest() in train_hashes for r in val):
                raise ValueError('Train/val image leakage')
        if a.task == 'joint' and a.mode not in ('both', 'visual_report'):
            raise ValueError('Joint training requires image and symptoms')
        set_seed(42)
        report['stage'] = 'load_base'
        model, processor = load_model()
        checkpointing = {'use_reentrant': False}
        if settings['precision'] == 'nf4':
            model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True,
                gradient_checkpointing_kwargs=checkpointing)
        else:
            model.gradient_checkpointing_enable(gradient_checkpointing_kwargs=checkpointing)
        projections = 'q_proj|v_proj|in_proj_qkv|out_proj' if settings['model_id'] == QWEN35 else 'q_proj|v_proj'
        model = get_peft_model(model, LoraConfig(r=8, lora_alpha=16, lora_dropout=0.05,
            target_modules=rf'.*language_model.*\.({projections})$', task_type='CAUSAL_LM'))
        model.config.use_cache = False
        parameters = [p for p in model.parameters() if p.requires_grad]
        if not parameters or any('language_model' not in name or 'lora_' not in name
                for name, p in model.named_parameters() if p.requires_grad):
            raise ValueError('Expected only trainable language LoRA weights')
        report['trainable_parameters'] = sum(p.numel() for p in parameters)
        optimizer = torch.optim.AdamW(parameters, lr=a.lr)
        model.train()
        torch.cuda.reset_peak_memory_stats()
        report['stage'] = 'train'
        losses = []
        gradient_norms = []
        train_started = time.perf_counter()
        best = float('inf')
        report['validation'] = []
        used_real, used_synthetic = set(), set()
        sample_limit = min(a.samples, len(train)) if a.samples is not None else len(train)
        for step in range(a.steps):
            micro_losses = []
            for micro_step in range(a.grad_accum):
                index = (step * a.grad_accum + micro_step) % sample_limit
                row = train[index]
                batch = training_batch(processor, model, row, a)
                loss = model(**batch, use_cache=False).loss
                if not torch.isfinite(loss):
                    raise ValueError('Nonfinite loss')
                (loss / a.grad_accum).backward()
                micro_losses.append(float(loss.detach()))
                (used_synthetic if row['is_simulated'] else used_real).add(index)
                del batch, loss
            gradient_norm = torch.nn.utils.clip_grad_norm_(parameters, 1.0)
            if not torch.isfinite(gradient_norm) or gradient_norm.item() == 0:
                raise ValueError('No finite nonzero adapter gradient')
            gradient_norms.append(float(gradient_norm))
            optimizer.step()
            optimizer.zero_grad(set_to_none=True)
            losses.append(sum(micro_losses) / len(micro_losses))
            report['steps_completed'] += 1
            print(json.dumps({'step': step+1, 'loss': losses[-1]}), flush=True)
            if (step + 1) % a.eval_every == 0 or step + 1 == a.steps:
                model.eval()
                with torch.no_grad():
                    values = [float(model(**training_batch(processor, model, row, a), use_cache=False).loss)
                              for row in val]
                score = sum(values) / len(values)
                if not math.isfinite(score):
                    raise ValueError('Nonfinite validation loss')
                report['validation'].append({'step': step+1, 'loss': score, 'samples': len(values)})
                print(json.dumps({'step': step+1, 'validation_loss': score}), flush=True)
                if score < best:
                    best = score
                    report['selected_step'] = step+1
                    model.save_pretrained(out / 'adapter')
                model.train()
        torch.cuda.synchronize()
        report.update(losses=losses, gradient_norms=gradient_norms, real_samples_used=len(used_real),
                      synthetic_samples_used=len(used_synthetic), train_seconds=time.perf_counter()-train_started,
                      train_peak_allocated_mib=torch.cuda.max_memory_allocated()/2**20,
                      train_peak_reserved_mib=torch.cuda.max_memory_reserved()/2**20)
        report['stage'] = 'save_adapter'
        processor.save_pretrained(out / 'adapter')
        del model, optimizer, parameters
        gc.collect()
        torch.cuda.empty_cache()
        report['stage'] = 'reload_and_infer'
        model, processor = load_model(str(out / 'adapter'))
        model.eval()
        prompt = conversation(val[0], a.task, a.mode)
        batch = chat_batch(processor, prompt, generation=True).to(model.device)
        torch.cuda.reset_peak_memory_stats()
        inference_started = time.perf_counter()
        with torch.inference_mode():
            generated = model.generate(**batch, max_new_tokens=256, do_sample=False)
        torch.cuda.synchronize()
        raw = processor.batch_decode(generated[:, batch.input_ids.shape[1]:], skip_special_tokens=True)[0]
        report.update(reload_inference_seconds=time.perf_counter()-inference_started,
            reload_peak_allocated_mib=torch.cuda.max_memory_allocated()/2**20, reload_output=raw)
        # Smoke success proves training/save/reload/inference, not accuracy after a few steps.
        if not raw.strip():
            raise ValueError('Reload inference produced no output')
        try:
            if a.task == 'recognition' and reviewed:
                attributes(raw)
            elif a.task == 'joint':
                _, chunks = prompt_evidence(val[0].get('evidence', []))
                parse_output(raw, chunks, a.mode, normalize_visual_fields=settings['model_id'] == QWEN35)
            report['reload_structure'] = 'valid' if reviewed else 'not_checked'
        except (ValueError, TypeError) as exc:
            report.update(reload_structure='invalid', reload_structure_error=str(exc))
        report.update(status='passed', stage='complete')
    except Exception:
        report['traceback'] = traceback.format_exc()
        raise
    finally:
        report['total_seconds'] = time.perf_counter()-started
        (out / 'run.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')

if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--task', choices=['recognition', 'joint'], default='recognition')
    p.add_argument('--mode', choices=['image', 'visual_report', 'both'], default='image')
    p.add_argument('--train', default='research/multimodal/data/recognition/train.jsonl')
    p.add_argument('--val', default='research/multimodal/data/recognition/val.jsonl')
    p.add_argument('--output', default='research/multimodal/results/qlora-smoke')
    p.add_argument('--steps', type=int, default=2)
    p.add_argument('--samples', type=int)
    p.add_argument('--max-length', type=int, default=1024)
    p.add_argument('--lr', type=float, default=2e-4)
    p.add_argument('--grad-accum', type=int, default=1)
    p.add_argument('--eval-every', type=int, default=100)
    p.add_argument('--reserved-test-yaml')
    p.add_argument('--smoke', action='store_true')
    a = p.parse_args()
    if (min(a.steps, a.grad_accum, a.eval_every, a.max_length) < 1 or a.lr <= 0
            or (a.samples is not None and a.samples < 1)):
        p.error('Invalid training dimensions or learning rate')
    run(a)
