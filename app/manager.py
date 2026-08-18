"""会话管理器。

负责：端口分配、会话的创建 / 查询 / 删除。所有会话存放在内存中。
"""
from __future__ import annotations

import threading
import uuid
from typing import Dict, List, Optional

from .session import ReverseShellSession


class SessionManager:
    def __init__(
        self,
        listen_host: str,
        advertise_host: str,
        port_min: int,
        port_max: int,
    ) -> None:
        self.listen_host = listen_host
        self.advertise_host = advertise_host
        self.port_min = port_min
        self.port_max = port_max
        self._sessions: Dict[str, ReverseShellSession] = {}
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- 端口分配
    def _allocate_port(self) -> int:
        used = {s.port for s in self._sessions.values()}
        for port in range(self.port_min, self.port_max + 1):
            if port not in used:
                return port
        raise RuntimeError("端口池已用尽，请先删除部分会话")

    # ---------------------------------------------------------------- 创建
    def create(self, session_id: Optional[str] = None) -> ReverseShellSession:
        with self._lock:
            sid = session_id or uuid.uuid4().hex[:12]
            if sid in self._sessions:
                return self._sessions[sid]  # 幂等：已存在直接返回
            port = self._allocate_port()
            session = ReverseShellSession(sid, self.listen_host, port, self.advertise_host)
            try:
                session.start_listener()
            except OSError as e:
                raise RuntimeError(f"无法监听端口 {port}: {e}") from e
            self._sessions[sid] = session
        session._disconnect_cb = self._on_disconnect
        return session

    # ---------------------------------------------------------------- 查询
    def get(self, session_id: str) -> Optional[ReverseShellSession]:
        return self._sessions.get(session_id)

    def list(self) -> List[ReverseShellSession]:
        return list(self._sessions.values())

    # ---------------------------------------------------------------- 删除
    def close(self, session_id: str) -> bool:
        with self._lock:
            session = self._sessions.pop(session_id, None)
        if session:
            session.close()
            return True
        return False

    def close_all(self) -> int:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for s in sessions:
            s.close()
        return len(sessions)

    # ---------------------------------------------------------------- 回调
    def _on_disconnect(self, session: ReverseShellSession) -> None:
        """目标断开连接时触发。

        默认仅更新状态（connected=False）。如需自动清理，可在此删除会话并释放端口。
        """
        pass
