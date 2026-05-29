import json
import sys
from pathlib import Path

order_id = sys.argv[1] if len(sys.argv) > 1 else "1063652"
report_path = sys.argv[2] if len(sys.argv) > 2 else "reports/gap-report.json"
data = json.loads(Path(report_path).read_text(encoding="utf-8"))
order = next((o for o in data["orders"] if o["order_number"] == order_id), None)
if not order:
    print(f"order {order_id} not in report")
    sys.exit(1)
print(f"=== {order['order_number']} — {order['customer']} ({order['job_name']}) ===")
print(f"err: {order['expand_bom_error']}")
for section, diffs in order["diffs_by_section"].items():
    print(f"\n[{section}]")
    for d in diffs:
        mark = {"MATCH": "OK ", "QTY_MISMATCH": "QTY", "MISSING_FROM_MATH": "MIS", "EXTRA_IN_MATH": "XTR"}.get(d["status"], "???")
        print(f"  {mark}  {d['category']:<25} exp={d['expected_qty']:<5} math={d['computed_qty']:<5}  exp_sku={d['expected_skus']}  math_sku={d['computed_skus']}")
