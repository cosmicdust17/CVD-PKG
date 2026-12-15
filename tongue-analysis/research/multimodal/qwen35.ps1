param([string]$Weights = "$PSScriptRoot/results/qwen35-base")

$env:QWEN_MODEL = 'Qwen/Qwen3.5-0.8B'
$env:QWEN_MODEL_PATH = (Resolve-Path $Weights -ErrorAction Stop).Path
$env:QWEN_OFFLINE = 'true'
$env:QWEN_PRECISION = 'bf16'
$env:QWEN_MAX_PIXELS = '262144'
$env:PYTHONPATH = (Resolve-Path "$PSScriptRoot/results/qwen35-deps" -ErrorAction Stop).Path
