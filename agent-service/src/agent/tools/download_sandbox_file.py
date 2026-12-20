"""
沙箱文件下载工具（Harness — 从当前会话沙箱提取文件）
从沙箱中下载文件到宿主机 download/ 目录，供用户通过 HTTP 访问。

工作原理：
1. 通过 sandbox_holder 获取**当前会话绑定的沙箱**（严禁按容器名猜测：
   暖池里同时存在多个 procure-sandbox-* 容器，按名字找会连到别人的容器，
   表现为"文件明明生成了却下载不到"）
2. 使用 read_file_bytes 读取容器内文件（base64 传输，支持二进制）
3. 解码并写入宿主机 download 目录
4. 返回 HTTP 下载链接

支持的文件类型：
- 图表 PNG/JPG（generate_chart 生成）
- 分析报告 MD/HTML
- 数据文件 CSV/JSON
- 任意沙箱内生成的文件
"""
import shutil
from pathlib import Path
from langchain_core.tools import tool

from ..log_utils import agent_logger

DOWNLOAD_DIR = Path(__file__).parent.parent.parent / "download"


def _current_sandbox():
    """获取当前会话绑定的沙箱（懒加载，避免与 10 章 backends 形成模块级依赖）"""
    from ..backends.sandbox_holder import get_sandbox

    return get_sandbox()


@tool
def download_sandbox_file(remote_path: str, filename: str = "") -> str:
    """从沙箱中下载文件到宿主机，生成 HTTP 下载链接。

    工作原理：
    - 通过当前会话绑定的沙箱读取文件（支持文本和二进制）
    - 保存到宿主机 download 目录
    - 返回 HTTP 下载链接

    Args:
        remote_path: 沙箱内的文件路径（如 /workspace/report.md, /tmp/chart.png）
        filename: 下载后的文件名（默认使用原文件名）

    Returns:
        下载链接和本地路径，或错误信息
    """
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)

    if not filename:
        filename = Path(remote_path).name

    # === 方式1：从当前会话沙箱下载 ===
    sandbox = _current_sandbox()
    if sandbox is not None:
        try:
            # 检查文件是否存在
            check = sandbox.execute(f"test -f '{remote_path}' && echo EXISTS || echo NOT_FOUND")
            if check.exit_code != 0 or "NOT_FOUND" in check.output:
                return f"文件不存在于沙箱中: {remote_path}"

            file_size = len(sandbox.read_file_bytes(remote_path))
            content = sandbox.read_file_bytes(remote_path)

            if not content:
                return f"文件内容为空: {remote_path}"

            # 写入下载目录
            target = DOWNLOAD_DIR / filename
            target.write_bytes(content)

            download_url = f"http://localhost:8000/api/download/{filename}"
            agent_logger.info(
                f"File downloaded from sandbox: {remote_path} -> {target} ({len(content)} bytes)"
            )
            return (
                f" 文件已从沙箱下载!\n"
                f"沙箱路径: {remote_path}\n"
                f"文件大小: {file_size / 1024:.1f} KB\n"
                f"下载链接: {download_url}\n"
                f"本地路径: {target}"
            )

        except Exception as e:
            agent_logger.error(f"Sandbox download error: {e}")
            # 回退到本地文件检查

    # === 方式2：回退到本地文件（开发模式 / 沙箱不可用）===
    source = Path(remote_path)
    if source.exists():
        if source.is_dir():
            return f"路径是目录而非文件: {remote_path}"

        target = DOWNLOAD_DIR / filename
        shutil.copy2(source, target)

        download_url = f"http://localhost:8000/api/download/{filename}"
        agent_logger.info(f"File downloaded (local fallback): {source} -> {target}")
        return (
            f" 文件已下载!\n"
            f"路径: {remote_path}\n"
            f"文件大小: {source.stat().st_size / 1024:.1f} KB\n"
            f"下载链接: {download_url}\n"
            f"本地路径: {target}\n"
            f"(注: 沙箱不可用，使用本地文件)"
        )

    return (
        f"文件下载失败:\n"
        f"- 沙箱路径: {remote_path}\n"
        f"- 沙箱状态: {'可用' if sandbox is not None else '不可用'}\n"
        f"- 本地文件: {'不存在' if not source.exists() else '存在'}\n"
        f"请确认文件已在沙箱中生成。"
    )


@tool
def list_sandbox_files(path: str = "/workspace") -> str:
    """列出沙箱内指定目录的文件。

    Args:
        path: 沙箱内的目录路径（默认 /workspace）

    Returns:
        文件列表
    """
    sandbox = _current_sandbox()
    if sandbox is None:
        return "沙箱不可用"

    try:
        result = sandbox.execute(f"ls -lah '{path}'")
        output = result.output or ""
        return f"沙箱目录 {path}:\n{output}" if output.strip() else f"目录为空: {path}"
    except Exception as e:
        return f"列出目录失败: {e}"
