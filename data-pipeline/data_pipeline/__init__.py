"""Data pipeline for the payment operations copilot.

seed_data + live_data -> bronze (raw files) -> silver (validated, masked SQLite) -> gold (read models)

- build.py: prepares the database from the seed and loads live events.
- bronze/: raw-file schema, hash manifest, and readers.
- silver/: validation models, masking, schema, writers, and ingest.
- gold/: read-only views for the copilot app, starting with the dispute queue.
- timeutils.py: UTC helpers for the pipeline.
- cli.py: `python -m data_pipeline build [--force] | sync`.
"""
