"""Render a sample Bid Request PDF from the Jino Jacob PW example + rasterize to PNG."""
import pypdfium2 as pdfium

from greentech_portal_automation.bom_pdf import BomDoc, BomLineItem, render_bom_pdf

doc = BomDoc(
    installer_name="Good Faith Energy",
    installer_address=["4122 Billy Mitchell Drive", "Addison, TX  75001"],
    po_number="P203347BOE PW",
    order_date="04/29/2026",
    date_scheduled="04/28/2026",
    buyer="admin",
    line_items=[
        BomLineItem("1841000-01-Y", "Gateway 3", 1),
        BomLineItem("1707000-21-Y", "Domestic Powerwall 3", 1),
        BomLineItem("1807000-20-Y", "Domestic Powerwall 3 Expansion", 1),
        BomLineItem("1875157-05-C", "Harness 0.5M, PW3 Expansion", 1),
        BomLineItem("1978069-00-B", "Expansion Wall Mount Kit, PW3 Expansion", 1),
        BomLineItem("1549184-00-C", '2" Hub for Gateway', 1),
        BomLineItem("2045796-00-A", "Tesla Remote Meter, NA (2CTs)", 1),
        BomLineItem("2045794-00-D", "RS485 Harness, TRM, NAM", 1),
    ],
)

pdf_path = "reports/sample-bid-request.pdf"
render_bom_pdf(doc, pdf_path)

pdf = pdfium.PdfDocument(pdf_path)
img = pdf[0].render(scale=2.0).to_pil()
png_path = "reports/sample-bid-request.png"
img.save(png_path)
print(f"PDF: {pdf_path}")
print(f"PNG: {png_path}")
