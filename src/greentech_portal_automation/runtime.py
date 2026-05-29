from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .audit import append_audit_record
from .bundles import load_flashing_bundles
from .checklist import load_companion_checklists
from .gmail_watcher import GmailAttachmentWatcher
from .matrix import load_customer_matrix, load_customer_matrix_by_slug
from .resolver import POInput, resolve_po_line
from .stock import load_stock_snapshot


@dataclass(slots=True)
class WatchLoopConfig:
    stock_target_path: Path
    audit_dir: Path
    heartbeat_log: Path
    matrix_path: Path | None = None
    matrix_slug: str | None = None
    pending_po_path: Path | None = None
    bundles_path: Path | None = None
    checklists_path: Path | None = None
    interval_seconds: int = 900
    gmail_host: str | None = None
    gmail_username: str | None = None
    gmail_password: str | None = None
    mailbox: str = "INBOX"


@dataclass(slots=True)
class CycleResult:
    attachment_saved: list[dict[str, Any]] = field(default_factory=list)
    resolved_lines: list[dict[str, Any]] = field(default_factory=list)
    heartbeat: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class PendingPOBatch:
    source: str
    items: list[POInput]


def load_pending_po_batch(path: str | Path) -> PendingPOBatch:
    path = Path(path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        source = str(payload.get("source", path.name))
        raw_items = payload.get("items", [])
    else:
        source = path.name
        raw_items = payload
    items = [
        POInput(
            text=str(item.get("text", "")).strip(),
            category=str(item.get("category", "")).strip(),
            quantity=int(item.get("quantity", 1)),
            source=str(item.get("source", source)),
            line_index=int(item.get("line_index", idx)),
            customer_slug=(str(item.get("customer_slug")).strip() or None) if item.get("customer_slug") is not None else None,
        )
        for idx, item in enumerate(raw_items)
    ]
    return PendingPOBatch(source=source, items=items)


def render_companion_checklist(category: str, checklist_path: str | Path | None) -> list[str]:
    if not checklist_path:
        return []
    checklist = load_companion_checklists(checklist_path)
    return checklist.items_for(category)


def write_heartbeat(log_path: str | Path, payload: dict[str, Any]) -> Path:
    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(payload)
    payload.setdefault("timestamp", datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"))
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
    return log_path


def _load_matrix_for(config: WatchLoopConfig, customer_slug: str | None):
    if customer_slug:
        return load_customer_matrix_by_slug(customer_slug)
    if config.matrix_slug:
        return load_customer_matrix_by_slug(config.matrix_slug)
    if config.matrix_path is None:
        raise ValueError("Either matrix_path or matrix_slug must be provided")
    return load_customer_matrix(config.matrix_path)


def run_cycle(config: WatchLoopConfig) -> CycleResult:
    watcher = GmailAttachmentWatcher(
        host=config.gmail_host,
        username=config.gmail_username,
        password=config.gmail_password,
        target_path=config.stock_target_path,
        mailbox=config.mailbox,
    )
    attachment_saved = watcher.poll_once()
    stock = load_stock_snapshot(config.stock_target_path) if config.stock_target_path.exists() else None
    bundles = load_flashing_bundles(config.bundles_path) if config.bundles_path else None
    checklist = load_companion_checklists(config.checklists_path) if config.checklists_path else None

    resolved_lines: list[dict[str, Any]] = []
    pending_count = 0
    if config.pending_po_path and config.pending_po_path.exists():
        pending_count = 1
        pending_mtime = config.pending_po_path.stat().st_mtime
        last_mtime_path = config.pending_po_path.with_suffix(config.pending_po_path.suffix + ".processed.json")
        last_mtime = None
        if last_mtime_path.exists():
            try:
                last_mtime = float(json.loads(last_mtime_path.read_text(encoding="utf-8")).get("mtime", 0))
            except Exception:
                last_mtime = None
        if last_mtime is None or pending_mtime > last_mtime:
            batch = load_pending_po_batch(config.pending_po_path)
            for po in batch.items:
                matrix = _load_matrix_for(config, po.customer_slug)
                result = resolve_po_line(matrix, po, stock=stock, flashing_bundles=bundles)
                payload = result.as_dict()
                payload["checklist_items"] = render_companion_checklist(po.category, config.checklists_path)
                append_audit_record(config.audit_dir, {
                    "timestamp": None,
                    "customer": result.customer,
                    "po_source": po.source,
                    "line_index": result.line_index,
                    "resolution_layer": result.resolution_layer,
                    "confidence": result.confidence,
                    "sku_resolved": result.sku_resolved,
                    "alternates_considered": result.alternates_considered,
                    "reasoning": result.reasoning,
                    "routing_decision": result.routing_decision,
                    "flags": result.flags,
                })
                resolved_lines.append(payload)
            last_mtime_path.write_text(json.dumps({"mtime": pending_mtime}), encoding="utf-8")

    heartbeat = {
        "event": "watcher_heartbeat",
        "gmail_attachment_saved": len(attachment_saved),
        "pending_present": bool(config.pending_po_path and config.pending_po_path.exists()),
        "pending_count": pending_count,
        "resolved_count": len(resolved_lines),
        "stock_path": str(config.stock_target_path),
        "matrix_path": str(config.matrix_path) if config.matrix_path else None,
        "matrix_slug": config.matrix_slug,
    }
    write_heartbeat(config.heartbeat_log, heartbeat)
    return CycleResult(
        attachment_saved=[{"uid": a.uid, "filename": a.filename, "path": str(a.path)} for a in attachment_saved],
        resolved_lines=resolved_lines,
        heartbeat=heartbeat,
    )


def run_loop(config: WatchLoopConfig, *, sleep_fn: Callable[[float], None] = time.sleep, max_cycles: int | None = None) -> None:
    cycles = 0
    while True:
        run_cycle(config)
        cycles += 1
        if max_cycles is not None and cycles >= max_cycles:
            return
        sleep_fn(max(1, int(config.interval_seconds)))
