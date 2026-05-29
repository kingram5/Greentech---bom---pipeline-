from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class FlashingBundle:
    flashing_sku: str
    manufacturer: str
    screw_sku: str
    qty_per_flashing: int


def load_flashing_bundles(path: str | Path) -> dict[str, FlashingBundle]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    bundles: dict[str, FlashingBundle] = {}
    for row in payload.get("bundles", []):
        bundle = FlashingBundle(
            flashing_sku=str(row["flashing_sku"]),
            manufacturer=str(row.get("manufacturer", "")),
            screw_sku=str(row["screw_sku"]),
            qty_per_flashing=int(row["qty_per_flashing"]),
        )
        bundles[bundle.flashing_sku] = bundle
    return bundles
