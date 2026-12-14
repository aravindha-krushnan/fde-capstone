"""Mock source-system generator (separate project).

Serves simulated live payment events over HTTP on its own port. The seed is
no longer generated here; seed_data/ is permanent.

- profiles.py, catalog.py: sizes and fixed vocabularies.
- records.py: builds one synthetic transaction from a seeded rng.
- live.py: in-memory live feed and the emitter.
- server.py: HTTP endpoint GET /live/events?after=<offset>.
- archive/: the retired seed generator, kept for reference and not imported.
"""
