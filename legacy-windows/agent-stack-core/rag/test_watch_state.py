from pathlib import Path
from tempfile import TemporaryDirectory
import time

import watch_state

with TemporaryDirectory() as raw:
    root = Path(raw) / "workspace"; root.mkdir()
    watch_state.STATE_PATH = Path(raw) / "state.json"
    watch_state.LOCK_PATH = Path(raw) / "state.lock"
    watch_state.mark_dirty(root)
    assert watch_state.claim_due(root, debounce_seconds=60, maximum_delay_seconds=120) is None
    claimed = watch_state.claim_due(root, debounce_seconds=0, maximum_delay_seconds=120)
    assert claimed is not None
    watch_state.complete(root, claimed, result={"embedded": 1})
    assert not watch_state.is_dirty(root)
    watch_state.mark_dirty(root)
    claimed = watch_state.claim_due(root, debounce_seconds=0, maximum_delay_seconds=120)
    assert claimed is not None
    time.sleep(.01); watch_state.mark_dirty(root)
    watch_state.complete(root, claimed, result={"embedded": 1})
    assert watch_state.is_dirty(root)
print("watch_state PASS")
