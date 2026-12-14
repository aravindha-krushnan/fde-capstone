"""Bronze layer: raw source files, recorded with SHA-256 hashes.

Bronze files are never edited after they are written. Ingest records a
manifest of every file under the run's source directory. Later ingests
verify the files against that manifest and fail closed if any file was
changed, removed, or added.
"""

import hashlib
import json
from pathlib import Path
from typing import Any

MANIFEST_NAME = "bronze_manifest.json"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_manifest(source_dir: Path) -> list[dict[str, Any]]:
    """Hash every file under source_dir, sorted by relative path."""
    return [
        {
            "path": path.relative_to(source_dir).as_posix(),
            "sha256": _sha256(path),
            "bytes": path.stat().st_size,
        }
        for path in sorted(p for p in source_dir.rglob("*") if p.is_file())
    ]


def write_manifest(run_dir: Path) -> Path:
    """Record the manifest for run_dir/source. Refuses to overwrite an existing one."""
    manifest_path = run_dir / MANIFEST_NAME
    if manifest_path.exists():
        raise FileExistsError(f"Bronze manifest already exists: {manifest_path}")
    payload = {
        "layer": "bronze",
        "files": build_manifest(run_dir / "source"),
    }
    manifest_path.write_text(
        json.dumps(payload, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return manifest_path


def verify_manifest(run_dir: Path) -> list[str]:
    """Return a list of problems; an empty list means bronze matches its manifest."""
    manifest_path = run_dir / MANIFEST_NAME
    recorded = {
        entry["path"]: entry
        for entry in json.loads(manifest_path.read_text(encoding="utf-8"))["files"]
    }
    current = {entry["path"]: entry for entry in build_manifest(run_dir / "source")}

    problems = []
    for path in sorted(recorded.keys() | current.keys()):
        if path not in current:
            problems.append(f"missing: {path}")
        elif path not in recorded:
            problems.append(f"added: {path}")
        elif current[path]["sha256"] != recorded[path]["sha256"]:
            problems.append(f"changed: {path}")
    return problems
