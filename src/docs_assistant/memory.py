"""In-process window memory (n8n "Simple Memory" / memoryBufferWindow)."""
from __future__ import annotations

import threading
from collections import OrderedDict, deque


class WindowMemory:
    """Keeps the last ``k`` user/assistant exchanges per session key."""

    def __init__(self, k: int = 5, max_sessions: int = 1000) -> None:
        self.k = k
        self.max_sessions = max_sessions  # oldest session is dropped beyond this
        self._store: OrderedDict[str, deque] = OrderedDict()
        self._lock = threading.Lock()

    def history(self, session_id: str | None) -> list[dict]:
        if not session_id:
            return []
        with self._lock:
            pairs = list(self._store.get(str(session_id), ()))
        msgs: list[dict] = []
        for user, assistant in pairs:
            msgs.append({"role": "user", "content": user})
            msgs.append({"role": "assistant", "content": assistant})
        return msgs

    def save(self, session_id: str | None, user: str, assistant: str) -> None:
        if not session_id:
            return
        with self._lock:
            sid = str(session_id)
            self._store.setdefault(sid, deque(maxlen=self.k)).append((user, assistant))
            self._store.move_to_end(sid)
            while len(self._store) > self.max_sessions:
                self._store.popitem(last=False)

    def clear(self, session_id: str | None = None) -> None:
        with self._lock:
            if session_id is None:
                self._store.clear()
            else:
                self._store.pop(str(session_id), None)
