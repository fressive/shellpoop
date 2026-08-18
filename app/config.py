"""全局配置。

所有配置项都通过 `.env` 文件或环境变量配置。优先级：已存在的环境变量
> `.env` 文件 > 内置默认值。

`.env` 文件放在项目根目录（与 pyproject.toml 同级），参见根目录的 `.env.example`。
"""
from __future__ import annotations

import os
import socket
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# 加载项目根目录下的 .env（不存在则静默跳过；不覆盖已存在的环境变量）
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(_PROJECT_ROOT / ".env", override=False)


def _detect_local_ip() -> str:
    """探测本机在局域网中的主 IP。

    通过向一个外部地址建立 UDP 连接（并不真正发包）来获取路由选择后的
    本地 IP；失败时退回 127.0.0.1。
    """
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
        finally:
            s.close()
    except OSError:
        return "127.0.0.1"


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class Settings:
    # HTTP 服务监听地址（WebUI 和 REST API 在这里提供服务）
    http_host: str = _env("SHELLPOOP_HOST", "0.0.0.0")
    http_port: int = int(_env("SHELLPOOP_PORT", "8000"))

    # 反弹 shell 监听端口池的范围
    listen_host: str = _env("SHELLPOOP_LISTEN_HOST", "0.0.0.0")
    port_min: int = int(_env("SHELLPOOP_PORT_MIN", "20000"))
    port_max: int = int(_env("SHELLPOOP_PORT_MAX", "21000"))

    # 返回给客户端 / 目标使用的“广告 IP”。
    # 默认自动探测本机 IP；如果服务器有公网 IP 或处于 NAT 之后，请显式设置。
    advertise_host: str = _env("SHELLPOOP_ADVERTISE_HOST", "") or _detect_local_ip()

    # 交互超时相关（秒）
    session_keepalive: int = int(_env("SHELLPOOP_SESSION_KEEPALIVE", "3600"))

    # API 密钥认证
    # 留空则不启用认证（默认）；设置后所有 API 请求需在 Header 中携带
    # `Authorization: Bearer <key>` 或 `X-API-Key: <key>`。
    api_key: str = _env("SHELLPOOP_API_KEY", "")


settings = Settings()
