"""Write generated rows to the bronze source formats.

Each function writes one file. None of them consume the shared random
generator, so the order of writes never changes the generated data.
"""

import csv
import json
import random
import textwrap
import xml.etree.ElementTree as ET
from email.message import EmailMessage
from email.utils import format_datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from ..bronze.schema import DISPUTE_FIELDS
from ..timeutils import parse_utc


def write_csv(path: Path, fields: list[str], rows: list[dict[str, Any]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            serialized = {
                key: json.dumps(value, separators=(",", ":"))
                if isinstance(value, (list, dict))
                else value
                for key, value in row.items()
            }
            writer.writerow(serialized)


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as file:
        for row in rows:
            file.write(json.dumps(row, separators=(",", ":"), ensure_ascii=True) + "\n")


def write_xml_disputes(path: Path, rows: list[dict[str, Any]]) -> None:
    root = ET.Element("disputes")
    for row in rows:
        item = ET.SubElement(root, "dispute")
        for key in DISPUTE_FIELDS:
            if key == "evidence_refs":
                evidence = ET.SubElement(item, key)
                for reference in row[key]:
                    ET.SubElement(evidence, "reference").text = reference
            else:
                ET.SubElement(item, key).text = str(row.get(key) or "")
    ET.indent(root, space="  ")
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def write_pdf(path: Path, text: str) -> None:
    lines = []
    for source_line in text.splitlines():
        lines.extend(
            textwrap.wrap(
                source_line,
                width=80,
                break_long_words=False,
                break_on_hyphens=False,
            )
            or [""]
        )
    lines = lines[:45]
    commands = ["BT", "/F1 10 Tf", "50 760 Td", "14 TL"]
    for line in lines:
        escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        commands.append(f"({escaped}) Tj")
        commands.append("T*")
    commands.append("ET")
    stream = "\n".join(commands).encode("ascii", errors="replace")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n"
        + stream
        + b"\nendstream",
    ]
    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for number, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{number} 0 obj\n".encode("ascii"))
        output.extend(body)
        output.extend(b"\nendobj\n")
    xref_offset = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    output.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode("ascii")
    )
    path.write_bytes(output)


def write_scanned_image(path: Path, text: str, seed: int) -> None:
    rng = random.Random(seed)
    image = Image.new("RGB", (1100, 800), (250, 249, 244))
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=26)
    y = 80
    for line in text.splitlines()[:18]:
        draw.text((85, y), line[:70], fill=(35, 35, 35), font=font)
        y += 34
    image = image.rotate(rng.uniform(-0.7, 0.7), fillcolor=(250, 249, 244))
    image = image.filter(ImageFilter.GaussianBlur(radius=0.25))
    image = ImageEnhance.Contrast(image).enhance(0.9)
    image.save(path, format="PNG")


def write_email(path: Path, row: dict[str, Any]) -> None:
    message = EmailMessage()
    message["From"] = f"customer-{row['complaint_id'].lower()}@example.invalid"
    message["To"] = "support@merchant.example.invalid"
    message["Subject"] = row["subject"]
    received_at = parse_utc(row["received_at"])
    message["Date"] = format_datetime(received_at)
    message["X-Complaint-ID"] = row["complaint_id"]
    message["X-Txn-ID"] = row["txn_id"]
    message.set_content(row["body"])
    path.write_bytes(message.as_bytes())


def write_complaint_text(path: Path, row: dict[str, Any]) -> None:
    path.write_text(
        f"Complaint-ID: {row['complaint_id']}\n"
        f"Received-At: {row['received_at']}\n"
        f"Transaction-ID: {row['txn_id']}\n"
        f"Subject: {row['subject']}\n\n"
        f"{row['body']}\n",
        encoding="utf-8",
    )


def write_complaint(directory: Path, row: dict[str, Any]) -> Path:
    """Write a complaint as .eml or .txt, matching its source_format."""
    if row["source_format"] == "eml":
        path = directory / f"{row['complaint_id']}.eml"
        write_email(path, row)
    else:
        path = directory / f"{row['complaint_id']}.txt"
        write_complaint_text(path, row)
    return path
