# ADR-002: Add scikit-learn for logistic regression

**Status:** Accepted (selected by the project owner, 2026-12-15)

## Context

The fraud model needs a tested logistic regression implementation. Earlier queue work used only the Python standard library.

## Options considered

1. Add scikit-learn.
2. Implement logistic regression using only the standard library.

## Decision

Add scikit-learn to `requirements.txt` and pin its version.

## Trade-offs

- **Benefits:** The implementation is widely used and tested, is easy for reviewers to inspect, and reduces code we need to maintain.
- **Costs:** It adds a large dependency and makes installation heavier. Exact model results can depend on the library version, so the version must be pinned for reproducibility (EV-08).

**Revisit if:** Install size or the dependency itself becomes a hard constraint. The brief does not currently require a standard-library-only model.
