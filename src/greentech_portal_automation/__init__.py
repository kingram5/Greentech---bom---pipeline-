"""Greentech portal automation toolkit."""

from .audit import append_audit_record
from .bom import (
    BomInput,
    expand_bom,
    expand_enphase_inverter_section,
    expand_enphase_storage_section,
    expand_panels_section,
    expand_racking_section,
    expand_solaredge_inverter_section,
    expand_solaredge_storage_section,
    expand_tesla_inverter_section,
    expand_tesla_storage_section,
    group_lines_by_section,
)
from .bundles import load_flashing_bundles
from .checklist import load_companion_checklists
from .gmail_watcher import GmailAttachmentWatcher
from .matrix import load_customer_matrix, load_customer_matrix_by_slug
from .models import CustomerMatrix, MatrixRow
from .resolver import POInput, ResolutionResult, resolve_po_line
from .runtime import WatchLoopConfig, run_cycle, run_loop
from .stock import StockSnapshot, StockWatcher, load_stock_snapshot

__all__ = [
    "append_audit_record",
    "BomInput",
    "CustomerMatrix",
    "expand_bom",
    "expand_enphase_inverter_section",
    "expand_enphase_storage_section",
    "expand_panels_section",
    "expand_racking_section",
    "expand_solaredge_inverter_section",
    "expand_solaredge_storage_section",
    "expand_tesla_inverter_section",
    "expand_tesla_storage_section",
    "GmailAttachmentWatcher",
    "GmailWatcherConfig",
    "GmailWatcherResult",
    "group_lines_by_section",
    "load_companion_checklists",
    "load_customer_matrix",
    "load_customer_matrix_by_slug",
    "load_flashing_bundles",
    "load_stock_snapshot",
    "MatrixRow",
    "POInput",
    "ResolutionResult",
    "resolve_po_line",
    "run_cycle",
    "run_loop",
    "StockSnapshot",
    "StockWatcher",
    "WatchLoopConfig",
]
