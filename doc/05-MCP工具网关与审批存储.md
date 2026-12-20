# 05-MCP工具网关与审批存储（完整代码版）

**施工阶段**：阶段 2

FastMCP 网关 :9000，把 mock_biz 的 22 个业务接口包装成 23 个 MCP 工具（supplier 5 + parts 5 + orders 7 + inventory 6）。注意：approval_store（审批存储）被 idempotency（写幂等）依赖，所以放在本章——这是依赖关系决定的，不是章节归类错误。

> 本章每份代码都是完整整份文件（非片段），路径为 procure-agent-harness 里的实际路径，并通过 Python 编译验证。
> 若同一文件在多个章节出现，只在首次出现的章节贴完整代码，其余位置只给引用。
> 复制 .md 文件（AGENTS.md/SKILL.md 等）时必须从代码块源码里整段复制——从渲染后的视图复制会吞掉内层 ``` 围栏行。
> 编写顺序 = 下面文件顺序。**按 03 章到本章的顺序依次完成各文件**——中途报 ModuleNotFoundError 说明前面的文件还没创建。

## 本章文件清单

| 序号 | 路径 | 获取方式 | 说明 |
|---|---|---|---|---|
| 1 | `src/mcp_server/server_config.py` | A | 网关配置（BIZ_BASE_URL 等） |
| 2 | `src/mcp_server/persistence.py` | A | 审批审计落 MongoDB |
| 3 | `src/agent/approval_store.py` | B | 审批记录存储与写授权判定（被 05 的 idempotency 和 13 的 write_approval 依赖） |
| 4 | `src/mcp_server/http_base.py` | A | httpx 单例客户端：连接池/超时/GET 指数退避重试/结构化错误 |
| 5 | `src/mcp_server/order_validation.py` | A | 订单写参数校验（被 12 章的 resume_validation、approval_view 复用） |
| 6 | `src/mcp_server/idempotency.py` | A | 写幂等存储：approval_id → 结果缓存（依赖 approval_store，故排在其后） |
| 7 | `src/mcp_server/tools/parts_tools.py` | A | 零件工具组 |
| 8 | `src/mcp_server/tools/suppliers_tools.py` | A | 供应商工具组 |
| 9 | `src/mcp_server/tools/inventory_tools.py` | A | 库存工具组 |
| 10 | `src/mcp_server/tools/order_tools.py` | A | 订单工具组（写操作） |
| 11 | `src/mcp_server/server_main.py` | A | FastMCP 入口 + 写工具自检审计 |

---

## <a id="f-1"></a> [⬇](#f-2) 文件 1/11：`agent-service/src/mcp_server/server_config.py`

**获取方式** A｜**作用** 网关配置（BIZ_BASE_URL 等）

```python
"""
MCP Server 配置模块
业务系统后端地址 + MCP 监听配置
"""
import os
from dotenv import load_dotenv

# 加载项目根目录 .env # 加载项目根目录 .env（MCP Server 独立运行，需要自己加载）
load_dotenv(os.path.join(os.path.dirname(__file__), '..', '..', '.env'))

# 真实业务系统 后端地址
BIZ_BASE_URL = os.getenv("BIZ_BASE_URL", "http://localhost:8081")

# MCP Server 监听配置
MCP_HOST = os.getenv("MCP_HOST", "0.0.0.0")
MCP_PORT = int(os.getenv("MCP_PORT", "9000"))

# HTTP 客户端配置
HTTP_TIMEOUT = int(os.getenv("HTTP_TIMEOUT", "30"))
HTTP_MAX_CONNECTIONS = int(os.getenv("HTTP_MAX_CONNECTIONS", "20"))
```

---

## <a id="f-2"></a> [⬇](#f-3) 文件 2/11：`agent-service/src/mcp_server/persistence.py`

**获取方式** A｜**作用** 审批审计落 MongoDB

```python
"""审批记录和写幂等的存储选择。

默认必须连上 MongoDB。连不上就拒绝写 Biz。
只有显式设置 APPROVAL_STORE_ALLOW_MEMORY=1 时才退回进程内表，并且仅限本地开发。
"""
from __future__ import annotations

import os

MONGODB_URI = os.getenv("MONGODB_URI", "mongodb://localhost:27017")
MONGODB_DB_NAME = os.getenv("MONGODB_DB_NAME", "procure_agent")

REFUSAL_MESSAGE = (
    "MongoDB 不可用，已拒绝写入业务系统。请确认 MongoDB 已启动并可连接；"
    "仅本地开发可设置 APPROVAL_STORE_ALLOW_MEMORY=1 使用进程内表。"
)

STARTUP_WARNING = (
    "APPROVAL_STORE_ALLOW_MEMORY=1：审批记录与写幂等允许在 MongoDB 不可用时退回进程内表，仅限本地开发。"
    "多用户上线前必须完成 R2（身份认证），上线环境必须使用 MongoDB，不能打开此开关。"
)


class ApprovalPersistenceUnavailable(RuntimeError):
    """MongoDB 不可用，且未允许内存回退。调用方不得写 Biz。"""


def memory_fallback_allowed() -> bool:
    return os.getenv("APPROVAL_STORE_ALLOW_MEMORY", "").strip().lower() in {"1", "true", "yes"}


def warn_if_memory_fallback_enabled(logger) -> None:
    """进程启动时调用。打开内存回退就要留下告警。"""
    if memory_fallback_allowed():
        logger.warning(STARTUP_WARNING)


def open_mongo(uri: str | None = None, timeout_ms: int = 400):
    from pymongo import MongoClient

    client = MongoClient(uri or MONGODB_URI, serverSelectionTimeoutMS=timeout_ms)
    client.admin.command("ping")
    return client


def resolve_store(mongo_factory, memory_factory, *, logger, component: str):
    """优先 MongoDB。失败时按开关决定退回内存或拒绝写操作。"""
    try:
        client = open_mongo()
    except Exception as exc:
        if not memory_fallback_allowed():
            raise ApprovalPersistenceUnavailable(f"{REFUSAL_MESSAGE}（{type(exc).__name__}）") from exc
        logger.warning(
            "APPROVAL_STORE_ALLOW_MEMORY=1：%s 退回进程内表（MongoDB 不可用：%s）。仅限本地开发。",
            component,
            type(exc).__name__,
        )
        return memory_factory()
    return mongo_factory(client)
```

---

## <a id="f-3"></a> [⬇](#f-4) 文件 3/11：`agent-service/src/agent/approval_store.py`

**获取方式** B｜**作用** 审批记录存储与写授权判定（被 05 的 idempotency 和 13 的 write_approval 依赖）

```python
"""审批审计。

MongoDB `approvals` 集合记录每一次 approve / reject / edit。
请求人和审批人在 R1 都取请求里的 user_id，并标注「未认证」；可信身份留给 R2。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Protocol

from .log_utils import agent_logger
from ..mcp_server.persistence import MONGODB_DB_NAME, resolve_store


UNAUTHENTICATED = "未认证"
# 请求里的 user_id 尚未经过认证。多用户上线前必须完成 R2（身份认证）。
IDENTITY_NOTE = "请求中的 user_id，未认证；可信身份留给后续 R2。多用户上线前必须完成 R2（身份认证）。"

APPROVAL_FIELDS = (
    "approval_id",
    "thread_id",
    "tool_name",
    "args_snapshot",
    "args_hash",
    "risk_level",
    "requester_user_id",
    "requester_auth_status",
    "approver_user_id",
    "approver_auth_status",
    "decision",
    "edit_diff",
    "requested_at",
    "decided_at",
    "biz_result",
    "identity_note",
)


def canonical_snapshot(args: dict | None) -> dict:
    """去掉幂等键，并把订单 JSON 字符串解析成对象，便于哈希和比对。"""
    if not isinstance(args, dict):
        return {}
    snapshot: dict[str, Any] = {}
    for key, value in args.items():
        if key == "approval_id":
            continue
        if key in ("order_data", "orderData") and isinstance(value, str):
            try:
                snapshot[key] = json.loads(value)
                continue
            except json.JSONDecodeError:
                pass
        snapshot[key] = value
    return snapshot


def args_hash(snapshot: dict) -> str:
    payload = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def deep_diff(before: Any, after: Any, prefix: str = "") -> dict:
    changes: dict[str, dict] = {}
    if isinstance(before, dict) and isinstance(after, dict):
        for key in set(before) | set(after):
            changes.update(deep_diff(before.get(key), after.get(key), f"{prefix}{key}."))
        return changes
    if isinstance(before, list) and isinstance(after, list):
        for index in range(max(len(before), len(after))):
            left = before[index] if index < len(before) else None
            right = after[index] if index < len(after) else None
            changes.update(deep_diff(left, right, f"{prefix}{index}."))
        return changes
    if before != after:
        changes[prefix[:-1] if prefix.endswith(".") else prefix or "$"] = {"before": before, "after": after}
    return changes


def build_edit_diff(before: dict, after: dict) -> dict:
    return {"before": before, "after": after, "changed": deep_diff(before, after)}


def is_terminal(record: dict) -> bool:
    if record.get("decision") == "reject":
        return True
    return record.get("biz_result") is not None


class ApprovalStore(Protocol):
    def record(self, doc: dict) -> dict: ...

    def attach_result(self, approval_id: str, biz_result: Any) -> dict | None: ...

    def get(self, approval_id: str) -> dict | None: ...

    def latest_terminal(self, thread_id: str) -> dict | None: ...


class MemoryApprovalStore:
    def __init__(self) -> None:
        self.records: list[dict] = []

    def record(self, doc: dict) -> dict:
        existing = self.get(doc.get("approval_id"))
        if existing:
            return existing
        stored = dict(doc)
        self.records.append(stored)
        return dict(stored)

    def attach_result(self, approval_id: str, biz_result: Any) -> dict | None:
        for record in self.records:
            if record.get("approval_id") == approval_id and record.get("biz_result") is None:
                record["biz_result"] = biz_result
                return dict(record)
        return None

    def get(self, approval_id: str) -> dict | None:
        for record in self.records:
            if record.get("approval_id") == approval_id:
                return dict(record)
        return None

    def latest_terminal(self, thread_id: str) -> dict | None:
        found = None
        for record in self.records:
            if record.get("thread_id") == thread_id and is_terminal(record):
                found = record
        return dict(found) if found else None

    def clear(self) -> None:
        self.records.clear()


class MongoApprovalStore:
    def __init__(self, client, db_name: str, collection_name: str = "approvals") -> None:
        self._col = client[db_name][collection_name]
        _ensure_unique_approval_id(self._col)
        self._col.create_index([("thread_id", 1), ("decided_at", 1)])

    def record(self, doc: dict) -> dict:
        from pymongo.errors import DuplicateKeyError

        stored = dict(doc)
        try:
            self._col.insert_one(stored)
        except DuplicateKeyError:
            existing = self.get(doc.get("approval_id"))
            if existing:
                return existing
            raise
        return dict(doc)

    def attach_result(self, approval_id: str, biz_result: Any) -> dict | None:
        self._col.update_one(
            {"approval_id": approval_id, "biz_result": None},
            {"$set": {"biz_result": biz_result}},
        )
        return self.get(approval_id)

    def get(self, approval_id: str) -> dict | None:
        doc = self._col.find_one({"approval_id": approval_id})
        return _public_doc(doc)

    def latest_terminal(self, thread_id: str) -> dict | None:
        cursor = self._col.find({"thread_id": thread_id}).sort("decided_at", 1)
        found = None
        for doc in cursor:
            if is_terminal(doc):
                found = doc
        return _public_doc(found)


def _ensure_unique_approval_id(collection) -> None:
    """approval_id 必须唯一。旧的非唯一索引先删掉再重建。"""
    for name, spec in collection.index_information().items():
        if spec.get("key") == [("approval_id", 1)] and not spec.get("unique"):
            collection.drop_index(name)
    collection.create_index("approval_id", unique=True, name="approval_id_unique")


def strip_reviewer_notice(text: str) -> str:
    """去掉 HITL 加在工具结果前面的编辑说明，审计里只留 Biz 返回。"""
    marker = "\n\nTool response:\n"
    if marker in text:
        return text.split(marker, 1)[1]
    if text.startswith("Note: a human reviewer"):
        return ""
    return text


def _public_doc(doc: dict | None) -> dict | None:
    if not doc:
        return None
    copied = dict(doc)
    copied.pop("_id", None)
    return copied


_store: ApprovalStore | None = None
_pending: dict[str, dict] = {}
_pending_by_call: dict[str, str] = {}


def set_approval_store(store: ApprovalStore | None) -> None:
    global _store
    _store = store


def get_approval_store() -> ApprovalStore:
    global _store
    if _store is None:
        _store = _build_default_store()
    return _store


def _build_default_store() -> ApprovalStore:
    def mongo_factory(client):
        agent_logger.info("审批审计写入 MongoDB approvals")
        return MongoApprovalStore(client, MONGODB_DB_NAME)

    return resolve_store(
        mongo_factory,
        MemoryApprovalStore,
        logger=agent_logger,
        component="审批记录",
    )


def reset_approval_runtime() -> None:
    _pending.clear()
    _pending_by_call.clear()


def remember_pending(pending: dict) -> None:
    approval_id = pending["approval_id"]
    _pending[approval_id] = pending
    tool_call_id = pending.get("tool_call_id")
    if tool_call_id:
        _pending_by_call[tool_call_id] = approval_id


def peek_pending_by_call(tool_call_id: str | None) -> dict | None:
    if not tool_call_id:
        return None
    approval_id = _pending_by_call.get(tool_call_id)
    if not approval_id:
        return None
    pending = _pending.get(approval_id)
    return dict(pending) if pending else None


def unrecorded_pending_ids(thread_id: str) -> set[str]:
    return {
        pending["approval_id"]
        for pending in _pending.values()
        if pending.get("thread_id") == thread_id and pending.get("approval_id")
    }


def pop_pending_by_call(tool_call_id: str | None) -> dict | None:
    if not tool_call_id:
        return None
    approval_id = _pending_by_call.pop(tool_call_id, None)
    if not approval_id:
        return None
    return _pending.pop(approval_id, None)


def record_decision(pending: dict, *, decision: str, edit_diff: dict | None, approver_user_id: str) -> dict:
    """落一条字段齐全的审批记录。biz_result 在工具返回后由 attach_biz_result 补上。"""
    now = datetime.now().isoformat()
    doc = {
        "approval_id": pending["approval_id"],
        "thread_id": pending.get("thread_id") or "",
        "tool_name": pending["tool_name"],
        "args_snapshot": pending["args_snapshot"],
        "args_hash": pending["args_hash"],
        "risk_level": pending["risk_level"],
        "requester_user_id": pending.get("requester_user_id") or "unknown",
        "requester_auth_status": UNAUTHENTICATED,
        "approver_user_id": approver_user_id or "unknown",
        "approver_auth_status": UNAUTHENTICATED,
        "decision": decision,
        "edit_diff": edit_diff,
        "requested_at": pending.get("requested_at") or now,
        "decided_at": now,
        "biz_result": None,
        "identity_note": IDENTITY_NOTE,
    }
    missing = [field for field in APPROVAL_FIELDS if field not in doc]
    if missing:
        raise RuntimeError(f"审批记录缺少字段: {missing}")
    return get_approval_store().record(doc)


def attach_biz_result(approval_id: str, biz_result: Any) -> dict | None:
    if not approval_id:
        return None
    if isinstance(biz_result, str):
        biz_result = strip_reviewer_notice(biz_result)
    return get_approval_store().attach_result(approval_id, biz_result)


def write_authorization(approval_id: str, tool_name: str) -> str | None:
    """写 Biz 之前确认这条审批已经落库。返回错误文案；None 表示可以写。"""
    if not str(approval_id or "").strip():
        return "缺少 approval_id，已拒绝写入业务系统"
    try:
        record = get_approval_store().get(approval_id)
    except Exception as exc:
        from ..mcp_server.persistence import ApprovalPersistenceUnavailable

        if isinstance(exc, ApprovalPersistenceUnavailable):
            return str(exc)
        raise
    if not record or record.get("decision") not in {"approve", "edit"}:
        return "没有对应的已批准审批记录，已拒绝写入业务系统"
    if record.get("tool_name") != tool_name:
        return "审批记录与当前工具不一致，已拒绝写入业务系统"
    return None


def latest_terminal(thread_id: str) -> dict | None:
    if not thread_id:
        return None
    return get_approval_store().latest_terminal(thread_id)
```

---

## <a id="f-4"></a> [⬇](#f-5) 文件 4/11：`agent-service/src/mcp_server/http_base.py`

**获取方式** A｜**作用** httpx 单例客户端：连接池/超时/GET 指数退避重试/结构化错误

```python
"""
HTTP 基础客户端模块
httpx AsyncClient 单例（连接池、超时），封装 GET/POST/PUT/PATCH/DELETE

网络超时和连接失败返回结构化错误，不把 httpx 异常抛到工具层。
只有 GET 做指数退避重试，最多 2 次；写操作不重试。
"""
import asyncio
import json
import os
import time
from typing import Optional

import httpx

from .server_config import BIZ_BASE_URL, HTTP_TIMEOUT, HTTP_MAX_CONNECTIONS

# 额外重试次数（不含第一次）。只用于 GET。
GET_MAX_RETRIES = 2
_NETWORK_ERRORS = (httpx.TimeoutException, httpx.NetworkError)
# 剩余预算低于这个值就不再发起下一次 GET，避免把最后几毫秒也耗进去。
_MIN_ATTEMPT_SECONDS = 0.05


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def get_read_budget_seconds() -> float:
    """一次 GET（含最多 2 次重试和退避）的最坏耗时，单位秒。

    单次尝试使用 HTTP_GET_ATTEMPT_TIMEOUT（默认 5），总预算使用
    HTTP_GET_DEADLINE_SECONDS（默认 12）。写操作不走这里，仍只用 HTTP_TIMEOUT 且不重试。
    """
    attempt = max(_MIN_ATTEMPT_SECONDS, _env_float("HTTP_GET_ATTEMPT_TIMEOUT", 5.0))
    deadline = max(_MIN_ATTEMPT_SECONDS, _env_float("HTTP_GET_DEADLINE_SECONDS", 12.0))
    base = max(0.0, _env_float("HTTP_GET_RETRY_BASE_SECONDS", 0.2))
    backoff = sum(base * (2 ** index) for index in range(GET_MAX_RETRIES))
    return min(deadline, (GET_MAX_RETRIES + 1) * attempt + backoff)


class BizHttpClient:
    """业务系统后端 HTTP 客户端单例"""
    """
    HTTP 客户端采用单例模式，因为其维护昂贵的连接池资源，全局共享可复用 TCP 连接、
    显著提升性能并统一超时/并发配置；而 LLM 实例不适合单例，因为不同任务需要独立的模型、温度、API Key 等参数配置，
    且调用本身是无状态的，按需创建更灵活、更经济。
    """
    _instance: Optional['BizHttpClient'] = None
    _client: Optional[httpx.AsyncClient] = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=BIZ_BASE_URL,
                timeout=httpx.Timeout(HTTP_TIMEOUT),
                limits=httpx.Limits(
                    max_connections=HTTP_MAX_CONNECTIONS,
                    max_keepalive_connections=10,
                ),
                headers={"Content-Type": "application/json"},
            )
        return self._client

    async def get(self, path: str, params: Optional[dict] = None) -> dict:
        """GET 请求。超时或连接失败时指数退避，最多再试 2 次。"""
        return await self._request("GET", path, params=params)

    async def post(self, path: str, json_data: Optional[dict] = None, params: Optional[dict] = None) -> dict:
        """POST 请求。写操作失败不重试。"""
        return await self._request("POST", path, params=params, json_data=json_data)

    async def put(self, path: str, json_data: Optional[dict] = None, params: Optional[dict] = None) -> dict:
        """PUT 请求。写操作失败不重试。"""
        return await self._request("PUT", path, params=params, json_data=json_data)

    async def patch(self, path: str, params: Optional[dict] = None) -> dict:
        """PATCH 请求。写操作失败不重试。"""
        return await self._request("PATCH", path, params=params)

    async def delete(self, path: str) -> dict:
        """DELETE 请求。写操作失败不重试。"""
        return await self._request("DELETE", path)

    def _retry_limit(self, method: str) -> int:
        if method.upper() == "GET":
            return GET_MAX_RETRIES
        return 0

    def _retry_base_delay(self) -> float:
        return max(0.0, _env_float("HTTP_GET_RETRY_BASE_SECONDS", 0.2))

    def _read_attempt_timeout(self) -> float:
        return max(_MIN_ATTEMPT_SECONDS, _env_float("HTTP_GET_ATTEMPT_TIMEOUT", 5.0))

    def _read_deadline(self) -> float:
        return max(_MIN_ATTEMPT_SECONDS, _env_float("HTTP_GET_DEADLINE_SECONDS", 12.0))

    async def _request(
        self,
        method: str,
        path: str,
        params: Optional[dict] = None,
        json_data: Optional[dict] = None,
    ) -> dict:
        kwargs = {}
        if params:
            kwargs["params"] = {k: v for k, v in params.items() if v is not None}
        if json_data is not None:
            kwargs["json"] = json_data

        is_get = method.upper() == "GET"
        attempts_allowed = self._retry_limit(method) + 1
        deadline = self._read_deadline() if is_get else None
        started = time.monotonic()
        last_error: Exception | None = None
        made = 0
        for attempt in range(1, attempts_allowed + 1):
            request_kwargs = dict(kwargs)
            if is_get:
                remaining = deadline - (time.monotonic() - started)
                if remaining < _MIN_ATTEMPT_SECONDS:
                    break
                request_kwargs["timeout"] = httpx.Timeout(min(self._read_attempt_timeout(), remaining))
            try:
                response = await self.client.request(method, path, **request_kwargs)
                return self._handle_response(response)
            except _NETWORK_ERRORS as exc:
                last_error = exc
                made = attempt
                if attempt >= attempts_allowed:
                    break
                if not is_get:
                    break
                remaining = deadline - (time.monotonic() - started)
                delay = self._retry_base_delay() * (2 ** (attempt - 1))
                delay = min(delay, max(0.0, remaining - _MIN_ATTEMPT_SECONDS))
                if delay <= 0:
                    break
                await asyncio.sleep(delay)
        if made == 0:
            last_error = last_error or TimeoutError("GET deadline exhausted")
        return self._network_error(last_error, method, made, deadline if is_get else None)

    def _network_error(
        self,
        exc: Exception | None,
        method: str,
        attempts: int,
        deadline: float | None = None,
    ) -> dict:
        """工具层可以直接序列化的错误，不向外抛 httpx 异常。"""
        is_timeout = isinstance(exc, (httpx.TimeoutException, TimeoutError))
        write = method.upper() != "GET"
        if write:
            message = (
                "业务系统写入失败（超时或连接中断）。请告知用户本次没有确认写入，"
                "不要重试写操作，也不要假设订单、库存或供应商数据已经变更。"
            )
        else:
            message = (
                "业务系统查询超时或连接失败。请告知用户稍后再试，"
                "不要编造零部件、库存、供应商或价格数据。"
            )
        payload = {
            "code": 504 if is_timeout else 503,
            "message": message,
            "error": "timeout" if is_timeout else "connect_error",
            "data": None,
            "method": method.upper(),
            "attempts": attempts,
            "retried": attempts > 1,
            "detail": exc.__class__.__name__ if exc else "network_error",
        }
        if deadline is not None:
            payload["deadline_seconds"] = deadline
        return payload

    def _handle_response(self, response: httpx.Response) -> dict:
        """统一响应处理"""
        try:
            data = response.json()
            if response.status_code == 200:
                return data
            else:
                return {
                    "code": response.status_code,
                    "message": f"HTTP Error: {response.status_code}",
                    "data": data,
                }
        except json.JSONDecodeError:
            return {
                "code": response.status_code,
                "message": f"Response not JSON: {response.text[:500]}",
                "data": None,
            }

    async def close(self):
        """关闭客户端"""
        if self._client and not self._client.is_closed:
            await self._client.aclose()


# 全局单例
biz_client = BizHttpClient()
```

---

## <a id="f-5"></a> [⬇](#f-6) 文件 5/11：`agent-service/src/mcp_server/order_validation.py`

**获取方式** A｜**作用** 订单写参数校验（被 12 章的 resume_validation、approval_view 复用）

```python
"""订单写入前的确定性校验。

失败时调用方不得进入审批，也不得请求 Biz。金额用 Decimal，偏差以 0.01 元为上限。
"""
from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from typing import Any


ORDER_WRITE_TOOLS = frozenset({"order_create", "order_update"})
_TOTAL_TOLERANCE = Decimal("0.01")


def _as_decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, AttributeError):
        return None
    if not number.is_finite():
        return None
    return number


def extract_order_payload(args: dict | None) -> tuple[dict | None, str | None]:
    """从工具参数里取出订单对象。

    返回 (payload, error)。payload 为 None 且 error 为 None 表示参数里没有订单体。
    """
    if not isinstance(args, dict):
        return None, "订单参数不是对象"
    raw = args.get("order_data", args.get("orderData"))
    if raw is None and ("orderDetail" in args or "order_detail" in args or "totalAmount" in args):
        raw = args
    if raw is None:
        return None, None
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None, None
        try:
            raw = json.loads(text)
        except json.JSONDecodeError:
            return None, "订单数据 JSON 解析失败"
    if not isinstance(raw, dict):
        return None, "订单数据不是对象"
    return raw, None


def validate_order_write(args: dict | None, *, tool_name: str = "order_create") -> str | None:
    """校验订单写入。通过时返回 None，否则返回给模型的错误说明。"""
    payload, error = extract_order_payload(args)
    if error:
        return error
    if payload is None:
        if tool_name == "order_create":
            return "订单数据缺失或不是合法 JSON"
        return None

    details = payload.get("orderDetail", payload.get("order_detail"))
    has_total = "totalAmount" in payload or "total_amount" in payload
    if tool_name != "order_create" and not details and not has_total:
        return None
    if not isinstance(details, list) or not details:
        return "订单明细不能为空"

    total = Decimal("0")
    for index, line in enumerate(details, start=1):
        if not isinstance(line, dict):
            return f"明细第{index}行不是对象"
        quantity = _as_decimal(line.get("quantity", line.get("qty")))
        price = _as_decimal(line.get("unitPrice", line.get("unit_price")))
        if quantity is None or quantity != quantity.to_integral_value() or quantity < 1:
            return f"明细第{index}行 quantity 必须是大于等于 1 的整数"
        if price is None or price <= 0:
            return f"明细第{index}行 unitPrice 必须 > 0"
        total += quantity * price

    if not has_total:
        return "缺少 totalAmount，无法与明细合计核对"
    declared = _as_decimal(payload.get("totalAmount", payload.get("total_amount")))
    if declared is None:
        return "totalAmount 不是有效金额"
    if abs(declared - total) > _TOTAL_TOLERANCE:
        return f"totalAmount {declared} 与明细合计 {total} 偏差超过 0.01"
    return None
```

---

## <a id="f-6"></a> [⬇](#f-7) 文件 6/11：`agent-service/src/mcp_server/idempotency.py`

**获取方式** A｜**作用** 写幂等存储：approval_id → 结果缓存（依赖 approval_store，故排在其后）

```python
"""MCP 写工具幂等。

Biz 不接受幂等键时，用 approval_id 在 MongoDB 去重表 write_idempotency 中只保留首次结果。
MongoDB 不可用且未设置 APPROVAL_STORE_ALLOW_MEMORY=1 时，直接拒绝写 Biz。
"""
from __future__ import annotations

import contextvars
import json
import logging
from datetime import datetime
from typing import Any, Awaitable, Callable, Protocol

from .persistence import (
    MONGODB_DB_NAME,
    ApprovalPersistenceUnavailable,
    resolve_store,
)


mcp_logger = logging.getLogger("mcp")


_approval_id: contextvars.ContextVar[str] = contextvars.ContextVar("biz_approval_id", default="")


def bind_approval_id(approval_id: str):
    """供审批中间件在工具执行期间把中断生成的幂等键传进 MCP 工具。"""
    return _approval_id.set(approval_id or "")


def reset_approval_id(token) -> None:
    _approval_id.reset(token)


def effective_approval_id(explicit: str | None) -> str:
    text = str(explicit or "").strip()
    if text:
        return text
    return _approval_id.get().strip()


class IdempotencyStore(Protocol):
    def replay(self, approval_id: str) -> str | None: ...

    def claim(self, approval_id: str, tool_name: str, snapshot: Any) -> bool: ...

    def complete(self, approval_id: str, result: str) -> None: ...


class MemoryIdempotencyStore:
    """单进程去重表。仅测试，或本地显式打开 APPROVAL_STORE_ALLOW_MEMORY 时使用。"""

    def __init__(self) -> None:
        self._rows: dict[str, dict] = {}

    def replay(self, approval_id: str) -> str | None:
        row = self._rows.get(approval_id)
        if row and row.get("status") == "done":
            return row.get("result")
        return None

    def claim(self, approval_id: str, tool_name: str, snapshot: Any) -> bool:
        if approval_id in self._rows:
            return False
        self._rows[approval_id] = {
            "approval_id": approval_id,
            "tool_name": tool_name,
            "snapshot": snapshot,
            "status": "pending",
            "result": None,
            "created_at": datetime.now().isoformat(),
        }
        return True

    def complete(self, approval_id: str, result: str) -> None:
        row = self._rows.setdefault(approval_id, {"approval_id": approval_id, "status": "pending"})
        row["status"] = "done"
        row["result"] = result
        row["completed_at"] = datetime.now().isoformat()

    def clear(self) -> None:
        self._rows.clear()


class MongoIdempotencyStore:
    def __init__(self, client, db_name: str) -> None:
        self._col = client[db_name]["write_idempotency"]
        self._col.create_index("approval_id", unique=True)

    def replay(self, approval_id: str) -> str | None:
        doc = self._col.find_one({"approval_id": approval_id, "status": "done"})
        if not doc:
            return None
        return doc.get("result")

    def claim(self, approval_id: str, tool_name: str, snapshot: Any) -> bool:
        from pymongo.errors import DuplicateKeyError

        try:
            self._col.insert_one({
                "approval_id": approval_id,
                "tool_name": tool_name,
                "snapshot": snapshot,
                "status": "pending",
                "result": None,
                "created_at": datetime.now().isoformat(),
            })
            return True
        except DuplicateKeyError:
            return False

    def complete(self, approval_id: str, result: str) -> None:
        self._col.update_one(
            {"approval_id": approval_id},
            {"$set": {"status": "done", "result": result, "completed_at": datetime.now().isoformat()}},
        )


_store: IdempotencyStore | None = None


def set_idempotency_store(store: IdempotencyStore | None) -> None:
    global _store
    _store = store


def get_idempotency_store() -> IdempotencyStore:
    global _store
    if _store is None:
        _store = _build_default_store()
    return _store


def _build_default_store() -> IdempotencyStore:
    def mongo_factory(client):
        mcp_logger.info("写操作幂等使用 MongoDB 去重表 write_idempotency")
        return MongoIdempotencyStore(client, MONGODB_DB_NAME)

    return resolve_store(
        mongo_factory,
        MemoryIdempotencyStore,
        logger=mcp_logger,
        component="写操作幂等",
    )


def _conflict(approval_id: str) -> str:
    return json.dumps(
        {"code": 409, "message": "相同审批正在执行，未再次写入业务系统", "approval_id": approval_id, "data": None, "written": False},
        ensure_ascii=False,
    )


def _refused(message: str) -> str:
    return json.dumps(
        {"code": 503, "message": message, "written": False, "data": None},
        ensure_ascii=False,
    )


async def run_idempotent(
    approval_id: str | None,
    tool_name: str,
    snapshot: Any,
    operation: Callable[[], Awaitable[str]],
) -> str:
    """同一非空 approval_id 只执行一次 operation，重复调用返回首次结果。

    持久化不可用时不调用 operation，因此不会写 Biz。
    """
    try:
        store = get_idempotency_store()
    except ApprovalPersistenceUnavailable as exc:
        mcp_logger.error(str(exc))
        return _refused(str(exc))
    approval_id = effective_approval_id(approval_id)
    from ..agent.approval_store import write_authorization

    denied = write_authorization(approval_id, tool_name)
    if denied:
        mcp_logger.error(denied)
        return _refused(denied)
    cached = store.replay(approval_id)
    if cached is not None:
        mcp_logger.info(f"幂等命中，跳过 业务系统写入: {tool_name} {approval_id}")
        return cached
    if not store.claim(approval_id, tool_name, snapshot):
        cached = store.replay(approval_id)
        return cached if cached is not None else _conflict(approval_id)
    try:
        result = await operation()
    except Exception as exc:
        # 请求可能已经到达 Biz。记下失败结果，避免同一个审批再写一次。
        result = json.dumps(
            {"code": 500, "message": f"业务系统写入失败: {type(exc).__name__}", "approval_id": approval_id, "data": None},
            ensure_ascii=False,
        )
    store.complete(approval_id, result)
    return result
```

---

## <a id="f-7"></a> [⬇](#f-8) 文件 7/11：`agent-service/src/mcp_server/tools/parts_tools.py`

**获取方式** A｜**作用** 零件工具组

```python
"""
产品/零部件管理 MCP 工具
part_query / part_search / part_by_supplier / part_page
"""
import json
from fastmcp import FastMCP
from ..http_base import biz_client
from ..idempotency import run_idempotent


def register_parts_tools(mcp: FastMCP):
    """注册零部件管理工具到 MCP Server"""

    @mcp.tool()
    async def part_query(id: int) -> str:
        """获取单个零部件的详细信息。

        Args:
            id: 零部件ID

        Returns:
            零部件详细信息JSON，包含 partCode, name, model, specification, unit, purchasePrice, suggestedRetailPrice, stockWarningValue, supplierId, category, description
        """
        result = await biz_client.get(f"/api/parts/get/{id}")
        return json.dumps(result, ensure_ascii=False, indent=2)

    @mcp.tool()
    async def part_search(name: str) -> str:
        """根据名称关键字搜索零部件。

        Args:
            name: 零件名称关键字，例如"火花塞"、"刹车片"、"滤芯"

        Returns:
            匹配的零部件列表JSON
        """
        result = await biz_client.get("/api/parts/search", params={"name": name})
        return json.dumps(result, ensure_ascii=False, indent=2)

    @mcp.tool()
    async def part_by_supplier(supplier_id: int) -> str:
        """获取指定供应商的所有产品列表。

        Args:
            supplier_id: 供应商ID

        Returns:
            该供应商提供的零部件列表JSON
        """
        result = await biz_client.get(f"/api/parts/supplier/{supplier_id}")
        return json.dumps(result, ensure_ascii=False, indent=2)

    @mcp.tool()
    async def part_page(
        current: int = 1,
        size: int = 10,
        name: str = None,
        category: str = None,
        supplier_id: int = None,
    ) -> str:
        """分页查询零部件列表。

        Args:
            current: 当前页码，默认1
            size: 每页大小，默认10
            name: 零件名称（可选，模糊匹配）
            category: 分类（可选），例如"发动机系统"、"制动系统"、"电气系统"
            supplier_id: 供应商ID（可选）

        Returns:
            分页零部件数据JSON，包含 records, total, current, size, pages
        """
        params = {
            "current": current,
            "size": size,
            "name": name,
            "category": category,
            "supplierId": supplier_id,
        }
        result = await biz_client.get("/api/parts/page", params=params)
        return json.dumps(result, ensure_ascii=False, indent=2)

    mcp.tool()(part_create)


async def part_create(
    part_code: str,
    name: str,
    purchase_price: float,
    model: str = None,
    specification: str = None,
    unit: str = None,
    suggested_retail_price: float = None,
    stock_warning_value: int = None,
    supplier_id: int = None,
    category: str = None,
    description: str = None,
    approval_id: str = "",
) -> str:
    """创建新零部件。

    Args:
        part_code: 零件编码（必填）
        name: 零件名称（必填）
        purchase_price: 采购单价（必填，>=0）
        model: 型号
        specification: 规格
        unit: 单位（个/套/件）
        suggested_retail_price: 建议零售价
        stock_warning_value: 库存预警值
        supplier_id: 供应商ID
        category: 分类
        description: 描述
        approval_id: 审批幂等键。同一键重复调用返回首次结果，不再写 Biz。

    Returns:
        创建结果JSON
    """
    data = {
        "partCode": part_code,
        "name": name,
        "purchasePrice": purchase_price,
        "model": model,
        "specification": specification,
        "unit": unit,
        "suggestedRetailPrice": suggested_retail_price,
        "stockWarningValue": stock_warning_value,
        "supplierId": supplier_id,
        "category": category,
        "description": description,
    }
    data = {k: v for k, v in data.items() if v is not None}

    async def operation() -> str:
        result = await biz_client.post("/api/parts/create", json_data=data)
        return json.dumps(result, ensure_ascii=False, indent=2)

    return await run_idempotent(approval_id, "part_create", data, operation)
```

---

## <a id="f-8"></a> [⬇](#f-9) 文件 8/11：`agent-service/src/mcp_server/tools/suppliers_tools.py`

**获取方式** A｜**作用** 供应商工具组

```python
"""
供应商管理 MCP 工具
supplier_query / supplier_page / supplier_get
"""
import json
from fastmcp import FastMCP
from ..http_base import biz_client
from ..idempotency import run_idempotent


def register_supplier_tools(mcp: FastMCP):
    """注册供应商管理工具到 MCP Server"""

    @mcp.tool()
    async def supplier_query(name: str) -> str:
        """根据名称关键字搜索供应商。

        Args:
            name: 供应商名称关键字，例如"博世"、"电装"

        Returns:
            匹配的供应商列表JSON
        """
        result = await biz_client.get("/api/suppliers/search", params={"name": name})
        return json.dumps(result, ensure_ascii=False, indent=2)

    @mcp.tool()
    async def supplier_page(
        current: int = 1,
        size: int = 10,
        name: str = None,
        status: int = None,
        credit_rating: str = None,
    ) -> str:
        """分页查询供应商列表。

        Args:
            current: 当前页码，默认1
            size: 每页大小，默认10
            name: 供应商名称（可选，模糊匹配）
            status: 合作状态（可选）：1=合作中, 0=已停止
            credit_rating: 信用评级（可选）：A/B/C/D

        Returns:
            分页供应商数据JSON，包含 records, total, current, size, pages
        """
        params = {
            "current": current,
            "size": size,
            "name": name,
            "status": status,
            "creditRating": credit_rating,
        }
        result = await biz_client.get("/api/suppliers/page", params=params)
        return json.dumps(result, ensure_ascii=False, indent=2)

    @mcp.tool()
    async def supplier_get(id: int) -> str:
        """获取单个供应商的详细信息。

        Args:
            id: 供应商ID

        Returns:
            供应商详细信息JSON，包含 supplierCode, name, contactPerson, phone, email, address, creditRating, status
        """
        result = await biz_client.get(f"/api/suppliers/get/{id}")
        return json.dumps(result, ensure_ascii=False, indent=2)

    mcp.tool()(supplier_create)
    mcp.tool()(supplier_update_status)


async def supplier_create(
    supplier_code: str,
    name: str,
    contact_person: str = None,
    phone: str = None,
    email: str = None,
    address: str = None,
    credit_rating: str = None,
    status: int = 1,
    approval_id: str = "",
) -> str:
    """创建新供应商。

    Args:
        supplier_code: 供应商编码（必填）
        name: 供应商名称（必填）
        contact_person: 联系人
        phone: 联系电话
        email: 邮箱
        address: 地址
        credit_rating: 信用评级 A/B/C/D
        status: 合作状态 1=合作中 0=停止
        approval_id: 审批幂等键。同一键重复调用返回首次结果，不再写 Biz。

    Returns:
        创建结果JSON
    """
    data = {
        "supplierCode": supplier_code,
        "name": name,
        "contactPerson": contact_person,
        "phone": phone,
        "email": email,
        "address": address,
        "creditRating": credit_rating,
        "status": status,
    }
    data = {k: v for k, v in data.items() if v is not None}

    async def operation() -> str:
        result = await biz_client.post("/api/suppliers/create", json_data=data)
        return json.dumps(result, ensure_ascii=False, indent=2)

    return await run_idempotent(approval_id, "supplier_create", data, operation)


async def supplier_update_status(id: int, status: int, approval_id: str = "") -> str:
    """更新供应商合作状态。

    Args:
        id: 供应商ID
        status: 新状态 1=合作中 0=已停止
        approval_id: 审批幂等键。同一键重复调用返回首次结果，不再写 Biz。

    Returns:
        操作结果JSON
    """

    async def operation() -> str:
        result = await biz_client.patch(
            f"/api/suppliers/update-status/{id}", params={"status": status}
        )
        return json.dumps(result, ensure_ascii=False, indent=2)

    return await run_idempotent(approval_id, "supplier_update_status", {"id": id, "status": status}, operation)
```

---

## <a id="f-9"></a> [⬇](#f-10) 文件 9/11：`agent-service/src/mcp_server/tools/inventory_tools.py`

**获取方式** A｜**作用** 库存工具组

```python
"""
库存管理 MCP 工具
inventory_warning / inventory_page / inventory_check / inventory_inbound / inventory_outbound
"""
import json
from fastmcp import FastMCP
from ..http_base import biz_client
from ..idempotency import run_idempotent


def register_inventory_tools(mcp: FastMCP):
    """注册库存管理工具到 MCP Server"""

    @mcp.tool()
    async def inventory_warning() -> str:
        """获取库存预警列表，返回当前库存量低于安全库存的所有零部件。

        Returns:
            库存预警列表JSON，每条包含库存信息和零部件详情（名称、编码、分类等）
        """
        result = await biz_client.get("/api/inventory/warning")
        return json.dumps(result, ensure_ascii=False, indent=2)

    @mcp.tool()
    async def inventory_page(
        current: int = 1,
        size: int = 10,
        part_name: str = None,
        warehouse_location: str = None,
    ) -> str:
        """分页查询库存列表。

        Args:
            current: 当前页码，默认1
            size: 每页大小，默认10
            part_name: 零件名称（可选，模糊匹配）
            warehouse_location: 仓库位置（可选）

        Returns:
            分页库存数据JSON，包含 currentQuantity, safetyStock, warehouseLocation, partDetail
        """
        params = {
            "current": current,
            "size": size,
            "partName": part_name,
            "warehouseLocation": warehouse_location,
        }
        result = await biz_client.get("/api/inventory/page", params=params)
        return json.dumps(result, ensure_ascii=False, indent=2)

    @mcp.tool()
    async def inventory_check() -> str:
        """执行库存盘点，返回库存总览统计。

        Returns:
            库存盘点统计JSON，包含总SKU数、预警数量、总库存价值等
        """
        result = await biz_client.get("/api/inventory/check")
        return json.dumps(result, ensure_ascii=False, indent=2)

    mcp.tool()(inventory_inbound)
    mcp.tool()(inventory_outbound)

    @mcp.tool()
    async def inventory_get(id: int) -> str:
        """获取单条库存记录详情。

        Args:
            id: 库存记录ID

        Returns:
            库存详情JSON
        """
        result = await biz_client.get(f"/api/inventory/get/{id}")
        return json.dumps(result, ensure_ascii=False, indent=2)


async def inventory_inbound(
    part_id: int,
    quantity: int,
    warehouse_location: str = None,
    approval_id: str = "",
) -> str:
    """执行入库操作。

    Args:
        part_id: 零件ID（必填）.
        quantity: 入库数量（必填，>0）
        warehouse_location: 仓库位置（可选）
        approval_id: 审批幂等键。同一键重复调用返回首次结果，不再写 Biz。

    Returns:
        操作结果JSON
    """
    params = {
        "partId": part_id,
        "quantity": quantity,
        "warehouseLocation": warehouse_location,
    }

    async def operation() -> str:
        result = await biz_client.post("/api/inventory/inbound", params=params)
        return json.dumps(result, ensure_ascii=False, indent=2)

    return await run_idempotent(approval_id, "inventory_inbound", params, operation)


async def inventory_outbound(part_id: int, quantity: int, approval_id: str = "") -> str:
    """执行出库操作。

    Args:
        part_id: 零件ID（必填）
        quantity: 出库数量（必填，>0）
        approval_id: 审批幂等键。同一键重复调用返回首次结果，不再写 Biz。

    Returns:
        操作结果JSON
    """
    params = {"partId": part_id, "quantity": quantity}

    async def operation() -> str:
        result = await biz_client.post("/api/inventory/outbound", params=params)
        return json.dumps(result, ensure_ascii=False, indent=2)

    return await run_idempotent(approval_id, "inventory_outbound", params, operation)
```

---

## <a id="f-10"></a> [⬇](#f-11) 文件 10/11：`agent-service/src/mcp_server/tools/order_tools.py`

**获取方式** A｜**作用** 订单工具组（写操作）

```python
"""
采购订单管理 MCP 工具
order_create / order_update / order_page / order_get / order_search_details / order_statistics
"""
import json
from typing import Optional
from fastmcp import FastMCP
from ..http_base import biz_client
from ..idempotency import run_idempotent
from ..order_validation import validate_order_write


def _json_error(message: str, code: int = 400) -> str:
    return json.dumps(
        {"code": code, "message": message, "validation_error": code == 400, "data": None},
        ensure_ascii=False,
    )


def _parse_order_data(order_data):
    try:
        data = json.loads(order_data) if isinstance(order_data, str) else order_data
    except json.JSONDecodeError as exc:
        return None, _json_error(f"JSON解析失败: {exc}")
    return data, None


async def order_create(order_data: str, approval_id: str = "") -> str:
    """创建采购订单。

    Args:
        order_data: 订单数据JSON字符串，格式：
            {
                "orderNumber": "PO20260101001",  // 必填，订单编号
                "totalAmount": 1000.0,           // 总金额
                "status": 0,                     // 状态：0=待审核,1=已审核,2=已发货,3=已收货,4=已完成
                "remark": "备注",
                "orderDetail": [                 // 订单明细列表
                    {
                        "partId": 1,            // 必填，零部件ID
                        "quantity": 100,        // 必填，数量>=1
                        "unitPrice": 25.5,      // 必填，单价
                        "remark": "明细备注"
                    }
                ]
            }
        approval_id: 审批幂等键。由审批中断注入；同一键重复调用返回首次结果，不再写 Biz。留空则不去重。

    Returns:
        创建结果JSON，包含订单ID和完整订单信息
    """
    data, error = _parse_order_data(order_data)
    if error:
        return error
    invalid = validate_order_write({"order_data": data}, tool_name="order_create")
    if invalid:
        return _json_error(invalid)

    async def operation() -> str:
        result = await biz_client.post("/api/orders/create", json_data=data)
        return json.dumps(result, ensure_ascii=False, indent=2)

    return await run_idempotent(approval_id, "order_create", data, operation)


async def order_update(id: int, order_data: str, approval_id: str = "") -> str:
    """更新采购订单。

    Args:
        id: 订单ID
        order_data: 更新的订单数据JSON字符串，格式同 order_create
        approval_id: 审批幂等键。同一键重复调用返回首次结果，不再写 Biz。

    Returns:
        更新结果JSON
    """
    data, error = _parse_order_data(order_data)
    if error:
        return error
    invalid = validate_order_write({"order_data": data}, tool_name="order_update")
    if invalid:
        return _json_error(invalid)

    async def operation() -> str:
        result = await biz_client.put(f"/api/orders/update/{id}", json_data=data)
        return json.dumps(result, ensure_ascii=False, indent=2)

    return await run_idempotent(approval_id, "order_update", {"id": id, "order": data}, operation)


def register_order_tools(mcp: FastMCP):
    """注册采购订单管理工具到 MCP Server"""

    mcp.tool()(order_create)
    mcp.tool()(order_update)

    @mcp.tool()
    async def order_page(
        current: int = 1,
        size: int = 10,
        order_number: str = None,
        status: int = None,
        start_date: str = None,
        end_date: str = None,
    ) -> str:
        """分页查询采购订单列表。

        Args:
            current: 当前页码，默认1
            size: 每页大小，默认10
            order_number: 订单编号（可选，模糊匹配）
            status: 订单状态（可选）：0=待审核,1=已审核,2=已发货,3=已收货,4=已完成
            start_date: 开始日期（可选），格式 yyyy-MM-dd
            end_date: 结束日期（可选），格式 yyyy-MM-dd

        Returns:
            分页订单数据JSON
        """
        params = {
            "current": current,
            "size": size,
            "orderNumber": order_number,
            "status": status,
            "startDate": start_date,
            "endDate": end_date,
        }
        result = await biz_client.get("/api/orders/page", params=params)
        return json.dumps(result, ensure_ascii=False, indent=2)

    @mcp.tool()
    async def order_get(id: int) -> str:
        """获取单个采购订单的详细信息（含订单明细）。

        Args:
            id: 订单ID

        Returns:
            订单详细信息JSON，包含 orderNumber, totalAmount, status, orderTime, orderDetail[]
        """
        result = await biz_client.get(f"/api/orders/get/{id}")
        return json.dumps(result, ensure_ascii=False, indent=2)

    @mcp.tool()
    async def order_search_details(
        part_name: str = None,
        start_date: str = None,
        end_date: str = None,
    ) -> str:
        """搜索订单明细，支持按零部件名称和时间范围过滤。

        Args:
            part_name: 零部件名称（可选，模糊匹配）
            start_date: 开始时间（可选），支持 yyyy-MM-dd 或 yyyy-MM-dd HH:mm:ss
            end_date: 结束时间（可选），支持 yyyy-MM-dd 或 yyyy-MM-dd HH:mm:ss

        Returns:
            订单明细列表JSON，每条包含零部件信息和供应商信息
        """
        params = {
            "partName": part_name,
            "startDate": start_date,
            "endDate": end_date,
        }
        result = await biz_client.get("/api/orders/search-details", params=params)
        return json.dumps(result, ensure_ascii=False, indent=2)

    @mcp.tool()
    async def order_statistics(
        start_date: str = None,
        end_date: str = None,
    ) -> str:
        """获取采购统计数据。

        Args:
            start_date: 开始日期（可选），格式 yyyy-MM-dd
            end_date: 结束日期（可选），格式 yyyy-MM-dd

        Returns:
            采购统计JSON，包含订单总数、总金额、各状态数量等
        """
        params = {
            "startDate": start_date,
            "endDate": end_date,
        }
        result = await biz_client.get("/api/orders/statistics", params=params)
        return json.dumps(result, ensure_ascii=False, indent=2)

    mcp.tool()(order_update_status)


async def order_update_status(id: int, status: int, approval_id: str = "") -> str:
    """更新订单状态。

    Args:
        id: 订单ID
        status: 新状态：0=待审核,1=已审核,2=已发货,3=已收货,4=已完成
        approval_id: 审批幂等键。同一键重复调用返回首次结果，不再写 Biz。

    Returns:
        操作结果JSON
    """

    async def operation() -> str:
        result = await biz_client.patch(
            f"/api/orders/update-status/{id}", params={"status": status}
        )
        return json.dumps(result, ensure_ascii=False, indent=2)

    return await run_idempotent(approval_id, "order_update_status", {"id": id, "status": status}, operation)
```

---

## <a id="f-11"></a> [⬇](#verify) 文件 11/11：`agent-service/src/mcp_server/server_main.py`

**获取方式** A｜**作用** FastMCP 入口 + 写工具自检审计

```python
"""
MCP Server 入口
FastMCP 实例创建，注册所有 tools，SSE 传输协议
"""
import sys
import os

# 确保项目根目录在 path 中
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse
from src.mcp_server.server_config import MCP_HOST, MCP_PORT
from src.mcp_server.tools.suppliers_tools import register_supplier_tools
from src.mcp_server.tools.parts_tools import register_parts_tools
from src.mcp_server.tools.order_tools import register_order_tools
from src.mcp_server.tools.inventory_tools import register_inventory_tools

# 创建 MCP Server 实例
mcp = FastMCP(
    name="Biz-Procurement-MCP",
    instructions="摩托车零部件采购管理系统 MCP 网关，提供供应商、零部件、订单、库存查询和管理能力。",
)

# 注册所有工具
register_supplier_tools(mcp)
register_parts_tools(mcp)
register_order_tools(mcp)
register_inventory_tools(mcp)


@mcp.custom_route("/health", methods=["GET"])
async def mcp_health(_request: Request) -> JSONResponse:
    """供 compose 和后端 /health 探测，避免打到会挂起的 SSE。"""
    return JSONResponse({"status": "ok", "service": "mcp"})


def audit_registered_tools() -> None:
    """启动自检：名字像写操作、却未进入 WRITE_TOOLS 的工具会告警或拒绝启动。"""
    import asyncio
    from src.agent.mcp_tools_bean import enforce_write_tool_coverage

    async def _names() -> list[str]:
        tools = await mcp.list_tools()
        return [tool.name for tool in tools]

    enforce_write_tool_coverage(asyncio.run(_names()))


if __name__ == "__main__":
    audit_registered_tools()
    from src.mcp_server.persistence import warn_if_memory_fallback_enabled
    import logging
    warn_if_memory_fallback_enabled(logging.getLogger("mcp"))
    print(f" Starting MCP Server on {MCP_HOST}:{MCP_PORT} (SSE transport)")
    mcp.run(transport="sse", host=MCP_HOST, port=MCP_PORT)
```

---

<a id="verify"></a>
## 本章验证

```powershell
uv run python -m src.mcp_server.server_main  # 另开终端 curl http://localhost:9000/sse
```

---

[上一章：04-模拟业务系统](04-模拟业务系统.md) ｜ [下一章：06-服务存储与可观测骨架](06-服务存储与可观测骨架.md)
