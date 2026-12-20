# 沙箱专用镜像：预装图表依赖，运行期完全离线可用
#
# 背景：沙箱容器以 --read-only + seccomp 加固创建，且没有外网出口，
# matplotlib/numpy 无法在运行期安装（pip 连不上 PyPI）。docker 模式下
# 要让 generate_chart 产出 PNG，必须把依赖打进镜像。
#
# 构建（在 agent-service 目录执行）：
#   docker build -t procure-sandbox:latest -f deploy/sandbox.Dockerfile deploy
#
# 启用：.env 里设置 SANDBOX_IMAGE=procure-sandbox:latest，重启 web_main。
# 未构建该镜像时系统照常启动（自动回退 python:3.11-slim），只是图表工具不可用。

FROM python:3.11-slim

# 中文字体：charts 的标题/轴标签全是中文，slim 镜像没有任何 CJK 字体，
# matplotlib 会把所有汉字画成方块。fonts-noto-cjk 提供 "Noto Sans CJK SC"。
# 必须在 pip install matplotlib 之前安装，保证首次构建字体缓存时收录 CJK。
RUN (sed -i 's|deb.debian.org|mirrors.tuna.tsinghua.edu.cn|g' /etc/apt/sources.list.d/debian.sources 2>/dev/null || true) \
    && (sed -i 's|deb.debian.org|mirrors.tuna.tsinghua.edu.cn|g' /etc/apt/sources.list 2>/dev/null || true) \
    && apt-get update \
    && apt-get install -y --no-install-recommends fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir -i https://pypi.tuna.tsinghua.edu.cn/simple matplotlib numpy
