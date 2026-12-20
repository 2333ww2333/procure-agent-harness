# 09-Agent工具集（一）（完整代码版）

**施工阶段**：阶段 4（依赖 03/05/07/08）

不依赖沙箱的工具：联网搜索/抓取、写校验、技能管理、记忆工具、RAG 工具、MCP 加载器、审批侧工具。

> 本章每份代码都是完整整份文件（非片段），路径为 procure-agent-harness 里的实际路径，并通过 Python 编译验证。
> 若同一文件在多个章节出现，只在首次出现的章节贴完整代码，其余位置只给引用。
> 复制 .md 文件（AGENTS.md/SKILL.md 等）时必须从代码块源码里整段复制——从渲染后的视图复制会吞掉内层 ``` 围栏行。
> 编写顺序 = 下面文件顺序。**按 03 章到本章的顺序依次完成各文件**——中途报 ModuleNotFoundError 说明前面的文件还没创建。

## 本章文件清单

| 序号 | 路径 | 获取方式 | 说明 |
|---|---|---|---|---|
| 1 | `src/agent/tools/web_search.py` | A | 联网搜索（DeepSeek Responses API） |
| 2 | `src/agent/tools/write_validation.py` | A | 写操作参数校验 |
| 3 | `src/agent/tools/skill_management.py` | A | 技能安装/管理 |
| 4 | `src/agent/tools/memory_tools.py` | A | 记忆读写工具 |
| 5 | `src/agent/tools/rag_tools.py` | A | 知识库检索工具 |
| 6 | `src/agent/tools/mcp_client.py` | B | 从 :9000 加载 MCP 工具为 LangChain 工具 |
| 7 | `src/agent/tools/hitl_tools.py` | B | 人工审批侧工具 |
| 8 | `src/agent/tools/assign_skill.py` | A | 技能分配工具 |

---

## <a id="f-1"></a> [⬇](#f-2) 文件 1/8：`agent-service/src/agent/tools/web_search.py`

**获取方式** A｜**作用** 联网搜索（DeepSeek Responses API）

```python
"""使用 DeepSeek Responses API 的内置 web_search 工具。"""

import httpx
from langchain_core.tools import tool

from ..log_utils import agent_logger
from ..env_utils import get_env


@tool
def web_search(query: str) -> str:
    """搜索互联网获取实时信息。

    Args:
        query: 搜索查询内容，例如"摩托车火花塞市场价格趋势 2026"

    Returns:
        搜索结果摘要文本.
    """
    # 主 Agent、grader 和联网搜索统一使用 DeepSeek key。
    api_key = get_env("DEEPSEEK_API_KEY", "")
    if not api_key:
        return "错误: 未配置 DEEPSEEK_API_KEY，无法执行网络搜索"

    try:
        # DeepSeek Responses API 的 web_search 是服务端执行的内置工具，
        # 不需要再配置 DashScope/Tavily 等第二个搜索 Key。
        response = httpx.post(
            get_env(
                "DEEPSEEK_RESPONSES_URL",
                "https://api.deepseek.com/responses",
            ),
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                # 搜索接口只接受 DeepSeek 搜索模型；不要复用可能仍是
                # qwen3.8-27b 等旧配置的 LLM_MODEL。
                "model": get_env("WEB_SEARCH_MODEL", "deepseek-flash"),
                "instructions": (
                    "你是一个联网搜索助手。请使用 web_search 获取最新、可靠的信息，"
                    "用中文总结结果；如果搜索结果不足或无法确认，请明确说明。"
                ),
                "input": query,
                "tools": [{"type": "web_search"}],
                # web_search 工具被显式要求调用，避免模型只凭训练记忆回答。
                "tool_choice": {"type": "web_search"},
                "temperature": 0.3,
                "max_output_tokens": 2000,
            },
            timeout=30,
        )

        if response.status_code == 200:
            result = response.json()
            content = _extract_response_text(result)
            if not content:
                return "搜索成功，但 DeepSeek 没有返回可读摘要"
            agent_logger.info(f"Web search completed for: {query[:50]}")
            return content
        else:
            try:
                error = response.json().get("error", {}).get(
                    "message", str(response.status_code)
                )
            except Exception:
                error = response.text or str(response.status_code)
            return f"搜索失败: {error}"

    except httpx.TimeoutException:
        return "搜索超时，请稍后重试"
    except Exception as e:
        agent_logger.error(f"Web search error: {e}")
        return f"搜索异常: {str(e)}"


def _extract_response_text(payload: dict) -> str:
    """兼容 Responses API 的 output_text 及原始 output 两种返回形态。"""
    output_text = payload.get("output_text")
    if isinstance(output_text, str) and output_text.strip():
        return output_text.strip()

    chunks: list[str] = []
    for item in payload.get("output", []) or []:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        content = item.get("content", [])
        if isinstance(content, str):
            chunks.append(content)
            continue
        for block in content or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") in {"output_text", "text"}:
                text = block.get("text")
                if isinstance(text, str) and text.strip():
                    chunks.append(text.strip())
    return "\n".join(chunks).strip()
```

---

## <a id="f-2"></a> [⬇](#f-3) 文件 2/8：`agent-service/src/agent/tools/write_validation.py`

**获取方式** A｜**作用** 写操作参数校验

```python
"""把订单写入校验错误交还给模型，不触发审批，也不访问 Biz。"""
import json

from langchain_core.tools import tool


@tool
def report_write_validation_error(tool_name: str, error: str) -> str:
    """返回订单写入前的确定性校验错误。这是内部工具，不要主动调用。

    Args:
        tool_name: 被拦截的写工具名
        error: 校验错误说明
    """
    return json.dumps(
        {
            "code": 400,
            "validation_error": True,
            "tool_name": tool_name,
            "message": error,
            "data": None,
        },
        ensure_ascii=False,
    )
```

---

## <a id="f-3"></a> [⬇](#f-4) 文件 3/8：`agent-service/src/agent/tools/skill_management.py`

**获取方式** A｜**作用** 技能安装/管理

```python
"""用户自定义 Skill 的发现工具。"""
from __future__ import annotations

from langchain_core.tools import tool

from ..config import skills_store_namespace
from ..runtime_context import get_current_store, get_current_user_id


@tool
def list_user_skills() -> str:
    """列出当前用户已安装、会在沙箱重建后自动恢复的自定义 Skills。

    当用户要求使用、查看或确认已安装的自定义 Skill 时，先调用此工具；返回的
    Skill 位于 ``/skills/custom/<skill_name>/``，可再读取其中的 ``SKILL.md``。
    """
    store = get_current_store()
    if store is None:
        return "当前没有可用的持久化 Store，无法列出用户自定义 Skills。"

    user_id = get_current_user_id()
    try:
        items = store.search(skills_store_namespace(user_id))
    except Exception as exc:
        return f"读取用户自定义 Skills 失败: {exc}"

    skills: dict[str, int] = {}
    for item in items or []:
        key = getattr(item, "key", "")
        if not isinstance(key, str) or not key:
            continue
        skill_name = key.replace("\\", "/").split("/", 1)[0]
        if skill_name:
            skills[skill_name] = skills.get(skill_name, 0) + 1

    if not skills:
        return "当前用户还没有持久化的自定义 Skills。"

    lines = [
        f"- {name}: {count} 个文件，路径 /skills/custom/{name}/"
        for name, count in sorted(skills.items())
    ]
    return "当前用户可用的自定义 Skills：\n" + "\n".join(lines)
```

---

## <a id="f-4"></a> [⬇](#f-5) 文件 4/8：`agent-service/src/agent/tools/memory_tools.py`

**获取方式** A｜**作用** 记忆读写工具

```python
"""记忆工具：让 Agent 能按需检索 COLD 层、并显式写入长期记忆。

COLD 层不进 system_prompt，靠这两个工具按需取用——这也是"按需检索"和
"全量注入"的分界线：系统提示词里只有 WARM 的少量高信号内容，历史细节
等真正被问到时再捞。
"""
from __future__ import annotations

from langchain_core.tools import tool

from ..memory.config import DEFAULT_MEMORY_CONFIG
from ..memory.keeper import MemoryKeeper
from ..memory.types import EPISODIC, PROCEDURAL, SEMANTIC
from ..runtime_context import get_current_store, get_current_user_id


@tool
def read_memory(query: str, limit: int = 5) -> str:
    """检索与当前问题相关的历史记忆（跨会话）。

    当出现以下情况时先调用本工具，再回答：
    - 用户提到"上次""之前""之前那家供应商"等跨会话指代
    - 用户问起过去做过的分析、下过的订单、得出的结论
    - 需要沿用用户此前表达过的偏好或约定

    Args:
        query: 检索意图，用自然语言描述要找什么
        limit: 返回条数，默认 5

    Returns:
        命中的历史记忆列表（含类型、日期、相关度），没有命中会明确说明。
    """
    store = get_current_store()
    if store is None:
        return "当前没有可用的持久化 Store，无法检索历史记忆。"

    user_id = get_current_user_id()
    try:
        keeper = MemoryKeeper(store, user_id, DEFAULT_MEMORY_CONFIG)
        return keeper.search_text(query, k=max(1, min(int(limit or 5), 20)))
    except Exception as exc:
        return f"检索历史记忆失败: {exc}"


@tool
def remember(content: str, key: str = "", memory_type: str = "semantic") -> str:
    """把需要长期记住的信息写入记忆，后续会话会自动生效。

    当用户说"记住…""以后都…""默认…"时调用本工具，而不是只在当前回答里应付。

    Args:
        content: 要记住的内容，一句话说清楚
        key: 冲突键。同一 key 再次写入会替换旧值（旧值保留为历史），
             例如图表偏好用 preferred_chart_type；留空则按内容自动生成
        memory_type: semantic（事实/偏好，默认）或 procedural（做事的方法/经验）

    Returns:
        写入结果说明。
    """
    store = get_current_store()
    if store is None:
        return "当前没有可用的持久化 Store，无法写入记忆。"

    normalized = (memory_type or "semantic").strip().lower()
    if normalized not in (SEMANTIC, PROCEDURAL, EPISODIC):
        return f"不支持的记忆类型: {memory_type}（可选 semantic / procedural）"
    if normalized == EPISODIC:
        return "情节记忆由系统在会话结束时自动归档，不能手动写入；请改用 semantic 或 procedural。"

    user_id = get_current_user_id()
    content = (content or "").strip()
    if not content:
        return "记忆内容不能为空。"

    try:
        keeper = MemoryKeeper(store, user_id, DEFAULT_MEMORY_CONFIG)
        if normalized == PROCEDURAL:
            item = keeper.upsert_procedural(
                key=key or content[:40], content=content, confidence=0.9
            )
        else:
            item = keeper.upsert_semantic(
                key=key or content[:40], content=content, confidence=0.9,
                evidence="用户显式要求记住",
            )
        if item is None:
            return "记忆写入失败。"
        return f"已记住（{normalized}）：{content}"
    except Exception as exc:
        return f"写入记忆失败: {exc}"
```

---

## <a id="f-5"></a> [⬇](#f-6) 文件 5/8：`agent-service/src/agent/tools/rag_tools.py`

**获取方式** A｜**作用** 知识库检索工具

```python
"""知识库 RAG 工具：供主 Agent 与子 Agent 按需检索企业制度、SOP、合同、技术规格书与手册。

与 memory_tools.py 遵循相同原则：知识库正文不塞进 system_prompt，靠工具按需精准检索，
并返回带结构化引用标签（[KB-1] 文件名 §章节 / 页码）的证据片段。
"""
from __future__ import annotations

from langchain_core.tools import tool

from ..observability import event as obs_event
from ..rag.config import DEFAULT_RAG_CONFIG
from ..rag.service import get_rag_service
from ..runtime_context import get_current_user_id


@tool
def search_knowledge_base(
    query: str,
    category: str = "",
    top_k: int = 5,
    doc_id: str = "",
) -> str:
    """检索企业知识库（采购制度、审批规范、SOP、供应商合同条款、零部件规格书、验收标准、操作手册）。

    当用户询问以下内容时，必须优先调用本工具获取真实依据，不得凭空编造：
    - 采购制度、审批权限与金额门槛、合规/风控流程、SOP
    - 供应商准入条件、合同条款、违约赔付、质保与结算约定
    - 零部件技术规格参数、国标/行标验收规范、故障排查与选型手册

    注意：实时库存、订单金额、供应商列表等 Biz 动态业务数据请继续调用 MCP 工具。

    Args:
        query: 检索问题或关键词（可包含零件型号、SKU、条款主题等）
        category: 可选文档分类过滤（policy / sop / contract / spec / manual / general），留空表示全库检索
        top_k: 返回最相关的片段数量，默认 5（上限 20）
        doc_id: 可选，限定只在某个文档 ID 内检索

    Returns:
        带编号引用标签（如 [KB-1] 文件名 §章节）的检索结果列表；未命中时会明确说明。
    """
    user_id = get_current_user_id()
    service = get_rag_service()
    k = max(1, min(int(top_k or DEFAULT_RAG_CONFIG.default_top_k), DEFAULT_RAG_CONFIG.max_top_k))

    try:
        hits, meta = service.search(
            query,
            top_k=k,
            category=(category or "").strip().lower() or None,
            doc_id=(doc_id or "").strip() or None,
            user_id=user_id,
            include_shared=True,
        )
    except Exception as exc:
        obs_event("rag.search", success=False)
        return f"检索企业知识库失败: {exc}"

    obs_event(
        "rag.search",
        success=True,
        hybrid=(meta.get("mode") == "hybrid"),
        hit_count=int(meta.get("hit_count", 0)),
        total_candidates=int(meta.get("total_candidates", 0)),
        top_score=float(meta.get("top_score", 0.0)),
        latency_ms=float(meta.get("latency_ms", 0.0)),
    )

    if not hits:
        docs = service.list_docs(user_id=user_id, include_shared=True)
        if not docs:
            return "当前企业知识库中尚无任何已入库文档。请先在「知识库管理」中上传相关制度、合同或手册文档。"
        return (
            f"在知识库中未检索到与“{query}”直接相关的内容（检索模式: {meta.get('mode')}，"
            f"候选切片数: {meta.get('total_candidates', 0)}）。可尝试换用更具体的关键词，或先调用 list_knowledge_docs 查看已入库文档目录。"
        )

    lines = [
        f"共命中 {len(hits)} 条知识库证据（检索模式: {meta.get('mode')}, 耗时: {meta.get('latency_ms')}ms）。"
        "回答时请标注对应的 [KB-编号] 来源引用：",
        "",
    ]
    for hit in hits:
        c = hit.chunk
        score_info = f"score={hit.score:.4f}"
        if hit.vector_score is not None:
            score_info += f", vec={hit.vector_score:.3f}"
        if hit.bm25_score is not None:
            score_info += f", bm25={hit.bm25_score:.2f}"
        lines.append(
            f"### {hit.format_citation()}  "
            f"(doc_id={c.doc_id}, chunk={c.chunk_index}, category={c.category}, {score_info})"
        )
        lines.append(c.content)
        lines.append("")
    return "\n".join(lines).strip()


@tool
def list_knowledge_docs(category: str = "") -> str:
    """查看企业知识库中已入库的文档清单（含文档 ID、文件名、分类、切片数和简介）。

    当不确定知识库里有哪些制度/手册/合同时，或需要定向检索某份文档前，调用本工具。

    Args:
        category: 可选分类过滤（policy / sop / contract / spec / manual / general），留空列出全部
    """
    user_id = get_current_user_id()
    service = get_rag_service()
    try:
        docs = service.list_docs(
            category=(category or "").strip().lower() or None,
            user_id=user_id,
            include_shared=True,
        )
    except Exception as exc:
        return f"获取知识库文档清单失败: {exc}"

    if not docs:
        return "当前知识库中没有符合条件的文档。"

    lines = [f"当前知识库共有 {len(docs)} 份可用文档：", ""]
    lines.append("| doc_id | 文件名 | 分类 | 切片数 | 可见范围 | 更新时间 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for d in docs:
        scope_label = "共享" if d.scope == "shared" else "个人"
        lines.append(
            f"| {d.doc_id} | {d.filename} | {d.category} | {d.chunk_count} | {scope_label} | {d.updated_at} |"
        )
    return "\n".join(lines)


@tool
def get_chunk_context(doc_id: str, chunk_index: int, window: int = 1) -> str:
    """获取某条命中知识切片的前后相邻上下文。

    当 search_knowledge_base 返回的某个片段在关键条款、表格或步骤处被截断时，
    传入其 doc_id 与 chunk_index 调用本工具补全上下文。

    Args:
        doc_id: 文档 ID（由 search_knowledge_base 或 list_knowledge_docs 返回）
        chunk_index: 目标切片序号（从 0 开始）
        window: 向前和向后各扩展几个切片，默认 1（最大 3）
    """
    user_id = get_current_user_id()
    service = get_rag_service()
    safe_window = max(0, min(int(window if window is not None else 1), 3))

    doc = service.get_doc(doc_id)
    if doc is None:
        return f"未找到文档: {doc_id}"
    if doc.scope != "shared" and doc.scope != f"user:{user_id}":
        return f"无权访问该文档: {doc_id}"

    chunks = service.get_chunk_context(doc_id, int(chunk_index), window=safe_window)
    if not chunks:
        return f"未找到文档 {doc_id} 在切片 {chunk_index} 附近的上下文。"

    lines = [f"文档 `{doc.filename}` ({doc_id}) 切片 #{chunk_index} 周边上下文：", ""]
    for c in chunks:
        marker = " [当前命中]" if c.chunk_index == int(chunk_index) else ""
        sec = f" §{c.section_path}" if c.section_path else ""
        page = f" (p.{c.page})" if c.page is not None else ""
        lines.append(f"#### Chunk #{c.chunk_index}{marker}{sec}{page}")
        lines.append(c.content)
        lines.append("")
    return "\n".join(lines).strip()
```

---

## <a id="f-6"></a> [⬇](#f-7) 文件 6/8：`agent-service/src/agent/tools/mcp_client.py`

**获取方式** B｜**作用** 从 :9000 加载 MCP 工具为 LangChain 工具

```python
"""
MCP 工具加载模块
使用 langchain-mcp-adapters 连接 MCP Server（SSE模式），获取所有 业务工具

生产级实现：
- 连接重试（指数退避）
- 连接健康检查
- 优雅降级（MCP不可用时返回空工具列表，Agent仍可对话）
"""
import asyncio
import threading
import time
from typing import List
from langchain_core.tools import BaseTool
from langchain_mcp_adapters.client import MultiServerMCPClient

from ..config import MCP_SERVER_URL, MCP_SSE_URL
from ..log_utils import mcp_logger

# 重试配置
MAX_RETRIES = 3
RETRY_BASE_DELAY = 1.0  # 秒
RETRY_BACKOFF_FACTOR = 2.0

# 缓存（避免重复连接）
_cached_tools: List[BaseTool] | None = None
_cache_time: float = 0
CACHE_TTL = 300  # 5分钟缓存
_load_tls = threading.local()
_public_lock = threading.Lock()
_public_last = {"count": 0, "degraded": True, "loaded": False}


def _remember_load(tools: List[BaseTool]) -> List[BaseTool]:
    """记录本次加载结果。空列表不写入缓存，会话层会据此做降级 TTL。"""
    info = {"count": len(tools), "degraded": len(tools) == 0, "loaded": True}
    _load_tls.last = info
    with _public_lock:
        _public_last.update(info)
    return tools


def last_load_info() -> dict:
    """供 AgentLoader 在构建线程内读取 MCP 工具数。"""
    info = getattr(_load_tls, "last", None)
    if not isinstance(info, dict):
        return {"count": 0, "degraded": True, "loaded": False}
    return {
        "count": int(info.get("count", 0)),
        "degraded": bool(info.get("degraded", True)),
        "loaded": bool(info.get("loaded", False)),
    }


def public_load_info() -> dict:
    """进程内最近一次加载结果，给 /health 用。"""
    with _public_lock:
        return dict(_public_last)


async def load_mcp_tools(force_refresh: bool = False) -> List[BaseTool]:
    """
    异步加载 MCP 工具列表（带重试和缓存）.

    Args:
        force_refresh: 强制刷新缓存

    Returns:
        MCP 工具列表，连接失败时返回空列表
    """
    global _cached_tools, _cache_time

    # 检查缓存
    if not force_refresh and _cached_tools is not None:
        if time.time() - _cache_time < CACHE_TTL:
            return _remember_load(_cached_tools)

    mcp_logger.info(f"Connecting to MCP Server: {MCP_SSE_URL}")

    last_error = None
    for attempt in range(MAX_RETRIES):
        try:
            client = MultiServerMCPClient(
                {
                    "biz": {
                        "url": MCP_SSE_URL,
                        "transport": "sse",
                    }
                }
            )

            tools = await client.get_tools()

            if tools:
                _cached_tools = tools
                _cache_time = time.time()
                mcp_logger.info(
                    f"Loaded {len(tools)} MCP tools: {[t.name for t in tools]}"
                )
                return _remember_load(tools)
            else:
                mcp_logger.warning("MCP Server returned 0 tools")
                return _remember_load([])

        except Exception as e:
            last_error = e
            delay = RETRY_BASE_DELAY * (RETRY_BACKOFF_FACTOR ** attempt)
            mcp_logger.warning(
                f"MCP connection attempt {attempt + 1}/{MAX_RETRIES} failed: {e}. "
                f"Retrying in {delay:.1f}s..."
            )
            if attempt < MAX_RETRIES - 1:
                await asyncio.sleep(delay)

    mcp_logger.error(
        f"All {MAX_RETRIES} MCP connection attempts failed. Last error: {last_error}. "
        f"Agent will operate without Biz tools."
    )
    return _remember_load([])


def load_mcp_tools_sync(force_refresh: bool = False) -> List[BaseTool]:
    """
    同步包装：加载 MCP 工具列表

    处理各种事件循环状态：
    - 无事件循环 → asyncio.run()
    - 有运行中的事件循环 → ThreadPoolExecutor + asyncio.run()
    """
    # 先检查缓存
    global _cached_tools, _cache_time
    if not force_refresh and _cached_tools is not None:
        if time.time() - _cache_time < CACHE_TTL:
            return _remember_load(_cached_tools)

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop and loop.is_running():
        # 在异步上下文中（如 FastAPI startup）。线程池里的记录不会回到当前线程。
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(asyncio.run, load_mcp_tools(force_refresh))
            return _remember_load(future.result(timeout=30))
    else:
        # 无运行中的事件循环
        return _remember_load(asyncio.run(load_mcp_tools(force_refresh)))


def invalidate_cache():
    """清除工具缓存（MCP Server 重启后调用）"""
    global _cached_tools, _cache_time
    _cached_tools = None
    _cache_time = 0
    mcp_logger.info("MCP tools cache invalidated")
```

---

## <a id="f-7"></a> [⬇](#f-8) 文件 7/8：`agent-service/src/agent/tools/hitl_tools.py`

**获取方式** B｜**作用** 人工审批侧工具

```python
"""
HITL 人工介入工具
request_order_info - 当订单必填字段缺失时，向用户请求补充信息
"""
import json
import re
from typing import Optional
from langchain_core.tools import tool
from langgraph.types import interrupt

from ..log_utils import agent_logger

# 订单必填字段
# 定义订单必填字段列表
# 这些字段在创建或更新订单时必须提供，否则数据不完整
# orderNumber: 订单编号（唯一标识）
# orderDetail: 订单明细列表（包含具体商品信息）
ORDER_REQUIRED_FIELDS = ["orderNumber", "orderDetail"]

# 定义订单明细必填字段列表
# 每个订单明细项必须包含以下三个字段
# partId: 商品/零件ID（标识具体商品）
# quantity: 订购数量（必须是正数）
# unitPrice: 商品单价（必须是正数）
ORDER_DETAIL_REQUIRED_FIELDS = ["partId", "quantity", "unitPrice"]


def validate_order_data(data: dict) -> list:
    """校验订单数据，返回缺失字段列表"""
    missing = []
    for field in ORDER_REQUIRED_FIELDS:
        if field not in data or data[field] is None:
            missing.append(field)

    if "orderDetail" in data and data["orderDetail"]:
        for i, detail in enumerate(data["orderDetail"]):
            for field in ORDER_DETAIL_REQUIRED_FIELDS:
                if field not in detail or detail[field] is None:
                    missing.append(f"orderDetail[{i}].{field}")
    elif "orderDetail" not in missing:
        missing.append("orderDetail (至少需要一条明细)")

    return missing

def parse_supplement_text(text: str, current_data: dict) -> dict:
    """解析用户补充的自由文本，提取结构化数据
    
    支持两种格式：
    1. JSON 格式：直接解析合并
    2. 自由文本：用正则提取关键字段
       例如 "零件ID=5 数量100 单价25.5" → {"orderDetail": [{"partId": 5, ...}]}
    """
    
    # ============ 第1步：复制当前数据（避免修改原始数据） ============
    # 将 current_data 复制一份，作为返回结果的基础
    # 这样既保留了已有数据，又不会影响外部传入的字典 current_data是原有的数据
    result = dict(current_data)
    
    # ============ 第2步：尝试 JSON 格式解析 ============
    # 先尝试把输入文本当作 JSON 字符串解析
    # 因为用户可能直接粘贴 JSON 格式的数据
    try:
        # 将 JSON 字符串解析为 Python 字典
        # 例如: '{"orderNumber": "ORD001", "quantity": 100}' → {"orderNumber": "ORD001", "quantity": 100}
        parsed = json.loads(text)
        
        # 检查解析结果是否为字典类型
        # 只有字典才能和当前数据合并
        if isinstance(parsed, dict):
            # 将解析出的数据更新到结果中
            # 如果字段已存在则覆盖，不存在则新增
            # 例如: result 有 "orderNumber"，parsed 有 "quantity" → 两者合并
            result.update(parsed)
            # JSON 解析成功，直接返回合并后的结果
            return result
            
    # 捕获 JSON 解析错误（非 JSON 格式或格式错误）
    except (json.JSONDecodeError, TypeError):
        # 解析失败则继续往下执行，尝试自由文本解析
        pass
    
    # ============ 第3步：自由文本正则解析 ============
    # 如果 JSON 解析失败，尝试从自然语言中提取关键信息
    
    # ----- 3.1 提取 partId（物料/零件 ID） -----
    # 正则表达式: r'(?:partId|物料\s*ID|零件\s*ID)[=:\s]*(\d+)'
    # 解释:
    #   (?:partId|物料\s*ID|零件\s*ID)  - 匹配关键词（不捕获分组）
    #     - partId: 英文字段名
    #     - 物料\s*ID: 中文"物料ID"或"物料 ID"
    #     - 零件\s*ID: 中文"零件ID"或"零件 ID"
    #   [=:\s]*  - 匹配分隔符：等号、冒号或空格（0个或多个）
    #   (\d+)    - 捕获组：匹配1个或多个数字（零件ID的值）
    # 
    # 匹配示例:
    #   "partId=123"      → 匹配 "123"
    #   "物料ID: 456"     → 匹配 "456"
    #   "零件 ID 789"     → 匹配 "789"
    part_id_match = re.search(r'(?:partId|物料\s*ID|零件\s*ID)[=:\s]*(\d+)', text, re.IGNORECASE)
    
    if part_id_match:
        # 如果匹配到 partId，将其添加到订单明细中
        # result.setdefault("orderDetail", [{}]) 的含义:
        #   - 如果 result 中有 "orderDetail" 字段，获取它的值
        #   - 如果没有，设置默认值为 [{}]（一个包含空字典的列表）
        # [0] 取列表中的第一个元素（第一个订单明细项）
        # ["partId"] = int(...) 设置 partId 字段，并转为整数
        # 
        # 这样做的目的是：如果 orderDetail 还不存在，自动创建它
        result.setdefault("orderDetail", [{}])[0]["partId"] = int(part_id_match.group(1))
    
    # ----- 3.2 提取 quantity（数量） -----
    # 正则表达式: r'(?:quantity|数量)[=:\s]*(\d+)'
    # 解释:
    #   (?:quantity|数量)  - 匹配关键词（不捕获分组）
    #     - quantity: 英文字段名
    #     - 数量: 中文字段名
    #   [=:\s]*  - 匹配分隔符：等号、冒号或空格
    #   (\d+)    - 捕获组：匹配1个或多个数字（数量的值）
    #
    # 匹配示例:
    #   "quantity=100"    → 匹配 "100"
    #   "数量: 200"       → 匹配 "200"
    qty_match = re.search(r'(?:quantity|数量)[=:\s]*(\d+)', text, re.IGNORECASE)
    
    if qty_match:
        # 将提取的数量添加到订单明细的第一项
        # 同样，如果 orderDetail 不存在则自动创建
        result.setdefault("orderDetail", [{}])[0]["quantity"] = int(qty_match.group(1))
    
    # ----- 3.3 提取 unitPrice（单价） -----
    # 正则表达式: r'(?:unitPrice|单价)[=:\s]*([\d.]+)'
    # 解释:
    #   (?:unitPrice|单价)  - 匹配关键词（不捕获分组）
    #     - unitPrice: 英文字段名
    #     - 单价: 中文字段名
    #   [=:\s]*  - 匹配分隔符：等号、冒号或空格
    #   ([\d.]+) - 捕获组：匹配数字和点号（支持小数）
    #     - \d 匹配数字
    #     - \. 匹配小数点
    #     - 例如: "25.5"、"100"、"99.99"
    #
    # 匹配示例:
    #   "unitPrice=25.5"  → 匹配 "25.5"
    #   "单价: 100"       → 匹配 "100"
    #   "单价 99.99"      → 匹配 "99.99"
    price_match = re.search(r'(?:unitPrice|单价)[=:\s]*([\d.]+)', text, re.IGNORECASE)
    
    if price_match:
        # 将提取的单价添加到订单明细的第一项，转为浮点数
        result.setdefault("orderDetail", [{}])[0]["unitPrice"] = float(price_match.group(1))
    
    # ============ 第4步：返回处理后的结果 ============
    # 将合并了提取数据的字典返回给调用者
    return result

@tool
def request_order_info(extracted_data: str, missing_fields: str) -> str:
    """当订单必填字段缺失时，向用户请求补充信息。此工具会暂停执行等待用户输入。

    Args:
        extracted_data: 当前已提取的订单数据JSON字符串
        missing_fields: 缺失字段列表JSON字符串，例如 ["partId", "quantity"]

    Returns:
        完整的订单数据JSON（所有必填字段已填充）
    """
    try:
        data = json.loads(extracted_data) if isinstance(extracted_data, str) else extracted_data
    except json.JSONDecodeError:
        data = {}

    try:
        missing = json.loads(missing_fields) if isinstance(missing_fields, str) else missing_fields
    except json.JSONDecodeError:
        missing = []

    agent_logger.info(f"Requesting order info supplement. Missing: {missing}")

    # 循环：校验 → 中断等待补充 → 解析 → 校验 ... 直到完整
    max_rounds = 5
    for round_num in range(max_rounds):
        if not missing:
            return json.dumps(data, ensure_ascii=False, indent=2)

        # 触发中断，等待用户补充
        supplement = interrupt({
            "type": "order_info_request",
            "missing_fields": missing,
            "current_data": data,
            "message": f"请补充以下订单信息: {', '.join(missing)}",
        })

        # 解析用户补充内容
        supplement_text = ""
        if isinstance(supplement, dict):
            supplement_text = supplement.get("supplement", "")
        elif isinstance(supplement, str):
            supplement_text = supplement

        # 合并数据
        data = parse_supplement_text(supplement_text, data)

        # 重新校验
        missing = validate_order_data(data)
        agent_logger.info(f"Round {round_num + 1}: still missing {missing}")

    # 超过最大轮次
    if missing:
        return json.dumps({
            "error": f"经过{max_rounds}轮补充仍有字段缺失: {missing}",
            "current_data": data,
        }, ensure_ascii=False)

    return json.dumps(data, ensure_ascii=False, indent=2)
```

---

## <a id="f-8"></a> [⬇](#verify) 文件 8/8：`agent-service/src/agent/tools/assign_skill.py`

**获取方式** A｜**作用** 技能分配工具

```python
"""
技能分配工具
下载 → 创建 → 测试 → 分配 → 持久化
"""
import os
import shutil
from pathlib import Path
from langchain_core.tools import tool

from ..log_utils import agent_logger

SKILLS_BASE_DIR = Path(__file__).parent.parent.parent / "skills"


@tool
def assign_skill(skill_name: str, agent_name: str = "main") -> str:
    """将技能分配给指定的 Agent。

    Args:
        skill_name: 技能名称（目录名），例如 "procurement-analysis"
        agent_name: 目标Agent名称，"main" 表示主Agent，其他为子Agent名称

    Returns:
        分配结果描述
    """
    # 查找技能目录
    skill_path = None
    for scope_dir in SKILLS_BASE_DIR.iterdir():
        if scope_dir.is_dir():
            candidate = scope_dir / skill_name
            if candidate.exists() and (candidate / "SKILL.md").exists():
                skill_path = candidate
                break

    if skill_path is None:
        # 也检查直接在 scope 下的 .md 文件
        for scope_dir in SKILLS_BASE_DIR.iterdir():
            if scope_dir.is_dir():
                candidate = scope_dir / f"{skill_name}.md"
                if candidate.exists():
                    skill_path = candidate
                    break

    if skill_path is None:
        available = []
        for scope_dir in SKILLS_BASE_DIR.iterdir():
            if scope_dir.is_dir():
                for item in scope_dir.iterdir():
                    if item.is_dir() and (item / "SKILL.md").exists():
                        available.append(item.name)
        return f"技能 '{skill_name}' 未找到。可用技能: {', '.join(available)}"

    # 如果目标是子Agent，复制到对应 scope。
    if agent_name != "main":
        target_dir = SKILLS_BASE_DIR / agent_name / skill_name
        if not target_dir.exists():
            target_dir.parent.mkdir(parents=True, exist_ok=True)
            if skill_path.is_dir():
                shutil.copytree(skill_path, target_dir)
            else:
                shutil.copy2(skill_path, target_dir / skill_path.name)
            agent_logger.info(f"Skill '{skill_name}' assigned to agent '{agent_name}'")
            return f"技能 '{skill_name}' 已成功分配给 Agent '{agent_name}'"
        else:
            return f"技能 '{skill_name}' 已存在于 Agent '{agent_name}' 中"

    agent_logger.info(f"Skill '{skill_name}' verified for main agent")
    return f"技能 '{skill_name}' 已在主 Agent 技能库中可用"
```

---

<a id="verify"></a>
## 本章验证

```powershell
uv run python -c "import src.agent.tools.mcp_client; print('导入 OK')"  # 若报缺 Mongo 连接属正常，阶段3联调时解决
```

---

[上一章：08-企业知识库RAG](08-企业知识库RAG.md) ｜ [下一章：10-代码执行沙箱](10-代码执行沙箱.md)
