from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def append_audit_record(audit_dir: str | Path, record: dict[str, Any]) -> Path:
    audit_dir = Path(audit_dir)
    audit_dir.mkdir(parents=True, exist_ok=True)
    timestamp = record.get("timestamp") or datetime.now(timezone.utc).isoformat()
    dt = datetime.fromisoformat(str(timestamp).replace("Z", "+00:00"))
    out = audit_dir / f"{dt:%Y-%m}.jsonl"
    payload = dict(record)
    payload["timestamp"] = dt.isoformat().replace("+00:00", "Z")
    with out.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
    return out
