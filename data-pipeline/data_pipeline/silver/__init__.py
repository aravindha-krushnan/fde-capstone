"""Silver layer: validated, masked, typed SQLite tables built from bronze sources.

- database.py: table and index definitions; opens the write connection.
- models.py: Pydantic models that validate rows before they are written.
- masking.py: PAN and email masking for free text.
- writer.py: validated, masked insert functions.
- ingest.py: bronze -> silver load (verifies the bronze manifest first).
"""
