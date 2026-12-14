"""Mock source-system generator (separate project).

Writes simulated live payment events to live_data/. The seed is no longer
generated here; seed_data/ is permanent.

- profiles.py, catalog.py: sizes and fixed vocabularies.
- records.py: builds one synthetic transaction from a seeded rng.
- live.py: streams events to live_data/transactions.jsonl.
- archive/: the retired seed generator, kept for reference and not imported.
"""
