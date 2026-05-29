from __future__ import annotations

import json
from pathlib import Path

from .models import CustomerMatrix

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CUSTOMER_MATRIX_DIR = PROJECT_ROOT / "data" / "customer-matrices"


def load_customer_matrix(path: str | Path) -> CustomerMatrix:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return CustomerMatrix.from_dict(payload)


def load_customer_matrix_by_slug(slug: str) -> CustomerMatrix:
    path = CUSTOMER_MATRIX_DIR / f"{slug}.json"
    if not path.exists():
        raise FileNotFoundError(f"Customer matrix not found for slug {slug!r}: {path}")
    return load_customer_matrix(path)
