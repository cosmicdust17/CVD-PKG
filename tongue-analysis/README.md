# 舌象智能分析 · 网页版

浏览器中可以选择图片、填写症状、查看任务进度、图谱证据和分析报告，也可以回看记录、下载 PDF。前端沿用 uni-app、Vue 3、TypeScript 和 Pinia。FastAPI 管理认证、上传、任务和报告，正式部署可使用 MySQL、Neo4j 和独立模型服务。

| 模式 | 可用入口 | 数据与推理 |
| --- | --- | --- |
| 本地演示 | 浏览器、三个开发角色 | SQLite、示例 JSON 图谱、固定模拟结果 |
| 服务联调 | 浏览器账号登录、微信小程序 | MySQL、Neo4j，可接入已有推理和检索服务 |

## 本地运行

需要 Python 3.11 或 3.12、Node.js 20.19+ 或 22+。命令以 Windows PowerShell 为例。进入本目录后，首次运行使用 SQLite 演示配置，无需准备数据库服务或模型权重。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
.\.venv\Scripts\python.exe scripts/configure.py --local-demo
cd backend
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe -m app.cli seed-graph
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

另开终端，从模块根目录启动网页：

```powershell
cd miniapp
npm ci
npm run dev
```

打开 [http://127.0.0.1:5173/](http://127.0.0.1:5173/) 的「用户端」演示入口。Vite 会将 `/api/v1` 代理到本机 8000。已有 `.env` 时，配置脚本会保留现有设置。请先确认连接的是演示数据库，再按照模板调整配置。

### 最小演示输入和预期输出

1. 在用户端选择 [合成示例 PNG](examples/synthetic-tongue.png)，在症状描述中输入 `演示，近一周口干`，然后提交。
2. 等待任务处理完成，查看报告。模拟适配器应返回 `is_demo: true`、模型版本 `mock-fixture-1.0`，并显示这是固定演示结果。图片为程序绘制的示例，无真人资料。
3. 在「我的」查看历史记录，或在报告页导出 PDF。示例图谱只用于展示交互。

也可在演示后端运行期间执行 `.\.venv\Scripts\python.exe scripts/verify_stack.py`，通过 HTTP 检查图片上传、分析任务、报告、历史和 PDF。

## 部署与配置

- 前端依赖由 [package.json](miniapp/package.json) 和 [package-lock.json](miniapp/package-lock.json) 声明。`npm run typecheck` 检查类型，`npm run build` 生成 `miniapp/dist/build/h5/`。网页采用哈希路由，生产部署可同源代理 `/api/v1`，或在构建时设置 `VITE_API_BASE_URL` 为明确的 HTTPS 后端地址。
- [前端配置模板](miniapp/.env.example) 含 API 地址和开发入口开关。[后端配置模板](.env.example) 含数据库、JWT、模型和检索服务设置。JWT 密钥、数据库口令、模型令牌及微信 AppSecret 由服务端读取。
- 正式环境使用 `APP_ENV=production`、`DEV_LOGIN_ENABLED=false` 和 `VITE_ENABLE_DEV_LOGIN=false`。数据库部署及迁移见 [MySQL 持久化](docs/mysql-persistence.md)。使用 `python -m app.cli create-user --username <账号>` 创建普通网页账号，使用 `create-admin --role knowledge_admin` 或 `ops_admin` 创建管理账号。命令从 `backend/` 执行，并在终端交互输入密码。
- 小程序沿用 `npm run dev:mp-weixin` 和 `npm run build:mp-weixin`。需要使用自己的小程序 AppID 和服务端微信配置。

## 模型与状态

浏览器登录、图片上传、分析任务、报告与历史均有实现。演示默认采用固定模拟输出。真实推理须另行准备合规的 YOLO 或多模态模型权重，启动对应服务，并在后端设置 `MODEL_PROVIDER=http`、`MODEL_BASE_URL` 及适用的 `MULTIMODAL_ENABLED`、`MODEL_API_KEY`。适配器协议与配置见 [模型接入](docs/yolo-integration.md)、[多模态服务](research/multimodal/README.md) 和 [教材检索](research/retrieval/README.md)。教材、用户上传、业务数据库和训练权重由部署者单独管理。公开仓库提供合成示例和启动流程。

联调验证涵盖模拟流程。实际模型结果、教材检索质量及正式环境部署需要用部署方的服务和索引单独验收。
