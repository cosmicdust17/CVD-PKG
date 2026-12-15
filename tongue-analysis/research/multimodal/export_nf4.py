"""Save the current 2B on-load NF4 baseline and its vision processor locally."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from runtime import MODEL_ID, load_model, model_settings


def export(output):
    settings = model_settings()
    if settings['model_id'] != MODEL_ID or settings['precision'] != 'nf4':
        raise ValueError('Select the Qwen3-VL-2B-Instruct NF4 baseline before export')
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    model, processor = load_model()
    if not model.is_loaded_in_4bit or model.hf_quantizer.pre_quantized:
        raise ValueError('Export requires the original weights quantized on load')
    with TemporaryDirectory(dir=output.parent) as folder:
        checkpoint = Path(folder) / 'checkpoint'
        model.save_pretrained(checkpoint, safe_serialization=True)
        processor.save_pretrained(checkpoint)
        saved_config = json.loads((checkpoint / 'config.json').read_text(encoding='utf-8'))
        if saved_config['quantization_config'] != model.config.quantization_config.to_dict():
            raise ValueError('Saved NF4 parameters differ from the loaded model')
        weights = list(checkpoint.glob('*.safetensors'))
        if not weights:
            raise ValueError('Missing safetensors weights')
        (checkpoint / 'nf4-export.json').write_text(json.dumps({
            'source': settings, 'quantization': saved_config['quantization_config'],
            'weights': {path.name: path.stat().st_size for path in weights},
        }, ensure_ascii=False, indent=2), encoding='utf-8')
        checkpoint.rename(output)
    print(output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path(__file__).parent / 'results/qwen3-vl-2b-nf4-local')
    export(parser.parse_args().output.resolve())
