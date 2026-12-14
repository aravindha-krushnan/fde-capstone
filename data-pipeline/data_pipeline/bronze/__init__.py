"""Bronze layer: raw source files as received, never edited.

- schema.py: column order of the CSV/JSONL/XML source files.
- manifest.py: SHA-256 manifest that proves the raw files are unchanged.
- readers.py: parse and normalize raw files into plain row dictionaries.
"""
