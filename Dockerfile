# ShellPoop —— 反弹 shell 管理器（REST API + WebUI）
# 基于 uv 官方镜像，携带 Python 3.12 与 uv。
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

WORKDIR /app

# 先复制依赖清单以利用层缓存：第一层只装第三方依赖，
# 项目本身（app/）必须存在才能正确打进 wheel，放到第二层安装。
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

# 再复制应用源码并安装项目本体。
COPY app ./app
RUN uv sync --frozen --no-dev

EXPOSE 8000
CMD ["uv", "run", "shellpoop"]
