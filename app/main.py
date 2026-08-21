"""ShellPoop —— REST API 主入口。

统一的 `/shell` REST 资源，覆盖：创建、查询、执行命令、删除。

    POST   /shell           创建（分配一个反弹 shell 端口）
    PUT    /shell/{id}      创建（指定 id，幂等；即 CREATE 语义）
    GET    /shell           列出所有 shell（含连接状态）
    GET    /shell/{id}      查询单个 shell 的状态
    POST   /shell/{id}/exec 向 shell 发送命令并返回输出
    DELETE /shell/{id}      删除/关闭 shell

另有兼容别名：
    GET    /status          等价于 GET /shell
"""
from __future__ import annotations

import asyncio
import secrets
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import settings
from .manager import SessionManager

manager = SessionManager(
    listen_host=settings.listen_host,
    advertise_host=settings.advertise_host,
    port_min=settings.port_min,
    port_max=settings.port_max,
)

app = FastAPI(title="ShellPoop", version="0.1.0", description="Reverse shell manager (REST API)")

# 允许 WebUI 从其它端口/域名跨域访问，便于二次开发。
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------- 认证
# 未配置 SHELLPOOP_API_KEY 时认证自动关闭，所有请求放行（向后兼容）。
# 启用后，受保护路径需在请求头携带密钥：
#   Authorization: Bearer <key>    或    X-API-Key: <key>
_PUBLIC_PATHS = {"/", "/login", "/auth"}


@app.middleware("http")
async def require_api_key(request: Request, call_next):
    if not settings.api_key:
        return await call_next(request)
    # CORS 预检 / 静态资源 / WebUI 页面 / 登录及状态接口放行
    if request.method == "OPTIONS":
        return await call_next(request)
    if request.url.path.startswith("/static") or request.url.path in _PUBLIC_PATHS:
        return await call_next(request)

    auth_header = request.headers.get("Authorization", "")
    key = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
    if not key:
        key = request.headers.get("X-API-Key", "").strip()
    if key and secrets.compare_digest(key, settings.api_key):
        return await call_next(request)
    return JSONResponse(
        status_code=401,
        content={"detail": "无效或缺失的 API 密钥"},
        headers={"WWW-Authenticate": "Bearer"},
    )


class LoginBody(BaseModel):
    api_key: str


@app.post("/login")
def login(body: LoginBody):
    """校验用户提交的 API 密钥（供 WebUI 登录页调用）。"""
    if not settings.api_key:
        return {"ok": True, "auth": False}
    if secrets.compare_digest(body.api_key, settings.api_key):
        return {"ok": True, "auth": True}
    raise HTTPException(status_code=401, detail="无效的 API 密钥")


@app.get("/auth")
def auth_status():
    """查询服务是否启用了 API 密钥认证。"""
    return {"auth": bool(settings.api_key), "scheme": "Bearer"}


# ---------------------------------------------------------------- 请求模型
class CreateBody(BaseModel):
    """可选：创建时自定义部分字段。"""
    note: str | None = None


class ExecBody(BaseModel):
    cmd: str
    timeout: float = 5.0


# ---------------------------------------------------------------- 创建
@app.post("/shell", status_code=201)
def create_shell(body: CreateBody | None = None):
    """创建新的反弹 shell 会话，返回可用的 ip:port。"""
    try:
        session = manager.create()
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e))
    data = session.to_dict()
    data["note"] = body.note if body else None
    return data


@app.put("/shell/{session_id}", status_code=201)
def create_shell_named(session_id: str):
    """以显式 id 创建会话（CREATE 语义，幂等：已存在则直接返回）。"""
    existing = manager.get(session_id)
    if existing:
        return existing.to_dict()
    try:
        session = manager.create(session_id=session_id)
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e))
    return session.to_dict()


# ---------------------------------------------------------------- 查询
@app.get("/shell")
def list_shells():
    """列出所有 shell 会话及聚合状态。"""
    sessions = manager.list()
    return {
        "total": len(sessions),
        "connected": sum(1 for s in sessions if s.connected),
        "shells": [s.to_dict() for s in sessions],
    }


@app.get("/shell/{session_id}")
def get_shell(session_id: str):
    """查询单个 shell 的状态。"""
    s = manager.get(session_id)
    if not s:
        raise HTTPException(status_code=404, detail="shell not found")
    return s.to_dict()


# ---------------------------------------------------------------- 执行命令
@app.post("/shell/{session_id}/exec")
async def exec_command(session_id: str, body: ExecBody):
    """向 shell 发送一条命令并等待输出返回。

    这是一个“请求-响应”式交互：发送命令后持续读取输出，直到输出静默
    超过约 0.4s 或达到 `timeout`。适合脚本调用；需要持续交互可轮询
    GET /shell/{id}/output。
    """
    session = manager.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="shell not found")
    if not session.connected:
        raise HTTPException(status_code=409, detail="shell not connected")
    try:
        session.send_command(body.cmd)
    except ConnectionError as e:
        raise HTTPException(status_code=409, detail=str(e))
    output = await _collect_output(session, body.timeout)
    return {"session_id": session_id, "cmd": body.cmd, "output": output}


@app.get("/shell/{session_id}/output")
async def drain_output(session_id: str, idle: float = 0.4):
    """读取 shell 当前待处理的输出（不发送命令）。

    用于持续交互：每轮读取“自上次读取以来新到的输出”。若当前没有新数据，
    会等待至多 `idle` 秒。
    """
    session = manager.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="shell not found")
    if not session.connected:
        raise HTTPException(status_code=409, detail="shell not connected")
    output = await _collect_output(session, timeout=idle)
    return {"session_id": session_id, "output": output}


# ---------------------------------------------------------------- 交互模式（WebSocket）
@app.websocket("/shell/{session_id}/ws")
async def shell_ws(websocket: WebSocket, session_id: str, key: str = ""):
    """交互模式：浏览器 ↔ 反弹 shell 的双向字节桥。

    浏览器（xterm.js）的按键原样写入目标，目标的输出原样推回，支持 TUI
    （claude / vim / htop 等，前提是目标侧有 PTY，见 payloads 中的 socat 变体）。
    与 REST /exec、/output 共用同一输出缓冲：前端开启交互模式后应停止轮询，
    否则两边会争抢输出。认证通过 `?key=` 查询参数（浏览器 WebSocket 无法
    自定义 Header，HTTP 中间件也不覆盖 WebSocket，故在此单独校验）。
    """
    if settings.api_key and not (key and secrets.compare_digest(key, settings.api_key)):
        await websocket.close(code=4401)
        return
    session = manager.get(session_id)
    if not session:
        await websocket.close(code=4404)
        return
    await websocket.accept()

    async def pump_output() -> None:
        try:
            while True:
                data = await asyncio.to_thread(session.read_available, 0.5)
                if data:
                    await websocket.send_bytes(data)
                elif not session.connected:
                    await websocket.send_bytes("\r\n\x1b[33m[目标已断开连接]\x1b[0m\r\n".encode())
                    await websocket.close()
                    return
        except Exception:
            pass  # WebSocket 已关闭或发送失败：静默结束

    pump = asyncio.create_task(pump_output())
    try:
        while True:
            text = await websocket.receive_text()
            try:
                session.send(text.encode())
            except ConnectionError:
                await websocket.send_bytes("\r\n\x1b[31m[连接已断开，无法发送]\x1b[0m\r\n".encode())
                break
    except WebSocketDisconnect:
        pass
    finally:
        pump.cancel()
        try:
            await websocket.close()
        except Exception:
            pass


# ---------------------------------------------------------------- 删除
@app.delete("/shell/{session_id}")
def delete_shell(session_id: str):
    """删除并关闭一个 shell 会话，释放其端口。"""
    if not manager.close(session_id):
        raise HTTPException(status_code=404, detail="shell not found")
    return {"ok": True, "deleted": session_id}


# ---------------------------------------------------------------- 兼容别名
@app.get("/status")
def status_alias():
    """兼容别名：等价于 GET /shell。"""
    return list_shells()


# ---------------------------------------------------------------- 工具
async def _collect_output(session, timeout: float, idle: float = 0.4) -> str:
    """读取输出，直到输出静默超过 idle 秒或累计超时 timeout 秒。返回 UTF-8 字符串。"""
    loop = asyncio.get_event_loop()
    deadline = loop.time() + timeout
    collected = bytearray()
    last_data: float | None = None

    while True:
        chunk = await asyncio.to_thread(session.read_available, 0.2)
        now = loop.time()
        if chunk:
            collected += chunk
            last_data = now
        elif last_data is not None and (now - last_data) >= idle:
            break
        if now >= deadline:
            break
    return bytes(collected).decode(errors="replace")


# ---------------------------------------------------------------- WebUI
_STATIC_DIR = Path(__file__).resolve().parent / "static"


@app.get("/")
def index():
    return FileResponse(_STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=_STATIC_DIR), name="static")


def main() -> None:
    """CLI 入口：`shellpoop` 启动服务。"""
    import uvicorn

    auth = f"已启用 (SHELLPOOP_API_KEY)" if settings.api_key else "未启用（无需认证）"
    print(
        f"[ShellPoop] REST API + WebUI 已启动: "
        f"http://{settings.http_host}:{settings.http_port}  "
        f"(advertise ip={settings.advertise_host}, 端口池 {settings.port_min}-{settings.port_max}, 认证: {auth})"
    )
    uvicorn.run("app.main:app", host=settings.http_host, port=settings.http_port)
