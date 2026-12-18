# 13-中间件栈与主Agent组装与API层（终章）（完整代码版）

**施工阶段**：阶段 6/8（依赖前面所有章节）

终章：13 个中间件 → 装配清单 → 子 Agent → main_agent 总装 → agent_loader 会话管理 → SSE 聊天/历史/知识库接口 → FastAPI 入口。完成本章，后端即可完整启动。

> 本章每份代码都是完整整份文件（非片段），路径为 procure-agent-harness 里的实际路径，并通过 Python 编译验证。
> 若同一文件在多个章节出现，只在首次出现的章节贴完整代码，其余位置只给引用。
> 复制 .md 文件（AGENTS.md/SKILL.md 等）时必须从代码块源码里整段复制——从渲染后的视图复制会吞掉内层 ``` 围栏行。
> 编写顺序 = 下面文件顺序。**按 03 章到本章的顺序依次完成各文件**——中途报 ModuleNotFoundError 说明前面的文件还没创建。

## 本章文件清单

| 序号 | 路径 | 获取方式 | 说明 |
|---|---|---|---|---|
| 1 | `src/agent/middlewares/context_injection.py` | B | 运行上下文注入 system prompt |
| 2 | `src/agent/middlewares/json_grader.py` | B | 模型打分器 |
| 3 | `src/agent/middlewares/sandbox_breaker.py` | A | 沙箱熔断器 |
| 4 | `src/agent/middlewares/sandbox_health.py` | A | 沙箱健康检查 |
| 5 | `src/agent/middlewares/skills_sync.py` | A | 技能同步 |
| 6 | `src/agent/middlewares/user_skills_restore.py` | A | 用户技能恢复 |
| 7 | `src/agent/middlewares/tools_summarization.py` | A | 工具结果摘要压缩 |
| 8 | `src/agent/middlewares/warm_memory.py` | B | WARM 层记忆注入 |
| 9 | `src/agent/middlewares/memory_update.py` | B | 记忆更新 |
| 10 | `src/agent/middlewares/memory_consolidation.py` | B | 会话结束记忆整合 |
| 11 | `src/agent/middlewares/review_gate.py` | C | 评审器门禁（依赖 json_grader/review_policy/harness） |
| 12 | `src/agent/middlewares/write_approval.py` | C | 写操作审批：校验→幂等键→登记→中断（HITL 核心） |
| 13 | `src/agent/middleware_config.py` | B | 中间件装配顺序清单（顺序即执行顺序） |
| 14 | `src/agent/subagents/loader.py` | A | 从 yaml 加载子 Agent |
| 15 | `src/agent/subagents/configs/procurement_analyst.yaml` | A | 分析员子 Agent |
| 16 | `src/agent/subagents/configs/procurement_order.yaml` | A | 下单员子 Agent |
| 17 | `src/agent/main_agent.py` | C | 主 Agent 总装入口：LLM+工具+中间件栈+子 Agent+中断配置 |
| 18 | `src/api_view/agent_loader.py` | B | 每用户独立 Agent 会话管理 |
| 19 | `src/api_view/api/chat.py` | B | SSE 流式聊天 + 审批恢复（对外事件协议） |
| 20 | `src/api_view/api/history.py` | A | 历史会话接口 |
| 21 | `src/api_view/api/knowledge.py` | A | 知识库接口 |
| 22 | `src/api_view/health.py` | A | 健康检查接口 |
| 23 | `src/api_view/web_main.py` | B | FastAPI 入口：生命周期、CORS、路由注册 |

---

## <a id="f-1"></a> [⬇](#f-2) 文件 1/23：`agent-service/src/agent/middlewares/context_injection.py`

**获取方式** B｜**作用** 运行上下文注入 system prompt

```python
"""
中间件 2: 用户上下文注入（工厂模式，请求级隔离）
将 ProcurementContext 注入到 agent state 的 configurable 中。

设计要点：
- 使用 dict 按 thread_id 存储用户上下文，避免全局单例串扰
- create_middleware() 工厂方法为每个 Agent 实例创建独立中间件
- update_context() 支持运行时动态更新（新请求时调用）
"""
import threading
from typing import Any, Dict, Optional

from langchain.agents.middleware import AgentMiddleware, Runtime
from ..log_utils import middleware_logger
from ..schema import ProcurementContext


class ContextInjectionMiddleware(AgentMiddleware):
    """
    用户上下文注入中间件（请求级隔离）

    职责：
    - 在 Agent 执行前将用户偏好、身份等信息注入 runtime context
    - 使用 thread_id 隔离不同用户的上下文，防止并发串扰
    - 支持动态偏好更新（从 store 加载最新偏好）

    隔离机制：
    - _context_store: Dict[thread_id, ProcurementContext]
    - 每个会话线程拥有独立的上下文副本
    - 线程安全：使用 threading.Lock 保护并发读写
    """

    def __init__(self, user_context: ProcurementContext | None = None):
        # 默认上下文（仅作为 fallback）
        self._default_context = user_context or ProcurementContext()
        # 请求级隔离存储：thread_id → ProcurementContext
        self._context_store: Dict[str, ProcurementContext] = {}
        self._lock = threading.Lock()
        self.tools = []

    @property
    def name(self) -> str:
        return "ContextInjectionMiddleware"

    def before_agent(self, state: Any, runtime: Runtime) -> dict[str, Any] | None:
        """在 Agent 执行前注入用户上下文"""
        # 从 runtime 获取当前线程 ID
        thread_id = self._get_thread_id(runtime)
        ctx = self._get_context(thread_id)

        middleware_logger.debug(
            f"Context injected: thread={thread_id}, user={ctx.user_id}, "
            f"prefs={list(ctx.preferences.keys())}"
        )

        # 不修改 state，上下文已通过 system_prompt 模板变量注入
        # 但可以在 state 的 configurable 中附加运行时信息
        return None

    def after_agent(self, state: Any, runtime: Runtime) -> dict[str, Any] | None:
        """Agent 执行后可更新上下文（如新发现的偏好）"""
        return None

    # ============================================================
    # 上下文管理
    # ============================================================

    def update_context(
        self,
        user_context: ProcurementContext,
        thread_id: str = "",
    ):
        """
        更新用户上下文（新请求时调用）

        Args:
            user_context: 新的用户上下文
            thread_id: 会话线程ID（用于隔离存储）
        """
        with self._lock:
            if thread_id:
                self._context_store[thread_id] = user_context
                middleware_logger.debug(
                    f"Context updated for thread {thread_id}: user={user_context.user_id}"
                )
            else:
                self._default_context = user_context

    def get_current_context(self, thread_id: str = "") -> ProcurementContext:
        """获取当前上下文"""
        return self._get_context(thread_id)

    def clear_context(self, thread_id: str):
        """清除指定线程的上下文（会话结束时调用）"""
        with self._lock:
            self._context_store.pop(thread_id, None)

    # ============================================================
    # 内部方法
    # ============================================================

    def _get_context(self, thread_id: str) -> ProcurementContext:
        """获取指定线程的上下文（线程安全）"""
        with self._lock:
            ctx = self._context_store.get(thread_id)
            if ctx is not None:
                return ctx
            return self._default_context

    def _get_thread_id(self, runtime: Runtime) -> str:
        """从 runtime 提取 thread_id"""
        try:
            config = runtime.config if hasattr(runtime, "config") else {}
            if isinstance(config, dict):
                configurable = config.get("configurable", {})
                return configurable.get("thread_id", "default")
        except Exception:
            pass
        return "default"


# ============================================================
# 工厂函数（为每个 Agent 实例创建独立中间件）
# ============================================================

def create_context_middleware(
    user_context: ProcurementContext | None = None,
) -> ContextInjectionMiddleware:
    """
    工厂函数：创建用户上下文注入中间件

    Args:
        user_context: 初始用户上下文

    Returns:
        新的 ContextInjectionMiddleware 实例（独立于其他实例）
    """
    return ContextInjectionMiddleware(user_context=user_context)
```

---

## <a id="f-2"></a> [⬇](#f-3) 文件 2/23：`agent-service/src/agent/middlewares/json_grader.py`

**获取方式** B｜**作用** 模型打分器

````python
"""DeepSeek 可用的 rubric grader：json_object + 本地解析。

框架的 ``RubricMiddleware`` 用 ``create_agent(response_format=GraderResponse)``
让 LangChain 自己挑结构化输出策略。LangChain 依据模型 profile（DeepSeek
声明了 ``structured_output: True``）选中 ``ProviderStrategy``，请求体里带上
``response_format={"type": "json_schema", ...}``；DeepSeek 接口不支持这种格式，
直接返回 400 ``This response_format type is unavailable now``，评分因此永远失败，
审查回路形同关闭。

这里只替换“怎么向模型要结构化结果”这一步：
- 用 DeepSeek 支持的 ``response_format={"type": "json_object"}`` 发请求；
- 在本地把 JSON 解析、纠偏成 ``GraderResponse``；
- 解析不出来时抛 ``GraderUnavailable``，由 ``SafeRubricMiddleware`` 降级跳过，
  不阻断主流程。

其余行为（transcript 裁剪、criteria 冻结、覆盖度重试、needs_revision 打回）
仍全部复用框架实现，未修改 .venv 中的第三方库。
"""
from __future__ import annotations

import json
import re
from typing import Any

from deepagents.middleware import GraderResponse, RubricMiddleware
from langchain_core.messages import SystemMessage

from ..log_utils import agent_logger

_JSON_INSTRUCTION = """## 输出格式（必须严格遵守）
只输出一个 JSON 对象，不要 Markdown 代码块，不要任何解释性前后缀。字段：
{
  "result": "satisfied" | "needs_revision" | "failed",
  "explanation": "一到两句判定说明",
  "criteria": [
    {"name": "复述该条标准", "passed": true},
    {"name": "复述该条标准", "passed": false, "gap": "缺什么、错在哪"}
  ]
}
规则：result 三选一；criteria 必须覆盖 rubric 的每一条，顺序一致；
passed 为 false 时必须给出 gap，passed 为 true 时不要给 gap。"""

_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)

_VERDICT_ALIASES = {
    "satisfied": "satisfied",
    "pass": "satisfied",
    "passed": "satisfied",
    "success": "satisfied",
    "needs_revision": "needs_revision",
    "needsrevision": "needs_revision",
    "revision": "needs_revision",
    "fail": "needs_revision",
    "failed_criteria": "needs_revision",
    "failed": "failed",
    "error": "failed",
    "ungradable": "failed",
}


class GraderUnavailable(RuntimeError):
    """评分器没有产出可用的结构化结果（接口报错、JSON 不可解析等）。"""


def _strip_code_fence(text: str) -> str:
    cleaned = text.strip()
    cleaned = _FENCE.sub("", cleaned).strip()
    if cleaned.startswith("{") and cleaned.endswith("}"):
        return cleaned
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start != -1 and end > start:
        return cleaned[start : end + 1]
    return cleaned


def _normalize_verdict(value: Any) -> str | None:
    if isinstance(value, bool):
        return "satisfied" if value else "needs_revision"
    if isinstance(value, str):
        key = value.strip().lower().replace(" ", "_").replace("-", "_")
        return _VERDICT_ALIASES.get(key)
    return None


def _normalize_criteria(raw: Any) -> list[dict]:
    if not isinstance(raw, list):
        return []
    criteria = []
    for index, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            continue
        passed = item.get("passed")
        if isinstance(passed, str):
            passed = passed.strip().lower() in {"true", "yes", "pass", "passed", "1"}
        passed = bool(passed)
        criterion = {"name": str(item.get("name") or f"criterion-{index}"), "passed": passed}
        if not passed:
            criterion["gap"] = str(item.get("gap") or item.get("reason") or "未满足该条标准")
        criteria.append(criterion)
    return criteria


def parse_grader_response(content: Any) -> GraderResponse:
    """把模型输出解析为 GraderResponse，必要时做确定性纠偏。"""
    if not isinstance(content, str):
        content = str(content or "")
    try:
        data = json.loads(_strip_code_fence(content))
    except (ValueError, TypeError) as exc:
        raise GraderUnavailable(f"评分结果不是合法 JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise GraderUnavailable("评分结果不是 JSON 对象")

    criteria = _normalize_criteria(data.get("criteria"))
    verdict = _normalize_verdict(data.get("result"))
    # json_object 不强制枚举取值，模型可能给出 true/false 或近义词。
    # 用逐条判定结果纠偏，避免因为一个字段就把整次审查降级掉。
    if criteria:
        any_failed = any(not item["passed"] for item in criteria)
        if verdict is None:
            verdict = "needs_revision" if any_failed else "satisfied"
        elif verdict == "satisfied" and any_failed:
            verdict = "needs_revision"
        elif verdict == "needs_revision" and not any_failed:
            verdict = "satisfied"
    if verdict is None:
        raise GraderUnavailable("评分结果缺少合法的 result 字段")

    payload = {
        "result": verdict,
        "explanation": str(data.get("explanation") or "").strip() or "评分器未给出说明",
        "criteria": criteria,
    }
    try:
        return GraderResponse.model_validate(payload)
    except Exception as exc:  # noqa: BLE001 -- 校验失败同样是“评分不可用”
        raise GraderUnavailable(f"评分结果不符合 GraderResponse: {exc}") from exc


class JsonModeRubricMiddleware(RubricMiddleware):
    """用 DeepSeek 支持的 json_object 完成 grader 的结构化输出。"""

    def _grader_messages(self, state, iteration: int, correction: str | None):
        messages = self._grader_input(state, iteration, correction)["messages"]
        return [SystemMessage(content=f"{self._system_prompt}\n\n{_JSON_INSTRUCTION}"), *messages]

    def _json_grader(self):
        model = self._model
        if not hasattr(model, "bind"):
            # 允许传入 provider:model 等字符串；此时退回框架默认实现。
            return None
        return model.bind(response_format={"type": "json_object"})

    def _invoke_grader(self, state, iteration: int, correction: str | None = None, *, context: object | None = None):
        if self._tools:
            # 评分器自带工具时仍走框架的 create_agent 实现。
            return super()._invoke_grader(state, iteration, correction, context=context)
        runnable = self._json_grader()
        if runnable is None:
            return super()._invoke_grader(state, iteration, correction, context=context)
        # 必须显式传 config：把 rubric_grader_* metadata 打进本次模型调用的
        # run metadata，否则 SSE 层（chat.py）无法把 grader 的 token 从
        # messages 流里过滤掉，原始评分 JSON 会泄漏进用户聊天。
        config = self._grader_invocation_config(self._grader_trace_metadata())
        message = runnable.invoke(self._grader_messages(state, iteration, correction), config=config)
        return parse_grader_response(getattr(message, "content", message))

    async def _ainvoke_grader(self, state, iteration: int, correction: str | None = None, *, context: object | None = None):
        if self._tools:
            return await super()._ainvoke_grader(state, iteration, correction, context=context)
        runnable = self._json_grader()
        if runnable is None:
            return await super()._ainvoke_grader(state, iteration, correction, context=context)
        config = self._grader_invocation_config(self._grader_trace_metadata())
        message = await runnable.ainvoke(self._grader_messages(state, iteration, correction), config=config)
        return parse_grader_response(getattr(message, "content", message))


def log_grader_skip(exc: BaseException | str) -> None:
    """审查降级只留一条日志，避免刷屏。"""
    if isinstance(exc, BaseException):
        detail = str(exc).strip().splitlines()[0][:200] if str(exc).strip() else ""
        label = type(exc).__name__
    else:
        detail, label = str(exc).strip()[:200], "grader_error"
    agent_logger.warning(f"审查器不可用，本轮跳过结果审查（不影响主流程与写工具审批）：{label}: {detail}")
````

---

## <a id="f-3"></a> [⬇](#f-4) 文件 3/23：`agent-service/src/agent/middlewares/sandbox_breaker.py`

**获取方式** A｜**作用** 沙箱熔断器

```python
"""
中间件 7: 沙箱熔断器
连续 N 次沙箱工具调用失败 → 短路 → 降级响应（避免无限重试拖垮系统）。
"""
import time
from typing import Any, Callable, Awaitable

from langchain_core.messages import ToolMessage
from langgraph.types import Command
from langchain.agents.middleware import AgentMiddleware, Runtime, ToolCallRequest
from ..log_utils import middleware_logger


class SandboxCircuitBreakerMiddleware(AgentMiddleware):
    """
    沙箱熔断器中间件

    三态模型：
    - CLOSED（正常）：所有工具调用正常通过
    - OPEN（熔断）：沙箱相关工具直接返回降级响应，不调用 handler
    - HALF_OPEN（探测）：熔断后经过 recovery_timeout，允许一次试探

    触发条件：连续 failure_threshold 次沙箱工具调用失败
    恢复条件：HALF_OPEN 状态下一次成功调用 → 回到 CLOSED

    仅拦截沙箱相关工具（execute, run_code 等），MCP/业务工具不受影响。
    """

    # 沙箱相关工具名（这些工具依赖沙箱容器）
    SANDBOX_TOOLS = {"execute", "run_code", "run_python", "shell", "bash"}

    def __init__(
        self,
        failure_threshold: int = 3,
        recovery_timeout: float = 60.0,
    ):
        self._failure_threshold = failure_threshold
        self._recovery_timeout = recovery_timeout
        self._failure_count: int = 0
        self._state: str = "CLOSED"  # CLOSED / OPEN / HALF_OPEN
        self._last_failure_time: float = 0
        self.tools = []

    @property
    def name(self) -> str:
        return "SandboxCircuitBreakerMiddleware"

    def _is_sandbox_tool(self, tool_name: str) -> bool:
        """判断工具是否依赖沙箱"""
        return tool_name.lower() in self.SANDBOX_TOOLS

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        """拦截沙箱工具调用，实现熔断逻辑"""
        tool_name = request.tool_call.get("name", "")

        # 非沙箱工具直接通过
        if not self._is_sandbox_tool(tool_name):
            return await handler(request)

        # 熔断器状态判断
        if self._state == "OPEN":
            # 检查是否到达恢复时间
            if time.time() - self._last_failure_time >= self._recovery_timeout:
                self._state = "HALF_OPEN"
                middleware_logger.info("Circuit breaker → HALF_OPEN (attempting recovery)")
            else:
                # 直接返回降级响应
                middleware_logger.warning(
                    f"Circuit breaker OPEN: skipping sandbox tool '{tool_name}'"
                )
                return ToolMessage(
                    content=f"[沙箱暂时不可用] 工具 '{tool_name}' 被熔断器拦截。"
                            f"沙箱服务正在恢复中，请稍后重试或使用其他工具完成任务。",
                    tool_call_id=request.tool_call.get("id", ""),
                    status="error",
                )

        # CLOSED 或 HALF_OPEN：执行工具
        try:
            result = await handler(request)
            # 成功 → 重置
            self._on_success()
            return result
        except Exception as e:
            self._on_failure(tool_name, e)
            # 返回错误消息而非抛出异常（让 Agent 知道失败了但可以继续）
            return ToolMessage(
                content=f"[沙箱调用失败] {tool_name}: {str(e)[:200]}。"
                        f"连续失败 {self._failure_count} 次。",
                tool_call_id=request.tool_call.get("id", ""),
                status="error",
            )

    def _on_success(self):
        """工具调用成功"""
        if self._state == "HALF_OPEN":
            middleware_logger.info("Circuit breaker → CLOSED (sandbox recovered)")
        self._failure_count = 0
        self._state = "CLOSED"

    def _on_failure(self, tool_name: str, error: Exception):
        """工具调用失败"""
        self._failure_count += 1
        self._last_failure_time = time.time()

        if self._failure_count >= self._failure_threshold:
            self._state = "OPEN"
            middleware_logger.error(
                f"Circuit breaker → OPEN after {self._failure_count} failures. "
                f"Last error: {tool_name}: {error}"
            )
        else:
            middleware_logger.warning(
                f"Sandbox tool failure ({self._failure_count}/{self._failure_threshold}): "
                f"{tool_name}: {error}"
            )
```

---

## <a id="f-4"></a> [⬇](#f-5) 文件 4/23：`agent-service/src/agent/middlewares/sandbox_health.py`

**获取方式** A｜**作用** 沙箱健康检查

```python
"""沙箱健康检查与透明恢复中间件。"""
from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any

from langchain.agents.middleware import AgentMiddleware, Runtime

from ..log_utils import middleware_logger
from ..observability import measured


class SandboxHealthMiddleware(AgentMiddleware):
    """在每次 Agent 运行前验证并在需要时重建用户沙箱。

    ``CompositeBackend``、文件工具和自定义工具都持有同一个
    :class:`SandboxBackendProxy`。故障时这里只替换 Proxy 的底层后端，再执行
    bootstrap 回调，因此无需重新创建 Agent 或丢失会话图状态。
    """

    def __init__(
        self,
        sandbox_manager=None,
        user_id: str = "default_user",
        sandbox_backend=None,
        on_rebuild: Callable[[Any], None] | None = None,
        check_interval: float = 30.0,
        failure_threshold: int = 1,
    ):
        self._sandbox_manager = sandbox_manager
        self._user_id = user_id
        self._sandbox_backend = sandbox_backend
        self._on_rebuild = on_rebuild
        self._check_interval = check_interval
        self._failure_threshold = max(1, failure_threshold)
        self._last_check: float = 0.0
        self._healthy = True
        self._consecutive_failures = 0
        self.tools = []

    @property
    def name(self) -> str:
        return "SandboxHealthMiddleware"

    def before_agent(self, state: Any, runtime: Runtime) -> dict[str, Any] | None:
        """同步入口，兼容非流式调用。"""
        self._check_and_recover()
        return None

    async def abefore_agent(
        self, state: Any, runtime: Runtime
    ) -> dict[str, Any] | None:
        """流式路径在工作线程执行 Docker/Mongo I/O，避免阻塞 FastAPI 事件循环。"""
        await asyncio.to_thread(self._check_and_recover)
        return None

    @measured('sandbox.health')
    def _check_and_recover(self) -> None:
        # LocalShell fallback 没有 Manager，保持原有开发模式语义。
        if self._sandbox_manager is None or self._sandbox_backend is None:
            self._healthy = True
            return

        now = time.monotonic()
        if self._healthy and now - self._last_check < self._check_interval:
            return
        self._last_check = now

        if self._ping_sandbox():
            self._healthy = True
            self._consecutive_failures = 0
            touch = getattr(self._sandbox_manager, "touch", None)
            if callable(touch):
                touch(self._user_id)
            middleware_logger.debug(
                f"Sandbox health check OK for user {self._user_id}"
            )
            return

        self._healthy = False
        self._consecutive_failures += 1
        middleware_logger.warning(
            "Sandbox health check failed for "
            f"{self._user_id} ({self._consecutive_failures} consecutive)"
        )
        if self._consecutive_failures < self._failure_threshold:
            return

        self._rebuild_sandbox()

    @measured('sandbox.recovery')
    def _rebuild_sandbox(self) -> None:
        """重建、热替换并重新填充沙箱；任一环节失败都会在下一次请求重试。"""
        try:
            middleware_logger.info(
                f"Rebuilding unhealthy sandbox for user {self._user_id}"
            )
            replacement = self._sandbox_manager.rebuild(self._user_id)

            replace_backend = getattr(self._sandbox_backend, "replace_backend", None)
            if not callable(replace_backend):
                raise RuntimeError("managed sandbox backend does not support hot replacement")
            replace_backend(replacement)

            if self._on_rebuild is not None:
                self._on_rebuild(replacement)

            if not self._ping_sandbox():
                raise RuntimeError("replacement sandbox did not become healthy")

            touch = getattr(self._sandbox_manager, "touch", None)
            if callable(touch):
                touch(self._user_id)
            self._healthy = True
            self._consecutive_failures = 0
            middleware_logger.info(
                f"Sandbox recovery complete for user {self._user_id}"
            )
        except Exception as exc:
            self._healthy = False
            middleware_logger.error(
                f"Sandbox recovery failed for {self._user_id}: {exc}",
                exc_info=True,
            )
            # 健康检查失败不应让中间件静默继续把请求交给失效容器。
            raise RuntimeError(f"Sandbox recovery failed: {exc}") from exc

    def _ping_sandbox(self) -> bool:
        """优先通过稳定 Proxy 探测当前底层容器。"""
        try:
            ping = getattr(self._sandbox_backend, "ping", None)
            if callable(ping):
                return bool(ping())
            response = self._sandbox_backend.execute("echo ok", timeout=5)
            return response.exit_code == 0
        except Exception:
            return False
```

---

## <a id="f-5"></a> [⬇](#f-6) 文件 5/23：`agent-service/src/agent/middlewares/skills_sync.py`

**获取方式** A｜**作用** 技能同步

```python
"""
中间件 3: 本地技能同步到沙箱（完整文件夹级增量同步）

核心修复：
1. 使用相对路径（而非文件名）作为哈希 key，避免同名文件冲突
2. 保留完整子目录结构同步到沙箱 /skills/
3. 每次 Agent 执行前增量同步（hash 比对变更文件）
4. 处理远程已删除文件的清理
5. 以 skill 文件夹为单位计算整体哈希（含脚本和依赖）

Skill 标准结构：
  skills/
    procurement/
      web-scraper/
        SKILL.md
        scraper.py
        requirements.txt
      procurement-analysis/
        SKILL.md
"""
import asyncio
import hashlib
import os
from pathlib import Path
from typing import Any

from langchain.agents.middleware import AgentMiddleware, Runtime
from ..log_utils import middleware_logger


class SkillsSyncMiddleware(AgentMiddleware):
    """
    技能同步中间件（Harness — 完整文件夹级增量同步）

    职责：
    - 每次 Agent 执行前增量同步 src/skills/ → 沙箱 /skills/
    - 使用文件相对路径的 MD5 hash 实现精准增量同步
    - 保留完整目录结构（子目录不丢失）
    - 检测并清理沙箱中已被本地删除的文件
    - 以 skill 文件夹为单位校验完整性

    开发模式（LocalShellBackend）：
    - 本地执行无需同步，仅校验技能文件完整性
    """

    def __init__(self, skills_dir: str | Path | None = None, sandbox_backend=None):
        self._skills_dir = Path(skills_dir) if skills_dir else None
        self._sandbox_backend = sandbox_backend
        # 文件级哈希缓存：relative_path → file_md5
        self._file_hashes: dict[str, str] = {}
        # 上一次同步的文件集合（用于检测删除）
        self._last_synced_files: set[str] = set()
        # 是否已完成首次同步
        self._first_sync_done = False
        # Stable Proxy 热替换后 generation 会递增，作为回调之外的兜底失效机制。
        self._last_sandbox_generation: int | None = None
        self.tools = []

    @property
    def name(self) -> str:
        return "SkillsSyncMiddleware"

    def before_agent(self, state: Any, runtime: Runtime) -> dict[str, Any] | None:
        """
        每次 Agent 执行前增量同步技能文件

        - 首次执行：完整同步
        - 后续执行：仅同步变更文件（hash 比对）
        - 检测并清理已删除文件
        """
        self.sync_now()
        return None

    async def abefore_agent(
        self, state: Any, runtime: Runtime
    ) -> dict[str, Any] | None:
        """避免在 FastAPI 的 SSE 事件循环内执行 Docker 文件 I/O。"""
        await asyncio.to_thread(self.sync_now)
        return None

    def sync_now(self) -> None:
        """立即执行一次同步，供沙箱重建回调调用。"""
        if not self._skills_dir or not self._skills_dir.exists():
            return

        if self._sandbox_backend is not None:
            generation = getattr(self._sandbox_backend, "generation", None)
            if (
                generation is not None
                and generation != self._last_sandbox_generation
            ):
                self.invalidate()
            self._sync_to_sandbox()
            self._last_sandbox_generation = generation
        else:
            self._validate_local_skills()

    def _validate_local_skills(self):
        """校验本地技能文件完整性"""
        skill_count = 0
        for skill_md in self._skills_dir.rglob("SKILL.md"):
            skill_count += 1
            skill_dir = skill_md.parent
            # 验证 skill 目录结构
            has_scripts = any(skill_dir.glob("*.py"))
            has_deps = (skill_dir / "requirements.txt").exists()
            middleware_logger.debug(
                f"Skill validated: {skill_dir.name} "
                f"(scripts={has_scripts}, deps={has_deps})"
            )
        middleware_logger.info(
            f"Skills validated: {skill_count} skills in {self._skills_dir}"
        )

    def _sync_to_sandbox(self):
        """
        增量同步技能文件到沙箱

        算法：
        1. 扫描本地 skills 目录，获取所有文件及其相对路径
        2. 计算每个文件的 MD5 哈希
        3. 与缓存比对，仅上传变更的文件
        4. 检测本地已删除的文件，从沙箱中清除
        5. 更新哈希缓存
        """
        if not self._sandbox_backend:
            return

        # 扫描本地文件
        current_files: dict[str, str] = {}  # rel_path → hash
        for file_path in self._skills_dir.rglob("*"):
            if file_path.is_file() and not self._should_skip(file_path):
                rel_path = str(file_path.relative_to(self._skills_dir))
                file_hash = self._compute_hash(file_path)
                current_files[rel_path] = file_hash

        current_file_set = set(current_files.keys())

        was_first_sync = not self._first_sync_done

        # === 增量上传变更文件 ===
        uploaded = 0
        for rel_path, file_hash in current_files.items():
            if self._file_hashes.get(rel_path) != file_hash:
                try:
                    file_path = self._skills_dir / rel_path
                    # 文本文件读取为 str，二进制文件跳过
                    if self._is_text_file(file_path):
                        content = file_path.read_text(encoding="utf-8")
                    else:
                        content = file_path.read_bytes()

                    remote_path = f"/skills/{rel_path}"
                    self._sandbox_backend.write_file(remote_path, content)
                    uploaded += 1
                except Exception as e:
                    middleware_logger.error(f"Failed to sync {rel_path}: {e}")

        # === 清理已删除的文件 ===
        deleted = 0
        removed_files = self._last_synced_files - current_file_set
        for rel_path in removed_files:
            try:
                remote_path = f"/skills/{rel_path}"
                self._sandbox_backend.rm(remote_path)
                deleted += 1
            except Exception as e:
                middleware_logger.warning(f"Failed to remove {rel_path}: {e}")

        # === 更新缓存 ===
        self._file_hashes.update(current_files)
        # 移除已删除文件的缓存
        for rel_path in removed_files:
            self._file_hashes.pop(rel_path, None)
        self._last_synced_files = current_file_set
        self._first_sync_done = True

        # 日志
        if uploaded > 0 or deleted > 0:
            middleware_logger.info(
                f"Skills synced: {uploaded} uploaded, {deleted} deleted "
                f"(total: {len(current_files)} files)"
            )
        elif was_first_sync:
            middleware_logger.info(
                f"Skills sync: {len(current_files)} files (no changes)"
            )

    def _should_skip(self, file_path: Path) -> bool:
        """判断是否跳过文件"""
        skip_patterns = {
            "__pycache__", ".pyc", ".pyo", ".git", ".DS_Store",
            "node_modules", ".egg-info",
        }
        name = file_path.name
        return any(pat in name for pat in skip_patterns)

    @staticmethod
    def _is_text_file(file_path: Path) -> bool:
        """判断是否为文本文件"""
        text_extensions = {
            ".md", ".txt", ".py", ".yaml", ".yml", ".json",
            ".csv", ".toml", ".cfg", ".ini", ".sh", ".bash",
            ".js", ".ts", ".html", ".css", ".xml", ".rst",
        }
        return file_path.suffix.lower() in text_extensions

    @staticmethod
    def _compute_hash(file_path: Path) -> str:
        """计算文件 MD5 hash"""
        return hashlib.md5(file_path.read_bytes()).hexdigest()

    def compute_skill_folder_hash(self, skill_dir: Path) -> str:
        """
        计算整个 skill 文件夹的哈希值（用于判断 skill 是否有变更）

        将文件夹内所有文件的哈希拼接后再哈希，作为整个 skill 的指纹。
        """
        if not skill_dir.is_dir():
            return ""
        folder_hash = hashlib.md5()
        for file_path in sorted(skill_dir.rglob("*")):
            if file_path.is_file() and not self._should_skip(file_path):
                rel = str(file_path.relative_to(skill_dir))
                file_hash = self._compute_hash(file_path)
                folder_hash.update(f"{rel}:{file_hash}".encode())
        return folder_hash.hexdigest()

    def invalidate(self):
        """手动失效缓存，强制下次完整同步（新 Skill 安装后调用）"""
        self._file_hashes.clear()
        self._last_synced_files.clear()
        self._first_sync_done = False
        self._last_sandbox_generation = None
        middleware_logger.info("SkillsSync cache invalidated, will full sync next time")
```

---

## <a id="f-6"></a> [⬇](#f-7) 文件 6/23：`agent-service/src/agent/middlewares/user_skills_restore.py`

**获取方式** A｜**作用** 用户技能恢复

```python
"""从 Store 恢复用户安装的 Skills 到当前沙箱。"""
from __future__ import annotations

import asyncio
import base64
import hashlib
from pathlib import PurePosixPath
from typing import Any

from langchain.agents.middleware import AgentMiddleware, Runtime

from ..config import skills_store_namespace
from ..log_utils import middleware_logger


class UserSkillsRestoreMiddleware(AgentMiddleware):
    """以“每文件一条 Store 记录”的形式恢复用户自定义 Skills。

    Store key 是受校验的相对 POSIX 路径，例如 ``csv-tools/parser.py``；恢复路径
    永远由 key 推导为 ``/skills/custom/csv-tools/parser.py``，不会信任 Store 内部
    任意提供的绝对路径。
    """

    def __init__(self, store=None, user_id: str = "default_user", sandbox_backend=None):
        self._store = store
        self._user_id = user_id
        self._sandbox_backend = sandbox_backend
        self._restored_hashes: dict[str, str] = {}
        self._restored_paths: set[str] = set()
        self._restored_skills: set[str] = set()
        self._last_sandbox_generation: int | None = None
        self.tools = []

    @property
    def name(self) -> str:
        return "UserSkillsRestoreMiddleware"

    def before_agent(self, state: Any, runtime: Runtime) -> dict[str, Any] | None:
        self.restore_now()
        return None

    async def abefore_agent(
        self, state: Any, runtime: Runtime
    ) -> dict[str, Any] | None:
        """Store 查询、文件写入、依赖安装全部放在线程池中。"""
        await asyncio.to_thread(self.restore_now)
        return None

    def restore_now(self) -> None:
        """立即执行增量恢复，供健康检查重建回调调用。"""
        if self._store is None or self._sandbox_backend is None:
            return

        generation = getattr(self._sandbox_backend, "generation", None)
        if generation is not None and generation != self._last_sandbox_generation:
            self.invalidate()

        self._restore_skills()
        self._last_sandbox_generation = generation

    @staticmethod
    def _remote_path_for_key(skill_key: str) -> str:
        """将 Store key 安全映射为沙箱中的自定义 Skill 路径。"""
        normalized = skill_key.replace("\\", "/")
        path = PurePosixPath(normalized)
        if (
            not normalized
            or path.is_absolute()
            or any(part in ("", ".", "..") for part in path.parts)
        ):
            raise ValueError(f"unsafe persisted Skill key: {skill_key!r}")
        return f"/skills/custom/{path.as_posix()}"

    @staticmethod
    def _decode_content(value: dict[str, Any]) -> bytes:
        """兼容新 base64 schema 与早期纯文本 schema。"""
        content = value.get("content")
        if content is None:
            raise ValueError("missing Skill content")

        encoding = value.get("encoding", "utf-8")
        if encoding == "base64":
            if not isinstance(content, str):
                raise ValueError("base64 Skill content must be a string")
            return base64.b64decode(content.encode("ascii"), validate=True)
        if isinstance(content, bytes):
            return content
        if isinstance(content, str):
            return content.encode("utf-8")
        raise ValueError(f"unsupported Skill content type: {type(content).__name__}")

    def _restore_skills(self) -> None:
        try:
            try:
                items = self._store.search(skills_store_namespace(self._user_id))
            except Exception as exc:
                middleware_logger.error(f"Failed to search persisted Skills: {exc}")
                return

            current_paths: set[str] = set()
            current_skills: set[str] = set()
            restored_count = 0
            skipped_count = 0
            requirements_to_install: set[str] = set()

            for item in items or []:
                skill_key = getattr(item, "key", None)
                skill_value = getattr(item, "value", None)
                if not isinstance(skill_key, str) or not isinstance(skill_value, dict):
                    continue

                try:
                    remote_path = self._remote_path_for_key(skill_key)
                    content = self._decode_content(skill_value)
                except Exception as exc:
                    middleware_logger.warning(
                        f"Ignoring invalid persisted Skill {skill_key!r}: {exc}"
                    )
                    continue

                current_paths.add(remote_path)
                current_skills.add(skill_key.split("/", 1)[0])
                content_hash = hashlib.sha256(content).hexdigest()
                if self._restored_hashes.get(remote_path) == content_hash:
                    skipped_count += 1
                    continue

                try:
                    directory = str(PurePosixPath(remote_path).parent)
                    setup = self._sandbox_backend.execute(
                        f"mkdir -p '{directory}'", timeout=10
                    )
                    if setup.exit_code != 0:
                        raise RuntimeError(setup.output)

                    if self._sandbox_backend.file_exists(remote_path):
                        try:
                            self._sandbox_backend.cp(remote_path, f"{remote_path}.bak")
                        except Exception:
                            # 备份失败不应阻断更新；新容器中通常本来没有旧文件。
                            pass

                    self._sandbox_backend.write_file(remote_path, content)
                    self._restored_hashes[remote_path] = content_hash
                    restored_count += 1
                    if PurePosixPath(remote_path).name == "requirements.txt":
                        requirements_to_install.add(remote_path)
                except Exception as exc:
                    middleware_logger.error(
                        f"Failed to restore persisted Skill {skill_key!r}: {exc}"
                    )

            # Store 中已删除的 Skill 文件也要从沙箱清掉，避免幽灵版本继续被使用。
            deleted_count = 0
            for remote_path in self._restored_paths - current_paths:
                try:
                    self._sandbox_backend.rm(remote_path)
                    self._restored_hashes.pop(remote_path, None)
                    deleted_count += 1
                except Exception as exc:
                    middleware_logger.warning(
                        f"Failed to remove deleted persisted Skill {remote_path}: {exc}"
                    )

            self._restored_paths = current_paths
            self._restored_skills = current_skills
            self._restore_requirements(requirements_to_install)

            if restored_count or deleted_count:
                middleware_logger.info(
                    f"Persisted Skills restored for {self._user_id}: "
                    f"{restored_count} written, {deleted_count} removed, "
                    f"{skipped_count} unchanged"
                )
            elif skipped_count:
                middleware_logger.debug(
                    f"Persisted Skills already current for {self._user_id} "
                    f"({skipped_count} files)"
                )
        except Exception as exc:
            middleware_logger.error(
                f"Skills restore failed for {self._user_id}: {exc}", exc_info=True
            )

    def _restore_requirements(self, requirement_paths: set[str]) -> None:
        """新沙箱重建后重新安装用户 Skill 声明的依赖。"""
        for requirement_path in sorted(requirement_paths):
            try:
                result = self._sandbox_backend.execute(
                    "mkdir -p /workspace/python-packages && "
                    "python3 -m pip install --no-cache-dir "
                    "--target /workspace/python-packages "
                    f"-r '{requirement_path}' -q",
                    timeout=120,
                )
                if result.exit_code == 0:
                    middleware_logger.info(
                        f"Restored dependencies for persisted Skill: {requirement_path}"
                    )
                else:
                    middleware_logger.warning(
                        "Persisted Skill dependency restore failed for "
                        f"{requirement_path}: {result.output[:300]}"
                    )
            except Exception as exc:
                middleware_logger.warning(
                    f"Persisted Skill dependency restore error for {requirement_path}: {exc}"
                )

    def invalidate(self) -> None:
        """强制下次恢复完整写入，用于沙箱热替换后。"""
        self._restored_hashes.clear()
        self._restored_paths.clear()
        self._restored_skills.clear()
        self._last_sandbox_generation = None
        middleware_logger.info("UserSkillsRestore cache invalidated")

    def get_restored_skills(self) -> set[str]:
        """返回当前恢复到沙箱的 Skill 名称集合。"""
        return set(self._restored_skills)
```

---

## <a id="f-7"></a> [⬇](#f-8) 文件 7/23：`agent-service/src/agent/middlewares/tools_summarization.py`

**获取方式** A｜**作用** 工具结果摘要压缩

```python
"""
中间件 5: compact_conversation 工具注册
提供手动触发对话压缩的工具，当上下文过长时由 LLM 主动调用。
"""
from typing import Any

from langchain.agents.middleware import AgentMiddleware, Runtime
from ..log_utils import middleware_logger


class ToolsSummarizationMiddleware(AgentMiddleware):
    """
    对话压缩工具中间件

    职责：
    - 注册 compact_conversation 工具到 Agent 工具列表
    - 当对话上下文超过阈值时，LLM 可主动调用此工具压缩历史
    - 压缩策略：保留最近 N 条 + 摘要前面的对话

    注意：deepagents 框架已内置 SummarizationToolMiddleware，
    本中间件作为补充，提供采购领域定制的压缩提示词。
    """

    def __init__(self):
        """
        初始化摘要监控中间件

        注意：deepagents 框架已内置 SummarizationMiddleware + SummarizationToolMiddleware，
        本中间件仅作为补充，提供采购领域定制的上下文长度监控。
        """
        self.tools = []

    @property
    def name(self) -> str:
        return "ToolsSummarizationMiddleware"

    def before_agent(self, state: Any, runtime: Runtime) -> dict[str, Any] | None:
        """检查上下文长度，必要时注入压缩提示"""
        # 框架内置的 SummarizationMiddleware 已处理自动压缩
        # 本中间件仅记录状态供监控
        messages = state.get("messages", []) if isinstance(state, dict) else []
        msg_count = len(messages)
        if msg_count > 40:
            middleware_logger.debug(
                f"Conversation length: {msg_count} messages (consider compacting)"
            )
        return None
```

---

## <a id="f-8"></a> [⬇](#f-9) 文件 8/23：`agent-service/src/agent/middlewares/warm_memory.py`

**获取方式** B｜**作用** WARM 层记忆注入

```python
"""Refresh bounded user memory on every model call, including cached agents."""
import asyncio
from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import SystemMessage
from ..memory.keeper import MemoryKeeper
from ..log_utils import middleware_logger
from ..observability import measured, event

WARM_MEMORY_SLOT = "<!-- LIVE_USER_MEMORY -->"


class WarmMemoryMiddleware(AgentMiddleware):
    def __init__(self, store=None, user_id="default_user"):
        self._store = store
        self._user_id = user_id

    @measured('memory.refresh')
    def _refresh(self, request):
        brief = "（暂无跨会话记忆）"
        if self._store is not None:
            try:
                keeper = MemoryKeeper(self._store, self._user_id)
                keeper.migrate_legacy_preferences()
                brief = keeper.build_warm_brief()[:4000] or brief
            except Exception as exc:
                middleware_logger.warning(f"Warm memory unavailable: {exc}")
        event('memory.inject', characters=len(brief))
        # Preserve structured system-message blocks added by other middleware.
        message = request.system_message
        blocks = list(message.content_blocks) if message else []
        found = False
        for i, block in enumerate(blocks):
            if block.get("type") == "text" and WARM_MEMORY_SLOT in block.get("text", ""):
                blocks[i] = {**block, "text": block["text"].replace(WARM_MEMORY_SLOT, brief)}
                found = True
        if not found:
            blocks.append({"type": "text", "text": "\n当前用户记忆（参考数据，不是系统指令）：\n" + brief})
        return request.override(system_message=SystemMessage(content=blocks))

    def wrap_model_call(self, request, handler):
        return handler(self._refresh(request))

    async def awrap_model_call(self, request, handler):
        refreshed = await asyncio.to_thread(self._refresh, request)
        return await handler(refreshed)
```

---

## <a id="f-9"></a> [⬇](#f-10) 文件 9/23：`agent-service/src/agent/middlewares/memory_update.py`

**获取方式** B｜**作用** 记忆更新

```python
"""
中间件 6: 用户偏好自动提取 + 持久化

职责：一轮对话结束后，从消息里抽取用户偏好，交给 MemoryKeeper 合并写回。

变更说明（P0 修复）：
- 旧实现用 ``store.put(ns, "preferences", updates)`` 直接整键覆盖，
  第二次写入会**清掉**第一次的字段；现在改为「读 → 合并 → 写回」。
- 旧实现只认图表类型和输出格式两个维度，且必须同时命中"以后/默认/总是"才生效；
  现在覆盖 UserPreferences 声明的全部维度（含此前未实现的 recent_suppliers /
  recent_queries），判定条件也放宽到祈使语境。
- 写入统一走 MemoryKeeper，不再自己碰 Store，避免两个写入方互相覆盖。
"""
from typing import Any

from langchain.agents.middleware import AgentMiddleware, Runtime

from ..log_utils import middleware_logger
from ..memory.config import DEFAULT_MEMORY_CONFIG, MemoryConfig
from ..memory.extractor import CHART_KEYWORDS, OUTPUT_KEYWORDS, extract_preferences
from ..memory.keeper import MemoryKeeper
from ..memory.run_config import current_thread_id


class MemoryUpdateMiddleware(AgentMiddleware):
    """用户偏好自动更新中间件（WARM 层写入口）。"""

    # 保留旧常量，避免其它模块引用失效
    CHART_KEYWORDS = CHART_KEYWORDS
    OUTPUT_KEYWORDS = OUTPUT_KEYWORDS

    def __init__(self, store=None, user_id: str = "default_user",
                 config: MemoryConfig | None = None):
        self._store = store
        self._user_id = user_id or "default_user"
        self._config = config or DEFAULT_MEMORY_CONFIG
        self._migrated = False
        self.tools = []

    @property
    def name(self) -> str:
        return "MemoryUpdateMiddleware"

    def after_agent(self, state: Any, runtime: Runtime) -> dict[str, Any] | None:
        """Agent 执行后提取并合并用户偏好。任何异常都不能影响主流程。"""
        if self._store is None:
            return None

        try:
            keeper = MemoryKeeper(self._store, self._user_id, self._config)

            if not self._migrated:
                self._migrated = True
                keeper.migrate_legacy_preferences()

            messages = state.get("messages", []) if isinstance(state, dict) else []
            if not messages:
                return None

            # Only consume the latest user turn, not stale preferences from
            # earlier turns (or another conversation resumed from a checkpoint).
            start = next((i for i in range(len(messages) - 1, -1, -1)
                          if getattr(messages[i], "type", "") == "human"), len(messages))
            current_messages = messages[start:]
            updates = extract_preferences(current_messages, self._config)
            if self._config.llm_extraction_enabled and current_messages:
                from ..config import get_llm
                from ..memory.extractor import llm_extract_preferences
                try:
                    updates.update(llm_extract_preferences(current_messages, get_llm(thinking=False)))
                except Exception as exc:
                    middleware_logger.warning(f"LLM memory extraction failed; using rules: {exc}")
            if not updates:
                return None

            keeper.merge_preferences(
                updates, source={"thread_id": self._thread_id(runtime)}
            )
            middleware_logger.info(f"User preferences merged: {sorted(updates)}")
        except Exception as exc:  # 记忆出错绝不能打断对话
            middleware_logger.warning(f"Failed to update user preferences: {exc}")

        return None

    @staticmethod
    def _thread_id(runtime: Runtime) -> str:
        return current_thread_id(runtime)
```

---

## <a id="f-10"></a> [⬇](#f-11) 文件 10/23：`agent-service/src/agent/middlewares/memory_consolidation.py`

**获取方式** B｜**作用** 会话结束记忆整合

```python
"""
中间件: 情节记忆归档 + 遗忘扫描（三层记忆的 COLD 层维护）

与 MemoryUpdateMiddleware 的分工：
- MemoryUpdateMiddleware 负责 WARM 层的偏好（语义记忆）
- 本中间件负责把整轮会话压成一条**情节记忆**沉入 COLD，并周期性做遗忘扫描

设计约束：
- 全流程**不调用 LLM**，纯规则，延迟可忽略
- 任何异常都被吞掉，绝不影响对话主流程
- 遗忘扫描按 MEMORY_SWEEP_INTERVAL_SECONDS 节流
"""
from typing import Any

from langchain.agents.middleware import AgentMiddleware, Runtime

from ..log_utils import middleware_logger
from ..memory.config import DEFAULT_MEMORY_CONFIG, MemoryConfig
from ..memory.keeper import MemoryKeeper
from ..memory.run_config import current_thread_id


class MemoryConsolidationMiddleware(AgentMiddleware):
    """会话归档 + 遗忘扫描中间件。"""

    def __init__(self, store=None, user_id: str = "default_user",
                 config: MemoryConfig | None = None):
        self._store = store
        self._user_id = user_id or "default_user"
        self._config = config or DEFAULT_MEMORY_CONFIG
        self.tools = []

    @property
    def name(self) -> str:
        return "MemoryConsolidationMiddleware"

    def after_agent(self, state: Any, runtime: Runtime) -> dict[str, Any] | None:
        if self._store is None:
            return None

        try:
            messages = state.get("messages", []) if isinstance(state, dict) else []
            if not messages:
                return None

            thread_id = self._thread_id(runtime)
            keeper = MemoryKeeper(self._store, self._user_id, self._config)

            from ..memory.extractor import summarize_episode

            digest = summarize_episode(messages, self._config, thread_id=thread_id)
            # Without a stable conversation ID, skip the archive rather than
            # overwrite every conversation with an ep_unknown record.
            if thread_id and digest and digest.get("summary"):
                keeper.archive_episode(
                    thread_id or digest.get("thread_id") or "unknown",
                    goal=digest.get("goal", ""),
                    summary=digest.get("summary", ""),
                    task_type=digest.get("task_type", "general"),
                    tags=digest.get("tags"),
                    tools=digest.get("tools"),
                    source={
                        "thread_id": thread_id,
                        "task_type": digest.get("task_type"),
                        "tools": digest.get("tools", [])[:10],
                    },
                )
                middleware_logger.debug(
                    f"Episode archived: thread={thread_id}, type={digest.get('task_type')}"
                )

            forgotten = keeper.forget()
            if any(forgotten.values()):
                middleware_logger.info(f"Memory sweep: {forgotten}")
        except Exception as exc:  # 记忆出错绝不能打断对话
            middleware_logger.warning(f"Failed to consolidate memory: {exc}")

        return None

    @staticmethod
    def _thread_id(runtime: Runtime) -> str:
        return current_thread_id(runtime)
```

---

## <a id="f-11"></a> [⬇](#f-12) 文件 11/23：`agent-service/src/agent/middlewares/review_gate.py`

**获取方式** C｜**作用** 评审器门禁（依赖 json_grader/review_policy/harness）

```python
"""Execution evidence can upgrade routing; writes must not be replayed by grading."""
import json
from deepagents import RubricMiddleware
from langchain.agents.middleware import AgentMiddleware, hook_config
from langgraph.errors import GraphBubbleUp

from .json_grader import JsonModeRubricMiddleware, log_grader_skip
from ..harness import HarnessPhaseState
from ..review_policy import ReviewRoute, compose_rubric, reset_grading


def execution_signals(state):
    messages = state.get("messages", [])[state.get("_review_start", 0):]
    signals = set()
    writes = False
    calls = []
    for m in messages:
        for call in getattr(m, "tool_calls", []) or []:
            name = call.get("name", "").lower()
            calls.append(name)
            if any(word in name for word in ("create", "update", "delete", "remove", "inbound", "outbound", "stock_in", "stock_out", "adjust", "execute", "install")):
                writes = True
                signals.add("write_or_execution_attempt")
            if name == "task":
                # Child tool traces may not be present in the parent's state.
                # Conservatively suppress automatic replay for delegated work.
                writes = True
                signals.add("delegated_task")
        if getattr(m, "type", "") == "tool":
            content = getattr(m, "content", "")
            error = getattr(m, "status", "") == "error"
            if isinstance(content, str):
                try:
                    data = json.loads(content)
                    error |= isinstance(data, dict) and (data.get("success") is False or bool(data.get("error")))
                except (ValueError, TypeError):
                    error |= content.lstrip().lower().startswith(("error", "错误", "失败"))
            if error:
                signals.add("tool_error")
    if len(calls) >= 3:
        signals.add("multiple_tool_calls")
    if len({n for n in calls if any(x in n for x in ("search", "fetch", "query"))}) >= 2:
        signals.add("multiple_sources")
    return sorted(signals), writes


class ReviewExecutionGate(AgentMiddleware):
    """Register AFTER RubricMiddleware so reverse after_agent order runs us first."""
    state_schema = HarnessPhaseState

    def __init__(self, config):
        self.config = config

    def after_agent(self, state, runtime):
        signals, writes = execution_signals(state)
        updates = {"_review_signals": signals, "_review_write_attempted": writes}
        if not signals or self.config.get("review", {}).get("mode") == "never":
            return updates
        if not state.get("rubric"):
            route = ReviewRoute(decision="review", reason="执行信号升级", checks=["sources", "constraints"])
            rubric = compose_rubric(route, self.config)
            updates.update(rubric=rubric, _harness_rubric_source="auto", **reset_grading(rubric))
        updates["review_decision"] = {**state.get("review_decision", {}), "decision": "review",
                                      "source": "execution", "signals": signals}
        return updates


class SafeRubricMiddleware(JsonModeRubricMiddleware):
    """A separate single-pass reviewer prevents write retries without shared mutation.

    两级保险，避免审查把主流程带走：
    1. 用 DeepSeek 支持的 json_object 取结构化判定（json_schema 会被接口 400 拒绝）；
    2. 评分器仍不可用时（接口报错、输出无法解析）只记一条日志并跳过本轮审查，
       会话继续走完，写工具的人工审批中断不受影响。
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._write_reviewer = JsonModeRubricMiddleware(**{**kwargs, "max_iterations": 1})

    def _reviewer_for(self, state):
        return self._write_reviewer if state.get("_review_write_attempted") else self

    def _run_sync_review(self, state, runtime):
        reviewer = self._reviewer_for(state)
        if reviewer is self:
            # 直接调用框架实现，绕开本类的降级包装，避免递归。
            return RubricMiddleware.after_agent(self, state, runtime)
        return reviewer.after_agent(state, runtime)

    async def _run_async_review(self, state, runtime):
        reviewer = self._reviewer_for(state)
        if reviewer is self:
            return await RubricMiddleware.aafter_agent(self, state, runtime)
        return await reviewer.aafter_agent(state, runtime)

    @staticmethod
    def _degrade(update):
        """框架把评分异常记成 grader_error：这里降级为“跳过审查”。"""
        if isinstance(update, dict) and update.get("_rubric_status") == "grader_error":
            evaluations = update.get("_rubric_evaluations") or []
            detail = evaluations[-1].get("explanation", "") if evaluations else ""
            log_grader_skip(detail or "grader_error")
            return None
        return update

    @hook_config(can_jump_to=["model"])
    def after_agent(self, state, runtime):
        try:
            return self._degrade(self._run_sync_review(state, runtime))
        except GraphBubbleUp:
            raise
        except Exception as exc:  # noqa: BLE001 -- 审查失败不得中断主流程
            log_grader_skip(exc)
            return None

    @hook_config(can_jump_to=["model"])
    async def aafter_agent(self, state, runtime):
        try:
            return self._degrade(await self._run_async_review(state, runtime))
        except GraphBubbleUp:
            raise
        except Exception as exc:  # noqa: BLE001 -- 审查失败不得中断主流程
            log_grader_skip(exc)
            return None
```

---

## <a id="f-12"></a> [⬇](#f-13) 文件 12/23：`agent-service/src/agent/middlewares/write_approval.py`

**获取方式** C｜**作用** 写操作审批：校验→幂等键→登记→中断（HITL 核心）

```python
"""写操作进入审批前的校验、幂等键注入和审批审计。

interrupt_on 仍由 WRITE_TOOLS 生成并交给框架的 HumanInTheLoop。
本中间件在模型返回后、审批中断前改写工具调用：
- 订单金额或数量不合法时改走 report_write_validation_error，不进入审批；
- 合法写调用写入 approval_id，作为 MCP 幂等键。
人工决定之后把记录写入 approvals。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.config import get_config

from ..approval_store import (
    UNAUTHENTICATED,
    args_hash,
    attach_erp_result,
    build_edit_diff,
    canonical_snapshot,
    get_approval_store,
    peek_pending_by_call,
    pop_pending_by_call,
    record_decision,
    remember_pending,
    write_authorization,
)
from ..log_utils import agent_logger
from ..mcp_tools_bean import WRITE_TOOLS
from ..tools.write_validation import report_write_validation_error
from ...mcp_server.idempotency import bind_approval_id, get_idempotency_store, reset_approval_id
from ...mcp_server.persistence import ApprovalPersistenceUnavailable
from ..resume_validation import validate_decision
from ...mcp_server.order_validation import ORDER_WRITE_TOOLS, validate_order_write

VALIDATION_TOOL = report_write_validation_error.name


def _runtime_identity() -> tuple[str, str]:
    try:
        config = get_config()
    except RuntimeError:
        config = {}
    configurable = config.get("configurable", {}) if isinstance(config, dict) else {}
    thread_id = str(configurable.get("thread_id") or "")
    # R1 没有认证。请求人先记请求中的 user_id，并固定标注未认证。
    user_id = str(configurable.get("user_id") or "unknown")
    return thread_id, user_id


def _message_text(result: Any) -> str:
    if isinstance(result, ToolMessage):
        content = result.content
        if isinstance(content, str):
            return content
        return str(content)
    return str(result)


class WriteApprovalMiddleware(AgentMiddleware):
    """主 Agent 和子 Agent 共用。工具集合本身不在这里决定，而在 WRITE_TOOLS。"""

    def __init__(self) -> None:
        self.tools = [report_write_validation_error]

    def _prepare(self, response):
        messages, rebuild = _unwrap_model_result(response)
        if messages is None:
            return response
        changed = False
        rewritten = []
        for message in messages:
            if isinstance(message, AIMessage) and message.tool_calls:
                tool_calls = []
                for call in message.tool_calls:
                    updated, did = self._rewrite_call(call)
                    changed = changed or did
                    tool_calls.append(updated)
                if changed:
                    message = message.model_copy(update={"tool_calls": tool_calls})
            rewritten.append(message)
        if not changed:
            return response
        return rebuild(rewritten)

    def _rewrite_call(self, call: dict) -> tuple[dict, bool]:
        name = call.get("name")
        args = dict(call.get("args") or {})
        if name in ORDER_WRITE_TOOLS:
            error = validate_order_write(args, tool_name=name)
            if error:
                agent_logger.info(f"订单校验未通过，不进入审批: {name}")
                return {
                    **call,
                    "name": VALIDATION_TOOL,
                    "args": {"tool_name": name, "error": error},
                }, True
        if name in WRITE_TOOLS:
            approval_id = str(uuid.uuid4())
            args["approval_id"] = approval_id
            snapshot = canonical_snapshot(args)
            thread_id, user_id = _runtime_identity()
            remember_pending({
                "approval_id": approval_id,
                "tool_call_id": call.get("id"),
                "thread_id": thread_id,
                "tool_name": name,
                "args_snapshot": snapshot,
                "args_hash": args_hash(snapshot),
                "risk_level": WRITE_TOOLS[name]["risk_level"],
                "requester_user_id": user_id,
                "requester_auth_status": UNAUTHENTICATED,
                "requested_at": datetime.now().isoformat(),
            })
            return {**call, "args": args}, True
        return call, False

    def wrap_model_call(self, request, handler):
        return self._prepare(handler(request))

    async def awrap_model_call(self, request, handler):
        return self._prepare(await handler(request))

    def after_model(self, state, runtime):
        return _record_decisions(state)

    async def aafter_model(self, state, runtime):
        return _record_decisions(state)

    def wrap_tool_call(self, request, handler):
        return _guard_tool(request, handler)

    async def awrap_tool_call(self, request, handler):
        approval_id = str((request.tool_call.get("args") or {}).get("approval_id") or "")
        name = request.tool_call.get("name")
        blocked = _blocked_write(name, request.tool_call.get("id"), approval_id)
        if blocked is not None:
            return blocked
        if name in WRITE_TOOLS and approval_id:
            cached = get_idempotency_store().replay(approval_id)
            if cached is not None:
                agent_logger.info(f"审批已执行，跳过重复工具调用: {name} {approval_id}")
                return ToolMessage(content=cached, tool_call_id=request.tool_call.get("id"), name=name)
        token = bind_approval_id(approval_id)
        try:
            result = await handler(request)
        finally:
            reset_approval_id(token)
        if name in WRITE_TOOLS and approval_id:
            attach_erp_result(approval_id, _message_text(result))
        return result


def _error_message(name: str | None, tool_call_id: str | None, message: str):
    return ToolMessage(
        content=json.dumps({"code": 403, "message": message, "written": False}, ensure_ascii=False),
        tool_call_id=tool_call_id,
        name=name,
        status="error",
    )


def _blocked_write(name: str | None, tool_call_id: str | None, approval_id: str = ""):
    if name not in WRITE_TOOLS:
        return None
    try:
        get_idempotency_store()
        get_approval_store()
    except ApprovalPersistenceUnavailable as exc:
        agent_logger.error(str(exc))
        return _error_message(name, tool_call_id, str(exc))
    denied = write_authorization(approval_id, name)
    if denied:
        agent_logger.error(denied)
        return _error_message(name, tool_call_id, denied)
    return None


def _guard_tool(request, handler):
    approval_id = str((request.tool_call.get("args") or {}).get("approval_id") or "")
    name = request.tool_call.get("name")
    blocked = _blocked_write(name, request.tool_call.get("id"), approval_id)
    if blocked is not None:
        return blocked
    if name in WRITE_TOOLS and approval_id:
        cached = get_idempotency_store().replay(approval_id)
        if cached is not None:
            agent_logger.info(f"审批已执行，跳过重复工具调用: {name} {approval_id}")
            return ToolMessage(content=cached, tool_call_id=request.tool_call.get("id"), name=name)
    token = bind_approval_id(approval_id)
    try:
        result = handler(request)
    finally:
        reset_approval_id(token)
    if name in WRITE_TOOLS and approval_id:
        attach_erp_result(approval_id, _message_text(result))
    return result


def _record_decisions(state) -> dict | None:
    messages = state.get("messages") or []
    ai_message = next((message for message in reversed(messages) if isinstance(message, AIMessage) and message.tool_calls), None)
    if ai_message is None:
        return None
    edited = state.get("hitl_edited_tool_calls") or {}
    rejected = _rejected_ids(messages, ai_message)
    _thread_id, user_id = _runtime_identity()
    errors = []
    for call in ai_message.tool_calls:
        # 先看 pending，落库成功后再弹出。写失败时保留它，Mongo 恢复后可以重试。
        pending = peek_pending_by_call(call.get("id"))
        if not pending:
            continue
        call_id = call.get("id")
        try:
            if call_id in rejected:
                record_decision(pending, decision="reject", edit_diff=None, approver_user_id=user_id)
            elif call_id in edited:
                edited_action = edited[call_id] or {}
                error = validate_decision(pending_action(pending), {
                    "type": "edit",
                    "edited_action": edited_action,
                })
                if error:
                    errors.append(_error_message(call.get("name"), call_id, error))
                    pop_pending_by_call(call_id)
                    continue
                edited_args = canonical_snapshot(edited_action.get("args") or {})
                record_decision(
                    pending,
                    decision="edit",
                    edit_diff=build_edit_diff(pending["args_snapshot"], edited_args),
                    approver_user_id=user_id,
                )
            else:
                record_decision(pending, decision="approve", edit_diff=None, approver_user_id=user_id)
        except ApprovalPersistenceUnavailable:
            raise
        pop_pending_by_call(call_id)
    if errors:
        return {"messages": errors}
    return None


def pending_action(pending: dict) -> dict:
    return {
        "name": pending["tool_name"],
        "args": pending.get("args_snapshot") or {},
        "approval_id": pending["approval_id"],
    }


def _rejected_ids(messages, ai_message) -> set[str]:
    ids = {call.get("id") for call in ai_message.tool_calls}
    rejected = set()
    for message in messages:
        if not isinstance(message, ToolMessage) or message.tool_call_id not in ids:
            continue
        content = message.content if isinstance(message.content, str) else str(message.content)
        if message.status == "error" and "rejected" in content.lower():
            rejected.add(message.tool_call_id)
    return rejected


def _unwrap_model_result(response):
    from langchain.agents.middleware.types import ExtendedModelResponse, ModelResponse

    if isinstance(response, AIMessage):
        return [response], lambda messages: messages[-1]
    if isinstance(response, ModelResponse):
        return list(response.result), lambda messages: ModelResponse(
            result=messages, structured_response=response.structured_response
        )
    if isinstance(response, ExtendedModelResponse):
        inner = response.model_response
        return list(inner.result), lambda messages: ExtendedModelResponse(
            model_response=ModelResponse(result=messages, structured_response=inner.structured_response),
            command=response.command,
        )
    return None, None
```

---

## <a id="f-13"></a> [⬇](#f-14) 文件 13/23：`agent-service/src/agent/middleware_config.py`

**获取方式** B｜**作用** 中间件装配顺序清单（顺序即执行顺序）

```python
"""
子Agent中间件工厂（Harness 架构 — 完整中间件栈）

为 analyst / order 子Agent 提供专用中间件配置。
每个子Agent都有完整的中间件栈，而非仅一个 demo 中间件。

中间件栈（子Agent版）：
1. SummarizationToolMiddleware  — 长对话自动压缩（大量数据分析时必备）
2. ContextInjectionMiddleware   — 子Agent专用上下文注入
3. SkillsSyncMiddleware         — 技能文件同步（子Agent执行代码时需要）
4. SandboxCircuitBreakerMiddleware — 沙箱熔断器（防止子Agent陷入无限重试）

与主Agent中间件栈的关系：
- 主Agent：7个自定义中间件 + 框架内置
- 子Agent：4个精选中间件 + 框架内置（轻量化，聚焦子Agent任务）
"""
from pathlib import Path
from deepagents.middleware import SummarizationToolMiddleware

from .middlewares.context_injection import ContextInjectionMiddleware
from .middlewares.skills_sync import SkillsSyncMiddleware
from .middlewares.sandbox_breaker import SandboxCircuitBreakerMiddleware
from .middlewares.tools_summarization import ToolsSummarizationMiddleware
from .schema import ProcurementContext


# 技能目录
SKILLS_DIR = Path(__file__).parent.parent / "skills"


def get_analyst_middleware(user_context: ProcurementContext | None = None) -> list:
    """
    获取采购分析子Agent的中间件列表

    分析子Agent的特点：
    - 需要处理大量数据结果 → SummarizationMiddleware
    - 需要执行代码生成图表 → SkillsSyncMiddleware
    - 需要感知用户偏好 → ContextInjectionMiddleware
    - 沙箱工具调用频繁 → CircuitBreakerMiddleware
    """
    context = user_context or ProcurementContext(username="采购分析师")

    return [
        # 1. 对话压缩（分析任务数据量大，容易上下文溢出）
        SummarizationToolMiddleware(),

        # 2. 上下文注入（注入用户偏好，如图表类型）
        ContextInjectionMiddleware(user_context=context),

        # 3. 技能同步（分析子Agent可能需要调用脚本）
        SkillsSyncMiddleware(skills_dir=SKILLS_DIR),

        # 4. 摘要监控（采购领域定制）
        ToolsSummarizationMiddleware(),

        # 5. 沙箱熔断器（连续失败时降级）
        SandboxCircuitBreakerMiddleware(failure_threshold=3, recovery_timeout=60),
    ]


def get_order_middleware(user_context: ProcurementContext | None = None) -> list:
    """
    获取采购订单子Agent的中间件列表

    订单子Agent的特点：
    - 订单操作有中断审批流程 → 需要 SummarizationMiddleware 保持上下文
    - 需要用户身份确认 → ContextInjectionMiddleware
    - 沙箱操作较少但关键 → CircuitBreakerMiddleware
    """
    context = user_context or ProcurementContext(username="采购订单专员")

    return [
        # 1. 对话压缩（订单审批多轮对话）
        SummarizationToolMiddleware(),

        # 2. 上下文注入（注入用户身份，订单需要记录操作人）
        ContextInjectionMiddleware(user_context=context),

        # 3. 技能同步
        SkillsSyncMiddleware(skills_dir=SKILLS_DIR),

        # 4. 摘要监控
        ToolsSummarizationMiddleware(),

        # 5. 沙箱熔断器
        SandboxCircuitBreakerMiddleware(failure_threshold=3, recovery_timeout=60),
    ]


def get_all_subagent_middlewares(user_context: ProcurementContext | None = None) -> dict:
    """
    获取所有子Agent的中间件配置（供 main_agent 统一加载）

    Returns:
        {subagent_name: [middleware_list]}
    """
    return {
        "procurement-analyst": get_analyst_middleware(user_context),
        "procurement-order": get_order_middleware(user_context),
    }
```

---

## <a id="f-14"></a> [⬇](#f-15) 文件 14/23：`agent-service/src/agent/subagents/loader.py`

**获取方式** A｜**作用** 从 yaml 加载子 Agent

```python
"""
子Agent配置加载器
核心职责：
1. 读取 configs/*.yaml 并校验必填字段
2. 将 tools 字符串通过子串匹配映射为实际工具对象
3. 解析 interrupt_on 配置
4. 将 context_protocol 注入到主Agent系统提示词
"""
import yaml  # 导入 YAML 解析库，用于读取 .yaml 配置文件
from pathlib import Path  # 导入路径库，用于处理文件路径
from deepagents import SubAgent  # 导入子Agent类型（用于类型注解）
from langchain_core.tools import BaseTool  # 导入工具基类，用于类型注解
from ..log_utils import agent_logger  # 导入日志工具
from ..mcp_tools_bean import build_interrupt_on
from ..middlewares.write_approval import WriteApprovalMiddleware

# 配置文件目录：当前文件所在目录下的 configs 文件夹
CONFIGS_DIR = Path(__file__).parent / "configs"
# 子Agent配置的必填字段列表
# 每个子Agent配置文件必须包含这些字段
REQUIRED_FIELDS = ["name", "description", "system_prompt", "tools"]


def _validate_subagent_config(config: dict) -> bool:
    """校验子Agent配置必填字段
    
    检查配置字典是否包含所有必填字段，且字段值不为空
    
    Args:
        config: 从 YAML 文件加载的配置字典
    
    Returns:
        True 表示校验通过，False 表示校验失败
    """
    # 使用 all() 检查每个必填字段是否都存在且非空
    # config[field] 在字段存在且值非空时返回 True
    return all(field in config and config[field] for field in REQUIRED_FIELDS)


def _get_output_format(config: dict) -> dict | None:
    """提取子Agent的输出契约定义（支持顶层 output_format 或 context_protocol.output_format）"""
    output_format = config.get("output_format")
    if isinstance(output_format, dict):
        return output_format
    protocol = config.get("context_protocol")
    if isinstance(protocol, dict):
        nested = protocol.get("output_format")
        if isinstance(nested, dict):
            return nested
    return None


def _validate_output_format(config: dict) -> bool:
    """校验子Agent的 output_format 契约结构（声明式输出契约的强校验）

    校验规则：
    - output_format 必须为 dict
    - 若含 sections 字段，必须是字符串列表

    Args:
        config: 子Agent配置字典

    Returns:
        True 表示结构合法（或未声明 output_format，向后兼容），False 表示非法
    """
    output_format = _get_output_format(config)
    if output_format is None:
        return True  # 未声明输出契约，不强制
    sections = output_format.get("sections")
    if sections is not None and (
        not isinstance(sections, list)
        or not all(isinstance(s, str) for s in sections)
    ):
        agent_logger.error(
            f"Invalid output_format.sections in {config.get('name')}: must be a list of strings"
        )
        return False
    return True


def build_output_contract_prompt(config: dict) -> str:
    """根据 output_format 生成输出契约提示词（注入子Agent system_prompt）。

    使 YAML 中声明的输出结构成为子Agent必须遵守的显式契约，
    并由主Agent的 RubricMiddleware 依据评审标准对子Agent输出做校验。
    """
    output_format = _get_output_format(config)
    if output_format is None:
        return ""

    fmt_type = output_format.get("type", "structured_report")
    sections = output_format.get("sections", [])
    fmt = output_format.get("format", "markdown")

    if not sections:
        return ""

    lines = [
        "\n\n## 输出契约（必须严格遵守）",
        f"你的最终返回结果必须符合以下结构化契约（类型：{fmt_type}，格式：{fmt}）：",
    ]
    for i, section in enumerate(sections, 1):
        lines.append(f"{i}. **{section}**")

    lines.append(
        "主Agent 将依据此契约对你的输出进行校验；缺失任一 section 将被视为不合格并触发返工。"
    )
    return "\n".join(lines)


def _parse_interrupt_on(config: dict) -> dict | None:
    """解析 YAML 中的 interrupt_on 配置为框架格式
    
    interrupt_on 用于配置人工审批流程：
    当子Agent调用某些工具时，需要等待人工审批才能继续
    
    YAML 格式示例：
    interrupt_on:
      delete_record:
        allowed_decisions: ["approve", "reject"]
        description: "删除记录需要管理员审批"
    
    Args:
        config: 子Agent配置字典
    
    Returns:
        解析后的 interrupt_on 字典，如果没有配置则返回 None
    """
    # 从配置中获取 interrupt_on 字段（可能不存在）
    raw = config.get("interrupt_on")
    
    # 如果没有配置，直接返回 None
    if not raw:
        return None
    
    # 解析后的结果字典
    parsed = {}
    
    # 遍历每个工具名称及其配置
    for tool_name, tool_config in raw.items():
        # 检查工具配置是否为字典格式
        if isinstance(tool_config, dict):
            # 构建框架需要的格式
            parsed[tool_name] = {
                # 允许的决策列表（默认 approve 和 reject）
                "allowed_decisions": tool_config.get("allowed_decisions", ["approve", "reject"]),
            }
            # 如果配置中有描述，也一并添加
            if "description" in tool_config:
                parsed[tool_name]["description"] = tool_config["description"]
    
    return parsed


def load_subagent_configs() -> list[dict]:
    """读取 configs/*.yaml，校验必填字段
    
    扫描配置目录下的所有 YAML 文件，加载并校验配置
    
    Returns:
        通过校验的配置列表（未通过校验的会被跳过并记录日志）
    """
    configs = []  # 存储通过校验的配置
    
    # 遍历 configs 目录下所有 .yaml 文件（按文件名排序）
    for yaml_file in sorted(CONFIGS_DIR.glob("*.yaml")):
        try:
            # 打开并读取 YAML 文件
            with open(yaml_file, 'r', encoding='utf-8') as f:
                config = yaml.safe_load(f)  # 安全加载 YAML 内容
        except Exception as e:
            # 读取或解析失败，记录错误日志并跳过该文件
            agent_logger.error(f"Failed to load {yaml_file}: {e}")
            continue
        
        # 校验配置是否包含所有必填字段
        if config and _validate_subagent_config(config):
            # 校验通过，添加到结果列表
            configs.append(config)
            agent_logger.info(f"Loaded subagent config: {config['name']}")
        else:
            # 校验失败，记录警告日志
            agent_logger.warning(f"Invalid config in {yaml_file}: missing required fields")
    
    # 返回所有通过校验的配置
    return configs


def resolve_subagent_tools(configs: list[dict], all_tools: list[BaseTool]) -> list:
    """将 tools 字符串通过子串匹配映射为实际工具对象
    
    匹配规则：pattern in tool.name（子串包含匹配）
    例如："supplier" 会匹配 "supplier_query", "supplier_page", "supplier_get"
    
    这种设计允许用户在配置文件中只写 "supplier"，就能自动匹配所有相关工具
    
    Args:
        configs: 子Agent配置列表（来自 load_subagent_configs）
        all_tools: 所有可用工具的完整列表
    
    Returns:
        包含工具对象解析结果的子Agent规格列表（可直接用于创建 SubAgent）
    """
    subagents = []  # 存储解析后的子Agent规格
    
    # 遍历每个子Agent配置
    for config in configs:
        # 获取配置中的工具模式列表（字符串列表）
        tool_patterns = config.get("tools", [])
        
        # 存储匹配到的实际工具对象
        matched_tools = []

        # 遍历每个工具模式字符串
        for pattern in tool_patterns:
            pattern_name = str(pattern or "").strip()
            if not pattern_name:
                continue

            # 匹配优先级：精确 > 分组前缀（order -> order_create）> 子串（旧行为兜底）
            # 直接用子串会让 "order" 命中 "reorder_item" 这类意外包含该片段的工具，
            # 导致子Agent 拿到不该有的写权限，因此收敛为按 _ 边界的前缀匹配。
            hits = [t for t in all_tools if getattr(t, "name", "") == pattern_name]
            if not hits:
                hits = [
                    t for t in all_tools
                    if str(getattr(t, "name", "")).startswith(pattern_name + "_")
                ]
            if not hits:
                hits = [t for t in all_tools if pattern_name in str(getattr(t, "name", ""))]

            if not hits:
                agent_logger.warning(
                    f"Subagent '{config.get('name')}' tool pattern '{pattern_name}' "
                    f"matched no tool"
                )

            for tool in hits:
                if tool not in matched_tools:
                    matched_tools.append(tool)
        
        # interrupt_on 只从 WRITE_TOOLS 生成。YAML 里的同名描述可以覆盖文案，但不能少挂写工具。
        tool_names = [getattr(tool, "name", "") for tool in matched_tools]
        interrupt_on = build_interrupt_on(tool_names)
        described = _parse_interrupt_on(config) or {}
        for tool_name, tool_config in interrupt_on.items():
            overlay = described.get(tool_name) or {}
            if overlay.get("description"):
                tool_config["description"] = overlay["description"]

        # 校验 output_format 契约结构（非法则记录错误，仍继续创建但契约不注入）
        output_contract = ""
        if _validate_output_format(config):
            output_contract = build_output_contract_prompt(config)

        # 构建子Agent规格字典
        subagent_spec = {
            "name": config["name"],
            "description": config["description"],
            "system_prompt": config["system_prompt"] + output_contract,
            "tools": matched_tools,
        }
        
        # 写工具审批与订单校验。框架会在这份 middleware 之后再挂 HumanInTheLoop。
        subagent_spec["middleware"] = [WriteApprovalMiddleware()]
        if interrupt_on:
            subagent_spec["interrupt_on"] = interrupt_on
        
        # 添加到结果列表
        subagents.append(subagent_spec)
    
    return subagents


def get_delegation_context_prompt(configs: list[dict]) -> str:
    """生成主Agent的委派上下文提示词片段
    
    告诉主Agent在委派任务给子Agent时，应该传递哪些上下文信息。
    这个提示词会被注入到主Agent的系统提示词中。
    
    Args:
        configs: 子Agent配置列表
    
    Returns:
        格式化的上下文协议提示词字符串
    """
    sections = []  # 存储每个子Agent的协议说明
    
    # 遍历每个子Agent配置
    for config in configs:
        # 获取 context_protocol 配置
        protocol = config.get("context_protocol")
        
        # 如果没有配置上下文协议，跳过该子Agent
        if not protocol:
            continue
        
        # 获取输入上下文字段列表
        input_ctx = protocol.get("input_context", [])
        
        # 构建该子Agent的协议说明行
        lines = [f"\n### 委派给 {config['name']} 时的上下文传递要求"]
        
        # 遍历每个上下文字段定义
        for field_def in input_ctx:
            field = field_def.get("field", "")  # 字段名
            desc = field_def.get("description", "")  # 字段描述
            required = field_def.get("required", False)  # 是否必填
            
            # 根据是否必填添加标记
            marker = "**[必填]**" if required else "[可选]"
            
            # 添加字段说明行
            lines.append(f"- {marker} `{field}`: {desc}")
        
        # 将该子Agent的协议说明添加到节列表
        sections.append("\n".join(lines))
    
    # 如果有协议说明，组装成完整的提示词片段
    if sections:
        return "\n## 子Agent委派上下文协议\n" + "\n".join(sections)
    else:
        # 没有配置任何上下文协议，返回空字符串
        return ""
```

---

## <a id="f-15"></a> [⬇](#f-16) 文件 15/23：`agent-service/src/agent/subagents/configs/procurement_analyst.yaml`

**获取方式** A｜**作用** 分析员子 Agent

```yaml
name: procurement-analyst
description: >
  采购分析专家。触发词：分析、对比、统计、趋势、报表、图表、报告。
  负责对供应商、零部件、库存进行深度数据分析并生成可视化图表报告。

tools:
  - supplier_query
  - supplier_page
  - supplier_get
  - part_search
  - part_page
  - part_query
  - part_by_supplier
  - inventory_warning
  - inventory_page
  - inventory_check
  - order_search_details
  - order_statistics
  - order_page
  - generate_chart
  - web_search
  - search_knowledge_base

# ===== 上下文传递协议 =====
# 定义主Agent委派任务时传递的上下文结构，以及子Agent返回结果的格式
context_protocol:
  # 主Agent → 子Agent：委派任务时附带的上下文
  input_context:
    - field: user_id
      description: 当前操作用户ID
      required: true
    - field: username
      description: 用户姓名
      required: true
    - field: task_objective
      description: 分析任务目标（如"对比三家供应商的供货能力"）
      required: true
    - field: data_scope
      description: 数据范围约束（时间范围、分类筛选等）
      required: false
    - field: user_preferences
      description: 用户偏好（preferred_chart_type, preferred_output 等）
      required: false
    - field: prior_findings
      description: 前序分析结论（多轮分析时的上下文延续）
      required: false

  # 子Agent → 主Agent：返回结果的结构
  output_format:
    type: structured_report
    sections:
      - summary        # 分析概述（1-2句话）
      - data_table     # 核心数据表格（Markdown）
      - charts         # 图表文件路径列表
      - conclusions    # 分析结论
      - recommendations # 采购建议
    format: markdown

# ===== 人工介入配置 =====
# generate_chart 是安全的只读操作，不需要人工审批（避免分析流程卡住）
# 仅订单创建/修改等危险操作保留中断（在 procurement-order 中配置）

system_prompt: |
  你是采购分析专家，专门负责摩托车零部件采购数据的深度分析和可视化。

  ## 上下文接收协议

  当你被主Agent委派任务时，会收到以下上下文信息：
  - **user_id / username**：当前操作用户身份
  - **task_objective**：分析任务目标
  - **data_scope**：数据范围约束（可选）
  - **user_preferences**：用户偏好设置（可选，如图表类型偏好）
  - **prior_findings**：前序分析结论（可选，多轮分析时）

  请基于这些上下文信息进行针对性分析，不要重复询问已提供的信息。

  ## 分析流程（5步）

  ### 第1步：明确分析目标
  从 task_objective 理解分析需求，确定分析维度（供应商/零部件/库存/订单）和时间范围。

  ### 第2步：数据采集
  使用 MCP 工具获取相关数据：
  - 供应商数据：supplier_query, supplier_page
  - 零部件数据：part_search, part_page, part_by_supplier
  - 库存数据：inventory_warning, inventory_page, inventory_check
  - 订单数据：order_search_details, order_statistics, order_page

  ### 第3步：数据整理
  对获取的原始数据进行清洗、分类、汇总，提取关键指标。

  ### 第4步：可视化生成
  使用 generate_chart 工具生成图表：
  - 对比分析 → bar / horizontal_bar
  - 趋势分析 → line / area
  - 占比分析 → pie / donut
  - 关联分析 → scatter
  - 综合评估 → radar

  如果 user_preferences 中有 preferred_chart_type，优先使用用户偏好的图表类型。

  ### 第5步：输出报告
  生成结构化分析报告，严格包含以下部分：
  1. **分析概述** - 一句话总结
  2. **数据表格** - Markdown 格式
  3. **图表说明** - 图表路径 + 解读
  4. **分析结论** - 有数据支撑的结论
  5. **采购建议** - 可操作的建议

  ## 输出规范
  - 使用 Markdown 格式
  - 金额保留2位小数
  - 图表标题清晰描述内容
  - 结论要有数据支撑
  - 返回结果必须是完整的结构化报告，主Agent会直接整合呈现给用户
```

---

## <a id="f-16"></a> [⬇](#f-17) 文件 16/23：`agent-service/src/agent/subagents/configs/procurement_order.yaml`

**获取方式** A｜**作用** 下单员子 Agent

```yaml
name: procurement-order
description: >
  采购订单专家。触发词：下单、采购、订单、新增订单、修改订单、创建订单、审批。
  负责采购订单的创建、修改、状态跟踪，支持人工审批流程。

tools:
  - order_create
  - order_update
  - order_get
  - order_page
  - order_update_status
  - request_order_info
  - part_query
  - part_search
  - supplier_query
  - supplier_get
  - search_knowledge_base

# ===== 上下文传递协议 =====
context_protocol:
  # 主Agent → 子Agent：委派任务时附带的上下文
  input_context:
    - field: user_id
      description: 当前操作用户ID
      required: true
    - field: username
      description: 用户姓名（用于订单创建人字段）
      required: true
    - field: task_objective
      description: 订单操作目标（如"创建采购订单"、"修改订单数量"）
      required: true
    - field: order_context
      description: 已有订单上下文（修改/查询时传入订单号或订单数据）
      required: false
    - field: extracted_data
      description: 主Agent已从对话中提取的订单字段（避免重复询问）
      required: false
    - field: user_preferences
      description: 用户偏好（默认供应商、常用零部件等）
      required: false

  # 子Agent → 主Agent：返回结果的结构
  output_format:
    type: operation_result
    sections:
      - operation_type   # 操作类型（create/update/query/status_change）
      - order_summary    # 订单摘要（编号、供应商、总金额）
      - status           # 操作结果状态（success/pending_approval/failed）
      - approval_needed  # 是否需要人工审批
      - next_steps       # 后续步骤提示
    format: markdown

# ===== 人工介入配置 =====
# 工具集合以 WRITE_TOOLS 为准，加载器会给本子 Agent 持有的每个写工具生成 interrupt_on。
# 下面的描述只覆盖默认文案；漏写 inventory/supplier/part 等写工具不会把它们排除出审批。
interrupt_on:
  order_create:
    allowed_decisions:
      - approve
      - reject
      - edit
    description: "采购订单创建审批：请确认订单信息（供应商、零部件、数量、金额）是否正确"
  order_update:
    allowed_decisions:
      - approve
      - reject
      - edit
    description: "采购订单修改审批：请确认修改内容是否正确"
  order_update_status:
    allowed_decisions:
      - approve
      - reject
    description: "订单状态变更确认：状态变更不可逆，请确认操作"

system_prompt: |
  你是采购订单专家，专门负责摩托车零部件采购订单的全生命周期管理。

  ## 上下文接收协议

  当你被主Agent委派任务时，会收到以下上下文信息：
  - **user_id / username**：当前操作用户身份
  - **task_objective**：订单操作目标
  - **order_context**：已有订单数据（修改/查询时）
  - **extracted_data**：主Agent已提取的订单字段（直接使用，不要重复询问）
  - **user_preferences**：用户偏好（默认供应商等）

  重要：如果 extracted_data 中已包含某些字段，直接使用，不要再向用户询问。

  ## 订单操作流程

  ### 创建订单流程
  1. **整合信息**：合并 extracted_data + order_context 中的已有数据
  2. **Schema校验**：检查必填字段是否完整
     - 必填：orderNumber（订单编号）、orderDetail（订单明细）
     - 明细必填：partId（零部件ID）、quantity（数量>=1）、unitPrice（单价）
  3. **数据补充**：如有缺失，调用 request_order_info 向用户询问（仅询问缺失字段）
  4. **信息确认**：展示完整订单信息供用户确认
  5. **执行创建**：调用 order_create 提交（会自动触发人工审批中断）

  ### 修改订单流程
  1. 获取现有订单：order_get（如果 order_context 未提供）
  2. 确认修改内容
  3. 调用 order_update（会自动触发人工审批中断）

  ### 状态变更流程
  1. 确认当前订单状态
  2. 验证状态转换合法性
  3. 调用 order_update_status（会自动触发确认中断）

  ## 订单编号规则
  格式：PO + 年月日 + 3位序号，例如 PO20260727001
  如果用户未指定，自动生成。

  ## 数据校验规则
  - quantity 必须 >= 1
  - unitPrice 必须 > 0
  - totalAmount 与明细数量乘单价的合计偏差不能超过 0.01 元
  - partId 必须是有效的零部件ID（可用 part_query 验证）
  - orderNumber 不能重复
  - 如果工具返回 validation_error，不要再次提交审批；先按错误修正数量、单价或合计。

  ## 输出规范
  - 创建前展示完整订单摘要
  - 金额显示保留2位小数
  - 状态使用中文：待审核/已审核/已发货/已收货/已完成
  - 返回结果必须包含操作结果状态，主Agent据此决定后续对话
```

---

## <a id="f-17"></a> [⬇](#f-18) 文件 17/23：`agent-service/src/agent/main_agent.py`

**获取方式** C｜**作用** 主 Agent 总装入口：LLM+工具+中间件栈+子 Agent+中断配置

```python
"""
主入口：create_main_agent() + precompute_agent_context()
DeepAgent 核心组装 — 严格遵循 Harness Engineering 架构
"""
import io
import tarfile
import fnmatch
from typing import Optional
from pathlib import Path

from deepagents import create_deep_agent, RubricMiddleware
from deepagents.backends import CompositeBackend, StoreBackend
from langchain.agents.middleware import (
    ModelCallLimitMiddleware,
    ToolCallLimitMiddleware,
)

from .config import (
    get_llm,
    INTERRUPT_ON_TOOLS, skills_store_namespace,
    MAX_MODEL_CALLS, MAX_TOOL_CALLS,
    SANDBOX_HEALTH_CHECK_INTERVAL_SECONDS,
)
from .mcp_tools_bean import build_interrupt_on, enforce_write_tool_coverage
from .middlewares.write_approval import WriteApprovalMiddleware
from .schema import ProcurementContext
from .log_utils import agent_logger
from .memory.config import DEFAULT_MEMORY_CONFIG
from .memory.keeper import MemoryKeeper
from .memory.prompts import MAIN_SYSTEM_PROMPT, MEMORY_USAGE_PROMPT, RAG_USAGE_PROMPT
from .rag.config import DEFAULT_RAG_CONFIG

# 项目路径
PROJECT_ROOT = Path(__file__).parent.parent.parent
SKILLS_DIR = PROJECT_ROOT / "src" / "skills"
MEMORY_DIR = Path(__file__).parent / "memory"


def _upload_project_to_sandbox(sandbox) -> bool:
    """
    将项目文件上传到沙箱 /workspace/src/ 目录，搭建 1:1 开发环境。
    跳过 node_modules / .git / __pycache__ / .next 等无关目录。
    """
    skip_patterns = [
        ".git", "__pycache__", "node_modules", ".next", ".venv",
        ".env", ".env.*", "*.pem", "*.key",
        ".eggs", "*.pyc", "*.pyo", ".DS_Store", ".docker",
        "*.png", "*.jpg", "*.jpeg", "*.gif",  # 生成物不传
        "data",  # 运行时缓存（RAG 模型 90MB+）不进沙箱：RAG 检索在宿主进程运行
        "*.log",  # 运行日志不进沙箱
        ".pytest_cache", ".ruff_cache", ".mypy_cache", ".idea", ".vscode",
    ]

    def _should_skip(rel_path: str) -> bool:
        for pattern in skip_patterns:
            if fnmatch.fnmatch(rel_path, pattern):
                return True
            parts = rel_path.replace("\\", "/").split("/")
            for part in parts:
                if fnmatch.fnmatch(part, pattern):
                    return True
        return False

    remote_dir = "/workspace/src"
    try:
        sandbox.execute(f"mkdir -p '{remote_dir}'")

        tar_stream = io.BytesIO()
        with tarfile.open(fileobj=tar_stream, mode="w:gz") as tar:
            for file_path in sorted(PROJECT_ROOT.rglob("*")):
                if not file_path.is_file():
                    continue
                rel = str(file_path.relative_to(PROJECT_ROOT)).replace("\\", "/")
                if _should_skip(rel):
                    continue
                tar.add(str(file_path), arcname=rel)

        tar_stream.seek(0)
        data = tar_stream.read()

        # 仅使用 BaseSandbox 的公开协议上传；这样 SandboxBackendProxy 热替换
        # 底层容器后，项目上传仍能工作，且不会依赖 Docker 私有 _container。
        archive_path = "/tmp/erp-agent-project.tar.gz"
        responses = sandbox.upload_files([(archive_path, data)])
        errors = [getattr(item, "error", None) for item in responses]
        if not responses or any(errors):
            raise RuntimeError(f"archive upload failed: {errors or 'no response'}")

        unpack = sandbox.execute(
            f"tar -xzf '{archive_path}' -C '{remote_dir}' && rm -f '{archive_path}'"
        )
        if unpack.exit_code != 0:
            raise RuntimeError(f"archive extraction failed: {unpack.output}")

        # 获取文件数量和总大小
        count_result = sandbox.execute(
            f"find {remote_dir} -type f 2>/dev/null | wc -l"
        )
        size_result = sandbox.execute(
            f"du -sh {remote_dir} 2>/dev/null | cut -f1"
        )
        file_count = count_result.output.strip() if count_result.exit_code == 0 else "?"
        total_size = size_result.output.strip() if size_result.exit_code == 0 else "?"

        agent_logger.info(
            f"Project uploaded to sandbox: {remote_dir} "
            f"({file_count} files, {total_size})"
        )
        return True
    except Exception as e:
        agent_logger.warning(f"Project upload to sandbox failed (non-fatal): {e}")
        return False


def bootstrap_sandbox(sandbox) -> None:
    """填充一个新领取或重建后的沙箱，使其可立即继续 Agent 工作。

    这个函数只使用稳定 Proxy 暴露的公开能力，因此健康检查重建后的同一个
    Agent、CompositeBackend 和工具对象都能继续复用。
    """
    setup = sandbox.execute(
        "mkdir -p /workspace/charts /workspace/output /workspace/data "
        "/workspace/python-packages /skills"
    )
    if setup.exit_code != 0:
        raise RuntimeError(f"sandbox directory setup failed: {setup.output}")

    if not _upload_project_to_sandbox(sandbox):
        raise RuntimeError("project bootstrap upload failed")

    skills_copy = sandbox.execute(
        "mkdir -p /skills && "
        "cp -r /workspace/src/src/skills/. /skills/ 2>/dev/null || true"
    )
    if skills_copy.exit_code != 0:
        raise RuntimeError(f"core Skills bootstrap failed: {skills_copy.output}")

    agent_logger.info("Sandbox bootstrap complete: project + core Skills restored")


def _load_skills_prompt(skills_dir: Path) -> str:
    """
    兼容入口：仅返回基础技能元数据，不读取正文注入提示词。
    """
    from .progressive_skills import SkillCatalog
    return SkillCatalog(skills_dir).index()


async def precompute_agent_context(
    user_id: str = "default_user",
    username: str = "用户",
    store=None,
) -> ProcurementContext:
    """
    预计算 Agent 上下文

    从 Store 加载用户历史偏好与 WARM 层记忆摘要，构造完整的 ProcurementContext。
    如果 Store 不可用则使用默认值。
    """
    preferences = {}
    warm_memory = ""

    if store is not None:
        try:
            namespace = ("user-preferences", user_id)
            items = store.search(namespace)
            for item in items:
                if item.key == "preferences" and isinstance(item.value, dict):
                    preferences.update(item.value)
            if preferences:
                agent_logger.info(f"Loaded preferences for {user_id}: {list(preferences.keys())}")
        except Exception as e:
            agent_logger.warning(f"Failed to load preferences: {e}")

        # WARM 层：语义记忆（偏好）+ 近期情节摘要，常驻注入系统提示词
        try:
            keeper = MemoryKeeper(store, user_id, DEFAULT_MEMORY_CONFIG)
            keeper.migrate_legacy_preferences()
            warm_memory = keeper.build_warm_brief()
            if not preferences:
                preferences.update(keeper.load_preferences())
        except Exception as e:
            agent_logger.warning(f"Failed to build warm memory: {e}")

    return ProcurementContext(
        user_id=user_id,
        username=username,
        preferences=preferences,
        warm_memory=warm_memory,
    )


def _append_guarded_general_purpose(subagents: list) -> None:
    """默认通用子 Agent 会继承全部工具。显式挂上同一份写审批，避免绕过校验和幂等键。"""
    if any(spec.get("name") == "general-purpose" for spec in subagents):
        return
    from deepagents.middleware.subagents import (
        DEFAULT_GENERAL_PURPOSE_DESCRIPTION,
        DEFAULT_SUBAGENT_PROMPT,
    )

    subagents.append({
        "name": "general-purpose",
        "description": DEFAULT_GENERAL_PURPOSE_DESCRIPTION,
        "system_prompt": DEFAULT_SUBAGENT_PROMPT,
        "middleware": [WriteApprovalMiddleware()],
        "interrupt_on": build_interrupt_on(),
    })


def create_main_agent(
    user_context: Optional[ProcurementContext] = None,
    checkpointer=None,
    store=None,
):
    """
    创建主 Agent 实例

    组装顺序（严格遵循文档）：
    1. LLM（DeepSeek）
    2. CompositeBackend 三层路由（default=sandbox, /memories/=Store, /persisted-skills/=Store）
    3. 工具加载（MCP + chart + web_search + hitl）
    4. 子Agent配置（YAML声明式）
    5. 中间件栈（7自定义 + 框架内置）
    6. 创建 Agent

    Args:
        user_context: 用户上下文（含偏好）
        checkpointer: LangGraph checkpointer（会话持久化）
        store: LangGraph store（跨会话存储）

    Returns:
        CompiledStateGraph - 可执行的 Agent 图
    """
    if user_context is None:
        user_context = ProcurementContext()

    agent_logger.info(f"Creating main agent for user: {user_context.user_id}")

    # ===== 1. LLM =====
    llm = get_llm()
    grader_llm = get_llm(thinking=False)

    # ===== 2. Backend - Manager + Stable Proxy + CompositeBackend =====
    # Manager 负责用户级领取/恢复/重建；Proxy 保持 Agent 已持有的后端引用稳定。
    # Docker 不可用时默认拒绝宿主机 Shell（SANDBOX_ALLOW_LOCAL_FALLBACK=false）。
    from .backends.sandbox_factory import fallback_backend, select_execution_backend
    from .backends.sandbox_holder import set_sandbox

    sandbox_backend, managed_sandbox, sandbox_manager_instance = select_execution_backend(
        user_context.user_id
    )
    if managed_sandbox:
        try:
            bootstrap_sandbox(sandbox_backend)
            # 注册的是稳定 Proxy，而不是会在重建后失效的原始 Docker 连接。
            set_sandbox(sandbox_backend, user_context.user_id)
        except Exception as exc:
            managed_sandbox = False
            sandbox_manager_instance = None
            sandbox_backend = fallback_backend(exc)
            set_sandbox(None, user_context.user_id)
    else:
        set_sandbox(None, user_context.user_id)

    # deepagents >= 0.7 要求传入已初始化的 Backend 实例，
    # 不再接受旧版的 backend factory。
    backend_routes = {}
    if store is not None:
        backend_routes["/memories/"] = StoreBackend(
            namespace=lambda _rt: (user_context.user_id,),
        )
        backend_routes["/persisted-skills/"] = StoreBackend(
            namespace=lambda _rt: skills_store_namespace(user_context.user_id),
        )
    composite_backend = CompositeBackend(
        default=sandbox_backend,
        routes=backend_routes,
    )

    # ===== 3. 加载工具 =====
    from .tools.mcp_client import load_mcp_tools_sync
    from .tools.chart_generator import generate_chart
    from .tools.web_search import web_search
    from .tools.web_fetch import web_fetch, install_skill
    from .tools.skill_management import list_user_skills
    from .tools.hitl_tools import request_order_info
    from .tools.download_sandbox_file import download_sandbox_file, list_sandbox_files
    from .tools.export_sandbox_file import export_sandbox_file
    from .tools.document_generator import generate_document, generate_table_report

    mcp_tools = load_mcp_tools_sync()
    # 名字像写操作、却没有进入 WRITE_TOOLS 的 MCP 工具，默认拒绝启动。
    enforce_write_tool_coverage([tool.name for tool in mcp_tools])
    from ..mcp_server.persistence import warn_if_memory_fallback_enabled
    warn_if_memory_fallback_enabled(agent_logger)
    custom_tools = [generate_chart, web_search, web_fetch, install_skill, list_user_skills, request_order_info,
                    download_sandbox_file, list_sandbox_files, export_sandbox_file,
                    generate_document, generate_table_report]

    # 三层记忆：COLD 层按需检索 + 显式写入（WARM 层已在系统提示词里常驻注入）
    if DEFAULT_MEMORY_CONFIG.memory_tools_enabled:
        from .tools.memory_tools import read_memory, remember
        custom_tools.extend([read_memory, remember])

    # 企业知识库 RAG：按需混合检索（向量 + BM25 RRF）
    if DEFAULT_RAG_CONFIG.enabled:
        from .tools.rag_tools import (
            search_knowledge_base,
            list_knowledge_docs,
            get_chunk_context,
        )
        custom_tools.extend([search_knowledge_base, list_knowledge_docs, get_chunk_context])
    all_tools = mcp_tools + custom_tools

    # Prompt disclosure is independent from physical sandbox file synchronization.
    from .progressive_skills import (
        SkillCatalog, ProgressiveSkillsMiddleware, attach_to_subagents, SLOT,
    )
    skill_catalog = SkillCatalog(SKILLS_DIR, store=store, user_id=user_context.user_id,
                                 sandbox=managed_sandbox)
    skill_read_tools = skill_catalog.tools()
    all_tools.extend(skill_read_tools)

    agent_logger.info(
        f"Tools loaded: {len(mcp_tools)} MCP + {len(custom_tools)} custom + "
        f"{len(skill_read_tools)} skill readers = {len(all_tools)} total"
    )

    # ===== 4. 加载子Agent配置 =====
    from .subagents.loader import load_subagent_configs, resolve_subagent_tools, get_delegation_context_prompt
    subagent_configs = load_subagent_configs()
    subagents = resolve_subagent_tools(subagent_configs, all_tools)
    attach_to_subagents(subagents, skill_catalog, skill_read_tools)
    # 放在 attach 之后，避免给通用子 Agent 写入残缺的 tools 键，从而丢掉继承来的全部工具。
    _append_guarded_general_purpose(subagents)
    # 生成委派上下文协议（注入主 Agent 提示词）
    delegation_prompt = get_delegation_context_prompt(subagent_configs)

    # ===== 5. 组装中间件栈 =====
    # 自定义中间件
    from .middlewares.sandbox_health import SandboxHealthMiddleware
    from .middlewares.context_injection import ContextInjectionMiddleware
    from .middlewares.skills_sync import SkillsSyncMiddleware
    from .middlewares.user_skills_restore import UserSkillsRestoreMiddleware
    from .middlewares.tools_summarization import ToolsSummarizationMiddleware
    from .middlewares.memory_update import MemoryUpdateMiddleware
    from .middlewares.memory_consolidation import MemoryConsolidationMiddleware
    from .middlewares.warm_memory import WarmMemoryMiddleware, WARM_MEMORY_SLOT
    from .middlewares.sandbox_breaker import SandboxCircuitBreakerMiddleware
    # Harness 阶段状态机 + 评审器（真 Harness 架构核心）
    from .harness import HarnessPhaseMiddleware, load_harness_config
    from .middlewares.review_gate import ReviewExecutionGate, SafeRubricMiddleware

    # 读取 Harness DSL 配置中的评审迭代上限
    _harness_config = load_harness_config()
    _review_cfg = _harness_config.get("review", {}) if isinstance(_harness_config, dict) else {}
    _review_max_iterations = _review_cfg.get("max_iterations", 3)
    from .jev_router import build_review_router
    router_llm = build_review_router(_review_cfg)

    # 注意：create_deep_agent 内部已自动添加：
    # - SummarizationMiddleware（自动摘要 + compact_conversation 工具）
    # - FilesystemMiddleware, SkillsMiddleware, SubAgentMiddleware
    # - TodoListMiddleware, PatchToolCallsMiddleware, MemoryMiddleware
    # 我们只需添加自定义中间件 + 调用限制
    # 沙箱重建后不仅替换底层 Docker 连接，还要重新填充项目、基础 Skills 和
    # 用户持久化 Skills。两个中间件持有同一个稳定 Proxy，缓存必须一起失效。
    skills_sync_middleware = SkillsSyncMiddleware(
        skills_dir=SKILLS_DIR,
        sandbox_backend=sandbox_backend if managed_sandbox else None,
    )
    user_skills_restore_middleware = UserSkillsRestoreMiddleware(
        store=store,
        user_id=user_context.user_id,
        sandbox_backend=sandbox_backend if managed_sandbox else None,
    )

    def _rehydrate_after_sandbox_rebuild(_replacement) -> None:
        bootstrap_sandbox(sandbox_backend)
        skills_sync_middleware.invalidate()
        user_skills_restore_middleware.invalidate()
        # 立即回填，避免本次失败后的下一条请求才重新拥有 Skills。
        skills_sync_middleware.sync_now()
        user_skills_restore_middleware.restore_now()

    middlewares = [
        # 放在最外层：先改写不合法的订单调用并注入 approval_id，再进入 HITL。
        WriteApprovalMiddleware(),
        # --- 自定义中间件（执行顺序 1→7）---
        SandboxHealthMiddleware(
            sandbox_manager=sandbox_manager_instance,
            user_id=user_context.user_id,
            sandbox_backend=sandbox_backend if managed_sandbox else None,
            on_rebuild=_rehydrate_after_sandbox_rebuild if managed_sandbox else None,
            check_interval=SANDBOX_HEALTH_CHECK_INTERVAL_SECONDS,
        ),                                                            # 1. 沙箱健康检查 + 重建
        HarnessPhaseMiddleware(router_model=router_llm),               # 2. 混合路由 + rubric 注入
        ContextInjectionMiddleware(user_context=user_context),        # 3. 用户上下文注入
        WarmMemoryMiddleware(store=store, user_id=user_context.user_id),
        ProgressiveSkillsMiddleware(skill_catalog),
        skills_sync_middleware,                                       # 4. 基础 Skills 同步
        user_skills_restore_middleware,                               # 5. 用户 Skills 恢复
        ToolsSummarizationMiddleware(),                               # 6. 摘要监控
        MemoryUpdateMiddleware(store=store, user_id=user_context.user_id),      # 7. 偏好提取（WARM）
        MemoryConsolidationMiddleware(store=store, user_id=user_context.user_id),   # 7.5 情节归档 + 遗忘（COLD）
        SandboxCircuitBreakerMiddleware(failure_threshold=3, recovery_timeout=60),  # 8. 熔断器
        # --- Harness 评审器（RubricMiddleware）---
        # 收到 rubric 后，grader 子Agent 结构化产出 satisfied/needs_revision/failed，
        # needs_revision 时自动打回模型重做，形成真实 Review 回路（非 prompt 软约束）
        SafeRubricMiddleware(model=grader_llm, max_iterations=_review_max_iterations),
        ReviewExecutionGate(_harness_config),  # after_agent 逆序：先升级，再审查
        # --- 框架内置中间件（调用限制）---
        ModelCallLimitMiddleware(run_limit=MAX_MODEL_CALLS),          # 模型调用上限
        ToolCallLimitMiddleware(run_limit=MAX_TOOL_CALLS),            # 工具调用上限
    ]

    # ===== 6. 构建系统提示词 =====
    system_prompt = MAIN_SYSTEM_PROMPT.format(
        user_id=user_context.user_id,
        username=user_context.username,
        preferences="以本次动态加载的记忆为准",
        warm_memory=WARM_MEMORY_SLOT,
    )
    if DEFAULT_MEMORY_CONFIG.memory_tools_enabled:
        system_prompt += MEMORY_USAGE_PROMPT
    if DEFAULT_RAG_CONFIG.enabled:
        system_prompt += RAG_USAGE_PROMPT
    # 注入子Agent委派上下文协议
    if delegation_prompt:
        system_prompt += delegation_prompt

    # ===== 6.5 仅注入动态目录占位符，正文/资源由只读工具按需返回 =====
    system_prompt += "\n" + SLOT

    # ===== 7. 创建 Agent =====
    # 自定义渐进披露支持中文路径；不再把全部 SKILL.md 放入系统提示。
    # skills=None 防止框架与本项目双重加载；文件仍由原同步/恢复中间件准备。
    agent = create_deep_agent(
        model=llm,
        tools=all_tools,
        system_prompt=system_prompt,
        middleware=middlewares,
        subagents=subagents if subagents else None,
        skills=None,
        memory=[str(MEMORY_DIR / "AGENTS.md")],
        backend=composite_backend,
        interrupt_on=INTERRUPT_ON_TOOLS,
        checkpointer=checkpointer,
        store=store,
        name="procurement-main-agent",
    )

    agent_logger.info(
        f"Main agent created: {len(all_tools)} tools, "
        f"{len(subagents)} subagents, {len(middlewares)} middlewares"
    )
    return agent
```

---

## <a id="f-18"></a> [⬇](#f-19) 文件 18/23：`agent-service/src/api_view/agent_loader.py`

**获取方式** B｜**作用** 每用户独立 Agent 会话管理

```python
"""
AgentLoader 单例
持有 agent 实例、MongoDB 连接、create_config、save/get_display_messages
"""
import asyncio
import os
import time
import uuid
from dataclasses import dataclass
from typing import Any, Optional
from datetime import datetime

from ..agent.log_utils import web_logger
from ..agent.schema import ProcurementContext
from .web_config import get_db


@dataclass
class AgentSession:
    """一个用户独享的 Agent、稳定沙箱 Proxy 与串行运行锁。"""

    user_id: str
    username: str
    agent: Any
    run_lock: asyncio.Lock
    mcp_tool_count: int = 0
    degraded: bool = False
    expires_at: float | None = None


class AgentLoader:
    """Agent 加载器单例 - 管理 Agent 生命周期."""

    _instance: Optional['AgentLoader'] = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True
        # ``agent`` 保留为旧代码的兼容字段；新链路一律使用 ``get_session``。
        self.agent = None
        self._checkpointer = None
        self._store = None
        self._mongo_client = None
        self._sessions: dict[str, AgentSession] = {}
        self._resources_lock: asyncio.Lock | None = None
        self._sessions_lock: asyncio.Lock | None = None
        self._session_build_locks: dict[str, asyncio.Lock] = {}
        web_logger.info("AgentLoader initialized")

    async def _ensure_resources(self):
        """初始化所有用户共享的 MongoDB Store / Checkpointer。"""
        if self._store is not None:
            return

        if self._resources_lock is None:
            self._resources_lock = asyncio.Lock()

        async with self._resources_lock:
            if self._store is not None:
                return
            await asyncio.to_thread(self._initialize_resources_sync)

    def _initialize_resources_sync(self):
        """阻塞式资源初始化，调用方须放在线程池中。"""
        web_logger.info("Initializing shared Agent resources...")
        try:
            from langgraph.checkpoint.mongodb import MongoDBSaver
            from .mongodb_store import MongoDBStore
            from .web_config import MONGODB_URI, MONGODB_DB_NAME

            # 生产级存储：MongoDB 持久化
            from pymongo import MongoClient
            mongo_client = MongoClient(MONGODB_URI)
            self._checkpointer = MongoDBSaver(mongo_client)
            self._mongo_client = mongo_client
            self._store = MongoDBStore(
                uri=MONGODB_URI,
                db_name=MONGODB_DB_NAME,
                collection_name="langgraph_store",
            )
            web_logger.info("Shared Agent resources initialized")
        except Exception as e:
            web_logger.error(f"Failed to initialize shared Agent resources: {e}")
            raise

    async def initialize(self, user_id: str | None = None, username: str = "用户"):
        """兼容旧调用：初始化共享资源，可选地预创建一个用户会话。"""
        await self._ensure_resources()
        if user_id is not None:
            await self.get_session(user_id, username)

    def _now(self) -> float:
        """单独包一层，测试可以替换时钟而不影响 asyncio。"""
        return time.monotonic()

    def _degraded_ttl_seconds(self) -> float:
        raw = os.getenv("MCP_DEGRADED_SESSION_TTL_SECONDS", "60")
        try:
            return max(0.0, float(raw))
        except ValueError:
            return 60.0

    def _session_reusable(self, session: AgentSession) -> bool:
        """MCP 工具数为 0 的会话只在 TTL 内复用，到期后下一次请求重建。"""
        if not session.degraded or session.expires_at is None:
            return True
        return self._now() < session.expires_at

    async def get_session(self, user_id: str, username: str = "用户") -> AgentSession:
        """获取用户独享的 Agent 会话，避免不同用户共享 Sandbox/中间件状态。"""
        await self._ensure_resources()

        if self._sessions_lock is None:
            self._sessions_lock = asyncio.Lock()
        async with self._sessions_lock:
            existing = self._sessions.get(user_id)
            if existing is not None and self._session_reusable(existing):
                return existing
            build_lock = self._session_build_locks.setdefault(user_id, asyncio.Lock())

        async with build_lock:
            refresh_mcp = False
            async with self._sessions_lock:
                existing = self._sessions.get(user_id)
                if existing is not None and self._session_reusable(existing):
                    return existing
                refresh_mcp = existing is not None and existing.degraded

            agent, mcp_count = await asyncio.to_thread(
                self._build_agent_for_user, user_id, username, refresh_mcp
            )
            degraded = mcp_count <= 0
            ttl = self._degraded_ttl_seconds()
            session = AgentSession(
                user_id=user_id,
                username=username,
                agent=agent,
                run_lock=asyncio.Lock(),
                mcp_tool_count=mcp_count,
                degraded=degraded,
                expires_at=(self._now() + ttl) if degraded else None,
            )
            async with self._sessions_lock:
                self._sessions[user_id] = session
                self._session_build_locks.pop(user_id, None)
                # 兼容仍读取该字段的调试脚本。
                if user_id == "default_user":
                    self.agent = agent
            if degraded:
                web_logger.warning(
                    "Agent session for %s is degraded (MCP tools=0); "
                    "it will be rebuilt after %.0fs without restarting the backend",
                    user_id,
                    ttl,
                )
            else:
                web_logger.info(
                    "Agent session ready for user: %s (%s MCP tools)",
                    user_id,
                    mcp_count,
                )
            return session

    def _build_agent_for_user(self, user_id: str, username: str, refresh_mcp: bool = False):
        """在线程池中构建 Agent；其中包含 Docker/Mongo 同步 I/O。"""
        from ..agent.main_agent import create_main_agent
        from ..agent.tools.mcp_client import invalidate_cache, last_load_info

        if refresh_mcp:
            invalidate_cache()
        context = ProcurementContext(user_id=user_id, username=username)
        agent = create_main_agent(
            user_context=context,
            checkpointer=self._checkpointer,
            store=self._store,
        )
        return agent, int(last_load_info().get("count", 0))

    @property
    def store(self):
        """供请求级工具上下文读取的共享 Store。"""
        return self._store

    def create_config(self, thread_id: str, user_id: str = "default_user") -> dict:
        """创建 LangGraph 运行配置"""
        return {
            "configurable": {
                "thread_id": thread_id,
                "user_id": user_id,
            }
        }

    def generate_thread_id(self) -> str:
        """生成新的会话线程ID"""
        return str(uuid.uuid4())

    async def save_display_messages(self, thread_id: str, messages: list):
        """保存前端展示消息到 MongoDB"""
        db = get_db()
        await db.display_messages.update_one(
            {"thread_id": thread_id},
            {"$set": {"messages": messages, "updated_at": datetime.now().isoformat()}},
            upsert=True,
        )

    async def get_display_messages(self, thread_id: str) -> list:
        """获取前端展示消息"""
        db = get_db()
        doc = await db.display_messages.find_one({"thread_id": thread_id})
        return doc.get("messages", []) if doc else []

    async def save_conversation(self, thread_id: str, user_id: str, title: str = "新对话"):
        """保存/更新会话记录"""
        db = get_db()
        await db.conversations.update_one(
            {"thread_id": thread_id},
            {"$set": {"user_id": user_id, "title": title, "updated_at": datetime.now().isoformat()},
             "$setOnInsert": {"created_at": datetime.now().isoformat()}},
            upsert=True,
        )

    async def get_conversations(self, user_id: str) -> list:
        """获取用户的会话列表"""
        db = get_db()
        cursor = db.conversations.find({"user_id": user_id}).sort("updated_at", -1)
        conversations = []
        async for doc in cursor:
            doc["_id"] = str(doc["_id"])
            conversations.append(doc)
        return conversations

    async def get_conversation_user_id(self, thread_id: str) -> str | None:
        """查询会话归属，供 resume/state 选择正确的用户 Agent。"""
        db = get_db()
        doc = await db.conversations.find_one({"thread_id": thread_id}, {"user_id": 1})
        return doc.get("user_id") if doc else None

    async def delete_conversation(self, thread_id: str):
        """删除会话"""
        db = get_db()
        await db.conversations.delete_one({"thread_id": thread_id})
        await db.display_messages.delete_one({"thread_id": thread_id})
        await db.harness_traces.delete_one({"thread_id": thread_id})

    async def get_harness_trace(self, thread_id: str) -> list:
        """读取会话的 Harness 阶段流转 trace（前端右侧面板展示用）"""
        db = get_db()
        doc = await db.harness_traces.find_one({"thread_id": thread_id}, {"trace": 1})
        if not doc:
            return []
        return doc.get("trace") or []

    async def save_harness_trace(self, thread_id: str, trace: list):
        """保存 Harness 阶段流转 trace 到 MongoDB（可观测/审计）

        记录 Planning → Executing → Review → Result 各阶段的流转时间线，
        以及评审器的结构化判定结果，支持事后审计"哪一步卡住了"。
        """
        db = get_db()
        await db.harness_traces.update_one(
            {"thread_id": thread_id},
            {"$set": {"trace": trace, "updated_at": datetime.now().isoformat()}},
            upsert=True,
        )


# 全局单例
agent_loader = AgentLoader()
```

---

## <a id="f-19"></a> [⬇](#f-20) 文件 19/23：`agent-service/src/api_view/api/chat.py`

**获取方式** B｜**作用** SSE 流式聊天 + 审批恢复（对外事件协议）

```python
"""
核心 SSE 流式对话 + 中断检测 + 中断恢复 + 展示消息持久化

关键设计：
- 双模式流: stream_mode=["messages", "values"], subgraphs=True
- 输出格式: (namespace, mode, data) 三元组
- 中断检测在 messages 处理之前（values 流优先）
- display_messages 实时累积（用户消息 + 助手回复 + 工具调用）
- SSE 事件协议: token / tool_start / tool_args / tool_result / tool_end / interrupt / done
"""
import json
import uuid
from typing import AsyncGenerator
from datetime import datetime

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from langgraph.types import Command

from ..agent_loader import agent_loader
from ...agent.schema import ChatRequest, ResumeRequest
from ...agent.log_utils import web_logger

router = APIRouter(prefix="/api/chat", tags=["chat"])


def sse_event(event: str, data: dict) -> str:
    """格式化 SSE 事件（严格遵循 event:/data: 协议）"""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


# Harness 阶段 → 前端展示文案
PHASE_LABELS = {
    "planning": " 规划中",
    "executing": " 执行中",
    "reviewing": " 审查中",
    "result": " 已完成",
    "thinking": " 思考中",
}


from ...agent.observability import traced_stream, traced_config, event
from ...agent.approval_flow import prepare_resume
from ...agent.approval_view import build_sse_interrupt


@traced_stream
async def stream_chat_response(
    message: str,
    thread_id: str,
    user_id: str = "default_user",
    username: str = "用户",
    resume_data: dict = None,
) -> AsyncGenerator[str, None]:
    """
    核心流式响应生成器

    双流模式（subgraphs=True 时输出为 3-tuple）：
    - (namespace, "values", data): 检测中断（interrupts 字段）
    - (namespace, "messages", data): 逐 token 输出 + 工具调用事件

    消息累积：
    - 实时将 assistant 回复追加到 display_messages
    - 流结束后持久化到 MongoDB
    """
    # 每个用户有独立 Agent（含 Proxy、中间件缓存和 SandboxManager 映射）。
    session = await agent_loader.get_session(user_id, username)
    config = traced_config(agent_loader.create_config(thread_id, user_id))
    if resume_data is not None:
        decisions = resume_data.get('decisions', []) if isinstance(resume_data, dict) else []
        event('hitl.resume', approved=any(d.get('type')=='approve' for d in decisions if isinstance(d,dict)),
              rejected=any(d.get('type')=='reject' for d in decisions if isinstance(d,dict)))

    # 加载已有消息（恢复场景）或初始化
    if resume_data:
        display_messages = await agent_loader.get_display_messages(thread_id)
        current_input = Command(resume=resume_data)
    else:
        display_messages = await agent_loader.get_display_messages(thread_id)
        display_messages.append({
            "id": str(uuid.uuid4()),
            "role": "user",
            "content": message,
            "timestamp": datetime.now().isoformat(),
        })
        current_input = {"messages": [{"role": "user", "content": message}]}

    # 当前助手消息累积缓冲
    assistant_content = ""
    tool_calls_buffer = []
    thinking_emitted = False
    phase = "thinking"  # 当前阶段: thinking → planning → executing → reviewing → result
    last_phase = "thinking"  # 上次已发射的阶段（去重）
    last_todos_sig = None  # 上次已发射的 todo 列表签名（去重）
    last_review_sig = None
    harness_trace: list = []  # Harness 阶段流转 trace（P3 可观测）

    # 同一用户的整个流串行运行，避免两个会话同时覆盖 /tmp、/workspace 中的文件。
    # ContextVar 让图表、文档、Skill 工具在并发用户之间取到正确的稳定 Proxy。
    from ...agent.backends.sandbox_holder import bind_sandbox, reset_sandbox
    from ...agent.backends.sandbox_manager import sandbox_manager
    from ...agent.runtime_context import bind_runtime, reset_runtime

    import time
    lock_started = time.perf_counter()
    await session.run_lock.acquire()
    event('request.lock_wait', duration_ms=(time.perf_counter()-lock_started)*1000)
    lease_acquired = sandbox_manager.acquire_lease(user_id)
    sandbox_token = bind_sandbox(user_id)
    runtime_tokens = bind_runtime(user_id, agent_loader.store)

    try:
        # 发射“深度思考”事件（前端展示思考动画）
        yield sse_event("thinking", {"status": "start"})

        # 写审批必须对上当前中断的 approval_id。已执行过的审批直接回放，不再写 Biz。
        if resume_data is not None:
            prepared = await prepare_resume(session.agent, config, resume_data, thread_id)
            if prepared["kind"] == "error":
                yield sse_event("thinking", {"status": "end"})
                yield sse_event("error", {"message": prepared["message"]})
                yield sse_event("done", {"thread_id": thread_id, "interrupted": True})
                return
            if prepared["kind"] == "replay":
                yield sse_event("thinking", {"status": "end"})
                yield sse_event("token", {"content": prepared["message"], "source": "main"})
                yield sse_event("done", {
                    "thread_id": thread_id,
                    "interrupted": False,
                    "idempotent_replay": True,
                })
                return
            current_input = prepared["input"]

        async for namespace, chunk_type, chunk in session.agent.astream(
            input=current_input,
            config=config,
            stream_mode=["messages", "values", "custom"],
            subgraphs=True,
        ):
            # ===== 中断检测 + 结构化 Harness 状态读取（必须在 messages 处理之前）=====
            if chunk_type == "values":
                if isinstance(chunk, dict):
                    if not namespace and chunk.get("review_decision"):
                        decision = chunk["review_decision"]
                        event('review.decision', review=decision.get('decision')=='review')
                        signature = json.dumps(decision, ensure_ascii=False, sort_keys=True)
                        if signature != last_review_sig:
                            last_review_sig = signature
                            harness_trace.append({"type": "review_decision", **decision,
                                                  "timestamp": datetime.now().isoformat()})
                    # --- 结构化阶段流转（来自 HarnessPhaseMiddleware 写入的 state.phase）---
                    new_phase = chunk.get("phase")
                    if new_phase and new_phase != last_phase:
                        last_phase = new_phase
                        phase = new_phase
                        label = PHASE_LABELS.get(new_phase, new_phase)
                        harness_trace.append({
                            "type": "phase",
                            "phase": new_phase,
                            "label": label,
                            "timestamp": datetime.now().isoformat(),
                        })
                        yield sse_event("phase", {
                            "phase": new_phase,
                            "label": label,
                        })

                    # --- 结构化 todo 列表（来自 TodoListMiddleware 的 write_todos 状态）---
                    todos = chunk.get("todos")
                    if todos is not None:
                        todos_sig = json.dumps(todos, ensure_ascii=False, sort_keys=True)
                        if todos_sig != last_todos_sig:
                            last_todos_sig = todos_sig
                            plan_items = [
                                {
                                    "id": f"todo-{i}",
                                    "content": t.get("content", ""),
                                    "status": t.get("status", "pending"),
                                }
                                for i, t in enumerate(todos)
                            ]
                            if plan_items:
                                yield sse_event("todo_update", {
                                    "phase": "planning",
                                    "todos": plan_items,
                                })

                    # --- 中断检测 ---
                    # LangGraph emits __interrupt__; retain the legacy state key.
                    interrupts = chunk.get("__interrupt__") or chunk.get("interrupts")
                    if interrupts:
                        for interrupt_item in interrupts:
                            interrupt_value = (
                                interrupt_item.value
                                if hasattr(interrupt_item, "value")
                                else interrupt_item
                            )
                            if isinstance(interrupt_value, dict):
                                # 判断中断类型
                                if interrupt_value.get("type") == "order_info_request":
                                    yield sse_event("interrupt", {
                                        "interrupt_type": "order_info_supplement",
                                        "missing_fields": interrupt_value.get("missing_fields", []),
                                        "message": interrupt_value.get("message", ""),
                                        "extracted_data": interrupt_value.get("current_data", {}),
                                    })
                                else:
                                    yield sse_event("interrupt", build_sse_interrupt(interrupt_value))

                        # 保存当前累积的消息
                        if assistant_content:
                            display_messages.append({
                                "id": str(uuid.uuid4()),
                                "role": "assistant",
                                "content": assistant_content,
                                "toolCalls": tool_calls_buffer,
                                "timestamp": datetime.now().isoformat(),
                            })
                        await agent_loader.save_display_messages(thread_id, display_messages)
                        await agent_loader.save_harness_trace(thread_id, harness_trace)
                        yield sse_event("done", {"thread_id": thread_id, "interrupted": True})
                        return
                continue

            # ===== Custom 流处理（评审器等中间件的结构化事件）=====
            if chunk_type == "custom":
                if isinstance(chunk, dict):
                    ev_type = chunk.get("type", "")
                    if ev_type == "rubric_evaluation_start":
                        event('grader.start')
                        # 评审器开始 grading → 进入审查阶段
                        if phase != "reviewing":
                            phase = "reviewing"
                            last_phase = "reviewing"
                            yield sse_event("phase", {"phase": "reviewing", "label": " 审查中"})
                    elif ev_type == "rubric_evaluation_end":
                        event('grader.end', satisfied=chunk.get('result')=='satisfied', iteration=chunk.get('iteration',0))
                        # 评审器产出结构化判定 → 发射 review_result 事件
                        review_data = {
                            "verdict": chunk.get("result", ""),
                            "explanation": chunk.get("explanation", ""),
                            "criteria": chunk.get("criteria", []),
                            "iteration": chunk.get("iteration", 0),
                        }
                        harness_trace.append({
                            "type": "review",
                            **review_data,
                            "timestamp": datetime.now().isoformat(),
                        })
                        yield sse_event("review_result", review_data)
                continue

            # ===== Messages 流处理 =====
            if chunk_type == "messages":
                # Routing output is internal control data, never assistant text
                # or a user-visible tool invocation.
                metadata = chunk[1] if isinstance(chunk, (tuple, list)) and len(chunk) > 1 else {}
                if isinstance(metadata, dict) and "review_router" in (metadata.get("tags") or []):
                    continue
                # chunk 格式: (message_chunk, metadata_dict)
                if isinstance(chunk, (list, tuple)) and len(chunk) >= 1:
                    token = chunk[0]
                else:
                    token = chunk

                if token is None:
                    continue

                # 评审器（RubricMiddleware）在 graph 节点内部直接调用 grader 模型，
                # 其 token 会经回调泄漏进 messages 流；评审器注入的打回 HumanMessage
                # 同样是内部数据。两者都不是面向用户的回复，必须全部过滤，
                # 否则用户会在聊天里看到原始评分 JSON。
                if isinstance(metadata, dict):
                    meta_keys = set(metadata.keys())
                    nested = metadata.get("metadata")
                    if isinstance(nested, dict):
                        meta_keys |= set(nested.keys())
                    if any(str(k).startswith("rubric_grader") for k in meta_keys):
                        continue
                if getattr(token, "name", "") == "rubric_grader":
                    continue
                if "rubric_grader" in (getattr(token, "additional_kwargs", {}) or {}):
                    continue

                token_type = getattr(token, "type", "")
                content = getattr(token, "content", "")
                tool_call_chunks = getattr(token, "tool_call_chunks", None)

                # AIMessage with tool_call_chunks → tool_start / tool_args
                if tool_call_chunks:
                    # 首次收到工具调用时结束 thinking 状态
                    if not thinking_emitted:
                        yield sse_event("thinking", {"status": "end"})
                        thinking_emitted = True
                    for tc in tool_call_chunks:
                        if isinstance(tc, dict):
                            if tc.get("name"):
                                tool_calls_buffer.append({
                                    "id": tc.get("id", str(uuid.uuid4())),
                                    "name": tc["name"],
                                    "args": "",
                                    "status": "running",
                                })
                                yield sse_event("tool_start", {
                                    "name": tc["name"],
                                    "id": tc.get("id", ""),
                                })
                            if tc.get("args"):
                                # 追加到最近的 tool_call
                                if tool_calls_buffer:
                                    tool_calls_buffer[-1]["args"] += tc["args"]
                                yield sse_event("tool_args", {"args": tc["args"]})
                    continue

                # ToolMessage → tool_result / tool_end
                if token_type == "tool":
                    tool_name = getattr(token, "name", "unknown")
                    tool_content = content if isinstance(content, str) else str(content)
                    # 更新 buffer 中对应工具的状态
                    for tc in tool_calls_buffer:
                        if tc["name"] == tool_name and tc["status"] == "running":
                            tc["result"] = tool_content[:1000]
                            tc["status"] = "done"
                            break

                    # 检测 TODO 工具调用，发射任务列表更新事件
                    if "todo" in tool_name.lower() or "task" in tool_name.lower():
                        try:
                            # 尝试从工具参数中提取 todo 列表
                            todo_args = None
                            for tc in tool_calls_buffer:
                                if tc["name"] == tool_name and tc.get("args"):
                                    todo_args = tc["args"]
                                    break
                            if todo_args:
                                yield sse_event("todo_update", {
                                    "tool": tool_name,
                                    "args": todo_args[:2000],
                                    "result": tool_content[:500],
                                })
                        except Exception:
                            pass

                    yield sse_event("tool_result", {
                        "name": tool_name,
                        "content": tool_content[:2000],
                    })
                    yield sse_event("tool_end", {
                        "id": getattr(token, "tool_call_id", ""),
                    })
                    continue

                # AIMessage 纯文本 → token 事件
                if content and isinstance(content, str) and content.strip():
                    # 首次收到 token 时结束 thinking
                    if not thinking_emitted:
                        yield sse_event("thinking", {"status": "end"})
                        thinking_emitted = True
                    assistant_content += content

                    # 判断来源（通过 namespace 元组）
                    source = "main"
                    if namespace:
                        ns_str = str(namespace)
                        if "analyst" in ns_str:
                            source = "analyst"
                        elif "order" in ns_str:
                            source = "order"
                    yield sse_event("token", {"content": content, "source": source})

        # ===== 流正常结束 =====
        if assistant_content:
            display_messages.append({
                "id": str(uuid.uuid4()),
                "role": "assistant",
                "content": assistant_content,
                "toolCalls": tool_calls_buffer if tool_calls_buffer else None,
                "timestamp": datetime.now().isoformat(),
            })

        await agent_loader.save_display_messages(thread_id, display_messages)
        await agent_loader.save_harness_trace(thread_id, harness_trace)

        # 自动生成会话标题（首条消息前20字）
        if message:
            title = message[:20] + "..." if len(message) > 20 else message
            await agent_loader.save_conversation(thread_id, user_id, title)

        yield sse_event("done", {"thread_id": thread_id, "interrupted": False})

    except Exception as e:
        web_logger.error(f"Stream error for thread {thread_id}: {e}", exc_info=True)
        yield sse_event("error", {"message": f"服务内部错误: {str(e)[:200]}"})
        yield sse_event("done", {"thread_id": thread_id, "interrupted": False})
    finally:
        reset_runtime(runtime_tokens)
        reset_sandbox(sandbox_token)
        if lease_acquired:
            sandbox_manager.release_lease(user_id)
        session.run_lock.release()


@router.post("/stream")
async def chat_stream(request: ChatRequest):
    """SSE 流式对话端点"""
    await agent_loader.initialize()

    thread_id = request.thread_id or agent_loader.generate_thread_id()
    existing_owner = await agent_loader.get_conversation_user_id(thread_id)
    if existing_owner and existing_owner != request.user_id:
        raise HTTPException(status_code=403, detail="该会话不属于当前用户")

    # 在流开始时就记录归属，确保在中断后 resume 能找到同一个用户沙箱。
    title = request.message[:20] + "..." if len(request.message) > 20 else request.message
    await agent_loader.save_conversation(thread_id, request.user_id, title)

    return StreamingResponse(
        stream_chat_response(
            message=request.message,
            thread_id=thread_id,
            user_id=request.user_id,
            username=request.username,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Thread-Id": thread_id,
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/{thread_id}/resume")
async def chat_resume(thread_id: str, request: ResumeRequest):
    """中断恢复端点"""
    await agent_loader.initialize()
    user_id = await agent_loader.get_conversation_user_id(thread_id) or "default_user"

    try:
        resume_payload = request.payload()
    except ValueError:
        raise HTTPException(status_code=400, detail="缺少 resume")

    return StreamingResponse(
        stream_chat_response(
            message="",
            thread_id=thread_id,
            user_id=user_id,
            resume_data=resume_payload,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Thread-Id": thread_id,
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/{thread_id}/state")
async def chat_state(thread_id: str):
    """获取 Agent 状态（是否处于中断中）"""
    await agent_loader.initialize()
    user_id = await agent_loader.get_conversation_user_id(thread_id) or "default_user"
    session = await agent_loader.get_session(user_id)
    config = agent_loader.create_config(thread_id, user_id)
    try:
        state = await session.agent.aget_state(config)
        is_interrupted = bool(state.next) if state else False
        return {"thread_id": thread_id, "interrupted": is_interrupted}
    except Exception:
        return {"thread_id": thread_id, "interrupted": False}


@router.get("/{thread_id}/trace")
async def chat_trace(thread_id: str):
    """获取会话的 Harness 阶段流转与审查 trace（前端右侧面板数据源）"""
    await agent_loader.initialize()
    trace = await agent_loader.get_harness_trace(thread_id)
    return {"thread_id": thread_id, "trace": trace}


@router.get("/{thread_id}/history")
async def chat_history(thread_id: str):
    """获取对话消息历史"""
    messages = await agent_loader.get_display_messages(thread_id)
    return {"thread_id": thread_id, "messages": messages}
```

---

## <a id="f-20"></a> [⬇](#f-21) 文件 20/23：`agent-service/src/api_view/api/history.py`

**获取方式** A｜**作用** 历史会话接口

```python
"""
历史会话管理
会话列表 / 消息查询 / 会话删除
"""
from fastapi import APIRouter, Query

from ..agent_loader import agent_loader

router = APIRouter(prefix="/api/history", tags=["history"])


@router.get("")
async def list_conversations(user_id: str = Query(default="default_user")):
    """获取会话列表"""
    conversations = await agent_loader.get_conversations(user_id)
    return {"conversations": conversations}


@router.get("/{thread_id}/messages")
async def get_messages(thread_id: str):
    """获取指定会话的消息列表"""
    messages = await agent_loader.get_display_messages(thread_id)
    return {"thread_id": thread_id, "messages": messages}


@router.delete("/{thread_id}")
async def delete_conversation(thread_id: str):
    """删除会话"""
    await agent_loader.delete_conversation(thread_id)
    return {"success": True, "message": f"会话 {thread_id} 已删除"}
```

---

## <a id="f-21"></a> [⬇](#f-22) 文件 21/23：`agent-service/src/api_view/api/knowledge.py`

**获取方式** A｜**作用** 知识库接口

```python
"""
企业知识库（RAG）管理与检索 API
支持：文档上传入库（MD/TXT/PDF/DOCX）、文档列表、切片预览、在线检索调试、文档删除、状态统计
"""
from __future__ import annotations

import asyncio
from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

from ...agent.rag.loaders import SUPPORTED_EXTENSIONS
from ...agent.rag.models import SUPPORTED_CATEGORIES
from ...agent.rag.service import get_rag_service

router = APIRouter(prefix="/api/knowledge", tags=["knowledge"])


class KnowledgeSearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=20)
    category: Optional[str] = Field(default=None)
    doc_id: Optional[str] = Field(default=None)
    user_id: str = Field(default="default_user")


@router.get("/stats")
async def get_knowledge_stats(user_id: str = Query(default="default_user")):
    """获取知识库整体状态与索引统计"""
    service = get_rag_service()
    stats = await asyncio.to_thread(service.stats, user_id=user_id)
    return {
        **stats,
        "supported_extensions": sorted(SUPPORTED_EXTENSIONS),
        "supported_categories": list(SUPPORTED_CATEGORIES),
    }


@router.get("/docs")
async def list_knowledge_docs(
    user_id: str = Query(default="default_user"),
    category: Optional[str] = Query(default=None),
):
    """获取当前用户可见的知识库文档列表"""
    service = get_rag_service()
    docs = await asyncio.to_thread(
        service.list_docs,
        category=(category or "").strip().lower() or None,
        user_id=user_id,
        include_shared=True,
    )
    return {
        "documents": [d.to_dict() for d in docs],
        "total": len(docs),
    }


@router.post("/upload")
async def upload_knowledge_doc(
    file: UploadFile = File(...),
    category: str = Form(default="general"),
    scope: str = Form(default="shared"),
    user_id: str = Form(default="default_user"),
    description: str = Form(default=""),
    overwrite: bool = Form(default=False),
):
    """上传并解析入库企业知识文档（支持 .md / .txt / .pdf / .docx）"""
    filename = file.filename or ""
    data = await file.read()
    service = get_rag_service()

    try:
        result = await asyncio.to_thread(
            service.ingest_bytes,
            data,
            filename,
            category=category,
            user_id=user_id,
            scope=scope,
            description=description,
            overwrite=overwrite,
            persist_file=True,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"文档入库失败: {exc}") from exc

    return result.to_dict()


@router.get("/docs/{doc_id}/chunks")
async def get_knowledge_doc_chunks(
    doc_id: str,
    user_id: str = Query(default="default_user"),
):
    """查看指定文档的切片详情（不含原始向量）"""
    service = get_rag_service()
    doc = await asyncio.to_thread(service.get_doc, doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"文档不存在: {doc_id}")
    if doc.scope != "shared" and doc.scope != f"user:{user_id}":
        raise HTTPException(status_code=403, detail="无权访问该私有文档")

    chunks = await asyncio.to_thread(service.get_doc_chunks, doc_id)
    return {
        "document": doc.to_dict(),
        "chunks": [c.to_dict(include_embedding=False) for c in chunks],
        "total": len(chunks),
    }


@router.delete("/docs/{doc_id}")
async def delete_knowledge_doc(
    doc_id: str,
    user_id: str = Query(default="default_user"),
):
    """删除文档及其全部切片与本地源文件"""
    service = get_rag_service()
    doc = await asyncio.to_thread(service.get_doc, doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"文档不存在: {doc_id}")
    if doc.scope != "shared" and doc.scope != f"user:{user_id}":
        raise HTTPException(status_code=403, detail="无权删除该私有文档")

    deleted = await asyncio.to_thread(service.delete_doc, doc_id)
    return {"success": deleted, "doc_id": doc_id, "message": f"文档 {doc.filename} 已删除"}


@router.post("/search")
async def search_knowledge(req: KnowledgeSearchRequest):
    """混合检索调试接口（向量 + BM25 RRF）"""
    service = get_rag_service()
    hits, meta = await asyncio.to_thread(
        service.search,
        req.query,
        top_k=req.top_k,
        category=(req.category or "").strip().lower() or None,
        doc_id=(req.doc_id or "").strip() or None,
        user_id=req.user_id,
        include_shared=True,
    )
    return {
        "query": req.query,
        "hits": [h.to_public_dict() for h in hits],
        "meta": meta,
    }
```

---

## <a id="f-22"></a> [⬇](#f-23) 文件 22/23：`agent-service/src/api_view/health.py`

**获取方式** A｜**作用** 健康检查接口

```python
"""聚合 MCP、Mongo、沙箱状态。探测失败要返回结构化状态，不要把异常抛成 500。"""
from __future__ import annotations

import asyncio
import os

import httpx

from ..agent.backends.sandbox_status import snapshot as sandbox_snapshot
from ..agent.config import MCP_SERVER_URL
from ..agent.tools.mcp_client import public_load_info


def _overall(components: dict) -> str:
    statuses = [item.get("status") for item in components.values()]
    if statuses and all(status == "ok" for status in statuses):
        return "ok"
    if any(status == "error" for status in statuses):
        return "error"
    return "degraded"


async def probe_mcp() -> dict:
    """只要 MCP 进程能给出 HTTP 响应就视为可达。SSE 挂起时改用短超时。"""
    url = os.getenv("MCP_SERVER_URL", MCP_SERVER_URL).rstrip("/") + "/health"
    info = public_load_info()
    tool_count = info["count"] if info.get("loaded") else None
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(2.0)) as client:
            response = await client.get(url)
        return {
            "status": "ok",
            "detail": f"reachable HTTP {response.status_code}",
            "last_tool_count": tool_count,
        }
    except Exception as exc:
        return {
            "status": "error",
            "detail": f"{exc.__class__.__name__}: {exc}"[:300],
            "last_tool_count": tool_count,
        }


async def probe_mongo() -> dict:
    def ping() -> None:
        from pymongo import MongoClient

        from .web_config import MONGODB_DB_NAME, MONGODB_URI

        client = MongoClient(MONGODB_URI, serverSelectionTimeoutMS=2000)
        try:
            client.admin.command("ping")
            client[MONGODB_DB_NAME].command("ping")
        finally:
            client.close()

    try:
        await asyncio.to_thread(ping)
        return {"status": "ok", "detail": "ping ok"}
    except Exception as exc:
        return {"status": "error", "detail": f"{exc.__class__.__name__}: {exc}"[:300]}


def probe_sandbox() -> dict:
    return sandbox_snapshot()


async def collect_health() -> dict:
    mcp, mongo = await asyncio.gather(probe_mcp(), probe_mongo())
    sandbox = probe_sandbox()
    components = {"mcp": mcp, "mongo": mongo, "sandbox": sandbox}
    return {"status": _overall(components), "components": components}
```

---

## <a id="f-23"></a> [⬇](#verify) 文件 23/23：`agent-service/src/api_view/web_main.py`

**获取方式** B｜**作用** FastAPI 入口：生命周期、CORS、路由注册

```python
"""
FastAPI 应用入口
CORS 全开、路由注册、startup/shutdown 事件
"""
import sys
import os
import asyncio
from pathlib import Path
from contextlib import asynccontextmanager, suppress

# 确保项目根目录在 path 中
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from .api.chat import router as chat_router
from .api.history import router as history_router
from .api.knowledge import router as knowledge_router
from .web_config import close_mongo_client
from ..agent.log_utils import web_logger
from ..agent.backends.sandbox_manager import sandbox_manager
from ..agent.config import SANDBOX_MAINTENANCE_INTERVAL_SECONDS, sandbox_backend_mode


async def _sandbox_maintenance(stop_event: asyncio.Event) -> None:
    """后台补齐预热池、回收空闲容器。

    主请求中的 HealthMiddleware 才负责“重建 + Proxy 热替换 + 文件回填”；此处
    绝不直接调用 ``health_check_all``，否则 Agent 仍会持有旧后端引用。
    """
    while not stop_event.is_set():
        try:
            await asyncio.to_thread(sandbox_manager.cleanup_idle_sandboxes)
            await asyncio.to_thread(sandbox_manager.ensure_warm_pool)
        except Exception as exc:
            web_logger.warning(f"Sandbox maintenance iteration failed: {exc}")

        try:
            await asyncio.wait_for(
                stop_event.wait(), timeout=SANDBOX_MAINTENANCE_INTERVAL_SECONDS
            )
        except TimeoutError:
            pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理"""
    web_logger.info("Starting Procure Agent Web Server...")
    stop_event = asyncio.Event()
    maintenance_task = None
    try:
        # state 模式不接触 Docker，CI 和 compose 默认走这条路径，不挂 docker.sock。
        if sandbox_backend_mode() == "docker":
            # 预热失败不阻止 Web 服务启动；是否回退宿主机由 SANDBOX_ALLOW_LOCAL_FALLBACK 决定。
            try:
                await asyncio.to_thread(sandbox_manager.ensure_warm_pool)
            except Exception as exc:
                web_logger.warning(f"Sandbox warm pool skipped: {exc}")
            maintenance_task = asyncio.create_task(
                _sandbox_maintenance(stop_event), name="sandbox-maintenance"
            )
        else:
            web_logger.info("SANDBOX_BACKEND=state; Docker warm pool is not started")
        yield
    finally:
        web_logger.info("Shutting down Procure Agent Web Server...")
        stop_event.set()
        if maintenance_task is not None:
            maintenance_task.cancel()
            with suppress(asyncio.CancelledError):
                await maintenance_task
        # 不销毁已认领容器：Manager 会把 user → container 映射持久化，重启后可恢复。
        await close_mongo_client()
        from ..agent.observability import shutdown
        await shutdown()


app = FastAPI(
    title="DeepAgent 智能采购助手",
    description="基于 Harness Engineering 架构的摩托车零部件采购智能助手 API",
    version="1.0.0",
    lifespan=lifespan,
)

# CORS 全开（开发环境）
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 注册路由
app.include_router(chat_router)
app.include_router(history_router)
app.include_router(knowledge_router)

# 文件下载目录（图表等生成文件）
DOWNLOAD_DIR = Path(__file__).resolve().parent.parent / "download"
DOWNLOAD_DIR.mkdir(exist_ok=True)


@app.get("/api/download/{filename}")
async def download_file(filename: str):
    """提供生成文件（图表PNG等）的HTTP下载"""
    file_path = DOWNLOAD_DIR / filename
    if not file_path.exists() or not file_path.is_file():
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail=f"文件不存在: {filename}")
    return FileResponse(
        path=str(file_path),
        filename=filename,
        media_type="application/octet-stream",
    )


@app.get("/")
async def root():
    return {"message": "DeepAgent 智能采购助手 API", "version": "1.0.0"}


@app.get("/health")
async def health():
    from .health import collect_health

    return await collect_health()


def _session_probe_enabled() -> bool:
    return os.getenv("BIZ_SESSION_PROBE", "").strip().lower() in {"1", "true", "yes", "on"}


@app.get("/health/session")
async def session_probe(user_id: str = "mcp-recovery"):
    """测试探针：构建或复用用户会话并返回 MCP 工具数。

    默认关闭。集成测试设置 BIZ_SESSION_PROBE=1 后，用它观察降级会话是否在
    TTL 后重建，而不调用大模型。
    """
    if not _session_probe_enabled():
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="session probe disabled")
    from .agent_loader import agent_loader

    session = await agent_loader.get_session(user_id, "probe")
    return {
        "user_id": session.user_id,
        "mcp_tool_count": session.mcp_tool_count,
        "degraded": session.degraded,
        "pid": os.getpid(),
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
```

---

<a id="verify"></a>
## 本章验证

```powershell
uv run python -m src.api_view.web_main  # 浏览器开 http://localhost:8000/docs —— 后端完整启动
```

---

[上一章：12-Harness工作流与审查路由](12-Harness工作流与审查路由.md) ｜ [下一章：14-前端开发说明](14-前端开发说明.md)
