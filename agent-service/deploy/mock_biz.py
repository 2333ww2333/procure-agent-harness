"""模拟业务系统（Mock Biz）HTTP 服务
监听 :8081，为 src/mcp_server 提供与真实业务系统完全一致的 HTTP 接口形状。
零第三方依赖（纯标准库），数据内置在文件里，重启即复位。

启动：uv run python -m deploy.mock_biz
"""
import json
import math
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

HOST = "0.0.0.0"
PORT = 8081

SUPPLIERS = [
    {"id": 1, "supplierCode": "SUP001", "name": "宏远摩配", "contactPerson": "张宏", "phone": "13800000001", "address": "广州市白云区摩配城A12", "creditRating": "A", "status": 1},
    {"id": 2, "supplierCode": "SUP002", "name": "渝州零部件", "contactPerson": "李渝", "phone": "13800000002", "address": "重庆市巴南区车配产业园", "creditRating": "A", "status": 1},
    {"id": 3, "supplierCode": "SUP003", "name": "浙东传动", "contactPerson": "王浙", "phone": "13800000003", "address": "宁波市慈溪传动件市场B7", "creditRating": "BBB", "status": 1},
    {"id": 4, "supplierCode": "SUP004", "name": "粤东车灯", "contactPerson": "陈粤", "phone": "13800000004", "address": "东莞市车灯配件城C3", "creditRating": "BB", "status": 1},
    {"id": 5, "supplierCode": "SUP005", "name": "北方减震", "contactPerson": "赵北", "phone": "13800000005", "address": "天津市北辰减震器厂", "creditRating": "A", "status": 1},
]

PARTS = [
    {"id": 1, "partCode": "P-CHAIN-520", "name": "链条", "model": "520H", "specification": "120节", "unit": "条", "purchasePrice": 45.0, "suggestedRetailPrice": 78.0, "stockWarningValue": 100, "supplierId": 3, "category": "传动系统", "description": "摩托车传动链条"},
    {"id": 2, "partCode": "P-SPARK-D8", "name": "火花塞", "model": "D8EA", "specification": "标准型", "unit": "个", "purchasePrice": 12.5, "suggestedRetailPrice": 25.0, "stockWarningValue": 200, "supplierId": 1, "category": "电气系统", "description": "点火火花塞"},
    {"id": 3, "partCode": "P-BRAKE-D1", "name": "刹车片", "model": "BD-101", "specification": "前碟", "unit": "套", "purchasePrice": 28.0, "suggestedRetailPrice": 55.0, "stockWarningValue": 150, "supplierId": 2, "category": "制动系统", "description": "前碟刹车片"},
    {"id": 4, "partCode": "P-OILF-C1", "name": "机油滤芯", "model": "OF-204", "specification": "通用", "unit": "个", "purchasePrice": 9.8, "suggestedRetailPrice": 20.0, "stockWarningValue": 300, "supplierId": 1, "category": "发动机系统", "description": "机油滤清器"},
    {"id": 5, "partCode": "P-TIRE-17", "name": "轮胎", "model": "TR-17", "specification": "17寸", "unit": "条", "purchasePrice": 135.0, "suggestedRetailPrice": 230.0, "stockWarningValue": 80, "supplierId": 2, "category": "行走系统", "description": "真空胎"},
    {"id": 6, "partCode": "P-BATT-12", "name": "蓄电池", "model": "BT-12V", "specification": "12V7Ah", "unit": "个", "purchasePrice": 88.0, "suggestedRetailPrice": 150.0, "stockWarningValue": 60, "supplierId": 4, "category": "电气系统", "description": "免维护蓄电池"},
    {"id": 7, "partCode": "P-SHOK-A2", "name": "减震器", "model": "SA-A2", "specification": "后减", "unit": "对", "purchasePrice": 156.0, "suggestedRetailPrice": 260.0, "stockWarningValue": 50, "supplierId": 5, "category": "行走系统", "description": "后减震器总成"},
    {"id": 8, "partCode": "P-SPKT-43", "name": "链轮", "model": "SK-43T", "specification": "43齿", "unit": "个", "purchasePrice": 32.0, "suggestedRetailPrice": 60.0, "stockWarningValue": 120, "supplierId": 3, "category": "传动系统", "description": "后链轮"},
    {"id": 9, "partCode": "P-CLUT-3D", "name": "离合器片", "model": "CL-3D", "specification": "3片装", "unit": "套", "purchasePrice": 66.0, "suggestedRetailPrice": 110.0, "stockWarningValue": 90, "supplierId": 3, "category": "传动系统", "description": "摩擦片三片装"},
    {"id": 10, "partCode": "P-METER-L5", "name": "仪表总成", "model": "MT-L5", "specification": "液晶", "unit": "个", "purchasePrice": 118.0, "suggestedRetailPrice": 198.0, "stockWarningValue": 40, "supplierId": 4, "category": "电气系统", "description": "液晶仪表盘"},
]

INVENTORY = [
    {"id": 1, "partId": 1, "currentQuantity": 320, "safetyStock": 100, "warehouseLocation": "A区-01"},
    {"id": 2, "partId": 2, "currentQuantity": 95, "safetyStock": 200, "warehouseLocation": "A区-02"},
    {"id": 3, "partId": 3, "currentQuantity": 180, "safetyStock": 150, "warehouseLocation": "B区-01"},
    {"id": 4, "partId": 4, "currentQuantity": 260, "safetyStock": 300, "warehouseLocation": "B区-02"},
    {"id": 5, "partId": 5, "currentQuantity": 110, "safetyStock": 80, "warehouseLocation": "C区-01"},
    {"id": 6, "partId": 6, "currentQuantity": 45, "safetyStock": 60, "warehouseLocation": "C区-02"},
    {"id": 7, "partId": 7, "currentQuantity": 70, "safetyStock": 50, "warehouseLocation": "D区-01"},
    {"id": 8, "partId": 8, "currentQuantity": 210, "safetyStock": 120, "warehouseLocation": "D区-02"},
    {"id": 9, "partId": 9, "currentQuantity": 88, "safetyStock": 90, "warehouseLocation": "E区-01"},
    {"id": 10, "partId": 10, "currentQuantity": 30, "safetyStock": 40, "warehouseLocation": "E区-02"},
]

ORDERS = [
    {"id": 1, "orderNumber": "PO20260101001", "totalAmount": 12750.0, "status": 4, "remark": "示例订单-已完成", "createTime": "2026-01-01 10:00:00",
     "orderDetail": [{"id": 1, "orderId": 1, "partId": 1, "quantity": 250, "unitPrice": 45.0, "remark": "链条补货"}]},
    {"id": 2, "orderNumber": "PO20260102001", "totalAmount": 1187.5, "status": 0, "remark": "示例订单-待审核", "createTime": "2026-01-02 14:30:00",
     "orderDetail": [{"id": 2, "orderId": 2, "partId": 2, "quantity": 95, "unitPrice": 12.5, "remark": "火花塞补货"}]},
]

_next_id = {"order": 3, "detail": 3, "part": 11, "supplier": 6}
_lock = threading.Lock()


def ok(data, message="ok"):
    return {"code": 200, "message": message, "data": data}


def err(code, message):
    return {"code": code, "message": message, "data": None}


def part_of(part_id):
    for p in PARTS:
        if p["id"] == part_id:
            return p
    return None


def supplier_of(supplier_id):
    for s in SUPPLIERS:
        if s["id"] == supplier_id:
            return s
    return None


def inv_with_detail(inv):
    item = dict(inv)
    item["partDetail"] = part_of(inv["partId"])
    return item


def paginate(items, q):
    try:
        current = max(1, int((q.get("current") or ["1"])[0]))
        size = max(1, int((q.get("size") or ["10"])[0]))
    except ValueError:
        current, size = 1, 10
    total = len(items)
    pages = max(1, math.ceil(total / size))
    start = (current - 1) * size
    return {
        "records": items[start:start + size],
        "total": total, "current": current, "size": size, "pages": pages,
    }


def fuzzy_by(items, field, keyword):
    return [i for i in items if keyword.lower() in str(i.get(field, "")).lower()]


def q_first(q, key):
    return (q.get(key) or [None])[0]


class Handler(BaseHTTPRequestHandler):

    def _send(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _route(self):
        parsed = urlparse(self.path)
        return parsed.path, parse_qs(parsed.query)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except json.JSONDecodeError:
            return {}

    def do_GET(self):
        path, q = self._route()

        # ---- 零件 ----
        m = re_fullmatch(r"/api/parts/get/(\d+)", path)
        if m:
            p = part_of(int(m.group(1)))
            self._send(ok(p) if p else err(404, "零件不存在"))
            return
        if path == "/api/parts/search":
            self._send(ok(fuzzy_by(PARTS, "name", q_first(q, "name") or "")))
            return
        m = re_fullmatch(r"/api/parts/supplier/(\d+)", path)
        if m:
            sid = int(m.group(1))
            self._send(ok([p for p in PARTS if p["supplierId"] == sid]))
            return
        if path == "/api/parts/page":
            items = PARTS
            name = q_first(q, "name")
            category = q_first(q, "category")
            supplier_id = q_first(q, "supplierId")
            if name:
                items = fuzzy_by(items, "name", name)
            if category:
                items = [p for p in items if p["category"] == category]
            if supplier_id:
                items = [p for p in items if p["supplierId"] == int(supplier_id)]
            self._send(ok(paginate(items, q)))
            return

        # ---- 供应商 ----
        if path == "/api/suppliers/search":
            self._send(ok(fuzzy_by(SUPPLIERS, "name", q_first(q, "name") or "")))
            return
        if path == "/api/suppliers/page":
            self._send(ok(paginate(SUPPLIERS, q)))
            return
        m = re_fullmatch(r"/api/suppliers/get/(\d+)", path)
        if m:
            s = supplier_of(int(m.group(1)))
            self._send(ok(s) if s else err(404, "供应商不存在"))
            return

        # ---- 库存 ----
        if path == "/api/inventory/warning":
            low = [inv_with_detail(i) for i in INVENTORY if i["currentQuantity"] < i["safetyStock"]]
            self._send(ok(low))
            return
        if path == "/api/inventory/page":
            items = [inv_with_detail(i) for i in INVENTORY]
            part_name = q_first(q, "partName")
            location = q_first(q, "warehouseLocation")
            if part_name:
                items = [i for i in items if i["partDetail"] and part_name.lower() in i["partDetail"]["name"].lower()]
            if location:
                items = [i for i in items if location.lower() in str(i["warehouseLocation"]).lower()]
            self._send(ok(paginate(items, q)))
            return
        if path == "/api/inventory/check":
            total_value = sum(
                i["currentQuantity"] * (part_of(i["partId"]) or {}).get("purchasePrice", 0)
                for i in INVENTORY
            )
            self._send(ok({
                "totalSku": len(INVENTORY),
                "warningCount": sum(1 for i in INVENTORY if i["currentQuantity"] < i["safetyStock"]),
                "totalQuantity": sum(i["currentQuantity"] for i in INVENTORY),
                "totalValue": round(total_value, 2),
            }))
            return
        m = re_fullmatch(r"/api/inventory/get/(\d+)", path)
        if m:
            iid = int(m.group(1))
            inv = next((i for i in INVENTORY if i["id"] == iid), None)
            self._send(ok(inv_with_detail(inv)) if inv else err(404, "库存记录不存在"))
            return

        # ---- 订单 ----
        if path == "/api/orders/page":
            items = sorted(ORDERS, key=lambda o: o["id"], reverse=True)
            self._send(ok(paginate(items, q)))
            return
        m = re_fullmatch(r"/api/orders/get/(\d+)", path)
        if m:
            o = next((o for o in ORDERS if o["id"] == int(m.group(1))), None)
            self._send(ok(o) if o else err(404, "订单不存在"))
            return
        if path == "/api/orders/search-details":
            part_name = q_first(q, "partName")
            result = []
            for o in ORDERS:
                for d in o.get("orderDetail", []):
                    p = part_of(d.get("partId", 0))
                    if part_name and p and part_name.lower() not in p["name"].lower():
                        continue
                    row = dict(d)
                    row["orderNumber"] = o["orderNumber"]
                    row["partName"] = p["name"] if p else None
                    result.append(row)
            self._send(ok(result))
            return
        if path == "/api/orders/statistics":
            by_status = {}
            for o in ORDERS:
                by_status[str(o["status"])] = by_status.get(str(o["status"]), 0) + 1
            self._send(ok({
                "totalOrders": len(ORDERS),
                "totalAmount": round(sum(o["totalAmount"] for o in ORDERS), 2),
                "statusCount": by_status,
            }))
            return

        if path == "/health":
            self._send(ok({"status": "up"}))
            return
        self._send(err(404, f"未知路径: {path}"))

    def do_POST(self):
        path, q = self._route()
        body = self._body()

        if path == "/api/parts/create":
            with _lock:
                p = {"id": _next_id["part"], **body}
                PARTS.append(p)
                _next_id["part"] += 1
            self._send(ok(p, "零件创建成功"))
            return
        if path == "/api/suppliers/create":
            with _lock:
                s = {"id": _next_id["supplier"], **body}
                SUPPLIERS.append(s)
                _next_id["supplier"] += 1
            self._send(ok(s, "供应商创建成功"))
            return

        if path == "/api/inventory/inbound":
            part_id, quantity = _int_pair(body, q)
            if part_id is None:
                self._send(err(400, "partId/quantity 参数缺失或非法"))
                return
            with _lock:
                inv = next((i for i in INVENTORY if i["partId"] == part_id), None)
                if inv is None:
                    self._send(err(404, "该零件没有库存记录"))
                    return
                inv["currentQuantity"] += quantity
            self._send(ok(inv_with_detail(inv), "入库成功"))
            return
        if path == "/api/inventory/outbound":
            part_id, quantity = _int_pair(body, q)
            if part_id is None:
                self._send(err(400, "partId/quantity 参数缺失或非法"))
                return
            with _lock:
                inv = next((i for i in INVENTORY if i["partId"] == part_id), None)
                if inv is None:
                    self._send(err(404, "该零件没有库存记录"))
                    return
                if inv["currentQuantity"] < quantity:
                    self._send(err(400, f"库存不足：当前 {inv['currentQuantity']}，申请出库 {quantity}"))
                    return
                inv["currentQuantity"] -= quantity
            self._send(ok(inv_with_detail(inv), "出库成功"))
            return

        if path == "/api/orders/create":
            if not body.get("orderNumber"):
                self._send(err(400, "orderNumber 必填"))
                return
            with _lock:
                o = {
                    "id": _next_id["order"],
                    "orderNumber": body["orderNumber"],
                    "totalAmount": body.get("totalAmount", 0),
                    "status": body.get("status", 0),
                    "remark": body.get("remark", ""),
                    "createTime": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "orderDetail": [],
                }
                for d in body.get("orderDetail") or []:
                    o["orderDetail"].append({"id": _next_id["detail"], "orderId": o["id"], **d})
                    _next_id["detail"] += 1
                ORDERS.append(o)
                _next_id["order"] += 1
            self._send(ok(o, "订单创建成功"))
            return
        self._send(err(404, f"未知写路径: {path}"))

    def do_PUT(self):
        path, _ = self._route()
        body = self._body()
        m = re_fullmatch(r"/api/orders/update/(\d+)", path)
        if m:
            oid = int(m.group(1))
            with _lock:
                o = next((o for o in ORDERS if o["id"] == oid), None)
                if o is None:
                    self._send(err(404, "订单不存在"))
                    return
                for k in ("totalAmount", "status", "remark"):
                    if k in body:
                        o[k] = body[k]
            self._send(ok(o, "订单更新成功"))
            return
        self._send(err(404, f"未知写路径: {path}"))

    def log_message(self, fmt, *args):
        pass  # 关闭逐请求日志，保持控制台干净


def re_fullmatch(pattern, path):
    import re as _re
    return _re.fullmatch(pattern, path)


def _int_pair(body, q):
    """从 body(JSON) 或 query 里取 partId/quantity，都合法返回 (int, int)，否则 (None, None)"""
    try:
        part_id = int(body.get("partId") or q_first(q, "partId"))
        quantity = int(body.get("quantity") or q_first(q, "quantity"))
        return part_id, quantity
    except (TypeError, ValueError):
        return None, None


def main():
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"mock-biz listening on http://0.0.0.0:{PORT}")
    print("接口：/api/parts/* /api/suppliers/* /api/inventory/* /api/orders/* /health")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("mock-biz stopped")


if __name__ == "__main__":
    main()
