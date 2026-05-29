from __future__ import annotations

import argparse
import json
from pathlib import Path

from .audit import append_audit_record
from .bundles import load_flashing_bundles
from .checklist import load_companion_checklists
from .gmail_watcher import GmailAttachmentWatcher
from .matrix import load_customer_matrix, load_customer_matrix_by_slug
from .resolver import POInput, resolve_po_line
from .runtime import WatchLoopConfig, run_cycle, run_loop
from .stock import load_stock_snapshot


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gtpa")
    sub = parser.add_subparsers(dest="command", required=True)

    ingest = sub.add_parser("ingest-stock", help="Save the latest xlsx attachment to a local path")
    ingest.add_argument("--target", required=True)
    ingest.add_argument("--host")
    ingest.add_argument("--username")
    ingest.add_argument("--password")

    resolve = sub.add_parser("resolve", help="Resolve a PO line against the matrix")
    matrix_group = resolve.add_mutually_exclusive_group(required=True)
    matrix_group.add_argument("--matrix", help="Path to a customer matrix JSON file")
    matrix_group.add_argument("--customer-slug", help="Customer matrix slug under data/customer-matrices")
    resolve.add_argument("--po-text", required=True)
    resolve.add_argument("--category", required=True)
    resolve.add_argument("--quantity", type=int, default=1)
    resolve.add_argument("--stock")
    resolve.add_argument("--bundles")
    resolve.add_argument("--checklists")
    resolve.add_argument("--audit-dir", required=True)
    resolve.add_argument("--line-index", type=int, default=0)

    loop = sub.add_parser("run-loop", help="Run the unattended Gmail→stock→resolver watcher")
    loop.add_argument("--stock-target", required=True)
    loop.add_argument("--matrix", help="Default matrix JSON path for PO lines without a slug")
    loop.add_argument("--matrix-slug", help="Default customer matrix slug for PO lines without an explicit slug")
    loop.add_argument("--audit-dir", required=True)
    loop.add_argument("--heartbeat-log", required=True)
    loop.add_argument("--pending-po")
    loop.add_argument("--bundles")
    loop.add_argument("--checklists")
    loop.add_argument("--interval-seconds", type=int, default=900)
    loop.add_argument("--host")
    loop.add_argument("--username")
    loop.add_argument("--password")
    loop.add_argument("--mailbox", default="INBOX")
    loop.add_argument("--max-cycles", type=int)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "ingest-stock":
        watcher = GmailAttachmentWatcher(
            host=args.host,
            username=args.username,
            password=args.password,
            target_path=args.target,
        )
        saved = watcher.poll_once()
        print(json.dumps([{"uid": a.uid, "filename": a.filename, "path": str(a.path)} for a in saved], indent=2))
        return 0

    if args.command == "resolve":
        if args.customer_slug:
            matrix = load_customer_matrix_by_slug(args.customer_slug)
        else:
            matrix = load_customer_matrix(args.matrix)
        stock = load_stock_snapshot(args.stock) if args.stock else None
        bundles = load_flashing_bundles(args.bundles) if args.bundles else None
        checklist = load_companion_checklists(args.checklists) if args.checklists else None
        po = POInput(text=args.po_text, category=args.category, quantity=args.quantity, line_index=args.line_index, customer_slug=args.customer_slug)
        result = resolve_po_line(matrix, po, stock=stock, flashing_bundles=bundles)
        payload = result.as_dict()
        if checklist:
            payload["checklist_items"] = checklist.items_for(args.category)
        append_audit_record(args.audit_dir, {
            "timestamp": None,
            "customer": result.customer,
            "po_source": "cli",
            "line_index": result.line_index,
            "resolution_layer": result.resolution_layer,
            "confidence": result.confidence,
            "sku_resolved": result.sku_resolved,
            "alternates_considered": result.alternates_considered,
            "reasoning": result.reasoning,
            "routing_decision": result.routing_decision,
            "flags": result.flags,
        })
        print(json.dumps(payload, indent=2))
        return 0

    if args.command == "run-loop":
        config = WatchLoopConfig(
            stock_target_path=Path(args.stock_target),
            matrix_path=Path(args.matrix) if args.matrix else None,
            matrix_slug=args.matrix_slug,
            audit_dir=Path(args.audit_dir),
            heartbeat_log=Path(args.heartbeat_log),
            pending_po_path=Path(args.pending_po) if args.pending_po else None,
            bundles_path=Path(args.bundles) if args.bundles else None,
            checklists_path=Path(args.checklists) if args.checklists else None,
            interval_seconds=args.interval_seconds,
            gmail_host=args.host,
            gmail_username=args.username,
            gmail_password=args.password,
            mailbox=args.mailbox,
        )
        run_loop(config, max_cycles=args.max_cycles)
        return 0

    return 1
