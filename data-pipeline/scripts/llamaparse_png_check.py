"""Run the 5 baseline PNG images through LlamaParse and reconcile with the expected text (W2).

Uploads the images to LlamaCloud. Use only on the synthetic baseline. Prints status, reason and
similarity per file. Never prints document text.
Run from data-pipeline/:  python scripts/llamaparse_png_check.py
"""
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "data-pipeline"))

from data_pipeline.silver.extract import extract_document
from data_pipeline.silver.llamaparse import llamaparse_ocr

BASE = ROOT / "seed_data" / "seed-small" / "source"
expected = {}
for line in (BASE / "document_records.jsonl").read_text(encoding="utf-8").splitlines():
    if line.strip():
        row = json.loads(line)
        expected[row.get("document_id")] = row.get("text")

pngs = sorted((BASE / "evidence").glob("*.png"))
outcomes = []
for png in pngs:
    result = extract_document(png, expected_text=expected.get(png.stem), ocr=llamaparse_ocr)
    outcomes.append({"document": png.stem, "status": result.status, "method": result.method,
                     "reason": result.reason or "ok", "similarity": result.similarity})
print(json.dumps(outcomes, indent=2))
print(json.dumps({"images": len(pngs), "by_status": dict(Counter(o["status"] for o in outcomes))}))
