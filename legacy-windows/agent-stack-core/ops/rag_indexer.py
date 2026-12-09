"""Event-driven, CPU-only automatic incremental RAG indexing for approved roots."""
from __future__ import annotations

import json
import logging
import signal
import subprocess
import sys
import time
from pathlib import Path

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "rag"))
from local_rag import IGNORED_PARTS, SENSITIVE_NAMES, TEXT_EXTENSIONS, index_semantic_workspace  # noqa: E402
from watch_state import claim_due, complete, is_indexing, is_known, mark_dirty, recover_interrupted_claims  # noqa: E402

NODE = Path(r"C:\Program Files\nodejs\node.exe")
POLICY = PROJECT / "security" / "workspace-policy.json"
POLICY_CHECK = PROJECT / "security" / "workspace-policy.mjs"
STATE_ROOT = Path(r"F:\AI\AgentStack\rag")
LOGS = Path(r"F:\AI\AgentStack\logs")
DEBOUNCE_SECONDS = 20.0
MAXIMUM_DELAY_SECONDS = 120.0


def approved_roots() -> list[Path]:
    policy = json.loads(POLICY.read_text(encoding="utf-8-sig"))
    if policy.get("schema") != 2 or policy.get("allowCommands") is not False:
        raise RuntimeError("invalid workspace policy")
    roots: list[Path] = []
    for raw in policy.get("ragRoots", []):
        root = Path(raw)
        checked = subprocess.run([str(NODE), str(POLICY_CHECK), "--check-rag-root", str(root)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if checked.returncode or not root.is_dir():
            raise RuntimeError("workspace policy contains an invalid root")
        roots.append(root.resolve())
    return roots


def indexable(root: Path, raw: str) -> bool:
    path = Path(raw)
    try:
        relative = path.resolve(strict=False).relative_to(root)
    except ValueError:
        return False
    name = path.name.lower()
    return path.suffix.lower() in TEXT_EXTENSIONS and not any(part.lower() in IGNORED_PARTS for part in relative.parts) and name not in SENSITIVE_NAMES and name != ".env" and not name.startswith(".env.")


class RootHandler(FileSystemEventHandler):
    def __init__(self, root: Path) -> None:
        self.root = root

    def on_any_event(self, event: FileSystemEvent) -> None:
        if event.is_directory or event.event_type not in {"created", "modified", "deleted", "moved"}:
            return
        # Windows can report a file attribute event while this very process is
        # reading it.  The current scan already includes that content; ignore
        # only `modified` events during an owned index.  Creation/deletion/move
        # still mark the root dirty for a follow-up incremental pass.
        if event.event_type == "modified" and is_indexing(self.root):
            return
        paths = [event.src_path]
        destination = getattr(event, "dest_path", None)
        if destination:
            paths.append(destination)
        if any(indexable(self.root, path) for path in paths):
            mark_dirty(self.root)


def main() -> int:
    LOGS.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=LOGS / "rag-indexer.log", level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    roots = approved_roots()
    recovered = recover_interrupted_claims()
    # New roots need one first pass even if no file changes after they are
    # registered. Existing roots retain their incremental state.
    for root in roots:
        if not is_known(root):
            mark_dirty(root)
    observer = Observer()
    for root in roots:
        observer.schedule(RootHandler(root), str(root), recursive=True)
    stopped = False
    def stop(*_args: object) -> None:
        nonlocal stopped
        stopped = True
    signal.signal(signal.SIGTERM, stop); signal.signal(signal.SIGINT, stop)
    observer.start()
    logging.info("RAG watcher started roots=%s debounce=%ss maximum_delay=%ss recovered=%s", len(roots), DEBOUNCE_SECONDS, MAXIMUM_DELAY_SECONDS, recovered)
    try:
        while not stopped:
            for root in roots:
                claimed = claim_due(root, DEBOUNCE_SECONDS, MAXIMUM_DELAY_SECONDS)
                if claimed is None:
                    continue
                try:
                    result = index_semantic_workspace(root, STATE_ROOT)
                    complete(root, claimed, result=result)
                    logging.info("RAG indexed root=%s result=%s", root, result)
                except Exception as error:
                    complete(root, claimed, error=str(error))
                    logging.exception("RAG indexing failed root=%s", root)
            time.sleep(.25)
    finally:
        observer.stop(); observer.join(timeout=10)
        logging.info("RAG watcher stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
