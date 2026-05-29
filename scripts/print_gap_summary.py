import json
from pathlib import Path

data = json.loads(Path("reports/gap-report.json").read_text(encoding="utf-8"))
s = data["summary"]
print(f"orders={s['total_orders']}  matched={s['fully_matched']}  failed={s['failed']}  expand_errors={s['expand_bom_errors']}")
print("--- spec gap top reasons ---")
for reason, count in s["spec_gap_top_reasons"]:
    print(f"  {count}x  {reason}")
print("--- category gap top reasons ---")
for c in s["category_gap_top_reasons"]:
    print(f"  {c['count']:>2}x  {c['section']:<10} {c['category']:<25} {c['status']}")
print("--- per-order outcomes ---")
for o in data["orders"]:
    err = o["expand_bom_error"] or ""
    err = (err[:60] + "...") if len(err) > 60 else err
    print(f"  {o['order_number']:<10}  matched={str(o['fully_matched']):<5}  err={err}")
