"""Keyword retrieval over masked text with SQLite FTS5 (retrieval plan).

Modules: chunker (split text with offsets), models (validation before indexing), index (build
the tables from silver), authz (what a principal may see), query (sanitised search), evidence
(dispute evidence set), evaluate (golden-set metrics). No LLM and no vector store are used.
"""
