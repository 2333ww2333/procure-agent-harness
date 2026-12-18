<div align="center">

# 🛒 Procure Agent Harness

**企业级多 Agent 智能采购助手**

基于 DeepAgents + LangGraph 的前后端分离 Agent 系统
Next.js 16 前端 · FastAPI 后端 · MCP 工具网关 · HITL 人工审批 · 混合 RAG

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-1.2+-1C3C3C?logo=langgraph&logoColor=white)
![Next.js](https://img.shields.io/badge/Next.js-16-000000?logo=next.js&logoColor=white)
![MongoDB](https://img.shields.io/badge/MongoDB-7-47A248?logo=mongodb&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-yellow)

</div>

---

## ✨ 功能特性

| 能力 | 说明 |
|---|---|
| 🔄 **四阶段 Harness 状态机** | `planning → executing → reviewing → result`，阶段流转全程可观测，写进图状态而非提示词软约束 |
| 🛡️ **HITL 写操作审批** | 下单、改库存等写操作先中断等人工批准；幂等键防重复执行，审批记录落审计库 |
| 🧠 **三层记忆** | HOT（本轮）/ WARM（偏好+摘要，注入提示词）/ COLD（全部历史，按需检索），跨会话记住用户偏好 |
| 📚 **企业知识库 RAG** | BM25 + 向量双路检索，RRF 排名融合，回答带 `[KB-x]` 引用；本地 ONNX 向量模型免费离线 |
| 🔌 **MCP 工具网关** | 23 个业务工具统一由 FastMCP 网关提供，主 Agent 不直连数据库 |
| 👥 **子 Agent 委派** | 分析员 / 下单员两个 YAML 声明式子 Agent，按任务类型自动路由 |
| 📦 **代码执行沙箱** | `state` 内存模式（开发）/ `docker` 隔离模式（上线，seccomp 加固 + 预热池） |
| ⚡ **SSE 流式对话** | token / 工具调用 / 阶段 / 审批事件实时推送前端 |

## 🏗️ 架构总览

```mermaid
flowchart TB
    UI["🌐 Next.js 前端 :3000<br/>聊天窗 / 阶段条 / 审批卡片 / 知识库管理"]
    API["⚡ FastAPI :8000<br/>REST + SSE 接口"]
    AGENT["🤖 DeepAgents 主 Agent<br/>14 层中间件 + 工具 + 子 Agent"]
    MCP["🔌 MCP 网关 :9000<br/>23 个业务工具 + 写幂等 + 审批持久化"]
    BIZ["🏭 模拟业务系统 :8081<br/>零件 / 供应商 / 库存 / 订单"]
    DB[("🗄️ MongoDB :27017<br/>会话 / 记忆 / 知识库 / 审批审计")]

    UI -- "HTTP / SSE" --> API
    API --> AGENT
    AGENT -- "MCP 协议" --> MCP
    MCP -- "HTTP" --> BIZ
    AGENT --> DB
    API --> DB
```

## 🚀 快速开始

### 前置要求

| 组件 | 版本 | 说明 |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) | 最新版 | Python 环境与依赖管理（自动锁定 Python 3.12） |
| Node.js | >= 20 | 前端构建 |
| Docker Desktop | 近期版 | 只用于运行 MongoDB |
| DeepSeek API Key | — | 在 [platform.deepseek.com](https://platform.deepseek.com) 申请 |

### 三步启动

**1️⃣ 安装依赖**

```powershell
cd agent-service
uv sync              # 后端依赖一次装齐（约 150 个包）

cd ..\frontend
npm install          # 前端依赖
```

**2️⃣ 配置环境**

复制 `agent-service/.env.example` 为 `agent-service/.env`，填入 `DEEPSEEK_API_KEY`（其余默认即可）。

**3️⃣ 一键启动**

```powershell
# 在项目根目录执行（MongoDB + 4 个服务，逐个等健康检查通过才起下一个）
powershell -ExecutionPolicy Bypass -File agent-service\scripts\start_all.ps1
```

输出全部 `[OK]` 后，浏览器打开 **http://localhost:3000** 即可使用。

一键停止（进程全停，MongoDB 数据保留，脚本可重复执行）：

```powershell
powershell -ExecutionPolicy Bypass -File agent-service\scripts\stop_all.ps1
```

<details>
<summary>手动逐终端启动（备用：5 个终端按依赖顺序）</summary>

```powershell
# 终端 1：MongoDB
cd agent-service && docker compose up -d

# 终端 2：模拟业务系统
uv run python -m deploy.mock_biz

# 终端 3：MCP 网关
uv run python -m src.mcp_server.server_main

# 终端 4：主后端
uv run python -m src.api_view.web_main

# 终端 5：前端
cd frontend && npm run dev
```

</details>

### ✅ 验证启动成功

```powershell
curl http://localhost:8081/health          # {"code":200,...}
curl http://localhost:9000/health          # {"status":"ok","service":"mcp"}
curl http://localhost:8000/health          # components 全 ok（mcp/mongo/sandbox）
uv run python scripts/verify_tools.py      # MCP 工具加载数量: 23
```

打开 http://localhost:3000 发一句 **"查一下零件 5 的库存"**，返回真实数据即全链路通。

## ⚙️ 核心配置

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `DEEPSEEK_API_KEY` | — | 主对话 / 评审器 / 联网搜索共用（**必填**） |
| `MONGODB_URI` | `mongodb://localhost:27017` | MongoDB 地址 |
| `MONGODB_DB_NAME` | `procure_agent` | 数据库名 |
| `BIZ_BASE_URL` | `http://localhost:8081` | 业务系统地址（接真实系统只需改这一项） |
| `MCP_SERVER_URL` | `http://localhost:9000` | MCP 网关地址（自动拼 `/sse`） |
| `SANDBOX_BACKEND` | `state` | 沙箱模式：`state` 内存 / `docker` 真容器 |
| `SANDBOX_IMAGE` | `erp-sandbox:latest` | docker 模式专用镜像（预装 matplotlib/numpy） |

完整配置与逐项注释见 `agent-service/.env.example`。

## 📁 项目结构

```text
procure-agent-harness/
├── doc/                 # 开发文档（00~18 共 19 篇）
├── frontend/            # Next.js 16 前端 :3000
│   └── src/             #   lib(类型/SSE解析/api) hooks components app
└── agent-service/       # 后端全部
    ├── pyproject.toml   #   uv 依赖管理（唯一入口）
    ├── .env.example     #   环境配置模板（.env 不提交 Git）
    ├── docker-compose.yml   #   只编排 MongoDB
    ├── deploy/          #   模拟业务系统 :8081 + 沙箱镜像构建文件
    ├── scripts/         #   启停与验证脚本（start_all / stop_all / verify_tools）
    └── src/
        ├── agent/       #   Agent 核心：中间件/记忆/RAG/工具/沙箱/子Agent
        ├── api_view/    #   FastAPI :8000（SSE 聊天/历史/知识库）
        ├── mcp_server/  #   FastMCP :9000 网关
        └── skills/      #   技能库（渐进式披露）
```

## 📚 开发文档

完整开发文档在 [`doc/`](doc/)（00~18 共 19 篇，按代码依赖顺序分章，每份代码均可直接取用）：

| 章节 | 内容 |
|---|---|
| [00](doc/00-项目总览.md) | 项目总览 |
| [01](doc/01-环境部署指南.md) | 环境部署指南（含排查表） |
| [02](doc/02-架构总览与目录结构.md) | 架构总览与依赖分层 |
| 03~13 | 后端全部代码逐文件精讲（按依赖顺序） |
| [14](doc/14-前端开发说明.md) | 前端开发说明 |
| [15](doc/15-后端开发总施工单.md) | 后端开发总施工单（命名约定 / 分层策略 / 阶段验收） |
| [16](doc/16-项目总结构地图.md) | 项目总结构地图 |
| [17](doc/17-全流程启动手册.md) | 全流程启动手册（一键启停 + 5 条冒烟测试） |
| [18](doc/18-上线部署与后续迭代.md) | 上线部署与后续迭代 |

## ⚠️ 注意事项

- **密钥安全**：`.env` 不提交 Git，只提交 `.env.example`（key 留空）。
- **沙箱模式**：开发期 `SANDBOX_BACKEND=state` 为内存执行，无隔离；上线必须切 `docker` 模式。
- **沙箱专用镜像**：docker 模式下生成 PNG 图表需先构建预装 matplotlib/numpy 的镜像（沙箱容器无外网）：
  `docker build -t erp-sandbox:latest -f deploy/sandbox.Dockerfile deploy`，然后 `.env` 设 `SANDBOX_IMAGE=erp-sandbox:latest`。未构建时自动回退基础镜像，仅图表工具不可用。
- **RAG 向量模型**：首次联网自动下载 `BAAI/bge-small-zh-v1.5`（90MB，存 `agent-service/data/rag_cache`）；国内直连 HF 超时时设 `HF_ENDPOINT=https://hf-mirror.com`。未下载时检索自动降级纯 BM25，功能不受影响。
- **审批交互**：下单时若模型未生成订单号，会先弹"补充订单信息"卡——粘贴含 `orderNumber` 与 `orderDetail` 的 JSON 即可继续（见文档 17 章第 5 节）。
- **系统代理**：若系统代理（Clash 等）不稳定，DeepSeek 调用可能间歇 502。`start_all.ps1` 已自动清除代理变量；手动启动遇 502 可先 `$env:HTTP_PROXY=''` 再起服务。

## 🧰 技术栈

| 层 | 技术 |
|---|---|
| Agent 框架 | DeepAgents · LangGraph · LangChain |
| 工具协议 | FastMCP（SSE 传输） · langchain-mcp-adapters |
| Web 层 | FastAPI · uvicorn · sse-starlette |
| 持久化 | MongoDB（motor / pymongo） · fastembed（本地 ONNX 向量化） |
| 前端 | Next.js 16 · React 19 · Tailwind CSS 4 · TypeScript |
| 可观测 | 结构化日志 · Langfuse（可选） |
