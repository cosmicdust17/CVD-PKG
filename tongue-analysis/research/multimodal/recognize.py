"""Use the attribute adapter with its actual training prompt (no symptoms invented)."""
import argparse
import json
import time
from pathlib import Path
from train import conversation
from runtime import chat_batch, load_model
from validate_sft import attributes, read_manifest

def observe(model, processor, row, reviewed):
    import torch
    prompt = conversation(row, 'recognition', 'image')
    batch = chat_batch(processor, prompt, generation=True).to(model.device)
    torch.cuda.synchronize()
    torch.cuda.reset_peak_memory_stats()
    start = time.perf_counter()
    with torch.inference_mode():
        generated = model.generate(**batch, do_sample=False, max_new_tokens=256)
    torch.cuda.synchronize()
    raw = processor.batch_decode(generated[:, batch.input_ids.shape[1]:], skip_special_tokens=True)[0]
    result = {'raw_output': raw, 'seconds': time.perf_counter()-start,
              'peak_allocated_mib': torch.cuda.max_memory_allocated()/2**20}
    try:
        if reviewed:
            output = attributes(raw)
        else:
            output = json.loads(raw)
            if set(output) != {'annotated_attributes', 'unknown_attributes'}:
                raise ValueError('Invalid legacy attribute output')
            attributes(json.dumps({**output, 'absent_attributes': []}))
        result.update(status='valid', output=output)
    except (ValueError, TypeError, KeyError):
        result['status'] = 'invalid_output'
    return result


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    inputs = p.add_mutually_exclusive_group(required=True)
    inputs.add_argument('--image')
    inputs.add_argument('--reviewed-val')
    p.add_argument('--reviewed', action='store_true')
    p.add_argument('--adapter')
    p.add_argument('--output', default='research/multimodal/results/recognition.json')
    a = p.parse_args()
    model, processor = load_model(a.adapter)
    model.eval()
    if a.reviewed_val:
        rows = read_manifest(a.reviewed_val)
        if not rows or any(r['split'] != 'val' or r.get('is_simulated') is not False
                or r.get('reference_kind') != 'human_observations' for r in rows):
            p.error('Use real reviewed validation rows')
        results = []
        for row in rows:
            result = observe(model, processor, row, reviewed=True)
            result.update(case_id=row['case_id'], expected=row['reference'],
                          reference_match=result.get('output') == row['reference'])
            results.append(result)
        result = {'samples': len(results), 'valid': sum(r['status'] == 'valid' for r in results),
                  'exact_matches': sum(r['reference_match'] for r in results),
                  'peak_allocated_mib': max(r['peak_allocated_mib'] for r in results), 'rows': results}
    else:
        row = {'image': a.image, 'reference_kind': 'human_observations' if a.reviewed else None}
        result = observe(model, processor, row, a.reviewed)
    Path(a.output).parent.mkdir(parents=True, exist_ok=True)
    Path(a.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k: v for k, v in result.items() if k != 'rows'}, ensure_ascii=False))
