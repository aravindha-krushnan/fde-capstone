# Plan: alert correlation into cases and rings

Written for: the project owner and the reviewers, to show how correlation will be built and checked. Tasks are tracked in [todo.md](./todo.md). The scoring this builds on is in [scoring_plan.md](./scoring_plan.md) and [ml_decisions.md](./ml_decisions.md).

Scope: correlation only. It groups alerts into cases using masked entity links, and checks the groups against the ring labels. Dispute drafting, the console and approvals come later.

Status (2026-12-16): built. The link policy was selected on training data and frozen as `links_v1` (device links, fan-out cap 43); the criteria and results are in [ADR-008](./adr/ADR-008-link-policy-for-correlation.md). The test split is not read. Tests: 165 pass in the full pipeline suite.

Requirements covered: FR-07 (correlate alerts into cases, link entities using protected identifiers), FR-08 (detect at least three labelled rings), FR-06 (reason for every case), FR-09 (no LLM), EV-02 (ring-detection accuracy), EV-08 (versions recorded).

## What the data shows (checked 2026-12-16)

- `entity_links` links every transaction to five entities: card, customer, device, merchant and network (5,000 links). All IDs are tokens (for example `CARD-TOKEN-0000251`, `IP-SUBNET-TOKEN-00001`); no raw card or IP values are stored.
- The scoring output has 250 alerts (`rules_v2`, `model_v2`). Ring members among the alerts: RING-001 74, RING-002 72, RING-003 66. The seed has 100 labelled members per ring.
- Fan-out differs by entity type. Maximum transactions per entity: card 5, customer 12, merchant 18, device 43, network 119. Networks and devices are shared with ordinary transactions as well as ring members (only 3 of 50 network entities and 9 of 100 device entities touch a ring at all, but those that do also mix with normal traffic).
- Card-only linking among the alerts gives 31 groups of two or more alerts. Only 8 of them contain a single ring label or none, so card links alone are not enough. Shared devices and networks would be needed for coverage, but they also merge unrelated transactions. The link policy must balance both.

These numbers come from a one-off check. Phase 0 turns them into a repeatable check in code.

## Approach

1. Build an entity graph from `entity_links`. Two alerts are linked when they share an entity of an allowed type, and that entity's fan-out is at or below a cap for its type.
2. A case is a connected component of linked alerts. Groups are built only from alerts (`alert = 1` in `scores`), not from every transaction.
3. Each case gets a deterministic ID (a hash of its sorted member IDs). Rerunning gives the same cases and writes nothing new.
4. Each case stores the shared entities that link its members (the reason, FR-06). Only token IDs are stored.
5. Ring labels are used only for evaluation. Linking never reads `gt_ring_id` or `gt_fraud`.

### Link policy (the key decision)

The policy is a small versioned file, `database/ml/links_v1.json`, with:
- the entity types allowed to link (a subset of card, customer, device, merchant, network);
- a fan-out cap per type;
- a minimum number of shared entities for an edge (default 1).

The policy is chosen on the training split, checked on validation, and then frozen with a SHA-256. The test split is not used to choose it.

Candidate policies are compared on:
- ring recall: share of ring members that land in a case with other members of their own ring;
- case purity: share of cases containing only one ring label (or none);
- case count and size, to avoid one large case that merges everything.

The choice is made with the pre-stated criteria in the ADR, not after looking at results.

## Scope decisions to confirm

- Alert set: only alerts from `rules_v2` / `model_v2`. A different scoring run needs a new correlation run.
- Test split: the test split was used once for the model report. Correlation is not learned, but reporting ring recall on the test split is a second read of it. Proposal: freeze the link policy on training and validation, then report the test read once, labelled as such. Stop if you want the test split left alone.
- Storage: new tables `cases` and `case_members` in the silver database, next to `scores`, following the same pattern (CHECK constraints, all-or-nothing writes).

## Phases

### Phase 0: Setup and checks
- Confirm the database has 1,000 transactions, 5,000 entity links, and 250 alerts for `rules_v2` / `model_v2`. Stop if not.
- Write the fan-out and card-only baseline as a repeatable check (`correlation/checks.py`).
- Record the Phase 0 numbers in the ADR.

### Phase 1: Link policy
- ADR-008: link policy, candidate list, pre-stated criteria, and why card-only is not enough.
- Evaluate candidate policies on training and validation (ring recall, purity, case sizes).
- Freeze `database/ml/links_v1.json` with `links_v1.sha256`. A `--check` re-derives the choice.

### Phase 2: Entity graph (read-only)
- `correlation/graph.py`: reads `entity_links` and `entities` through a read-only connection; applies the frozen policy; returns edges between alert IDs with the shared entity IDs.
- Refuses any policy whose file does not verify.
- Tests: fan-out cap drops high-fan-out entities; an entity type not in the policy adds no edges; edges are symmetric.

### Phase 3: Case builder
- `correlation/cases.py`: connected components over the alert graph (union-find, deterministic order).
- Deterministic case IDs; each case carries its member IDs and the shared entity IDs that link them.
- Pydantic model `correlation/models.py` (`CaseIn`, `CaseMemberIn`) validates rows before writing. A case needs at least one shared entity (FR-06).
- Tests: components correct on a fixed fixture; order of input does not change the result; singletons are not cases.

### Phase 4: Storage
- `cases(case_id PK, run_id, rules_version, model_version, policy_version, member_count, created_at)`.
- `case_members(case_id, txn_id, PK(case_id, txn_id))`, with the shared entity IDs as JSON.
- `INSERT OR IGNORE`; all-or-nothing batches; replays write nothing new.
- Tests: schema and keys; replay; invalid rows refused; a token-looking value that is not a token is refused.

### Phase 5: Commands
- `python -m data_pipeline correlate`: verifies the frozen policy, scores and split; builds cases from alerts; writes them.
- `python -m data_pipeline evaluate-cases --split validation`: ring metrics, writes nothing.
- `python -m data_pipeline evaluate-cases --split test`: refused. Decision of 2026-12-16: the test split is left alone for correlation; results are reported on training and validation only.
- Tests: commands run on a copy of the database; output matches the function results.

### Phase 6: Ring evaluation (EV-02, FR-08)
- Per ring: members, members in alerts, members in a case with other members of the same ring.
- Overall: cases, cases with one ring label, cases with none, cases mixing rings, largest case size.
- Target: each of the three rings is recovered in at least one pure case. Report misses as misses.
- Counts are reported, not percentages alone.

### Phase 7: Tests
- Leakage: flipping `gt_ring_id` / `gt_fraud` in the input leaves the cases unchanged.
- Idempotency: correlating twice writes the same rows.
- Independence: correlation runs with no network and no LLM (same check as scoring).
- Masking: no raw card, IP or customer values appear in cases or output.
- Full suite from `data-pipeline/` with the 60-second timeout.

### Phase 8: Documentation
- `docs/architecture.md`: correlation moves from "not started" to "built" only after tests pass.
- `README.md`: correlate and evaluate-cases commands; project status.
- `docs/ml_decisions.md`: link policy version and test-read status.
- ADR-008: results, including any missed ring.

## Known limits

- The seed's rings are unusually easy to spot and the network entities are coarse (one network is linked to 119 transactions). Results describe this data, not real fraud rings.
- Correlation only sees alerts. A ring member that is not alerted cannot appear in a case. Ring recall is reported over all ring members, and over alerted members, so the gap is visible.
- Shared-entity links can merge unrelated customers. The purity and case-size counts show how much.
