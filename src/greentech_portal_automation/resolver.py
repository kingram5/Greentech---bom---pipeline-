from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .bundles import FlashingBundle
from .models import CustomerMatrix, MatrixRow, normalize, fuzzy_matches
from .stock import StockSnapshot


@dataclass(slots=True)
class POInput:
    text: str
    category: str
    quantity: int = 1
    source: str = "unknown"
    line_index: int = 0
    customer_slug: str | None = None


@dataclass(slots=True)
class BundleExpansion:
    parent_sku: str
    child_sku: str
    qty_per_unit: int
    total_qty: int
    manufacturer: str = ""


@dataclass(slots=True)
class ResolutionResult:
    po_text: str
    customer: str
    category: str
    line_index: int
    resolution_layer: int
    confidence: float
    routing_decision: str
    sku_resolved: str | None
    reasoning: str
    flags: list[str] = field(default_factory=list)
    alternates_considered: list[str] = field(default_factory=list)
    hard_bundle: BundleExpansion | None = None
    checklist_key: str | None = None
    stock_qty: int | None = None

    def as_dict(self) -> dict[str, Any]:
        data = {
            "po_text": self.po_text,
            "customer": self.customer,
            "category": self.category,
            "line_index": self.line_index,
            "resolution_layer": self.resolution_layer,
            "confidence": self.confidence,
            "routing_decision": self.routing_decision,
            "sku_resolved": self.sku_resolved,
            "reasoning": self.reasoning,
            "flags": list(self.flags),
            "alternates_considered": list(self.alternates_considered),
            "checklist_key": self.checklist_key,
            "stock_qty": self.stock_qty,
        }
        if self.hard_bundle:
            data["hard_bundle"] = {
                "parent_sku": self.hard_bundle.parent_sku,
                "child_sku": self.hard_bundle.child_sku,
                "qty_per_unit": self.hard_bundle.qty_per_unit,
                "total_qty": self.hard_bundle.total_qty,
                "manufacturer": self.hard_bundle.manufacturer,
            }
        return data


def resolve_po_line(
    matrix: CustomerMatrix,
    po: POInput,
    *,
    stock: StockSnapshot | None = None,
    flashing_bundles: dict[str, FlashingBundle] | None = None,
    checklist_key: str | None = None,
) -> ResolutionResult:
    text_norm = normalize(po.text)
    row: MatrixRow | None = None
    layer = 5
    confidence = 0.0
    routing = "PARK_FOR_HUMAN"
    reasoning = "No match found; park for human review."
    flags: list[str] = []
    alternates: list[str] = []
    sku_resolved: str | None = None

    for candidate in matrix.lines:
        if normalize(candidate.primary_sku) == text_norm:
            row = candidate
            layer = 1
            confidence = 1.0
            sku_resolved = candidate.primary_sku
            reasoning = f"Exact SKU match on {candidate.primary_sku}."
            flags.append("exact_match")
            break

    if row is None:
        for candidate in matrix.lines:
            if any(fuzzy_matches(alias, po.text) for alias in candidate.aliases):
                row = candidate
                layer = 2
                confidence = 0.9
                sku_resolved = candidate.primary_sku
                reasoning = f"Alias/description match on {candidate.primary_sku}."
                flags.append("alias_match")
                break

    category_default = matrix.category_default(po.category)
    if row is None and category_default is not None:
        if stock is not None and stock.available(po.text) > 0:
            layer = 4
            confidence = 0.5
            sku_resolved = po.text
            routing = "PARK_FOR_HUMAN"
            reasoning = f"Global stock match on {po.text} without a matrix entry."
            flags.append("no_matrix_entry")
        else:
            layer = 3
            confidence = 0.7
            sku_resolved = str(category_default.get("sku", "")).strip() or None
            routing = "BUILD_QUOTE"
            reasoning = f"Category default used for {po.category}."
            flags.append("category_default")
    elif row is None and category_default is None:
        return ResolutionResult(
            po_text=po.text,
            customer=matrix.customer,
            category=po.category,
            line_index=po.line_index,
            resolution_layer=5,
            confidence=0.0,
            routing_decision="REQUEST_A_QUOTE",
            sku_resolved=None,
            reasoning=f"No category default for {po.category}; request a quote.",
            flags=["no_category_default"],
            alternates_considered=[],
            checklist_key=checklist_key,
        )

    if row is not None:
        alternates = list(row.preferred_alternates)
        if row.blocked or row.primary_sku in matrix.blocked_skus:
            return ResolutionResult(
                po_text=po.text,
                customer=matrix.customer,
                category=po.category,
                line_index=po.line_index,
                resolution_layer=layer,
                confidence=confidence,
                routing_decision="PARK_FOR_HUMAN",
                sku_resolved=row.primary_sku,
                reasoning=f"SKU {row.primary_sku} is blocked; park and ping Kyle.",
                flags=["blocked_sku"],
                alternates_considered=alternates,
                checklist_key=checklist_key,
            )
        if row.discontinued:
            return ResolutionResult(
                po_text=po.text,
                customer=matrix.customer,
                category=po.category,
                line_index=po.line_index,
                resolution_layer=layer,
                confidence=confidence,
                routing_decision="PARK_FOR_HUMAN",
                sku_resolved=row.primary_sku,
                reasoning=f"SKU {row.primary_sku} is discontinued; park and ping Kyle.",
                flags=["discontinued_sku"],
                alternates_considered=alternates,
                checklist_key=checklist_key,
            )
        sku_resolved = row.primary_sku
        routing = "QUICK_ORDER" if confidence >= 0.9 else "BUILD_QUOTE"
        if layer == 2:
            reasoning = f"Alias match on {row.primary_sku}."
        elif layer == 1:
            reasoning = f"Exact SKU match on {row.primary_sku}."

    stock_qty = None
    if stock is not None and sku_resolved:
        stock_qty = stock.available(sku_resolved)
        if stock_qty < po.quantity:
            routing = "PARK_FOR_HUMAN"
            flags.append("stock_out")
            reasoning = f"Resolved SKU {sku_resolved} is short on stock ({stock_qty} available, {po.quantity} needed)."

    hard_bundle = None
    if sku_resolved and flashing_bundles and sku_resolved in flashing_bundles:
        bundle = flashing_bundles[sku_resolved]
        hard_bundle = BundleExpansion(
            parent_sku=sku_resolved,
            child_sku=bundle.screw_sku,
            qty_per_unit=bundle.qty_per_flashing,
            total_qty=bundle.qty_per_flashing * po.quantity,
            manufacturer=bundle.manufacturer,
        )
        flags.append("hard_bundle")

    if layer == 3:
        routing = "BUILD_QUOTE"
    elif layer in (1, 2) and routing != "PARK_FOR_HUMAN":
        routing = "QUICK_ORDER"

    return ResolutionResult(
        po_text=po.text,
        customer=matrix.customer,
        category=po.category,
        line_index=po.line_index,
        resolution_layer=layer,
        confidence=confidence,
        routing_decision=routing,
        sku_resolved=sku_resolved,
        reasoning=reasoning,
        flags=flags,
        alternates_considered=alternates,
        hard_bundle=hard_bundle,
        checklist_key=checklist_key,
        stock_qty=stock_qty,
    )
