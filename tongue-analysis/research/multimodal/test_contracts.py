import json
import pytest
from contracts import parse_output, messages, retrieve
from prepare_data import convert
from validate_sft import audit, CLASSES

def test_citations_and_json():
    raw = json.dumps({'symptoms_summary': '', 'analysis': '无知识证据', 'cited_chunk_ids': []})
    assert parse_output(raw, [])['cited_chunk_ids'] == []
    with pytest.raises(ValueError):
        parse_output(raw.replace('[]', '["invented"]'), [])
    with pytest.raises(ValueError):
        parse_output(raw[:-1]+',"text":"invented"}', [])
    assert retrieve('', '', []) == ('disabled', [])
    assert retrieve('http://127.0.0.1:1', '', [], .1) == ('unavailable', [])

def test_visual_report_only_generates_report_text_and_known_ids():
    chunks = [{'chunk_id': 'E1', 'text': '审核原文'}]
    prompt = messages('photo.jpg', '饭后腹胀', [], chunks, 'visual_report')
    assert prompt[1]['content'][0]['type'] == 'image'
    output = {'analysis': '舌苔薄白，未观察到明确裂纹。', 'advice_focus': 'meal',
              'cited_chunk_ids': ['E1']}
    assert parse_output(json.dumps(output), chunks, 'visual_report') == output
    assert parse_output(json.dumps(dict(output, advice_focus='生成的建议')), chunks, 'visual_report')['advice_focus'] == 'photo'
    for invalid in (dict(output, cited_chunk_ids=['E2']), dict(output, source_title='虚构书名')):
        with pytest.raises(ValueError):
            parse_output(json.dumps(invalid), chunks, 'visual_report')


def test_qwen35_empty_evidence_is_supplied_by_service():
    raw = '{"analysis":"舌面可见细纹","advice_focus":"photo"}'
    assert parse_output(raw, [], 'visual_report', normalize_visual_fields=True)['cited_chunk_ids'] == []
    with pytest.raises(ValueError):
        parse_output(raw[:-1] + ',"cited_chunk_ids":["E1"]}', [], 'visual_report',
                     normalize_visual_fields=True)
    with pytest.raises(ValueError):
        parse_output(raw, [{'chunk_id': 'E1'}], 'visual_report', normalize_visual_fields=True)
    projected = parse_output(raw[:-1] + ',"body":"模拟自述","cited_chunk_ids":["E1"]}',
                             [{'chunk_id': 'E1'}], 'visual_report', normalize_visual_fields=True)
    assert set(projected) == {'analysis', 'advice_focus', 'cited_chunk_ids'}


def test_reviewed_sft_rejects_patient_and_pixel_leaks(tmp_path):
    from PIL import Image

    train_image = tmp_path / 'train.png'
    val_image = tmp_path / 'val.bmp'
    Image.new('RGB', (5, 5), 'red').save(train_image)
    Image.new('RGB', (5, 5), 'blue').save(val_image)
    row = {'reviewer': 'reviewer', 'is_simulated': False, 'reference_kind': 'human_observations',
           'reference': {'annotated_attributes': [], 'absent_attributes': [], 'unknown_attributes': list(CLASSES)}}
    train = dict(row, image=train_image, patient_id='p', case_id='case1', split='train')
    val = dict(row, image=val_image, patient_id='q', case_id='case2', split='val')
    assert audit({'train': [train], 'val': [val]}, 'recognition')['splits']['train']['real'] == 1
    with pytest.raises(ValueError, match='patient group'):
        audit({'train': [train], 'val': [dict(val, patient_id='p')]}, 'recognition')
    Image.new('RGB', (5, 5), 'red').save(val_image)
    with pytest.raises(ValueError, match='duplicate image'):
        audit({'train': [train], 'val': [val]}, 'recognition')


def test_modality_does_not_leak():
    image_only = messages('local.jpg', 'private symptoms', [{'class_id': 1}], [], 'image')
    assert 'private symptoms' not in str(image_only)
    symptoms_only = messages(None, '症状', [{'class_id': 1}], [], 'symptoms')
    assert 'local.jpg' not in str(symptoms_only) and 'class_id' not in str(symptoms_only)
    assert all(isinstance(m['content'], list) for m in image_only)
    report = messages(None, '症状', [{'class_id': 4}], [], 'report')
    assert all(c['type'] != 'image' for c in report[1]['content'])
    assert 'class_id' in str(report)

def test_no_negative_labels_and_split_preserved(tmp_path):
    import yaml
    names = ['hongshe', 'zishe', 'liewenshe', 'chihenshe', 'baitaishe', 'huangtaishe', 'heitaishe']
    for split in ('train', 'val'):
        (tmp_path/split/'images').mkdir(parents=True)
        (tmp_path/split/'labels').mkdir()
        (tmp_path/split/'images'/'x.jpg').write_bytes(split.encode())
        (tmp_path/split/'labels'/'x.txt').write_text('2 0.5 0.5 0.2 0.2\n')
    config = tmp_path/'data.yaml'
    config.write_text(yaml.safe_dump({'path': str(tmp_path), 'train': 'train/images', 'val': 'val/images', 'names': names}))
    assert convert(config, tmp_path/'out') == {'train': 1, 'val': 1}
    row = json.loads((tmp_path/'out/train.jsonl').read_text())
    assert row['reference']['annotated_attributes'] == ['liewenshe']
    assert 'hongshe' in row['reference']['unknown_attributes']
