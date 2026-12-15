from functools import wraps
import os
from threading import Lock
import time
from PIL import Image, ImageOps
from contracts import IMAGE_MODES, messages, parse_output, prompt_evidence

MODEL_ID = 'Qwen/Qwen3-VL-2B-Instruct'
REVISION = '89644892e4d85e24eaac8bacfd4f463576704203'
QWEN35 = 'Qwen/Qwen3.5-0.8B'

def model_settings():
    model_id = os.getenv('QWEN_MODEL', MODEL_ID)
    return {
        'model_id': model_id,
        'source': os.getenv('QWEN_MODEL_PATH') or model_id,
        'revision': os.getenv('QWEN_REVISION') or (REVISION if model_id == MODEL_ID else 'main'),
        'precision': os.getenv('QWEN_PRECISION') or ('bf16' if model_id == QWEN35 else 'nf4'),
        'max_pixels': int(os.getenv('QWEN_MAX_PIXELS', str(256*32*32))),
    }

def chat_batch(processor, conversation, *, generation):
    # The official 0.8B template defaults to the empty thinking prefix when unset.
    # Passing enable_thinking via Transformers 5.3 also forwards it to the image processor.
    if model_settings()['model_id'] == QWEN35 and processor.chat_template is None:
        raise ValueError('The official Qwen3.5 non-thinking template is required')
    batch = processor.apply_chat_template(conversation, tokenize=True, add_generation_prompt=generation,
        return_dict=True, return_tensors='pt')
    has_image = any(item['type'] == 'image' for turn in conversation for item in turn['content'])
    if has_image and ('image_grid_thw' not in batch or 'pixel_values' not in batch):
        raise ValueError('Vision input was dropped by the processor')
    return batch

def load_model(adapter=None):
    import torch
    from transformers import AutoConfig, AutoProcessor, AutoModelForImageTextToText, BitsAndBytesConfig
    if not torch.cuda.is_available():
        raise RuntimeError('CUDA GPU is required')
    settings = model_settings()
    max_pixels = settings['max_pixels']
    if settings['precision'] not in ('bf16', 'nf4'):
        raise ValueError('QWEN_PRECISION must be bf16 or nf4')
    offline = os.getenv('QWEN_OFFLINE', 'false').lower() == 'true'
    pretrained = dict(revision=settings['revision'], local_files_only=offline)
    source = settings['source']
    if offline and source == settings['model_id']:
        from huggingface_hub import snapshot_download
        source = snapshot_download(source, **pretrained)
    processor = AutoProcessor.from_pretrained(source, **pretrained,
        size={'shortest_edge': min(128*32*32, max_pixels), 'longest_edge': max_pixels})
    quantization = {}
    if settings['precision'] == 'nf4':
        nf4 = BitsAndBytesConfig(load_in_4bit=True,
            bnb_4bit_quant_type='nf4', bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=torch.bfloat16)
        config = AutoConfig.from_pretrained(source, **pretrained)
        quantization['config'] = config
        stored = getattr(config, 'quantization_config', None)
        if stored is None:
            quantization['quantization_config'] = nf4
        else:
            required = ('quant_method', 'load_in_4bit', 'bnb_4bit_quant_type',
                        'bnb_4bit_use_double_quant', 'bnb_4bit_compute_dtype')
            expected = nf4.to_dict()
            if any(stored.get(key) != expected[key] for key in required):
                raise ValueError('Saved quantization does not match the baseline NF4 configuration')
    model = AutoModelForImageTextToText.from_pretrained(source, **pretrained, **quantization,
        dtype=torch.bfloat16, device_map={'': 0}, attn_implementation='sdpa')
    if adapter:
        from peft import PeftModel
        model = PeftModel.from_pretrained(model, adapter)
    return model, processor

def prepare(processor, image, symptoms, detections, chunks, mode):
    picture = None
    image_decode_seconds = 0.0
    if mode in IMAGE_MODES:
        started = time.perf_counter()
        with Image.open(image) as im:
            picture = ImageOps.exif_transpose(im).convert('RGB')
        image_decode_seconds = time.perf_counter() - started
    conversation = messages(picture, symptoms, detections, chunks, mode,
                            explicit_citations=model_settings()['model_id'] == QWEN35)
    batch = chat_batch(processor, conversation, generation=True)
    return batch, image_decode_seconds

class Engine:
    def __init__(self, adapter=None):
        self.lock = Lock()
        settings = model_settings()
        self.model_id = settings['model_id']
        self.source = settings['source']
        started = time.perf_counter()
        self.model, self.processor = load_model(adapter)
        self.prequantized = bool(getattr(getattr(self.model, 'hf_quantizer', None), 'pre_quantized', False))
        self.image_processor_seconds = 0.0
        preprocess_image = self.processor.image_processor.preprocess

        @wraps(preprocess_image)
        def timed_image_preprocess(*args, **kwargs):
            started = time.perf_counter()
            result = preprocess_image(*args, **kwargs)
            self.image_processor_seconds += time.perf_counter() - started
            return result

        self.processor.image_processor.preprocess = timed_image_preprocess
        self.model.eval()
        self.load_seconds = time.perf_counter()-started

    def infer(self, image, symptoms, detections, chunks, mode='both'):
        import torch
        from transformers import StoppingCriteriaList
        with self.lock, torch.inference_mode():
            torch.cuda.synchronize()
            torch.cuda.reset_peak_memory_stats()
            start = time.perf_counter()
            # Only short aliases and verbatim text enter the prompt; provenance stays in the backend.
            aliases, prompt_chunks = prompt_evidence(chunks)
            prepare_started = time.perf_counter()
            self.image_processor_seconds = 0.0
            batch, image_decode_seconds = prepare(self.processor, image, symptoms, detections, prompt_chunks, mode)
            batch = batch.to(self.model.device)
            torch.cuda.synchronize()
            prepare_seconds = time.perf_counter()-prepare_started
            if batch.input_ids.shape[1] > int(os.getenv('QWEN_MAX_INPUT_TOKENS', '3072')):
                raise ValueError('Input too long; reduce evidence or image pixels')
            first_token_at = None
            keep_generating = torch.zeros(batch.input_ids.shape[0], dtype=torch.bool, device=batch.input_ids.device)

            def record_first_token(input_ids, scores):
                nonlocal first_token_at
                if first_token_at is None:
                    # Generation checks stopping criteria after appending the sampled token.
                    torch.cuda.synchronize()
                    first_token_at = time.perf_counter()
                return keep_generating

            generation_started = time.perf_counter()
            generated = self.model.generate(**batch, max_new_tokens=int(os.getenv('QWEN_MAX_NEW_TOKENS', '384')),
                                            # Keep the limit longer than a source chunk_id so copying legal IDs remains possible.
                                            do_sample=False, repetition_penalty=1.05, no_repeat_ngram_size=32,
                                            stopping_criteria=StoppingCriteriaList([record_first_token]))
            torch.cuda.synchronize()
            generation_finished = time.perf_counter()
            raw = self.processor.batch_decode(generated[:, batch.input_ids.shape[1]:], skip_special_tokens=True)[0]
            metrics = {'seconds': time.perf_counter()-start,
                       'peak_allocated_mib': torch.cuda.max_memory_allocated()/2**20,
                       'peak_reserved_mib': torch.cuda.max_memory_reserved()/2**20,
                       'input_tokens': batch.input_ids.shape[1],
                       'output_tokens': generated.shape[1]-batch.input_ids.shape[1],
                       'image_preprocess_seconds': image_decode_seconds + self.image_processor_seconds,
                       'preprocess_seconds': prepare_seconds,
                       'prefill_seconds': first_token_at-generation_started,
                       'first_token_seconds': first_token_at-start,
                       'decode_seconds': generation_finished-first_token_at,
                       'generation_seconds': generation_finished-generation_started}
            if 'image_grid_thw' in batch:
                metrics.update(image_grid_thw=batch.image_grid_thw.tolist(),
                               pixel_values_shape=list(batch.pixel_values.shape))
            try:
                output = parse_output(raw, prompt_chunks, mode,
                                      normalize_visual_fields=self.model_id == QWEN35)
                output['cited_chunk_ids'] = [aliases[i] for i in output['cited_chunk_ids']]
                if mode == 'visual_report':
                    output['symptoms_summary'] = symptoms
                if mode != 'image' and symptoms.strip() and not output['symptoms_summary'].strip():
                    raise ValueError('Qwen omitted the symptoms summary')
                return {'status': 'valid', 'output': output, 'raw_output': raw, 'metrics': metrics}
            except ValueError as exc:
                return {'status': 'invalid_output', 'error': str(exc), 'raw_output': raw, 'metrics': metrics}
