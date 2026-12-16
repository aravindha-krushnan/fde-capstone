"""Create a versioned evidence-rich copy of the permanent synthetic seed.

The original seed remains untouched. This revision replaces its generic
merchant evidence with reason-specific synthetic records and adds one
customer complaint for each existing dispute.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "data-pipeline"))
DEFAULT_BASE = ROOT / "seed_data" / "seed-small"
DEFAULT_OUTPUT = ROOT / "seed_data" / "seed-small-evidence-v2"


def _read_disputes(source_dir: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with (source_dir / "disputes.csv").open(newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            rows.append({**row, "evidence_refs": json.loads(row.get("evidence_refs") or "[]")})

    root = ET.parse(source_dir / "disputes.xml").getroot()
    for item in root.findall("dispute"):
        row: dict[str, Any] = {}
        for child in item:
            if child.tag == "evidence_refs":
                row[child.tag] = [reference.text or "" for reference in child.findall("reference")]
            else:
                row[child.tag] = child.text or ""
        rows.append(row)
    return sorted(rows, key=lambda row: row["dispute_id"])


def _scenarios(reason_code: str) -> tuple[str, str, str]:
    scenarios = {
        "goods_not_received": (
            "goods not received",
            "I am disputing this payment as goods not received. I did not receive the parcel, and I cannot confirm delivery.",
            "The carrier delivery scan records the parcel delivered to the building reception. The order record links that scan to this shipment.",
        ),
        "service_not_provided": (
            "service not provided",
            "I am disputing this payment as service not provided. The booked service did not take place, and I could not use it.",
            "The service completion log records the booked session as completed. The session record shows a customer connection and no cancellation.",
        ),
        "fraudulent_transaction": (
            "fraudulent transaction unauthorised",
            "I am reporting a fraudulent transaction as unauthorised. I did not authorize this purchase and do not recognize it.",
            "The checkout record shows account verification succeeded and an order confirmation was issued for this purchase. These records address the unauthorised transaction claim.",
        ),
        "duplicate_processing": (
            "duplicate processing charged twice",
            "I am disputing duplicate processing because I believe I was charged twice. I see two entries for this payment.",
            "The settlement ledger records one captured payment. A second authorization was reversed before settlement, so the ledger shows no second capture.",
        ),
    }
    try:
        return scenarios[reason_code]
    except KeyError as error:
        raise ValueError("Evidence revision has no scenario for a dispute reason code.") from error


def _utc_datetime(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def _write_complaint(
    complaint_dir: Path,
    complaint_id: str,
    txn_id: str,
    received_at: datetime,
    subject: str,
    body: str,
    use_email: bool,
) -> None:
    if use_email:
        suffix = ".eml"
        content = (
            f"From: customer-{complaint_id.lower()}@example.invalid\n"
            "To: support@merchant.example.invalid\n"
            f"Subject: {subject}\n"
            f"Date: {format_datetime(received_at)}\n"
            f"X-Complaint-ID: {complaint_id}\n"
            f"X-Txn-ID: {txn_id}\n"
            'Content-Type: text/plain; charset="utf-8"\n'
            "Content-Transfer-Encoding: 8bit\n\n"
            f"{body} This is a synthetic demonstration record.\n"
        )
    else:
        suffix = ".txt"
        received_text = received_at.strftime("%Y-%m-%dT%H:%M:%SZ")
        content = (
            f"Complaint-ID: {complaint_id}\n"
            f"Received-At: {received_text}\n"
            f"Transaction-ID: {txn_id}\n"
            f"Subject: {subject}\n\n"
            f"{body} This is a synthetic demonstration record.\n"
        )
    (complaint_dir / f"{complaint_id}{suffix}").write_text(content, encoding="utf-8", newline="\n")


def _append_refs_to_csv(source_dir: Path, references: dict[str, list[str]]) -> None:
    path = source_dir / "disputes.csv"
    with path.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        fieldnames = reader.fieldnames
        rows = list(reader)
    if not fieldnames:
        raise ValueError("Disputes CSV has no header.")
    for row in rows:
        dispute_id = row["dispute_id"]
        refs = [
            reference
            for reference in json.loads(row.get("evidence_refs") or "[]")
            if not reference.startswith("EVID-")
        ]
        row["evidence_refs"] = json.dumps(refs + references[dispute_id], separators=(",", ":"))
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _append_refs_to_xml(source_dir: Path, references: dict[str, list[str]]) -> None:
    path = source_dir / "disputes.xml"
    tree = ET.parse(path)
    for item in tree.getroot().findall("dispute"):
        dispute_id = item.findtext("dispute_id")
        refs = item.find("evidence_refs")
        if refs is None:
            refs = ET.SubElement(item, "evidence_refs")
        else:
            for reference in list(refs):
                if (reference.text or "").startswith("EVID-"):
                    refs.remove(reference)
        for reference in references[dispute_id or ""]:
            ET.SubElement(refs, "reference").text = reference
    tree.write(path, encoding="utf-8", xml_declaration=True)


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in rows),
        encoding="utf-8",
        newline="\n",
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _revise_seed(output_seed: Path) -> None:
    source_dir = output_seed / "source"
    disputes = _read_disputes(source_dir)
    documents_path = source_dir / "document_records.jsonl"
    document_rows = []
    for line in documents_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            if row["document_type"] != "merchant_evidence":
                document_rows.append(row)
    complaint_dir = source_dir / "complaints"
    evidence_dir = source_dir / "evidence"
    references: dict[str, list[str]] = {}
    new_documents: list[dict[str, Any]] = []

    first_document_number = 1
    first_complaint_number = 1 + max(
        int(path.stem.rsplit("-", 1)[1])
        for path in complaint_dir.iterdir()
        if path.suffix.lower() in {".eml", ".txt"}
    )

    # The baseline's generic merchant templates are replaced in this revision. The
    # baseline itself remains intact and is still available as seed-small.
    for source_file in evidence_dir.iterdir():
        if source_file.is_file():
            source_file.unlink()

    for offset, dispute in enumerate(disputes):
        evidence_id = f"EVID-{first_document_number + offset:06d}"
        complaint_id = f"COMP-{first_complaint_number + offset:07d}"
        txn_id = dispute["txn_id"]
        reason_code = dispute["reason_code"]
        reason_phrase, complaint_body, merchant_finding = _scenarios(reason_code)
        received_at = _utc_datetime(dispute["received_at"])
        record_at = received_at - timedelta(hours=1)
        source_text = (
            "SYNTHETIC MERCHANT EVIDENCE\n"
            f"Evidence reference: {evidence_id}\n"
            f"Dispute: {dispute['dispute_id']}\n"
            f"Transaction: {txn_id}\n"
            f"Reason code: {reason_code} ({reason_phrase})\n"
            f"Merchant record: {merchant_finding}\n"
            "This is generated demonstration content only.\n"
        )
        if offset == 0:
            source_text = source_text.replace(
                "This is generated demonstration content only.\n",
                "Masking test canary: 0000000000000001\n"
                "This is generated demonstration content only.\n",
            )
        evidence_path = evidence_dir / f"{evidence_id}.txt"
        evidence_path.write_text(source_text, encoding="utf-8", newline="\n")
        new_documents.append(
            {
                "document_id": evidence_id,
                "document_type": "merchant_evidence",
                "received_at": record_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "txn_id": txn_id,
                "dispute_id": dispute["dispute_id"],
                "text": source_text,
                "content_hash": hashlib.sha256(source_text.encode("utf-8")).hexdigest(),
                "format": "text",
                "source_path": f"source/evidence/{evidence_id}.txt",
            }
        )

        use_email = offset % 2 == 0
        _write_complaint(
            complaint_dir,
            complaint_id,
            txn_id,
            record_at,
            f"Dispute follow-up: {reason_code.replace('_', ' ')}",
            complaint_body,
            use_email,
        )
        references[dispute["dispute_id"]] = [evidence_id, complaint_id]

    _append_refs_to_csv(source_dir, references)
    _append_refs_to_xml(source_dir, references)
    _write_jsonl(documents_path, document_rows + new_documents)

    manifest_path = output_seed / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["revision"] = "evidence-v2"
    manifest["revision_notes"] = (
        "Replaces generic merchant evidence templates with one reason-specific synthetic merchant "
        "record per dispute and adds one synthetic customer complaint per dispute. Transaction "
        "rows and fraud labels are unchanged."
    )
    manifest["counts"]["complaints"] = len(
        [path for path in complaint_dir.iterdir() if path.suffix.lower() in {".eml", ".txt"}]
    )
    manifest["counts"]["complaints_eml"] = sum(
        path.suffix.lower() == ".eml" for path in complaint_dir.iterdir()
    )
    manifest["counts"]["complaints_text"] = sum(
        path.suffix.lower() == ".txt" for path in complaint_dir.iterdir()
    )
    manifest["counts"]["evidence_documents"] = sum(
        row["document_type"] == "merchant_evidence" for row in document_rows + new_documents
    )
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")


def create_seed_evidence_v2(
    base_seed: Path = DEFAULT_BASE,
    output_seed: Path = DEFAULT_OUTPUT,
) -> Path:
    """Create a distinct revision from the baseline, refusing to overwrite either one."""
    base_seed = Path(base_seed).resolve()
    output_seed = Path(output_seed).resolve()
    if not base_seed.is_dir():
        raise FileNotFoundError("Base seed directory does not exist.")
    if output_seed.exists():
        raise FileExistsError(f"Refusing to overwrite seed revision: {output_seed}")
    if output_seed == base_seed or base_seed in output_seed.parents:
        raise ValueError("Output seed must not be inside the base seed directory.")

    from data_pipeline.bronze.manifest import verify_manifest

    base_problems = verify_manifest(base_seed)
    if base_problems:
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
        _revise_seed(staged_seed)

        bronze_manifest = staged_seed / "bronze_manifest.json"
        bronze_manifest.unlink()
        from data_pipeline.bronze.manifest import verify_manifest, write_manifest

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
    output = create_seed_evidence_v2(args.base_seed, args.output_seed)
    print(f"Created evidence revision at {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
