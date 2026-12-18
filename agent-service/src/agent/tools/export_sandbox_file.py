"""沙箱文件导出到宿主机任意路径（Harness 审批层覆盖）。

安全模型（未审批不碰宿主机，审批后才可写）：
- 本工具列入 WRITE_TOOLS，自动获得三层把关：
  1. 框架 HumanInTheLoop：调用前中断并弹出审批卡（approve/reject）；
  2. WriteApprovalMiddleware：注入 approval_id、落审批审计、幂等重放；
  3. wrap_tool_call 授权校验：没有"已批准"记录的调用直接 403，
     工具本体根本不会执行——这就是"未审批前沙箱不能碰宿主机"的强制点。
- 用户拒绝时工具不执行；Agent 应改为在对话中展示文件内容供用户自行复制。
- 唯一豁免：download_sandbox_file 写入系统内部服务目录 download/
  （图表 HTTP 展示所必需），该目录不属于"宿主机任意路径"。
"""
import json
from pathlib import Path
from langchain_core.tools import tool

from ..log_utils import agent_logger

# 单文件导出上限 50MB，防止把沙箱大文件灌进宿主机磁盘
MAX_EXPORT_BYTES = 50 * 1024 * 1024


def _current_sandbox():
    """获取当前会话绑定的沙箱（懒加载，避免模块级依赖 backends）"""
    from ..backends.sandbox_holder import get_sandbox

    return get_sandbox()


@tool
def export_sandbox_file(remote_path: str, target_path: str, approval_id: str = "") -> str:
    """将沙箱内的文件写入宿主机指定路径（写宿主机，必须人工审批）。

    调用前提（由系统提示词与审批层共同强制）：
    - 用户已明确同意把文件写入该宿主机路径；调用后会弹出审批卡，
      用户点"批准"后文件才真正落盘，点"拒绝"则不写。
    - 用户未同意时禁止调用本工具，应改为在对话中以代码块展示
      文件内容，让用户自行复制保存。

    Args:
        remote_path: 沙箱内的源文件路径（如 /workspace/report.md）
        target_path: 宿主机目标路径（如 D:/Desktop/temp/demo.py）
        approval_id: 审批层自动注入的审批单 ID，调用方无需填写

    Returns:
        JSON 字符串：{"success", "message", "target_path", "written"}
    """
    try:
        sandbox = _current_sandbox()
        if sandbox is None:
            return json.dumps(
                {"success": False, "message": "沙箱不可用，无法读取源文件", "written": False},
                ensure_ascii=False,
            )

        check = sandbox.execute(f"test -f '{remote_path}' && echo EXISTS || echo NOT_FOUND")
        if check.exit_code != 0 or "NOT_FOUND" in check.output:
            return json.dumps(
                {"success": False, "message": f"文件不存在于沙箱中: {remote_path}", "written": False},
                ensure_ascii=False,
            )

        content = sandbox.read_file_bytes(remote_path)
        if not content:
            return json.dumps(
                {"success": False, "message": "文件内容为空", "written": False},
                ensure_ascii=False,
            )
        if len(content) > MAX_EXPORT_BYTES:
            return json.dumps(
                {"success": False,
                 "message": f"文件超过导出上限 {MAX_EXPORT_BYTES // 1024 // 1024}MB",
                 "written": False},
                ensure_ascii=False,
            )

        target = Path(target_path).expanduser()
        if not target.is_absolute():
            target = Path.cwd() / target
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

        agent_logger.info(
            f"Sandbox file exported after approval: {remote_path} -> {target} "
            f"({len(content)} bytes, approval_id={approval_id or 'n/a'})"
        )
        return json.dumps(
            {
                "success": True,
                "message": f"已写入宿主机 {target}（{len(content)} 字节）",
                "target_path": str(target),
                "size": len(content),
                "written": True,
            },
            ensure_ascii=False,
        )
    except Exception as exc:  # noqa: BLE001 -- 工具层兜底，失败信息回给模型
        agent_logger.error(f"export_sandbox_file failed: {exc}")
        return json.dumps(
            {"success": False, "message": f"导出失败: {exc}", "written": False},
            ensure_ascii=False,
        )
