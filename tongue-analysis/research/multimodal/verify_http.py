"""Real local GPU model through the FastAPI upload route; no production database."""
import argparse
import json
import os
import sys
from pathlib import Path
from fastapi.testclient import TestClient

root = Path(__file__).resolve().parents[2]
os.environ['MODEL_MODE'] = 'qwen'
os.environ.setdefault('MODEL_DEVICE', 'cpu')
os.environ.setdefault('YOLO_CONFIG_DIR', str(root/'research/multimodal/results/yolo-settings'))
Path(os.environ['YOLO_CONFIG_DIR']).mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(root/'model-service'))
from app import app

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image')
    parser.add_argument('--symptoms', default='近一周口干，睡眠浅')
    parser.add_argument('--report-only', action='store_true')
    parser.add_argument('--evidence-file', type=Path)
    parser.add_argument('--output', type=Path, default=Path(__file__).parent/'results/http-smoke.json')
    args = parser.parse_args()
    if not args.image:
        sample = json.loads((root/'research/multimodal/data/recognition/val.jsonl').read_text(encoding='utf-8').splitlines()[0])
        args.image = sample['image']
    chunks = json.loads(args.evidence_file.read_text(encoding='utf-8'))['evidence'] if args.evidence_file else []
    key = os.getenv('MODEL_API_KEY', '')
    headers = {'Authorization': 'Bearer '+key} if key else {}
    with TestClient(app) as client:
        health = client.get('/health', headers=headers)
        assert health.status_code == 200 and health.json()['ready'], health.text
        if args.report_only:
            image_path = Path(args.image)
            upload = {'image': (image_path.name, image_path.read_bytes(), 'image/jpeg')}
            detected = client.post('/v1/detect', files=upload, headers=headers)
            detected.raise_for_status()
            report_results = {}
            variants = [('without_evidence', [])]
            if chunks:
                variants.append(('retrieved_evidence', chunks))
            for name, evidence in variants:
                response = client.post('/v1/infer', files=upload, headers=headers, data={
                    'symptoms': args.symptoms, 'mode': 'both', 'detector_result': detected.text,
                    'evidence': json.dumps(evidence, ensure_ascii=False)})
                result = {'http_status': response.status_code, 'retrieved_ids': [c['chunk_id'] for c in evidence]}
                if response.is_success:
                    generated = response.json()['fusion_result']['qwen']
                    output = generated['output']
                    result.update(model_status=generated['status'], metrics=generated['metrics'], output=output,
                                  symptoms_match=output['symptoms_summary'] == args.symptoms,
                                  citation_ids_valid=set(output['cited_chunk_ids']) <= set(result['retrieved_ids']))
                    assert generated['metrics']['pixel_values_shape'][0] > 0
                    assert result['symptoms_match'] and result['citation_ids_valid']
                else:
                    result['error'] = response.json()
                    if response.status_code == 502:
                        result['rejected_generation'] = json.loads(
                            (root/'storage/qwen-last-rejected.json').read_text(encoding='utf-8'))
                report_results[name] = result
            args.output.parent.mkdir(parents=True, exist_ok=True)
            summary = {'health': health.json(), 'reports': report_results}
            args.output.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
            for name, result in report_results.items():
                print(name, result['http_status'], result.get('output') or result.get('rejected_generation'),
                      flush=True)
            raise SystemExit(0 if all(r['http_status'] == 200 for r in report_results.values()) else 1)
        results = {}
        for mode in ('image', 'symptoms', 'both'):
            with Path(args.image).open('rb') as image:
                response = client.post('/v1/infer', files={'image': ('image.jpg', image, 'image/jpeg')},
                    data={'symptoms': '近一周口干，睡眠欠佳' if mode != 'image' else '',
                          'mode': mode, 'evidence': '[]'}, headers=headers)
            assert response.status_code == 200, response.text
            result = response.json()
            assert result['fusion_result']['qwen']['status'] == 'valid'
            assert result['fusion_result']['qwen']['output']['cited_chunk_ids'] == []
            results[mode] = result
            print(json.dumps({'mode': mode, 'qwen': result['fusion_result']['qwen']}, ensure_ascii=False))
        args.output.write_text(
            json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')
