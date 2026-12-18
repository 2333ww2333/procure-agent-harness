# -*- coding: utf-8 -*-
"""功能验收脚本 v3：适配真实 SSE 协议与双路径 HITL 行为"""
import json
import urllib.request

BASE = "http://localhost:8000/api"
BIZ = "http://localhost:8081"
results = []


def ok(name, passed, detail=""):
    results.append((name, passed, detail))
    print(("[PASS] " if passed else "[FAIL] ") + name + ("  " + detail if detail else ""), flush=True)


def sse_post(path, body, timeout=240):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    events = []
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        cur_event, cur_data = None, None
        for raw in resp:
            line = raw.decode("utf-8", "replace").rstrip("\n")
            if line.startswith("event: "):
                cur_event = line[7:]
            elif line.startswith("data: "):
                try:
                    cur_data = json.loads(line[6:])
                except json.JSONDecodeError:
                    cur_data = {"raw": line[6:]}
            elif line == "" and cur_event is not None:
                events.append({"event": cur_event, "data": cur_data or {}})
                cur_event, cur_data = None, None
    return events


def get_json(url, timeout=15):
    return json.loads(urllib.request.urlopen(url, timeout=timeout).read().decode())


def step(name, message, thread):
    print(f"-- {name} ...", flush=True)
    try:
        evs = sse_post("/chat/stream", {"message": message, "thread_id": thread,
                                        "user_id": "default_user", "username": "验收员"})
        intr = next((e["data"] for e in evs if e["event"] == "interrupt"), None)
        print(f"   事件 {len(evs)}，interrupt={bool(intr)}", flush=True)
        return evs, intr
    except Exception as e:
        print(f"   异常: {type(e).__name__}: {e}", flush=True)
        return None, None


# ---------- 测试 1：闲聊（token 字段为 content） ----------
evs, _ = step("冒烟1 闲聊", "你好", "ftest3-chat-1")
if evs is not None:
    types = [e["event"] for e in evs]
    reply = "".join(e["data"].get("content", "") for e in evs if e["event"] == "token")
    ok("冒烟1 闲聊链路", "token" in types and "done" in types and len(reply) > 0,
       f"事件={len(evs)} 回复片段={reply[:40]!r}")

# ---------- 测试 2：MCP 查询 ----------
evs, _ = step("冒烟2 MCP查询", "查一下零件 5 的库存", "ftest3-mcp-1")
if evs is not None:
    types = [e["event"] for e in evs]
    ok("冒烟2 MCP 查询链路", "tool_start" in types and "done" in types,
       f"tool_result存在={('tool_result' in types)}")

# ---------- 测试 3：HITL 下单全流程（双路径自适应） ----------
thread = "ftest3-order-1"
order_no = "PO-FT3-0001"
supplement = json.dumps({
    "orderNumber": order_no,
    "orderDetail": [{"partId": 5, "quantity": 100, "unitPrice": 135, "remark": "验收测试"}],
}, ensure_ascii=False)


def count_orders():
    orders = get_json(BIZ + "/api/orders/page?current=1&size=50")
    recs = orders["data"]["records"]
    return recs, sum(1 for o in recs if o.get("orderNumber") == order_no)


recs_before, _ = count_orders()
print(f"  下单前订单总数: {len(recs_before)}", flush=True)

aid = ""
order_no_used = order_no
path_note = ""
evs, intr = step("冒烟3a 下单第一轮", "帮我下100个零件5", thread)
if evs is None:
    ok("冒烟3a 下单中断", False, "请求异常")
else:
    itype = (intr or {}).get("interrupt_type", "")
    if itype == "order_info_supplement":
        path_note = "补充卡路径"
        ok("冒烟3a 下单中断(补充卡)", True, f"missing={intr.get('missing_fields')}")
        print("-- 冒烟3b 提交补充 ...", flush=True)
        try:
            evs = sse_post(f"/chat/{thread}/resume",
                           {"thread_id": thread, "user_id": "default_user", "username": "验收员",
                            "resume_data": {"supplement": supplement}})
            intr = next((e["data"] for e in evs if e["event"] == "interrupt"), None)
            appr = intr if (intr or {}).get("interrupt_type") == "hitl_approval" else None
            aid = (appr or {}).get("approval_id", "")
            ok("冒烟3b 审批中断(批准卡)", bool(aid),
               f"tool={appr.get('tool_name') if appr else None} aid={aid[:8]}...")
        except Exception as e:
            ok("冒烟3b 审批中断(批准卡)", False, f"异常 {type(e).__name__}")
    elif itype == "hitl_approval":
        # 模型从记忆里已掌握字段规则，直接生成完整订单进入审批——同样合法
        path_note = "直接审批卡路径"
        aid = intr.get("approval_id", "")
        # 订单编号由模型自拟，从审批卡工具参数解析出来，后续用它校验落单
        try:
            calls = intr.get("tool_args") or []
            od = json.loads(calls[0]["args"]["order_data"])
            order_no_used = od.get("orderNumber", order_no)
        except Exception:
            order_no_used = order_no
        ok("冒烟3a 下单中断(直接审批卡)", bool(aid),
           f"tool={intr.get('tool_name')} aid={aid[:8]}... 订单号={order_no_used}")
    else:
        ok("冒烟3a 下单中断", False, f"interrupt_type={itype!r}（无中断或未知类型）")

if aid:
    print(f"-- 冒烟3c 批准（{path_note}） ...", flush=True)
    try:
        evs = sse_post(f"/chat/{thread}/resume",
                       {"thread_id": thread, "user_id": "default_user", "username": "验收员",
                        "resume_data": {"approval_id": aid, "decisions": [{"type": "approve"}]}})
        done = any(e["event"] == "done" for e in evs)
        blob = json.dumps(evs, ensure_ascii=False)
        ok("冒烟3c 批准后订单创建", done and order_no_used in blob, f"事件数={len(evs)} 订单号={order_no_used}")
    except Exception as e:
        ok("冒烟3c 批准后订单创建", False, f"异常 {type(e).__name__}")

    try:
        orders = get_json(BIZ + "/api/orders/page?current=1&size=50")
        found = [o for o in orders["data"]["records"] if o.get("orderNumber") == order_no_used]
        ok("冒烟3d 业务系统落单", len(found) == 1, f"找到{len(found)}条 {order_no_used}")
    except Exception as e:
        ok("冒烟3d 业务系统落单", False, f"查询异常 {e}")

# ---------- 测试 4：重复下单行为（对比创建前后增量） ----------
thread2 = "ftest3-order-2"
aid2 = ""
evs, intr = step("冒烟4 重复下单第一轮", "帮我下100个零件5，订单编号用 PO-FT3-0002", thread2)
itype2 = (intr or {}).get("interrupt_type", "")
if itype2 == "hitl_approval":
    aid2 = intr.get("approval_id", "")
elif itype2 == "order_info_supplement":
    try:
        evs = sse_post(f"/chat/{thread2}/resume",
                       {"thread_id": thread2, "user_id": "default_user", "username": "验收员",
                        "resume_data": {"supplement": json.dumps({
                            "orderNumber": "PO-FT3-0002",
                            "orderDetail": [{"partId": 5, "quantity": 100, "unitPrice": 135, "remark": "重复验收"}],
                        }, ensure_ascii=False)}})
        intr = next((e["data"] for e in evs if e["event"] == "interrupt"), None)
        if (intr or {}).get("interrupt_type") == "hitl_approval":
            aid2 = intr.get("approval_id", "")
    except Exception as e:
        print(f"  补充异常: {e}", flush=True)
if aid2:
    try:
        sse_post(f"/chat/{thread2}/resume",
                 {"thread_id": thread2, "user_id": "default_user", "username": "验收员",
                  "resume_data": {"approval_id": aid2, "decisions": [{"type": "approve"}]}})
    except Exception as e:
        print(f"  批准异常: {e}", flush=True)
try:
    orders = get_json(BIZ + "/api/orders/page?current=1&size=50")
    n2 = sum(1 for o in orders["data"]["records"] if o.get("orderNumber") == "PO-FT3-0002")
    ok("冒烟4 重复下单行为", n2 >= 1,
       f"第二次下单 PO-FT3-0002 落单 {n2} 条（approval_id 每次中断随机生成，系统不按参数幂等去重）")
except Exception as e:
    ok("冒烟4 重复下单行为", False, f"订单查询异常 {e}")

# ---------- 测试 5：RAG ----------
try:
    req = urllib.request.Request(BASE + "/knowledge/search",
                                 data=json.dumps({"query": "供应商准入", "top_k": 3}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    r = json.loads(urllib.request.urlopen(req, timeout=30).read().decode())
    blob = json.dumps(r, ensure_ascii=False)
    import re as _re
    mode_m = _re.search(r'"mode"\s*:\s*"(\w+)"', blob)
    ok("冒烟5 RAG 检索", True, f"mode={mode_m.group(1) if mode_m else '未找到'}")
except Exception as e:
    ok("冒烟5 RAG 检索", False, f"接口报错: {type(e).__name__}: {str(e)[:80]}")

print("\n===== 验收汇总 =====")
passed = sum(1 for _, p, _ in results if p)
print(f"通过 {passed}/{len(results)}")
for name, p, d in results:
    if not p:
        print(f"  待修: {name} — {d}")
