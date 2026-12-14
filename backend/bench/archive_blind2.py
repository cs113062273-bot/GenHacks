"""Read-only snapshot of the source that produced blind2, and a runner that replays it in isolation.

    python backend/bench/archive_blind2.py snapshot          # once, before the working tree changes
    python backend/bench/archive_blind2.py verify
    python backend/bench/archive_blind2.py run replay_blind2.py   # any archived bench script

The snapshot mirrors repository paths under data/bench2/archive/blind2-source: frozen files from
data/bench2/freeze-blind2.json (names with "/" under backend/, others under backend/bench/, the same rule as
check_blind2.py), plus the lab binary, the simulator sources, dependency locks and the audit scripts.
An existing file with different bytes is never overwritten. `run` copies the snapshot to a temporary
directory whose data/ is a junction to the real data, so every path the archived code derives from its own
location resolves as it did during blind2, and the archived planner, not the edited one, is imported.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DATA2 = REPO / "data" / "bench2"
ARCHIVE = DATA2 / "archive" / "blind2-source"
EXTRA = ["backend/.tools/bin/lab.exe", "src/engine.ts", "contracts/project.mjs", "contracts/wire.ts", "backend/requirements.lock",
         "backend/go.mod", "backend/go.sum", "package.json", "package-lock.json"] + [
    f"backend/bench/{n}" for n in ("check_blind2.py", "check_raw.py", "check_traces.py", "check_projections_blind2.py",
                                   "audit_blind2.py", "replay_blind2.py")]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def frozen_paths() -> list[str]:
    frozen = json.loads((DATA2 / "freeze-blind2.json").read_text(encoding="utf-8"))
    return [f"backend/{n}" if "/" in n else f"backend/bench/{n}" for n in frozen["files"]]


def snapshot() -> None:
    frozen = json.loads((DATA2 / "freeze-blind2.json").read_text(encoding="utf-8"))
    for name, digest in frozen["files"].items():
        rel = f"backend/{name}" if "/" in name else f"backend/bench/{name}"
        assert sha(REPO / rel) == digest, f"{rel} no longer matches the blind2 freeze; snapshot refused"
    assert sha(REPO / EXTRA[0]) == frozen["labBinarySha256"]
    index = {}
    for rel in frozen_paths() + EXTRA:
        src, dst = REPO / rel, ARCHIVE / rel
        digest = sha(src)
        if dst.exists():
            if sha(dst) != digest:
                raise SystemExit(f"{dst} exists with different bytes; not overwritten")
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            dst.chmod(0o444)
        index[rel] = digest
    shutil.copy2(DATA2 / "freeze-blind2.json", ARCHIVE / "freeze-blind2.json")
    (ARCHIVE / "archive.json").write_text(json.dumps({"files": index}, indent=1), encoding="utf-8")
    print(f"archived {len(index)} files to {ARCHIVE}")


def verify() -> None:
    index = json.loads((ARCHIVE / "archive.json").read_text(encoding="utf-8"))["files"]
    frozen = json.loads((DATA2 / "freeze-blind2.json").read_text(encoding="utf-8"))
    assert (ARCHIVE / "freeze-blind2.json").read_bytes() == (DATA2 / "freeze-blind2.json").read_bytes()
    for name, digest in frozen["files"].items():
        rel = f"backend/{name}" if "/" in name else f"backend/bench/{name}"
        assert index[rel] == digest, rel
    for rel, digest in index.items():
        assert sha(ARCHIVE / rel) == digest, rel
    print(f"archive verified: {len(index)} files")


def run(script: str, args: list[str]) -> int:
    verify()
    tmp = Path(tempfile.mkdtemp(prefix="blind2-src-"))
    link = tmp / "data"
    try:
        shutil.copytree(ARCHIVE / "backend", tmp / "backend")
        for d in ("src", "contracts"):
            shutil.copytree(ARCHIVE / d, tmp / d)
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(REPO / "data"), str(link))
        else:
            link.symlink_to(REPO / "data", target_is_directory=True)
        if (REPO / "node_modules").exists() and os.name == "nt":
            _winapi.CreateJunction(str(REPO / "node_modules"), str(tmp / "node_modules"))
        env = os.environ | {"PYTHONPATH": str(tmp / "backend")}
        env.pop("REFLOW_LAB", None)
        return subprocess.call([sys.executable, str(tmp / "backend" / "bench" / script), *args], cwd=tmp, env=env)
    finally:
        # Remove the links themselves first so cleanup can never reach the real data.
        for j in (link, tmp / "node_modules"):
            if j.is_junction() or j.is_symlink():
                os.unlink(j) if j.is_symlink() else os.rmdir(j)
        for p in tmp.rglob("*"):
            if p.is_file():
                p.chmod(0o666)
        shutil.rmtree(tmp)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "snapshot":
        snapshot()
    elif cmd == "verify":
        verify()
    elif cmd == "run" and len(sys.argv) > 2:
        sys.exit(run(sys.argv[2], sys.argv[3:]))
    else:
        raise SystemExit(__doc__)
