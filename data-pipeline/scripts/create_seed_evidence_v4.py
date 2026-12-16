"""Create the customer-name revision of the 5,000 transaction seed.

Revision "customer-names-v4" adds a synthetic customer name to every complaint:
the EML From display name, a greeting, and a sign-off. Complaint text otherwise
stays as it was. Transactions, labels, disputes, evidence, policies and device
events are copied byte for byte, so the transaction-level split (split_v2) keeps
the same assignments.

The base seed (seed-small-evidence-v3-5000) is not changed. The output has its
own manifest, and its manifest hash differs from the base, so split files bound
to the base seed do not verify against this revision. See docs/seed_names_v4.md.

Names come from a fixed synthetic pool. They are generic names chosen by a hash
of the complaint ID, not records about real customers. One test-only canary name
is placed in COMP-0000001 and recorded in the manifest's sensitive_test_canaries.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "data-pipeline"))
DEFAULT_BASE = ROOT / "seed_data" / "seed-small-evidence-v3-5000"
DEFAULT_OUTPUT = ROOT / "seed_data" / "seed-small-evidence-v4"
REVISION = "customer-names-v4"
CANARY_COMPLAINT = "COMP-0000001"
CANARY_NAME = "Qorvelle Testcanary"

FIRST_NAMES = (
    "Asha", "Bharat", "Chitra", "Dinesh", "Esha", "Farhan", "Geeta", "Harish", "Ishaan", "Jaya",
    "Karthik", "Lakshmi", "Manoj", "Nandini", "Omar", "Priya", "Rahul", "Sana", "Tarun", "Uma",
    "Vikram", "Waheeda", "Yash", "Zara", "Anil", "Bindu", "Charu", "Deepak", "Elena", "Gopal",
)
LAST_NAMES = (
    "Iyer", "Menon", "Patel", "Sharma", "Nair", "Reddy", "Khan", "Gupta", "Verma", "Pillai",
    "Rao", "Joshi", "Mehta", "Kulkarni", "Das", "Bose", "Shetty", "Varma", "Chopra", "Naidu",
    "Hegde", "Malhotra", "Kapoor", "Desai", "Sen", "Ghosh", "Thomas", "Mathew", "Bhat", "Saxena",
)


def name_for(complaint_id: str) -> tuple[str, str]:
    """Deterministic synthetic (first, full) name for a complaint ID."""
    if complaint_id == CANARY_COMPLAINT:
        first = CANARY_NAME.split()[0]
        return first, CANARY_NAME
    digest = hashlib.sha256(complaint_id.encode("utf-8")).digest()
    first = FIRST_NAMES[digest[0] % len(FIRST_NAMES)]
    last = LAST_NAMES[digest[1] % len(LAST_NAMES)]
    return first, f"{first} {last}"


def _split_headers(text: str) -> tuple[list[str], str]:
    headers, separator, body = text.partition("\n\n")
    if not separator:
        raise ValueError("Complaint has no header/body separator.")
    return headers.split("\n"), body


def _named_complaint(path: Path) -> str:
    """Return the complaint text with a name in the From header (EML) and body."""
    complaint_id = path.stem
    first, full = name_for(complaint_id)
    text = path.read_text(encoding="utf-8")
    headers, body = _split_headers(text)
    if path.suffix.lower() == ".eml":
        headers = [
            f'From: "{full}" <{line[len("From: "):]}>' if line.startswith("From: ") else line
            for line in headers
        ]
    body = body.rstrip("\n")
    named_body = f"Dear {first},\n\n{body}\n\nRegards,\n{full}\n"
    return "\n".join(headers) + "\n\n" + named_body


def _revise_complaints(output_seed: Path) -> int:
    complaint_dir = output_seed / "source" / "complaints"
    count = 0
    for path in sorted(complaint_dir.iterdir()):
        if path.suffix.lower() not in {".eml", ".txt"}:
            continue
        path.write_text(_named_complaint(path), encoding="utf-8", newline="\n")
        count += 1
    return count


def _update_manifest(output_seed: Path, complaints: int) -> None:
    manifest_path = output_seed / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["revision"] = REVISION
    manifest["revision_notes"] = (
        "Adds a synthetic customer name to every complaint (EML From display name, greeting, "
        "sign-off). Transaction rows, labels, disputes, evidence, policies and device events are "
        "unchanged. One test-only canary name is in COMP-0000001."
    )
    manifest["counts"]["complaints"] = complaints
    sensitive = list(manifest.get("sensitive_test_canaries", []))
    if CANARY_NAME not in sensitive:
        sensitive.append(CANARY_NAME)
    manifest["sensitive_test_canaries"] = sensitive
    manifest["customer_name_pool"] = {
        "first_names": len(FIRST_NAMES),
        "last_names": len(LAST_NAMES),
        "selection": "sha256 of complaint ID, first and last name indices",
        "canary": {"complaint": CANARY_COMPLAINT, "name": CANARY_NAME},
    }
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def create_seed_evidence_v4(
    base_seed: Path = DEFAULT_BASE,
    output_seed: Path = DEFAULT_OUTPUT,
) -> Path:
    """Create the names revision from the 5,000 transaction seed, refusing to overwrite."""
    base_seed = Path(base_seed).resolve()
    output_seed = Path(output_seed).resolve()
    if not base_seed.is_dir():
        raise FileNotFoundError("Base seed directory does not exist.")
    if output_seed.exists():
        raise FileExistsError(f"Refusing to overwrite seed revision: {output_seed}")
    if output_seed == base_seed or base_seed in output_seed.parents:
        raise ValueError("Output seed must not be inside the base seed directory.")

    from data_pipeline.bronze.manifest import verify_manifest, write_manifest

    if verify_manifest(base_seed):
        raise ValueError("Base seed does not match its manifest.")
    base_manifest_hash = _sha256(base_seed / "bronze_manifest.json")

    output_seed.parent.mkdir(parents=True, exist_ok=True)
    staging_root = output_seed.parent / f".{output_seed.name}.staging"
    if staging_root.exists():
        raise FileExistsError(f"Refusing to reuse a seed staging directory: {staging_root}")
    staging_root.mkdir()
    staged_seed = staging_root / output_seed.name
    try:
        shutil.copytree(base_seed, staged_seed)
        complaints = _revise_complaints(staged_seed)
        _update_manifest(staged_seed, complaints)

        (staged_seed / "bronze_manifest.json").unlink()
        write_manifest(staged_seed)
        if verify_manifest(staged_seed):
            raise RuntimeError("Generated seed revision does not match its manifest.")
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
    output = create_seed_evidence_v4(args.base_seed, args.output_seed)
    print(f"Created names revision at {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
