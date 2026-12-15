param([switch]$UseV2, [string]$Adapter = '', [int]$Port = 8002,
    [ValidateSet('configured', 'baseline', 'baseline-nf4-local', 'qwen35')][string]$Model = 'baseline-nf4-local',
    [ValidateSet('Start', 'Stop', 'StopModel', 'RestartModel', 'StopBackend', 'RestartBackend', 'ModelOnly')]
    [string]$Action = 'Start', [int]$BackendPort = 8000)
$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path "$PSScriptRoot/../..").Path
Set-Location $projectRoot
if (-not $PSBoundParameters.ContainsKey('Action') -and ($PSBoundParameters.ContainsKey('Model') -or $UseV2 -or $Adapter)) {
    $Action = 'ModelOnly'
}
if ($Action -ne 'ModelOnly') {
    if ($Model -ne 'baseline-nf4-local' -or $UseV2 -or $Adapter) {
        throw '常驻模式使用本地 2B NF4 配置。其他模型或检测配置请使用 -Action ModelOnly。'
    }
    & "$projectRoot/.venv/Scripts/python.exe" "$PSScriptRoot/local_services.py" $Action --model-port $Port --backend-port $BackendPort
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    return
}
. "$PSScriptRoot/use-env.ps1"
if ($Model -eq 'qwen35') { . "$PSScriptRoot/qwen35.ps1" }
if ($Model -in @('baseline', 'baseline-nf4-local')) {
    $env:QWEN_MODEL = 'Qwen/Qwen3-VL-2B-Instruct'
    $env:QWEN_OFFLINE = 'true'
    $qwen35Deps = Join-Path $PSScriptRoot 'results\qwen35-deps'
    if ($env:PYTHONPATH -eq $qwen35Deps) { Remove-Item Env:PYTHONPATH }
    foreach ($key in @('QWEN_MODEL_PATH', 'QWEN_REVISION', 'QWEN_PRECISION')) {
        Remove-Item "Env:$key" -ErrorAction SilentlyContinue
    }
    if ($Model -eq 'baseline-nf4-local') {
        $env:QWEN_MODEL_PATH = (Resolve-Path "$PSScriptRoot/results/qwen3-vl-2b-nf4-local").Path
        $env:QWEN_PRECISION = 'nf4'
    }
}
$env:MODEL_MODE = 'qwen'
$env:MODEL_DEVICE = 'cpu'
$env:YOLO_CONFIG_DIR = "$PSScriptRoot/results/yolo-settings"
New-Item -ItemType Directory -Force -Path $env:YOLO_CONFIG_DIR | Out-Null
if ($UseV2) {
    $env:MODEL_WEIGHTS = "$projectRoot/research/results/formal/clean-v2-yolo11n-seed42/weights/best.pt"
    $env:MODEL_DATA_YAML = "$projectRoot/research/datasets/clean_v2/data.yaml"
}
$env:QWEN_ADAPTER = $Adapter
& "$PSScriptRoot/.venv/Scripts/python.exe" -m uvicorn app:app --app-dir model-service --host 127.0.0.1 --port $Port --workers 1
