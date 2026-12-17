"""Local OCR for images through the Tesseract command-line program (W2, local path).

No network call. The engine runs `tesseract <image> stdout` with an argument list (no shell) and a
timeout. The binary is found from TESSERACT_CMD, then PATH, then the default Windows install folder.

Errors never include the output or the image content: a failure raises TesseractError with a fixed
message, and extract.py records only the exception type name.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

TIMEOUT_SECONDS = 60
DEFAULT_LOCATIONS = (
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Tesseract-OCR" / "tesseract.exe",
    Path(os.environ.get("ProgramFiles", "")) / "Tesseract-OCR" / "tesseract.exe",
)


class TesseractError(RuntimeError):
    """The OCR run failed. The message is fixed and never contains document content."""


def find_tesseract() -> Path | None:
    configured = os.environ.get("TESSERACT_CMD")
    if configured and Path(configured).is_file():
        return Path(configured)
    on_path = shutil.which("tesseract")
    if on_path:
        return Path(on_path)
    for location in DEFAULT_LOCATIONS:
        if location and location.is_file():
            return location
    return None


def tesseract_ocr(path: Path) -> str:
    """Text of one image. Raises TesseractError if the engine is missing or fails."""
    binary = find_tesseract()
    if binary is None:
        raise TesseractError("tesseract binary not found")
    try:
        completed = subprocess.run(
            [str(binary), str(path), "stdout", "-l", "eng"],
            capture_output=True,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise TesseractError("tesseract timed out") from error
    if completed.returncode != 0:
        raise TesseractError(f"tesseract exited with code {completed.returncode}")
    return completed.stdout.decode("utf-8", "replace")
