"""Atomic shared dirty-state for the RAG watcher and MCP process."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from filelock import FileLock

STATE_PATH = Path(r"F:\AI\AgentStack\state\rag-indexer.json")
LOCK_PATH = STATE_PATH.with_suffix(".lock")


def key(workspace: Path) -> str:
    return str(workspace.resolve()).lower()


def _read() -> dict[str, Any]:
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        return data if data.get("schema") == 1 and isinstance(data.get("roots"), dict) else {"schema": 1, "roots": {}}
    except FileNotFoundError:
        return {"schema": 1, "roots": {}}


def _write(data: dict[str, Any]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    data["updated_unix"] = time.time()
    temporary = STATE_PATH.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, STATE_PATH)


def mark_dirty(workspace: Path) -> None:
    now = time.time()
    with FileLock(str(LOCK_PATH), timeout=10):
        state = _read(); roots = state["roots"]; entry = roots.setdefault(key(workspace), {})
        entry.setdefault("first_change_unix", now)
        entry.update(dirty=True, last_change_unix=now, event_count=int(entry.get("event_count", 0)) + 1)
        _write(state)


def claim_due(workspace: Path, debounce_seconds: float, maximum_delay_seconds: float) -> float | None:
    now = time.time()
    with FileLock(str(LOCK_PATH), timeout=10):
        state = _read(); entry = state["roots"].get(key(workspace), {})
        if not entry.get("dirty") or entry.get("indexing"):
            return None
        first = float(entry.get("first_change_unix", now)); last = float(entry.get("last_change_unix", now))
        if now - last < debounce_seconds and now - first < maximum_delay_seconds:
            return None
        entry["indexing"] = True; state["roots"][key(workspace)] = entry; _write(state)
        return last


def claim_for_search(workspace: Path) -> tuple[bool, bool, float | None]:
    """Return (claimed, another_indexer_active, last_change)."""
    with FileLock(str(LOCK_PATH), timeout=10):
        state = _read(); entry = state["roots"].get(key(workspace), {})
        if not entry.get("dirty"):
            return False, False, None
        if entry.get("indexing"):
            return False, True, float(entry.get("last_change_unix", 0))
        entry["indexing"] = True; state["roots"][key(workspace)] = entry; _write(state)
        return True, False, float(entry.get("last_change_unix", 0))


def complete(workspace: Path, claimed_last_change: float | None, result: dict[str, Any] | None = None, error: str | None = None) -> None:
    now = time.time()
    with FileLock(str(LOCK_PATH), timeout=10):
        state = _read(); entry = state["roots"].setdefault(key(workspace), {})
        entry["indexing"] = False; entry["last_index_unix"] = now
        if error:
            entry["last_error"] = error[:500]
        else:
            entry.pop("last_error", None); entry["last_result"] = result or {}
        # Do not clear a new save that arrived while indexing.
        if claimed_last_change is not None and float(entry.get("last_change_unix", 0)) <= claimed_last_change:
            entry.update(dirty=False, event_count=0)
            entry.pop("first_change_unix", None)
        elif entry.get("dirty"):
            # A new save arrived during indexing.  It starts a new debounce
            # window, preventing repeated immediate indexing after the 120 s cap.
            entry["first_change_unix"] = now
        _write(state)


def is_dirty(workspace: Path) -> bool:
    with FileLock(str(LOCK_PATH), timeout=10):
        return bool(_read()["roots"].get(key(workspace), {}).get("dirty"))


def is_indexing(workspace: Path) -> bool:
    with FileLock(str(LOCK_PATH), timeout=10):
        return bool(_read()["roots"].get(key(workspace), {}).get("indexing"))


def recover_interrupted_claims() -> int:
    """On watcher restart, make an interrupted index eligible again exactly once."""
    recovered = 0
    with FileLock(str(LOCK_PATH), timeout=10):
        state = _read()
        for entry in state["roots"].values():
            if entry.get("indexing"):
                entry.update(indexing=False, dirty=True, first_change_unix=time.time())
                recovered += 1
        if recovered:
            _write(state)
    return recovered


def is_known(workspace: Path) -> bool:
    """Whether a root has ever been registered by the automatic watcher."""
    with FileLock(str(LOCK_PATH), timeout=10):
        return key(workspace) in _read().get("roots", {})
