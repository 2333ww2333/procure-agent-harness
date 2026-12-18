# -*- coding: utf-8 -*-
"""verify_tools.py：验证 MCP 工具链端到端可用。

前置：mock_biz(:8081) 与 mcp_server(:9000) 已启动。
运行：cd agent-service && uv run python scripts/verify_tools.py
预期输出：MCP 工具加载数量: 23，且真实调用 inventory_page 返回库存数据。
"""
import asyncio
import os

os.environ.setdefault("PYTHONUTF8", "1")

# 让 scripts/ 下的脚本也能 import src 包（按 pyproject 所在目录定位）
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.agent.tools.mcp_client import load_mcp_tools  # noqa: E402


async def main():
    tools = await load_mcp_tools()
    print(f"MCP 工具加载数量: {len(tools)}（预期 23）")
    for t in tools:
        print(" -", t.name)
    target = next((t for t in tools if t.name == "inventory_page"), None)
    if target is None:
        print("未找到 inventory_page 工具！")
        return
    print("真实调用 inventory_page(current=1, size=2) ...")
    result = await target.ainvoke({"current": 1, "size": 2})
    text = str(result)
    if '"code": 200' in text or "200" in text:
        print("调用成功，返回片段:")
        print(text[:200])
    else:
        print(f"调用异常返回: {text[:200]}")


if __name__ == "__main__":
    asyncio.run(main())
