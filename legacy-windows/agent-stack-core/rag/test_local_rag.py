from pathlib import Path
from tempfile import TemporaryDirectory
from local_rag import index_workspace, search

with TemporaryDirectory() as raw:
    root = Path(raw) / "workspace"; root.mkdir()
    state = Path(raw) / "state"
    (root / "notes.md").write_text("Il router automatico mantiene un solo modello GPU attivo.", encoding="utf-8")
    (root / "ignore.bin").write_bytes(b"no")
    assert index_workspace(root, state)["documents"] == 1
    hits = search(root, state, "modello GPU")
    assert hits and hits[0]["path"] == "notes.md", hits
    assert index_workspace(root, state)["unchanged"] == 1
print("local_rag PASS")
