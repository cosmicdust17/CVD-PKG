"""Audit reviewed SFT manifests and convert the existing human fissure review."""
import argparse
import hashlib
import json
from pathlib import Path

from PIL import Image, ImageOps
import yaml

from contracts import Chunk, json_object_text, parse_output

CLASSES = ('hongshe', 'zishe', 'liewenshe', 'chihenshe', 'baitaishe', 'huangtaishe', 'heitaishe')
ATTRIBUTE_FIELDS = ('annotated_attributes', 'absent_attributes', 'unknown_attributes')


def attributes(raw):
    value = json.loads(json_object_text(raw))
    if not isinstance(value, dict) or set(value) != set(ATTRIBUTE_FIELDS):
        raise ValueError('Expected positive, absent and unknown attribute arrays')
    labels = []
    for field in ATTRIBUTE_FIELDS:
        if not isinstance(value[field], list):
            raise ValueError('Expected an attribute array')
        labels.extend(value[field])
    if len(labels) != len(CLASSES) or set(labels) != set(CLASSES):
        raise ValueError('Attribute arrays must partition the class map')
    return value


def image_hashes(path):
    byte_hash = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    with Image.open(path) as original:
        image = ImageOps.exif_transpose(original).convert('RGB')
        pixel_hash = hashlib.sha256(str(image.size).encode() + image.tobytes()).hexdigest()
    return byte_hash, pixel_hash


def audit(manifests, task, reserved=None, smoke=False, mode='visual_report'):
    owners = {}
    seen_images = [set(), set()]
    counts = {}
    patient_ids = {}
    for split, rows in manifests.items():
        if not rows:
            raise ValueError(f'{split}: no samples')
        counts[split] = {'real': 0, 'synthetic': 0, 'with_patient_id': 0}
        for i, row in enumerate(rows, 1):
            where = f'{split}:{i}'
            simulated = row.get('is_simulated')
            if row.get('split') != split or type(simulated) is not bool or (simulated and (not smoke or split == 'test')):
                raise ValueError(f'{where}: invalid split or provenance')
            case = row.get('case_id')
            patient = row.get('patient_id')
            if not isinstance(case, str) or not case.strip() or (patient is not None and
                    (not isinstance(patient, str) or not patient.strip())):
                raise ValueError(f'{where}: invalid group ID')
            if case in patient_ids and patient_ids[case] != patient:
                raise ValueError(f'{where}: inconsistent patient identity for case')
            patient_ids[case] = patient
            for category, identity in (('case', case), ('patient', patient)):
                if identity and owners.setdefault((category, identity), split) != split:
                    raise ValueError(f'{where}: {category} group crosses splits')
            hashes = image_hashes(row['image'])
            if row.get('image_sha256', hashes[0]) != hashes[0]:
                raise ValueError(f'{where}: supplied image hash mismatches actual bytes')
            for seen, digest in zip(seen_images, hashes):
                if digest in seen:
                    raise ValueError(f'{where}: duplicate image bytes or RGB pixels')
                seen.add(digest)
            if not isinstance(row.get('reviewer'), str) or not row['reviewer'].strip():
                raise ValueError(f'{where}: reference reviewer required')
            if task == 'recognition':
                if row.get('reference_kind') != 'human_observations' or row.get('symptoms'):
                    raise ValueError(f'{where}: require image-only, human-reviewed observations')
                attributes(json.dumps(row['reference']))
            else:
                symptoms = row.get('symptoms')
                if row.get('reference_kind') != 'paired_case' or not isinstance(symptoms, str) or not 1 <= len(symptoms.strip()) <= 200:
                    raise ValueError(f'{where}: missing same-case symptom self-report')
                chunks = [Chunk.model_validate(chunk).model_dump() for chunk in row.get('evidence', [])]
                if len(chunks) > 10 or len({c['chunk_id'] for c in chunks}) != len(chunks) or (
                        not simulated and any(c['is_demo'] for c in chunks)):
                    raise ValueError(f'{where}: invalid retrieved evidence')
                parse_output(json.dumps(row['reference']), chunks, mode)
            counts[split]['synthetic' if simulated else 'real'] += 1
            counts[split]['with_patient_id'] += patient is not None
    reserved_count = 0
    if reserved:
        config = yaml.safe_load(Path(reserved).read_text(encoding='utf-8'))
        test_root = Path(config['path']) / config['test']
        for image in sorted(test_root.iterdir()):
            if image.suffix.lower() not in ('.jpg', '.jpeg', '.png', '.bmp', '.webp'):
                continue
            reserved_count += 1
            if any(digest in seen for digest, seen in zip(image_hashes(image), seen_images)):
                raise ValueError('A development image duplicates a reserved test image')
        if not reserved_count:
            raise ValueError('Reserved test has no images')
    return {'splits': counts, 'duplicates': 0, 'reserved_test_images_checked': reserved_count}


def read_manifest(filename):
    path = Path(filename).resolve()
    rows = [json.loads(line) for line in path.read_text(encoding='utf-8-sig').splitlines() if line.strip()]
    for row in rows:
        row['image'] = str(path.parent / row['image'])
    return rows


def export_reviewed(candidates, dataset, output):
    config = yaml.safe_load(Path(dataset).read_text(encoding='utf-8'))
    review = json.loads(Path(candidates).read_text(encoding='utf-8'))
    manifests = {'train': [], 'val': []}
    for row in review['candidates']:
        if row['split'] not in manifests or row.get('human_presence') not in ('present', 'absent'):
            continue
        image = Path(config['path']) / config[row['split']] / Path(row['clean_image']).name
        present = row['human_presence'] == 'present'
        manifests[row['split']].append({'case_id': row['candidate_id'], 'split': row['split'],
            'image': str(image), 'image_sha256': row['image_sha256'], 'reviewer': row['reviewer'],
            'is_simulated': False, 'reference_kind': 'human_observations',
            'reference': {'annotated_attributes': ['liewenshe'] if present else [],
                          'absent_attributes': [] if present else ['liewenshe'],
                          'unknown_attributes': [name for name in CLASSES if name != 'liewenshe']}})
    result = audit(manifests, 'recognition', reserved=dataset)
    folder = Path(output)
    folder.mkdir(parents=True, exist_ok=True)
    for split, rows in manifests.items():
        (folder / f'{split}.jsonl').write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows),
                                             encoding='utf-8')
    return result


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--train')
    p.add_argument('--val')
    p.add_argument('--test')
    p.add_argument('--reserved-test-yaml')
    p.add_argument('--task', choices=['recognition', 'joint'], default='recognition')
    p.add_argument('--export-reviewed')
    p.add_argument('--output')
    a = p.parse_args()
    if a.export_reviewed:
        if not (a.output and a.reserved_test_yaml):
            p.error('Review conversion requires --output and --reserved-test-yaml')
        result = export_reviewed(a.export_reviewed, a.reserved_test_yaml, a.output)
    else:
        if not (a.train and a.val):
            p.error('Require --train and --val')
        result = audit({split: read_manifest(path) for split in ('train', 'val', 'test')
                        if (path := getattr(a, split))}, a.task, a.reserved_test_yaml)
    print(json.dumps(result, ensure_ascii=False, indent=2))
