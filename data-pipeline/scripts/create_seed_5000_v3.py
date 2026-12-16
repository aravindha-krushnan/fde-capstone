"""Create a 5,000 transaction revision of the evidence-rich synthetic seed.

The 1,000 transaction baseline and evidence-v2 seed remain unchanged. This
revision appends 4,000 deterministic transactions and their device events.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import random
import shutil
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "data-pipeline"))

from data_pipeline.bronze.schema import TRANSACTION_FIELDS
from data_pipeline.bronze.manifest import verify_manifest, write_manifest
from data_scripts_generator.profiles import Profile
from data_scripts_generator.records import build_device_events, make_transaction

DEFAULT_BASE = ROOT / "seed_data" / "seed-small-evidence-v2"
DEFAULT_OUTPUT = ROOT / "seed_data" / "seed-small-evidence-v3-5000"
BASE_TRANSACTION_COUNT = 1_000
TOTAL_TRANSACTION_COUNT = 5_000
ADDED_FRAUD_COUNT = 1_200
AS_OF = "2026-12-14T12:00:00Z"
EXTENSION_SEED = 5_000


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _read_transactions(source_dir: Path) -> list[dict[str, Any]]:
    with (source_dir / "transactions.csv").open(newline="", encoding="utf-8") as file:
        csv_rows = list(csv.DictReader(file))
    rows = csv_rows + _read_jsonl(source_dir / "transactions.jsonl")
    return sorted(rows, key=lambda row: row["txn_id"])


def _write_transactions(source_dir: Path, rows: list[dict[str, Any]]) -> None:
    ordered = sorted(rows, key=lambda row: row["txn_id"])
    csv_count = len(ordered) // 2
    with (source_dir / "transactions.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=TRANSACTION_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(ordered[:csv_count])
    (source_dir / "transactions.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in ordered[csv_count:]),
        encoding="utf-8",
        newline="\n",
    )


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in rows),
        encoding="utf-8",
        newline="\n",
    )


def _added_transactions() -> list[dict[str, Any]]:
    profile = Profile(
        transactions=TOTAL_TRANSACTION_COUNT - BASE_TRANSACTION_COUNT,
        ring_count=ADDED_FRAUD_COUNT // 100,
        ring_members_per_ring=100,
        disputes=0,
        complaints=0,
        device_events=TOTAL_TRANSACTION_COUNT - BASE_TRANSACTION_COUNT,
        evidence_documents=0,
        policies=0,
    )
    rng = random.Random(EXTENSION_SEED)
    rows: list[dict[str, Any]] = []
    for offset in range(profile.transactions):
        row = make_transaction(offset, profile, rng, _parse_as_of(AS_OF))
        transaction_number = BASE_TRANSACTION_COUNT + offset + 1
        txn_id = f"TXN-{transaction_number:07d}"
        row["txn_id"] = txn_id
        row["idempotency_key"] = txn_id
        # The baseline already owns RING-001 through RING-003.
        if offset < ADDED_FRAUD_COUNT:
            row["gt_ring_id"] = f"RING-{4 + offset // 100:03d}"
        # Keep this revision's card identities distinct from the baseline, while
        # retaining repeated cards within the added transactions for grouping.
        old_card_number = int(row["card_token"].rsplit("-", 1)[1])
        row["card_token"] = f"CARD-TOKEN-{1_000 + old_card_number:07d}"
        rows.append(row)
    return rows


def _parse_as_of(value: str):
    from datetime import datetime

    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _revise_seed(seed_dir: Path) -> None:
    source_dir = seed_dir / "source"
    base_rows = _read_transactions(source_dir)
    if len(base_rows) != BASE_TRANSACTION_COUNT:
        raise ValueError(f"Evidence-v2 seed must contain {BASE_TRANSACTION_COUNT} transactions.")
    if sum(int(row["gt_fraud"]) for row in base_rows) != 300:
        raise ValueError("Evidence-v2 seed fraud labels do not match the expected baseline.")

    additions = _added_transactions()
    rows = base_rows + additions
    if len(rows) != TOTAL_TRANSACTION_COUNT:
        raise RuntimeError("Generated transaction count is incorrect.")
    fraud_count = sum(int(row["gt_fraud"]) for row in rows)
    if fraud_count != 1_500:
        raise RuntimeError(f"Generated fraud count is incorrect: {fraud_count}.")
    _write_transactions(source_dir, rows)

    device_events = _read_jsonl(source_dir / "device_events.jsonl")
    new_events = build_device_events(additions, len(additions), random.Random(EXTENSION_SEED + 1))
    for offset, event in enumerate(new_events, start=BASE_TRANSACTION_COUNT + 1):
        event["event_id"] = f"DEV-{offset:08d}"
    _write_jsonl(source_dir / "device_events.jsonl", device_events + new_events)

    manifest_path = seed_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest.update(
        {
            "profile": "small-5000",
            "seed": 42,
            "base_seed": 42,
            "extension_seed": EXTENSION_SEED,
            "as_of": AS_OF,
            "generator_version": "0.2.0",
            "revision": "transactions-5000-v3",
            "revision_notes": (
                "Extends evidence-v2 with 4,000 deterministic synthetic transactions: "
                "1,200 fraud labels across 12 additional 100-transaction rings and "
                "2,800 legitimate labels. Retains the existing 50 disputes, 100 "
                "complaints, evidence records, policies, and their original links."
            ),
        }
    )
    manifest["counts"].update(
        {
            "transactions": TOTAL_TRANSACTION_COUNT,
            "transactions_csv": TOTAL_TRANSACTION_COUNT // 2,
            "transactions_jsonl": TOTAL_TRANSACTION_COUNT // 2,
            "fraud_rings": 15,
            "ring_members_per_ring": 100,
            "device_events": TOTAL_TRANSACTION_COUNT,
        }
    )
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")


def create_seed_5000_v3(base_seed: Path = DEFAULT_BASE, output_seed: Path = DEFAULT_OUTPUT) -> Path:
    base_seed = Path(base_seed).resolve()
    output_seed = Path(output_seed).resolve()
    if not base_seed.is_dir():
        raise FileNotFoundError("Base evidence-v2 seed directory does not exist.")
    if output_seed.exists():
        raise FileExistsError(f"Refusing to overwrite seed revision: {output_seed}")
    if output_seed == base_seed or base_seed in output_seed.parents:
        raise ValueError("Output seed must not be inside the base seed directory.")
    problems = verify_manifest(base_seed)
    if problems:
        raise ValueError("Base seed does not match its manifest: " + "; ".join(problems[:5]))
    base_manifest_hash = _sha256(base_seed / "bronze_manifest.json")
    output_seed.parent.mkdir(parents=True, exist_ok=True)
    staging_root = output_seed.parent / f".{output_seed.name}.staging"
    if staging_root.exists():
        raise FileExistsError(f"Refusing to reuse a seed staging directory: {staging_root}")
    staging_root.mkdir()
    staged_seed = staging_root / output_seed.name
    try:
        shutil.copytree(base_seed, staged_seed)
        _revise_seed(staged_seed)
        (staged_seed / "bronze_manifest.json").unlink()
        write_manifest(staged_seed)
        problems = verify_manifest(staged_seed)
        if problems:
            raise RuntimeError("Generated seed revision does not match its manifest: " + "; ".join(problems[:5]))
        if _sha256(base_seed / "bronze_manifest.json") != base_manifest_hash:
            raise RuntimeError("Base seed changed while the new revision was created.")
        os.replace(staged_seed, output_seed)
    finally:
        shutil.rmtree(staging_root, ignore_errors=True)
    return output_seed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-seed", type=Path, default=DEFAULT_BASE)
    parser.add_argument("--output-seed", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    output = create_seed_5000_v3(args.base_seed, args.output_seed)
    print(f"Created 5,000 transaction seed revision at {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
