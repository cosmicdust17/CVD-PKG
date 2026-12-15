"""Keep the local model and backend in separate, reusable Windows processes."""
import argparse
from contextlib import contextmanager
import json
import msvcrt
import os
from pathlib import Path
import socket
import subprocess
import sys
from threading import Event, Thread
import time
from uuid import uuid4

import httpx
from dotenv import dotenv_values

MM = Path(__file__).resolve().parent
ROOT = MM.parents[1]
WEIGHTS = (MM / 'results/qwen3-vl-2b-nf4-local').resolve()
RUN = MM / 'results/local-services'
MODEL_ID = 'Qwen/Qwen3-VL-2B-Instruct'


@contextmanager
def exclusive(path, timeout=0):
    with path.open('a+b') as file:
        deadline = time.monotonic() + timeout
        while True:
            try:
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f'进程锁忙：{path.name}') from None
                time.sleep(.1)
        try:
            yield
        finally:
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)


def occupied(port):
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=.15):
            return True
    except OSError:
        return False


def active(slot):
    try:
        with exclusive(slot.with_suffix('.lock')):
            return False
    except TimeoutError:
        return True


def probe(client, port, key):
    try:
        headers = {'Authorization': f'Bearer {key}'} if key else {}
        response = client.get(f'http://127.0.0.1:{port}/health', headers=headers)
        data = response.json() if response.is_success else None
        return data if isinstance(data, dict) else None
    except (httpx.HTTPError, ValueError):
        return None


def matches(role, data, model_url):
    if not data:
        return False
    if role == 'backend':
        return (data.get('status') == 'ok' and data.get('model_provider') == 'http'
                and data.get('model_base_url') == model_url and data.get('multimodal_enabled') is True
                and data.get('worker_enabled') is True and bool(data.get('local_instance')))
    source = data.get('qwen_source')
    return (data.get('ready') is True and data.get('qwen_model') == MODEL_ID
            and data.get('qwen_prequantized') is True and data.get('qwen_adapter') is None
            and isinstance(source, str) and Path(source).resolve() == WEIGHTS)


def serve(role, port, slot, instance):
    import uvicorn

    app_dir, app = (('model-service', 'app:app') if role == 'model' else ('backend', 'app.main:app'))
    sys.path.insert(0, str(ROOT / app_dir))
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, workers=1))
    done = Event()

    def watch_stop():
        flag = RUN / f'{slot.name}-{instance}.stop'
        while not done.wait(.2):
            if flag.exists():
                server.should_exit = True
                return

    with exclusive(slot.with_suffix('.lock')):
        Thread(target=watch_stop, daemon=True).start()
        try:
            server.run()
        finally:
            done.set()


def ensure(client, role, port, config, model_url):
    slot = RUN / f'{role}-{port}'
    key = config['MODEL_API_KEY'] if role == 'model' else ''
    data = probe(client, port, key)
    if matches(role, data, model_url):
        print(f'{role} reused pid={data.get("pid")} port={port}', flush=True)
        return
    if occupied(port):
        raise RuntimeError(f'{role} 端口 {port} 已被占用，健康检查或指定配置不匹配。')
    if active(slot):
        raise RuntimeError(f'{role} 进程仍在启动或退出，请查看 {slot.name}-*.log。')
    if role == 'model' and not all((WEIGHTS / name).is_file() for name in ('config.json', 'model.safetensors')):
        raise RuntimeError(f'F 盘预量化权重缺失：{WEIGHTS}')
    instance = uuid4().hex
    log_path = RUN / f'{slot.name}-{instance}.log'
    env = {**os.environ, 'TONGUE_LOCAL_INSTANCE': instance, 'MODEL_API_KEY': config['MODEL_API_KEY'],
           'PYTHONUTF8': '1', 'PYTHONUNBUFFERED': '1', 'TEMP': str(RUN), 'TMP': str(RUN)}
    env.pop('PYTHONPATH', None)
    if role == 'model':
        env.update(MODEL_MODE='qwen', MODEL_DEVICE='cpu', QWEN_MODEL=MODEL_ID, QWEN_MODEL_PATH=str(WEIGHTS),
                   QWEN_PRECISION='nf4', QWEN_OFFLINE='true', HF_HUB_OFFLINE='1', QWEN_ADAPTER='',
                   YOLO_CONFIG_DIR=str(MM / 'results/yolo-settings'))
        Path(env['YOLO_CONFIG_DIR']).mkdir(parents=True, exist_ok=True)
        python = MM / '.venv/Scripts/python.exe'
    else:
        env.update(MODEL_PROVIDER='http', MULTIMODAL_ENABLED='true', WORKER_ENABLED='true', MODEL_BASE_URL=model_url)
        python = ROOT / '.venv/Scripts/python.exe'
    slot.with_suffix('.json').write_text(json.dumps({'instance': instance, 'log': log_path.name}), encoding='utf-8')
    start = time.perf_counter()
    with log_path.open('wb') as log:
        child = subprocess.Popen([str(python), str(Path(__file__).resolve()), 'serve', role, str(port), instance],
                                 cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=log,
                                 stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        while time.perf_counter() - start < 180:
            if child.poll() is not None:
                break
            data = probe(client, port, key)
            if data:
                if data.get('local_instance') != instance or not matches(role, data, model_url):
                    break
                print(f'{role} ready pid={data["pid"]} port={port} seconds={time.perf_counter()-start:.3f} log={log_path}',
                      flush=True)
                return
            time.sleep(.05)
    except KeyboardInterrupt:
        (RUN / f'{slot.name}-{instance}.stop').touch()
        raise
    (RUN / f'{slot.name}-{instance}.stop').touch()
    raise RuntimeError(f'{role} 启动失败或未通过健康检查（端口 {port}）。日志：{log_path}')


def stop(client, role, port, config):
    slot = RUN / f'{role}-{port}'
    if not active(slot):
        if occupied(port):
            raise RuntimeError(f'{role} 端口 {port} 的进程不属于此启动脚本，请从原启动终端停止。')
        print(f'{role} stopped port={port}', flush=True)
        return
    instance = json.loads(slot.with_suffix('.json').read_text(encoding='utf-8'))['instance']
    data = probe(client, port, config['MODEL_API_KEY'] if role == 'model' else '')
    if data and data.get('local_instance') != instance:
        raise RuntimeError(f'{role} 端口 {port} 的进程身份不匹配。')
    (RUN / f'{slot.name}-{instance}.stop').touch()
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if not active(slot) and not occupied(port):
            print(f'{role} stopped port={port}', flush=True)
            return
        time.sleep(.1)
    raise RuntimeError(f'{role} 尚未退出，请查看 {slot.name}-*.log。')


def main():
    if len(sys.argv) == 5 and sys.argv[1] == 'serve':
        role, raw_port, instance = sys.argv[2:]
        port = int(raw_port)
        serve(role, port, RUN / f'{role}-{port}', instance)
        return
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('Start', 'Stop', 'StopModel', 'RestartModel', 'StopBackend', 'RestartBackend'))
    parser.add_argument('--model-port', type=int, required=True)
    parser.add_argument('--backend-port', type=int, required=True)
    args = parser.parse_args()
    model_port, backend_port = args.model_port, args.backend_port
    if model_port == backend_port or not all(1 <= port <= 65535 for port in (model_port, backend_port)):
        parser.error('模型端口和后端端口必须有效且不同')
    config = {**dotenv_values(ROOT / '.env'), **dotenv_values(ROOT.parent / '.env')}
    config['MODEL_API_KEY'] = os.environ.get('MODEL_API_KEY', config.get('MODEL_API_KEY') or '')
    model_url = f'http://127.0.0.1:{model_port}'
    RUN.mkdir(parents=True, exist_ok=True)
    with exclusive(RUN / 'launcher.lock', timeout=240), httpx.Client(timeout=.6, trust_env=False) as client:
        if args.action in ('Stop', 'StopBackend', 'RestartBackend'):
            stop(client, 'backend', backend_port, config)
        if args.action in ('Stop', 'StopModel', 'RestartModel'):
            stop(client, 'model', model_port, config)
        if args.action in ('Start', 'RestartModel', 'RestartBackend'):
            ensure(client, 'model', model_port, config, model_url)
        if args.action in ('Start', 'RestartBackend'):
            ensure(client, 'backend', backend_port, config, model_url)


if __name__ == '__main__':
    try:
        main()
    except (OSError, RuntimeError, ValueError) as exc:
        sys.exit(str(exc))
