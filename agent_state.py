"""Persistent LangGraph state. Raw Gemini messages retain tool thought signatures."""

import operator
import json
import os
import tempfile
from pathlib import Path
from typing import Annotated, TypedDict
from threading import RLock

try:
    import fcntl
except ImportError:
    fcntl = None

_state_lock = RLock()


class AgentState(TypedDict, total=False):
    messages: Annotated[list[dict], operator.add]
    tool_memory: dict  # Tool arguments, results, timestamps and catalog revision.
    used_tools: dict  # Per-turn limits; reset for each new customer message.
    tool_rounds: int
    pending_visit: dict | None
    last_visit_submission: dict | None
    last_channel_event: str  # Retry marker for a durable channel task.
    last_channel_reply: str
    turn_images: list[dict]  # Verified photo attachments for the current completed answer.


def _read_sessions(path):
    path = Path(path)
    if not path.exists():
        return {"sessions": {}}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("sessions"), dict):
        raise ValueError("Agent state file is invalid; existing data was not overwritten.")
    return data


def _load_state(path, session_id):
    state = _read_sessions(path)["sessions"].get(session_id, {})
    if not isinstance(state, dict):
        raise ValueError("Saved session state is invalid.")
    return state


def _save_state(path, session_id, state):
    """Atomically save session memory after a completed turn; no checkpoints."""
    path = Path(path)
    data = _read_sessions(path)
    if state is None:
        data["sessions"].pop(session_id, None)
    else:
        data["sessions"][session_id] = state
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         suffix=".tmp", delete=False) as file:
            temporary = Path(file.name)
            json.dump(data, file, ensure_ascii=False, indent=2)
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def load_state(path, session_id):
    import config
    if config.DATA_STORE == "firestore":
        from cloud_store import load_session
        return load_session(session_id)
    with _state_lock:
        return _load_state(path, session_id)


def save_state(path, session_id, state):
    import config
    if config.DATA_STORE == "firestore":
        from cloud_store import save_session
        return save_session(session_id, state)
    # Serialize file updates from different browser-session worker threads.
    with _state_lock:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.with_suffix(path.suffix + ".lock").open("a") as lock:
            if fcntl is not None:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                _save_state(path, session_id, state)
            finally:
                if fcntl is not None:
                    fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
