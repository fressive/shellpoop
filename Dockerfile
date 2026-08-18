# ShellPoop —— 反弹 shell 管理器（REST API + WebUI）
# 基于 uv 官方镜像，携带 Python 3.12 与 uv。
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

WORKDIR /app

# 先复制依赖清单以利用层缓存。
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

# 再复制应用源码。
COPY app ./app

EXPOSE 8000
CMD ["uv", "run", "shellpoop"]
