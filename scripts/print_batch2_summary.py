import json
from pathlib import Path
import sys

path = sys.argv[1] if len(sys.argv) > 1 else "reports/gap-report-batch2.json"
data = json.loads(Path(path).read_text(encoding="utf-8"))
s = data["summary"]
print(f"orders={s['total_orders']}  matched={s['fully_matched']}  failed={s['failed']}  errors={s['expand_bom_errors']}")
print("--- category gap top reasons ---")
for c in s["category_gap_top_reasons"]:
    print(f"  {c['count']:>2}x  {c['section']:<10} {c['category']:<22} {c['status']}")
print("--- per-order outcomes ---")
for o in data["orders"]:
    err = o["expand_bom_error"] or ""
    err = (err[:50] + "...") if len(err) > 50 else err
    print(f"  {o['order_number']:<25}  matched={str(o['fully_matched']):<5}  err={err}")
