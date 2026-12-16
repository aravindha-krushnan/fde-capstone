"""Command line for the copilot data pipeline.

    python -m data_pipeline build [--force]   prepare the database, then pull live events
    python -m data_pipeline sync              pull live events only
    python -m data_pipeline split [--seed-dir DIR] [--db DB] [--version VERSION] [--check]
                                             write or verify a versioned frozen split
    python -m data_pipeline rules [--check]   learn and freeze rules_v1 once, or verify it
    python -m data_pipeline model [--check]   fit and freeze model_v2 once, or verify it
    python -m data_pipeline score             score all transactions and write the scores table
    python -m data_pipeline evaluate --split validation|test [--final] [--rerun]
"""

import argparse
import sqlite3
import sys
from pathlib import Path
from typing import Sequence

from .build import DATABASE_PATH, SEED_RUN, prepare_database, sync_live_events
from .silver.llamaparse import parse_stored_document


def _sync_message(database_path: Path = DATABASE_PATH) -> str:
    """Pull live events. A missing generator is reported, not fatal, on build."""
    try:
        return f"{sync_live_events(database_path=database_path)} new live events loaded."
    except OSError as error:
        return f"live events skipped (generator not reachable: {error})."


def _build_command(args: argparse.Namespace) -> int:
    ocr = None
    if args.ocr == "llamaparse":
        # Cloud OCR: uploads images and scanned PDFs to LlamaCloud. Opt-in, synthetic data only.
        from .silver.llamaparse import llamaparse_ocr

        ocr = llamaparse_ocr
    result = prepare_database(
        seed_run=args.seed_dir, database_path=args.db, force=args.force,
        document_mode=args.documents, ocr=ocr,
    )
    live_result = "live events not requested." if args.no_sync else _sync_message(args.db)
    counts = ""
    if result.document_counts:
        counts = (
            f" Documents: {result.document_counts['documents_loaded']} loaded, "
            f"{result.document_counts['documents_quarantined']} quarantined."
        )
    print(f"Database {result.action}; {live_result}{counts}")
    return 0


def _sync_command(args: argparse.Namespace) -> int:
    print(f"{sync_live_events()} new live events loaded.")
    return 0


def _parse_document_command(args: argparse.Namespace) -> int:
    connection = sqlite3.connect(args.db)
    connection.row_factory = sqlite3.Row
    try:
        markdown = parse_stored_document(
            connection, args.document_id, seed_dir=args.seed_dir
        )
        connection.commit()
    finally:
        connection.close()

    preview = markdown[:600]
    if len(markdown) > len(preview):
        preview += "..."
    print(f"Parsed {args.document_id} to Markdown ({len(markdown)} characters).")
    print(preview)
    return 0


def _split_command(args: argparse.Namespace) -> int:
    from .scoring.split import SPLIT_DIR, verify_split, write_split

    split_path = SPLIT_DIR / f"{args.version}.json"
    hash_path = SPLIT_DIR / f"{args.version}.sha256"

    if args.check:
        problems = verify_split(args.db, split_path, hash_path, seed_run=args.seed_dir)
        if problems:
            for problem in problems:
                print(f"PROBLEM: {problem}")
            return 1
        print("Frozen split verified: hash, seed, coverage, card separation and counts match.")
        return 0
    document = write_split(
        args.db,
        split_path,
        hash_path,
        seed_run=args.seed_dir,
        split_version=args.version,
    )
    for name, counts in document["summary"].items():
        print(f"{name}: {counts['rows']} rows, {counts['fraud']} fraud ({counts['fraud_rate']:.1%})")
    print("Split written once. Regenerating it is refused.")
    return 0


def _rules_command(args: argparse.Namespace) -> int:
    from .scoring.rules import verify_rules, write_rules

    if args.check:
        problems = verify_rules(args.db)
        if problems:
            for problem in problems:
                print(f"PROBLEM: {problem}")
            return 1
        print("Frozen rules verified: hash and thresholds re-derive from the training split.")
        return 0
    document = write_rules(args.db)
    for rule in document["rules"]:
        print(
            f"{rule['name']}: fires when {rule['feature']} >= {rule['threshold']} "
            f"(training fire rate {rule['train_fire_rate']:.1%}) -> {rule['reason_code']}"
        )
    print("Rules written once. Regenerating them is refused.")
    return 0


def _model_command(args: argparse.Namespace) -> int:
    from .scoring.model import verify_model, write_model

    if args.check:
        problems = verify_model(args.db)
        if problems:
            for problem in problems:
                print(f"PROBLEM: {problem}")
            return 1
        print("Frozen model verified: hash and parameters re-fit from the training split.")
        return 0
    document = write_model(args.db)
    print(f"C selected on validation: {document['C']} (validation log loss by C: {document['selection']['losses']})")
    print(f"Fitted on {document['train_rows']} training rows ({document['train_fraud']} fraud).")
    print("Model written once. Regenerating it is refused.")
    return 0


def _score_command(args: argparse.Namespace) -> int:
    from .scoring.score import run_score

    result = run_score(args.db)
    print(
        f"Scored {result['rows_scored']} transactions in {result['run_id']} "
        f"({result['model_version']}, {result['rules_version']}): "
        f"{result['rows_written']} new rows written, {result['alerts']} alerts at the 25% budget."
    )
    return 0


def _score_pending_command(args: argparse.Namespace) -> int:
    from .scoring.stream import score_pending

    result = score_pending(args.db)
    print(
        f"{result['run_id']}: {result['pending']} unscored transactions, {result['written']} written in "
        f"{result['elapsed_seconds']} s (per event p50 {result['p50_ms']} ms, p99 {result['p99_ms']} ms)."
    )
    return 0


def _evaluate_command(args: argparse.Namespace) -> int:
    from .scoring.evaluate import FinalEvaluationAlreadyRun, run_evaluate

    try:
        result = run_evaluate(args.split, final=args.final, rerun=args.rerun, database_path=args.db)
    except FinalEvaluationAlreadyRun as error:
        print(f"REFUSED: {error}")
        return 2
    except ValueError as error:
        print(f"REFUSED: {error}")
        return 1
    headline = result["headline"]
    print(f"Split: {result['split']}  rows {result['rows']}  fraud {result['fraud']}")
    for entry in result["budgets"]:
        marker = "  <- headline" if entry["budget"] == result["headline_budget"] else ""
        print(
            f"  budget {entry['budget']:.0%}: alerts {entry['alerts']:4d}  "
            f"caught {entry['fraud_caught']:3d}/{result['fraud']}  "
            f"precision {entry['precision']:.1%}  recall {entry['recall']:.1%}{marker}"
        )
    print(
        f"Headline at {result['headline_budget']:.0%}: recall {headline['recall']:.1%} "
        f"({headline['fraud_caught']} of {result['fraud']}), precision {headline['precision']:.1%}."
    )
    for ring, counts in result["rings"].items():
        print(f"  {ring}: {counts['in_top_budget']} of {counts['members']} members in the top budget")
    print(
        f"Flagged transactions with at least one reason code: "
        f"{result['flagged_with_reason_code']} of {result['flagged_total']}."
    )
    if "recorded" in result:
        print(f"Test evaluation recorded: {result['recorded']}.")
    return 0


def _links_command(args: argparse.Namespace) -> int:
    from .correlation.evaluate import run_write_policy
    from .correlation.policy import verify_policy

    if args.check:
        problems = verify_policy(args.db)
        if problems:
            for problem in problems:
                print(f"PROBLEM: {problem}")
            return 1
        print("Frozen link policy verified: hash and selection re-derive from the training split.")
        return 0
    document = run_write_policy(args.db)
    print(
        f"Candidates evaluated: {document['candidates_evaluated']} "
        f"({document['eligible_candidates']} eligible on training, {document['train_alerts']} training alerts)."
    )
    print(f"Selected: {document['selected']}")
    print(f"Training metrics: {document['selected_metrics']}")
    print("Link policy written once. Regenerating it is refused.")
    return 0


def _correlate_command(args: argparse.Namespace) -> int:
    from .correlation.evaluate import run_correlate

    result = run_correlate(args.db)
    print(
        f"Correlated {result['alerts']} alerts into {result['cases']} cases "
        f"({result['cases_written']} new cases, {result['members_written']} new members) in {result['run_id']}."
    )
    return 0


def _evaluate_cases_command(args: argparse.Namespace) -> int:
    from .correlation.evaluate import evaluate_split

    result = evaluate_split(args.split, database_path=args.db)
    metrics = result["metrics"]
    print(f"Split: {result['split']}  alerts {result['alerts']}  policy {result['policy']}")
    print(
        f"Cases {metrics['cases']}: pure ring {metrics['pure_ring_cases']}, "
        f"mixed {metrics['mixed_cases']}, non-ring {metrics['non_ring_cases']}; "
        f"largest {metrics['largest_case']}"
    )
    print(f"Ring recall in pure ring cases: {metrics['ring_recall_pure']:.1%}")
    for ring, counts in metrics["rings"].items():
        status = "recovered" if counts["recovered"] else "MISSED"
        print(
            f"  {ring}: {counts['in_pure_case']} of {counts['alerted_members']} alerted members "
            f"in pure cases ({status})"
        )
    return 0


def _principal_from_args(args: argparse.Namespace):
    from .search.authz import Principal

    return Principal(
        role=args.role,
        merchant_id=args.merchant_scope,
        entitlements=frozenset(args.entitlement or []),
    )


def _index_command(args: argparse.Namespace) -> int:
    from .search.index import rebuild_index

    result = rebuild_index(args.db)
    print(f"Index {result['index_version']}: {result['chunks']} chunks from {result['sources']} sources.")
    return 0


def _search_command(args: argparse.Namespace) -> int:
    from .search.authz import AccessDenied
    from .search.query import Filters, search

    filters = Filters(
        merchant_id=args.merchant,
        reason_code=args.reason,
        payment_method=args.payment_method,
        source_type=args.source_type,
        date_from=args.date_from,
        date_to=args.date_to,
    )
    try:
        result = search(args.db, args.query, _principal_from_args(args), filters, k=args.k)
    except AccessDenied as error:
        print(f"DENIED: {error}")
        return 3
    print(f"Status: {result['status']} ({result['elapsed_ms']} ms)")
    if result["status"] == "no_evidence":
        print("No matching evidence was found. Treat this as insufficient evidence.")
    for hit in result["results"]:
        print(f"  {hit['score']:6.3f}  {hit['citation']}  {hit['excerpt']}")
    return 0


def _draft_command(args: argparse.Namespace) -> int:
    from .drafting.service import draft_dispute
    from .search.authz import AccessDenied

    try:
        result = draft_dispute(
            args.db, args.dispute_id, _principal_from_args(args),
            use_llm=not args.no_llm, model=args.model,
        )
    except AccessDenied as error:
        print(f"DENIED: {error}")
        return 3
    if result["status"] == "unknown_dispute":
        print(f"{args.dispute_id}: unknown dispute")
        return 1
    print(f"Draft {result['draft_id']} for {result['dispute_id']}: {result['status']}")
    if result.get("missing"):
        print(f"  missing evidence: {', '.join(result['missing'])}")
    if result.get("notes"):
        print(f"  note: {result['notes']}")
    if result.get("letter"):
        print()
        print(result["letter"])
    else:
        print("No letter was produced. Treat this as insufficient evidence or a degraded run.")
    return 0


def _dispute_evidence_command(args: argparse.Namespace) -> int:
    from .search.authz import AccessDenied
    from .search.evidence import dispute_evidence

    try:
        result = dispute_evidence(args.db, args.dispute_id, _principal_from_args(args))
    except AccessDenied as error:
        print(f"DENIED: {error}")
        return 3
    print(f"{result['dispute_id']} ({result.get('reason_code')}): {result['status']}")
    print(f"  required: {result.get('required', [])}  present: {result.get('present', [])}  missing: {result.get('missing', [])}")
    for item in result["items"]:
        print(f"  {item['source_type']:18s} {item['citation']}")
    return 0


def _eval_retrieval_command(args: argparse.Namespace) -> int:
    from .search.evaluate import evaluate_retrieval

    result = evaluate_retrieval(args.db, k=args.k)
    print(f"Disputes {result['disputes']}, k={result['k']}")
    print(f"Mean recall at k: {result['mean_recall_at_k']:.1%}  (disputes with full recall: {result['disputes_with_full_recall']})")
    print(f"Mean search completeness: {result['mean_search_completeness']:.1%}")
    print(
        f"Control, same query with no filters: mean recall {result['control_mean_recall_at_k_no_filters']:.1%} "
        f"(disputes with full recall: {result['control_disputes_full_recall_no_filters']})"
    )
    print(f"Linked evidence complete: {result['linked_complete']}, insufficient: {result['linked_insufficient']}")
    for reason, counts in result["per_reason"].items():
        print(f"  {reason}: {counts['disputes']} disputes, mean recall {counts['mean_recall_at_k']:.1%}")
    print(f"Latency p50 {result['latency_ms_p50']} ms, p95 {result['latency_ms_p95']} ms")
    return 0


def _actor_from_args(args: argparse.Namespace):
    from .actions.models import ActorIn

    return ActorIn(id=args.actor, role=args.role)


def _print_action(result: dict) -> None:
    print(
        f"{result['action_id']}  {result['action_type']}  target {result['target']}  "
        f"status {result['status']}  approvals {len(result['approvals'])} of {result['required_approvals']}"
    )
    if result.get("replayed"):
        print("  (same idempotency key and proposal: existing action returned)")


def _action_command(args: argparse.Namespace) -> int:
    from pydantic import ValidationError

    from .actions import workflow
    from .actions.models import ProposalIn

    try:
        if args.action_command == "propose":
            try:
                proposal = ProposalIn(
                    action_type=args.type,
                    target=args.target,
                    amount=args.amount,
                    currency=args.currency,
                    reason=args.reason,
                    expected_impact=args.impact,
                    rollback_plan=args.rollback,
                    evidence_refs=args.evidence or [],
                    case_id=args.case,
                    draft_id=args.draft,
                    idempotency_key=args.key,
                )
            except ValidationError as error:
                message = _first_validation_message(error)
                try:
                    workflow.record_validation_refusal(args.db, _actor_from_args(args), message)
                except ValidationError:
                    pass  # the actor itself is malformed; nothing to attribute the refusal to
                print(f"REFUSED: {message}")
                return 2
            _print_action(workflow.propose(args.db, _actor_from_args(args), proposal))
        elif args.action_command == "approve":
            _print_action(workflow.approve(args.db, _actor_from_args(args), args.action_id))
        elif args.action_command == "reject":
            _print_action(workflow.reject(args.db, _actor_from_args(args), args.action_id, args.reason))
        elif args.action_command == "execute":
            _print_action(workflow.execute(args.db, _actor_from_args(args), args.action_id))
        elif args.action_command == "reverse":
            _print_action(workflow.reverse(args.db, _actor_from_args(args), args.action_id, args.reason))
        elif args.action_command == "show":
            result = workflow.show(args.db, args.action_id)
            _print_action(result)
            print(f"  reason: {result['reason']}")
            print(f"  impact: {result['expected_impact']}  rollback: {result['rollback_plan']}")
            print(f"  impact summary: {result['impact_summary']}")
            for approval in result["approvals"]:
                print(f"  approval: {approval['approver_id']} ({approval['approver_role']}) {approval['decision']}")
            print(f"  verification: {result['verification']}")
            for event in result["events"]:
                print(f"  event {event['event_id']}: {event['event_type']} by {event['actor_id']} -> {event['outcome']}")
        elif args.action_command == "list":
            for result in workflow.list_actions(args.db, args.status):
                _print_action(result)
    except ValidationError as error:
        print(f"REFUSED: {_first_validation_message(error)}")
        return 2
    except workflow.AuthorizationError as error:
        print(f"DENIED: {error}")
        return 3
    except workflow.WorkflowError as error:
        print(f"REFUSED: {error}")
        return 1
    return 0


def _first_validation_message(error) -> str:
    # Pydantic messages name the field and the rule. Input values are hidden by the models.
    first = error.errors()[0]
    location = ".".join(str(part) for part in first.get("loc", ())) or "input"
    return f"{location}: {first.get('msg', 'invalid')}"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m data_pipeline",
        description="Build the copilot database from the seed and pull live events.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    build = subparsers.add_parser("build", help="Prepare the database and pull live events.")
    build.add_argument(
        "--force", action="store_true", help="Rebuild the database even if it matches the seed."
    )
    build.add_argument("--seed-dir", type=Path, default=SEED_RUN, help="Seed revision directory to build from.")
    build.add_argument("--db", type=Path, default=DATABASE_PATH, help="Database path to create or reuse.")
    build.add_argument("--no-sync", action="store_true", help="Build only from the selected seed revision.")
    build.add_argument(
        "--documents", choices=("records", "extract"), default="extract",
        help="extract (default): read each document file, reconcile it, and quarantine failures. "
             "records: legacy, use the seed's pre-extracted text.",
    )
    build.add_argument(
        "--ocr", choices=("none", "llamaparse"), default="none",
        help="OCR for images in extract mode. none (default): images are quarantined. "
             "llamaparse: upload to LlamaCloud (opt-in, synthetic data only).",
    )
    build.set_defaults(handler=_build_command)
    sync = subparsers.add_parser("sync", help="Pull new live events into the database.")
    sync.set_defaults(handler=_sync_command)
    parse_document = subparsers.add_parser(
        "parse-document",
        help="Parse one stored PDF/image with LlamaParse and save masked Markdown.",
    )
    parse_document.add_argument("document_id", help="Stored document ID, e.g. EVID-000002")
    parse_document.add_argument("--db", type=Path, default=DATABASE_PATH)
    parse_document.add_argument("--seed-dir", type=Path, default=SEED_RUN)
    parse_document.set_defaults(handler=_parse_document_command)
    split = subparsers.add_parser(
        "split",
        help="Write the frozen train/validation/test split once, or verify it with --check.",
    )
    split.add_argument("--db", type=Path, default=DATABASE_PATH)
    split.add_argument("--seed-dir", type=Path, default=SEED_RUN)
    split.add_argument("--version", choices=("split_v1", "split_v2"), default="split_v1")
    split.add_argument("--check", action="store_true", help="Verify the existing split.")
    split.set_defaults(handler=_split_command)
    rules = subparsers.add_parser(
        "rules",
        help="Learn and freeze rules_v1 from the training split once, or verify with --check.",
    )
    rules.add_argument("--db", type=Path, default=DATABASE_PATH)
    rules.add_argument("--check", action="store_true", help="Verify the existing rules.")
    rules.set_defaults(handler=_rules_command)
    model = subparsers.add_parser(
        "model",
        help="Fit and freeze model_v1 on the training split once, or verify it with --check.",
    )
    model.add_argument("--db", type=Path, default=DATABASE_PATH)
    model.add_argument("--check", action="store_true", help="Verify the existing model.")
    model.set_defaults(handler=_model_command)
    score = subparsers.add_parser("score", help="Score every transaction and write the scores table.")
    score.add_argument("--db", type=Path, default=DATABASE_PATH)
    score.set_defaults(handler=_score_command)
    score_pending = subparsers.add_parser(
        "score-pending", help="Score live transactions that have no score yet (real-time catch-up, idempotent)."
    )
    score_pending.add_argument("--db", type=Path, default=DATABASE_PATH)
    score_pending.set_defaults(handler=_score_pending_command)
    evaluate = subparsers.add_parser(
        "evaluate",
        help="Report precision and recall at several budgets. The test split needs --final.",
    )
    evaluate.add_argument("--split", choices=("validation", "test"), required=True)
    evaluate.add_argument("--final", action="store_true", help="Required for the test split (one-time).")
    evaluate.add_argument("--rerun", action="store_true", help="Allow a second test run; it is logged.")
    evaluate.add_argument("--db", type=Path, default=DATABASE_PATH)
    evaluate.set_defaults(handler=_evaluate_command)
    links = subparsers.add_parser(
        "links",
        help="Select and freeze the link policy on the training split once, or verify it with --check.",
    )
    links.add_argument("--db", type=Path, default=DATABASE_PATH)
    links.add_argument("--check", action="store_true", help="Verify the existing link policy.")
    links.set_defaults(handler=_links_command)
    correlate = subparsers.add_parser("correlate", help="Group alerts into cases and write them.")
    correlate.add_argument("--db", type=Path, default=DATABASE_PATH)
    correlate.set_defaults(handler=_correlate_command)
    evaluate_cases = subparsers.add_parser(
        "evaluate-cases",
        help="Report case and ring metrics for the training or validation split. The test split is not read.",
    )
    evaluate_cases.add_argument("--split", choices=("train", "validation"), required=True)
    evaluate_cases.add_argument("--db", type=Path, default=DATABASE_PATH)
    evaluate_cases.set_defaults(handler=_evaluate_cases_command)

    index = subparsers.add_parser("index", help="Rebuild the FTS5 search index from masked silver text.")
    index.add_argument("--db", type=Path, default=DATABASE_PATH)
    index.set_defaults(handler=_index_command)

    search_parser = subparsers.add_parser("search", help="Keyword search over masked text, with citations.")
    search_parser.add_argument("query")
    search_parser.add_argument("--db", type=Path, default=DATABASE_PATH)
    _add_principal_arguments(search_parser)
    search_parser.add_argument("--merchant", help="Filter by merchant ID (refused for a merchant user asking for another).")
    search_parser.add_argument("--reason", help="Filter by reason code.")
    search_parser.add_argument("--payment-method", dest="payment_method")
    search_parser.add_argument("--source-type", dest="source_type")
    search_parser.add_argument("--from", dest="date_from", help="Earliest event date, YYYY-MM-DD.")
    search_parser.add_argument("--to", dest="date_to", help="Latest event date, YYYY-MM-DD.")
    search_parser.add_argument("-k", type=int, default=5)
    search_parser.set_defaults(handler=_search_command)

    draft_parser = subparsers.add_parser(
        "draft",
        help="Draft a representment for one dispute: LLM judges relevance and quotes, code writes the letter.",
    )
    draft_parser.add_argument("dispute_id")
    draft_parser.add_argument("--db", type=Path, default=DATABASE_PATH)
    _add_principal_arguments(draft_parser)
    draft_parser.add_argument("--no-llm", action="store_true", help="Do not call the model; record llm_disabled.")
    draft_parser.add_argument("--model", help="Model name. Defaults to LLM_MODEL from the environment or .env.")
    draft_parser.set_defaults(handler=_draft_command)

    evidence_parser = subparsers.add_parser("dispute-evidence", help="Evidence set and missing items for one dispute.")
    evidence_parser.add_argument("dispute_id")
    evidence_parser.add_argument("--db", type=Path, default=DATABASE_PATH)
    _add_principal_arguments(evidence_parser)
    evidence_parser.set_defaults(handler=_dispute_evidence_command)

    eval_parser = subparsers.add_parser("eval-retrieval", help="Golden-set retrieval metrics on the seed.")
    eval_parser.add_argument("--db", type=Path, default=DATABASE_PATH)
    eval_parser.add_argument("-k", type=int, default=5)
    eval_parser.set_defaults(handler=_eval_retrieval_command)

    action = subparsers.add_parser(
        "action",
        help="Privileged actions: propose, approve, reject, execute, reverse, show, list (approval workflow).",
    )
    action.add_argument("--db", type=Path, default=DATABASE_PATH)
    action_sub = action.add_subparsers(dest="action_command", required=True)

    def _actor_arguments(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("--actor", required=True, help="Actor ID, e.g. analyst.ravi (declared, not authenticated).")
        parser.add_argument(
            "--role", required=True, help="analyst, approver or senior_approver (declared, not authenticated)."
        )

    propose = action_sub.add_parser("propose", help="Propose a privileged action with its evidence and rollback plan.")
    propose.add_argument("--type", required=True, choices=("payout_hold", "refund", "representment"))
    propose.add_argument(
        "--target", required=True,
        help="Merchant ID (payout_hold), transaction ID (refund) or dispute ID (representment).",
    )
    propose.add_argument("--draft", help="Draft ID from the draft command (representment only).")
    propose.add_argument("--amount", help="Amount, required for refunds (e.g. 1200.00).")
    propose.add_argument("--currency", help="Currency code, required for refunds (e.g. INR).")
    propose.add_argument("--reason", required=True)
    propose.add_argument("--impact", required=True, help="Expected customer or merchant impact.")
    propose.add_argument("--rollback", required=True, help="How the action is reversed.")
    propose.add_argument("--evidence", action="append", help="Evidence reference, e.g. EVID-000002. Repeatable.")
    propose.add_argument("--case", help="Case ID the action belongs to, e.g. CASE-0001.")
    propose.add_argument("--key", required=True, help="Idempotency key (8 to 64 characters).")
    _actor_arguments(propose)

    for name, help_text in (
        ("approve", "Record an approval. The requester cannot approve their own action."),
        ("execute", "Run an approved action in the simulator and verify it."),
        ("show", "Show one action with its approvals and audit events."),
    ):
        sub = action_sub.add_parser(name, help=help_text)
        sub.add_argument("action_id")
        if name != "show":
            _actor_arguments(sub)

    reject = action_sub.add_parser("reject", help="Reject a proposed action.")
    reject.add_argument("action_id")
    reject.add_argument("--reason", required=True)
    _actor_arguments(reject)

    reverse = action_sub.add_parser("reverse", help="Reverse an executed action in the simulator.")
    reverse.add_argument("action_id")
    reverse.add_argument("--reason", required=True)
    _actor_arguments(reverse)

    list_parser = action_sub.add_parser("list", help="List actions, optionally by status.")
    list_parser.add_argument("--status", choices=("proposed", "approved", "rejected", "executed", "verified", "reversed"))

    action.set_defaults(handler=_action_command)
    return parser


def _add_principal_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--role", default="analyst", help="analyst, support_agent, merchant_user or investigator.")
    parser.add_argument("--merchant-scope", dest="merchant_scope", help="The merchant a merchant user belongs to.")
    parser.add_argument(
        "--entitlement", action="append", help="Entitlement, e.g. restricted_notes (investigator only)."
    )


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except (OSError, ValueError) as error:
        print(f"data_pipeline: {error}", file=sys.stderr)
        return 2
