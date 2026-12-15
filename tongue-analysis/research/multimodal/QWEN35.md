# Qwen3.5-0.8B 本机接入与 LoRA

## 运行模型服务

从仓库实际代码目录 `F:\code\tongue-analysis\tongue-analysis` 运行 PowerShell。每次启动一个模型，默认服务端口 8002。

```powershell
Set-Location F:\code\tongue-analysis\tongue-analysis
.\research\multimodal\start.ps1 -Model baseline
.\research\multimodal\start.ps1 -Model qwen35
.\research\multimodal\start.ps1 -Model qwen35 -Adapter research/multimodal/results/qwen35-fissure-lora/adapter
```

三行分别启动现有 2B NF4、0.8B 原版 BF16、0.8B BF16 加裂纹 LoRA。2B 从原有离线缓存加载。服务启动后查 `/health`，其中 `qwen_model` 和 `qwen_adapter` 报告实际载入的版本。后端仍走 `/v1/detect`、检索、`/v1/infer`，沿用现有报告和证据 ID。检索返回的正文进入提示，短别名在服务端还原为原始 `chunk_id`。0.8B 的图文报告先解析完整 JSON，仅将报告定义的字段交给原校验器。无证据时服务可补空引用数组。有证据时引用字段必填，未知 ID、无效 JSON 或缺少正文依然被拒绝。

现有机器已经安装依赖和权重。重建时先运行原 `setup.ps1`，再执行以下命令。安装目录仅供 0.8B 进程优先导入，同时复用现有 CUDA PyTorch。

```powershell
$py = '.\research\multimodal\.venv\Scripts\python.exe'
$run = 'research/multimodal/results'
& $py -m pip install --no-deps --target "$run/qwen35-deps" -r research/multimodal/requirements-qwen35.txt
$env:PYTHONPATH = (Resolve-Path "$run/qwen35-deps").Path
& $py -c "from huggingface_hub import snapshot_download; snapshot_download('Qwen/Qwen3.5-0.8B', local_dir='research/multimodal/results/qwen35-base')"
Get-FileHash "$run/qwen35-base/model.safetensors-00001-of-00001.safetensors" -Algorithm SHA256
. .\research\multimodal\qwen35.ps1
```

本次从 Qwen 的 ModelScope 仓库下载，按仓库清单逐文件比对 SHA-256。1,746,942,600 字节权重分片的 SHA-256 为 `04b1c301231dd422b8860db31311ab2721511346a32cb1e079c4c4e5f1fe4696`。Windows 11 在 Python 3.12.7、torch 2.6.0+cu124、Transformers 5.3.0、PEFT 0.18.1 上通过。加载 `Qwen3_5ForConditionalGeneration`，使用官方模板默认的空思考前缀和 PyTorch 注意力实现。仓库内已有图文 SFT 脚本可直接复用。 [Hugging Face 官方模型](https://huggingface.co/Qwen/Qwen3.5-0.8B) · [ModelScope 官方文件](https://modelscope.cn/models/Qwen/Qwen3.5-0.8B/files)

## 数据与训练

clean_v2 有 3,653 张训练图、244 张验证图和 471 张保留测试图。人工裂纹复核覆盖其中 28 张，25 张确认有裂纹、3 张确认无裂纹。此次沿用现有案例划分，训练与验证各 14 张，只监督人工确认的裂纹属性，其余 6 个标签保持未知。用实际文件 SHA-256 和统一方向的 RGB 像素 SHA-256 查重，28 张之间及与 471 张测试图之间均无重复。测试图只做哈希比对，未用于训练、选择或生成。现有复核没有患者 ID，能确认案例隔离，无法验证同一人不同照片的归组，也未做跨编码的近似重复识别。

完整报告可用的真实配对病例为 **0 条**。已有照片和检测标签缺少同案例真实症状自述及人工审核报告。补录数据时使用匿名患者 ID 将同一人全部病例分到同一组，或在只有案例级标识时按案例分组。每个 JSONL 文件只放一个 split。最终测试独立存放，先用校验器查组和重复图，训练命令只传 train/val。

视觉任务每行示例，`absent_attributes` 只记录已明确审核为阴性的属性。

```json
{"case_id":"c001","patient_id":"p001","split":"train","image":"images/c001.jpg","reviewer":"reviewer-id","is_simulated":false,"reference_kind":"human_observations","reference":{"annotated_attributes":["liewenshe"],"absent_attributes":[],"unknown_attributes":["hongshe","zishe","chihenshe","baitaishe","huangtaishe","heitaishe"]}}
```

完整报告每行示例，`symptoms` 填患者同案例原话，`reference` 填审核后的模型侧输出。证据由同一次真实检索导出，有证据时填完整返回的 `chunk_id`、`text`、`source_title`、`location` 和 `is_demo`。人工目标保留原始 ID。训练把 ID 换成服务使用的短别名，教材正文在输入侧。

```json
{"case_id":"c002","patient_id":"p002","split":"train","image":"images/c002.jpg","reviewer":"reviewer-id","is_simulated":true,"reference_kind":"paired_case","symptoms":"示例症状自述","evidence":[{"chunk_id":"example-chunk","text":"格式示例用文本","source_title":"格式示例","location":"示例章节","is_demo":true}],"reference":{"analysis":"格式示例用照片观察。","advice_focus":"photo","cited_chunk_ids":["example-chunk"]}}
```

真实病例录入后用 `--task joint` 查 train/val/test，`--mode visual_report` 对齐应用生产路径。冒烟数据需要显式传入 `--smoke`，输出只供流程验证。

```powershell
. .\research\multimodal\qwen35.ps1
$py = '.\research\multimodal\.venv\Scripts\python.exe'
$run = 'research/multimodal/results'
$data = 'research/multimodal/data/reviewed-fissures'
$reserved = 'research/datasets/clean_v2/data.yaml'
& $py research/multimodal/validate_sft.py --export-reviewed research/results/fissure_review/candidates.json --reserved-test-yaml $reserved --output $data
& $py research/multimodal/train.py --train "$data/train.jsonl" --val "$data/val.jsonl" --reserved-test-yaml $reserved --steps 7 --samples 14 --grad-accum 2 --eval-every 3 --max-length 1024 --output "$run/qwen35-fissure-lora-rerun"

$adapter = "$run/qwen35-fissure-lora/adapter"
$sample = Get-Content "$data/val.jsonl" -First 1 | ConvertFrom-Json
& $py research/multimodal/recognize.py --image $sample.image --reviewed --adapter $adapter
& $py research/multimodal/recognize.py --reviewed-val "$data/val.jsonl" --adapter $adapter --output "$run/qwen35-lora-labels.json"
& $py research/multimodal/verify_http.py --image $sample.image --report-only --evidence-file "$run/qwen35-evidence.json" --output "$run/qwen35-base-http-validated.json"
$env:QWEN_ADAPTER = (Resolve-Path $adapter).Path
& $py research/multimodal/verify_http.py --image $sample.image --report-only --evidence-file "$run/qwen35-evidence.json" --output "$run/qwen35-lora-http-validated.json"
Remove-Item Env:QWEN_ADAPTER
```

有真实配对数据后，把下列变量指向本机真实数据文件再运行。

```powershell
$train = 'F:/cases/train.jsonl'
$val = 'F:/cases/val.jsonl'
$test = 'F:/cases/test.jsonl'
& $py research/multimodal/validate_sft.py --task joint --train $train --val $val --test $test
& $py research/multimodal/train.py --task joint --mode visual_report --train $train --val $val --steps 100 --grad-accum 2 --eval-every 20 --max-length 2048 --output "$run/qwen35-paired-lora"
```

硬件为 RTX 4060 Laptop 8,188 MiB。裂纹样本 03 和 05 对比了 65,536 和 262,144 像素上限。03 从 192×320 提高到 384×672，05 从 320×192 提高到 640×384，较高尺寸可看清更多浅纵纹，所以用 262,144 像素上限训练。没有对图片裁剪。真正模型报告样例的图像张量为 `[936,1536]`，视觉网格为 `[1,36,26]`，对应 416×576。

实际 SFT 使用 BF16、batch size 1、梯度累积 2、梯度检查点、rank 8 和学习率 0.0002。冻结视觉编码器，只更新语言层的 LoRA。训练和验证共耗时 43.7 秒，PyTorch 峰值 allocated **2,868.42 MiB**、reserved **5,434 MiB**。7 个优化步共使用 14 张真实训练图。验证 loss 为第 3 步 0.03177、第 6 步 0.03605、第 7 步 0.02428，保存第 7 步。独立重载后生成合规的裂纹 JSON，峰值 allocated 1,720.08 MiB。该规模在 8 GB 内运行，无需启动量化微调。

适配器位于 [qwen35-fissure-lora/adapter](results/qwen35-fissure-lora/adapter)。权重 SHA-256 为 `90474acc19b763ee1ef247e3f109e52099d2bea060b4de9d6f5e1b8378b0fe5d`。训练和重载见 [run.json](results/qwen35-fissure-lora/run.json)。

## 2026-12-08 验证结果

| 开发验证指标 | 0.8B 原版 | 0.8B 裂纹 LoRA |
| --- | ---: | ---: |
| 14 张人工审核验证图，属性 JSON 合规 | 0/14 | 14/14 |
| 与人工裂纹标签及未知类完全匹配 | 0/14 | 12/14 |
| 12 张裂纹阳性，标签匹配 | 0/12 | 12/12 |
| 2 张裂纹阴性，标签匹配 | 0/2 | 0/2 |

原版的 14 条输出都未满足属性结构。LoRA 把两张人工阴性也判成阳性，且验证集参与了选权重。该结果展示了格式学习和当前偏向阳性的问题。 [原版逐图结果](results/qwen35-base-labels.json) · [LoRA 逐图结果](results/qwen35-lora-labels.json)

报告联调使用 1 张真实舌照和模拟症状「近一周口干，睡眠浅」。先经真实 YOLO 检测，再走 FastAPI 两阶段路径。教材由既有 BGE 本地索引实际检索出 3 段，该次检索的输出作为证据请求输入。两种模型分别测无证据和有证据两次。症状忠实度指标为服务回填的自述与输入逐字匹配，引用指标为输出 ID 属于检索集合。相关性仅对这个样本人工检查。 [检索快照](results/qwen35-evidence.json)

| 模型 | HTTP 和报告结构 | 症状原文一致 | 有证据时 ID 命中 | 有证据推理峰值 allocated / reserved |
| --- | ---: | ---: | ---: | ---: |
| 0.8B 原版 | 2/2 | 2/2 | 1/1 | 1,786.71 / 1,860 MiB |
| 0.8B 裂纹 LoRA | 2/2 | 2/2 | 1/1 | 1,793.55 / 1,868 MiB |
| 2B 基线 | 2/2 | 2/2 | 3/3 | 2,099.19 / 2,136 MiB |

三个模型在无证据时均返回空引用。两个 0.8B 都引用 `ch_cf3c3748c3789bf4c2d252f8`，与观察中描述的白苔直接相关。LoRA 的有证据报告同时写了“有细裂纹”和“未见明显裂纹”，观察仍需人工判读。原提示曾生成额外正文键，在 0.8B 服务中收敛到既有报告字段后通过；原始未知引用拒绝用例仍通过。回归测试 67 项通过。 [0.8B 原版 HTTP](results/qwen35-base-http-validated.json) · [0.8B LoRA HTTP](results/qwen35-lora-http-validated.json) · [2B 基线 HTTP](results/qwen2b-baseline-http.json)

另运行了完整报告 SFT 的流程冒烟。2 条模拟配对训练、2 条模拟配对验证，实际执行 1 个优化步。适配器独立重载后生成了通过报告校验的 JSON。峰值 allocated 3,418.34 MiB、reserved 6,316 MiB。这组样本使用真实照片搭配模拟症状和目标，真实配对训练计数为 0。 [联合流程冒烟记录](results/qwen35-joint-smoke/run.json)

```powershell
$smoke = 'research/multimodal/data/qwen35-joint-smoke'
& $py research/multimodal/train.py --task joint --mode visual_report --smoke --train "$smoke/train.jsonl" --val "$smoke/val.jsonl" --steps 1 --samples 2 --grad-accum 2 --max-length 2048 --output "$run/qwen35-joint-smoke-rerun"
```
