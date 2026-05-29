from greentech_portal_automation.bom_pdf_parser import parse_bom_pdf

PATH = r"C:\Users\kylei\Box\000 - DFW Customers\Kyle Ingram\Plansets and BOMs\1063652.pdf"

quote = parse_bom_pdf(PATH)
print(f"Quote: Q{quote.quote_number} rev {quote.revision}")
print(f"Customer: {quote.customer}")
print(f"Job: {quote.job_name}")
print(f"PO: {quote.customer_po}")
print(f"Merchandise: ${quote.merchandise_total:,.2f}  Total: ${quote.grand_total:,.2f}")
print(f"Info lines ({len(quote.info_lines)}):")
for line in quote.info_lines:
    print(f"  - {line}")
print(f"Line items ({len(quote.line_items)}):")
for li in quote.line_items:
    print(f"  {li.ln:>2}  qty={li.qty:>3}  sku={li.sku!r}")
    print(f"      desc={li.description!r}")
