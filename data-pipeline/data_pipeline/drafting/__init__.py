"""Dispute drafting with an LLM, kept inside a deterministic checker (drafting plan, Build order).

The model only judges whether the authorised evidence addresses the reason code, and selects
verbatim quotes. The letter is composed by code from those quotes. Every quote is checked against
the authorised excerpt text before any letter is written. A failed check refuses the draft.
"""
