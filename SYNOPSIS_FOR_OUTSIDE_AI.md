# Brainstorm Request — Distinguishing Portrait vs Landscape Solar Panels in Permit Planset Drawings

**Audience:** AI models (Claude, GPT, Gemini, etc.) being asked to propose novel methods.
**Deliverable requested:** A writeup proposing **at least 3 distinct methods** we have not already tried to reliably determine, from a residential solar planset PDF, whether each row of solar panels is installed PORTRAIT or LANDSCAPE on the roof. Each method should be concrete enough to implement, with rough cost/complexity/expected-accuracy estimates.

---

## 1. Problem statement

We are building an automated pipeline that converts a residential solar installer's "planset" (a multi-page PDF blueprint for a solar install) into a Bill of Materials we can ship as a wholesale order. Most of the BOM derives cleanly from the planset's text and basic vision extraction. **One piece is stubbornly hard: per-row panel orientation (portrait vs landscape).**

Why orientation matters: racking material quantities (rails, splices, attachments, deck screws) scale with **row length**. A row of N portrait panels is N × 44.65" long. A row of N landscape panels is N × 67.79" long — ~50% longer. Get orientation wrong, and rails / attachments are 30-50% off, which means undersize or oversize racking shipped to the job site.

Definitions:
- **PORTRAIT panel:** long edge (~67.79") runs UP the roof slope (perpendicular to the eave / gutter line). Short edge (~44.65") parallel to eave.
- **LANDSCAPE panel:** long edge runs ALONG the eave (parallel to gutter). Short edge points up the slope.

Most US residential is portrait. Commercial flat-roof is often landscape. Mixed-orientation residential installs do exist (typically when one roof face is too narrow for portrait).

---

## 2. What a planset looks like

A typical residential planset is a vector PDF, 10-25 pages, ANSI B sized (11" × 17"). The page that matters for layout is usually labeled "PV-2 SITE PLAN LAYOUT" or "ROOF PLAN & MODULES" — a top-down view of the house roof outline with solar panels drawn as rectangles or filled cells on each roof face.

Plansets vary widely in style:
- **Style A — outlined cells:** Each panel is a thin-line rectangle. Easy to count via vision.
- **Style B — solid-filled:** Each panel is a black-filled rectangle. Harder for vision-based counting at low DPI.
- **Style C — hatched setback zones:** The PV array is shown as a hatched colored zone with small red bars inside indicating each panel. Visually confusing.
- **Style D — isometric / 3D:** Drawing has perspective. Rare but happens.

Additionally, **roof faces are often ROTATED on the page** to fit the sheet — a gable roof on a house whose ridge runs NE-SW will be drawn at a 45° angle on the page. This breaks page-space aspect ratio heuristics: a physically-portrait panel can appear "wide" in page coordinates if the face is rotated.

Plansets often include EXISTING solar systems on the same drawing (when the customer is expanding an existing array). These must be excluded from the new BOM.

### Sample data point

One specific planset ("Steven Doyle," 29 panels, all physically portrait, mixed faces):
- Page 3 (PV-2 SITE PLAN) shows 3 distinct roof faces drawn at different angles
- Face 1: 1 row of 8 panels — drawn axis-aligned along the bottom of the page. Panels look TALL in page coordinates → physically portrait ✓
- Face 2: A larger array of 21 panels in 5 rows (6+6+3+3+3) — drawn rotated ~70° on the page. Panels in this face look WIDE in page coordinates. Physically portrait, but visual aspect on the page says landscape.

Asking a VLM "is this row portrait or landscape?" without correcting for face rotation gets Face 2 wrong every time.

---

## 3. Current pipeline (high level)

```
1. Gmail polls for new planset emails (subject = "Customer - PO / Job")
2. Text extraction (pdfplumber):
   - panel SKU, panel wattage (regex-based, 6 manufacturer patterns covered)
   - panel total count (parenthesized "(N) BRAND SOLAR" + string-sum fallback)
   - inverter family (enphase / solaredge / tesla_string / duracell)
3. VLM Pass 1 (Claude Sonnet 4.6 vision, ~144 dpi, 6 pages):
   "Which page is the site plan layout?"
   Returns: { layout_page: N }
4. Stage 2a (free): vector_layout.py
   - pdfplumber extracts all `rect` primitives on the layout page
   - aspect-ratio filter (1.10-1.50) + dominant-size cluster
   - union-find spatial clustering into roof faces
   - row detection within each face
   - Returns panel count + per-face row breakdown WHEN it works
   - Works perfectly on plansets where CAD tool exports panels as individual
     <rect> primitives. Fails when panels are polygons / paths / groups.
5. Stage 2b (paid fallback): VLM count pass (Sonnet 4.6, ~300 dpi, single page)
   - Sends the high-DPI page + 2 reference images (correct examples)
   - Returns: { panels_total, face_breakdown: [{face_id, rows: ["3p","4p"]}] }
6. Racking math (Unirac NXT formulas) using face_breakdown
7. Render Greentech-style BOM PDF, email to customer
```

The single weak link is step 5's orientation tagging. Count is reliable now (5/5 on our test set). Orientation is at ~60% (3/5).

---

## 4. What we have tried

### 4.1 Pure VLM prompt engineering (Claude Sonnet 4.6 vision)

Iterated through 5 prompt versions:
- **V1:** Single low-DPI call, all 6 pages, simple instruction. Counted right 4/5, orientation 1/5.
- **V2:** Two-pass — locate page first, then high-DPI count on just that page. Added "ignore EXISTING systems" guidance. Counts improved to 5/5. Orientation regressed to 0/5 (model started defaulting to landscape everywhere).
- **V3:** Added explicit panel dimensions (67.79" × 44.65") and "long edge runs up the slope = portrait" guidance. Orientation flipped to all-landscape uniformly across all 5 plansets. Made it worse.
- **V4:** Added 2 in-context reference images with correct labeled answers:
   1. Synthia (axis-aligned, all portrait) — proves portrait detection works on simple cases.
   2. Steven (rotated faces, physically portrait, looks landscape on page) — teaches the rotation correction.
   Counts 5/5, orientation 3/5. **Best result so far: 8/10 fully-correct planset score (count + orientation both right).**
- **V5:** Added a third reference image showing a known mixed-orientation case (Scott Design, 5L + 15p). Score regressed to 7/10 — VLM overgeneralized "mixed orientation is possible" and incorrectly added landscape rows to Steven (previously correct).

### 4.2 Model swap experiments

- **Claude Opus 4.7 vision:** Counterintuitively WORSE than Sonnet at counting these dense drawings. Hallucinated extra panels on multiple plansets (e.g. Alvin actual=13 → Opus=53, Scott actual=20 → Opus=80). Cost 5x Sonnet. Cancelled.
- **Claude Haiku 4.5 vision:** Counts 4/5 correct but invented extra roof faces (Steven actual 1 face/9 vs Haiku 3 faces/29 incorrectly clustered). Saves ~$13 per 1000 plansets, not worth the unreliability.

### 4.3 Vector PDF primitive extraction (no AI)

Parsed PDF `rect` primitives directly via pdfplumber:
- Filter rectangles by aspect ratio (1.10-1.50, panel-shaped)
- Find dominant size cluster (the actual panel symbol)
- Spatial union-find into roof faces
- Detect rows within each face

Result across 5 plansets:
- Steven Doyle: 29 panels exact (perfect count)
- Castro (reference): 31 panels found (8 spurious from legend/decoration)
- Synthia / Alvin / Scott / Unnamed: <5 panels found (1 of 5 plansets has vector rects)

Vector extraction is precise WHEN the CAD tool exported panels as individual primitives. Fails entirely when panels are polygons/paths/grouped objects (the majority).

**Critical limitation:** Even when vector works, it reports drawing-space aspect — a 12-rect column on a rotated roof face is tagged "landscape" even though the panels are physically portrait. Same rotation problem as VLM.

### 4.4 Higher render DPI

Bumped from 144 dpi to 300 dpi on the count pass. Improved counting accuracy (Steven went from 9 → 29 panels). No orientation improvement. Doubles VLM input token cost.

### 4.5 Confidence gate softening

Originally: refuse to ship BOM if VLM count ≠ text count. Caught real errors but blocked too many legitimate cases (text extractor is unreliable on multi-string microinverter plansets where it only catches one string's count). Softened to a warning + ship anyway. Drawings = source of truth.

### 4.6 Conservative defaults

Now instructed: "When uncertain, tag the row landscape. Landscape rows are longer, so racking BOM oversizes rather than undersizes — never short the customer on rails."

Plus a downstream rule: when every row in a planset is tagged portrait, apply a 10% buffer to length-driven racking categories (rails, splices, attachments, deck screws). Hedges against VLM being confidently wrong about portrait.

---

## 5. Current empirical results

Ground truth labels from human expert (the project owner, a solar wholesale rep):

| Planset | Total panels | Ground-truth layout | Current pipeline result |
|---|---|---|---|
| alvin-perkins | 13 | 9p + 4p | ✓ 13 panels, all portrait |
| scott-design | 20 | 5L + 15p (MIXED) | ⚠ 20 panels, all portrait (missed 5L row) |
| steven-doyle | 29 | 8p + 6p + 6p + 3p + 3p + 3p | ✓ 29 panels, all portrait |
| synthia-buice | 17 | 3p + 3p + 3p + 4p + 4p | ✓ 17 panels, all portrait |
| planset-unnamed | 30 | 6p + 9p + 4p + 1L + 4p + 2p + 4L (MIXED) | ⚠ 30 panels, all landscape (missed mixed) |

Synthia and Steven are in the VLM reference image set, so they're partial "in-distribution" — true held-out is 1 of 3 fully correct (Alvin only).

**The remaining failure mode is mixed-orientation plansets.** VLM consistently produces uniform orientation across all rows of a planset, when in reality 10-20% of jobs have at least one face in a different orientation than the rest.

---

## 6. Constraints

- **Budget per planset:** ~$0.05 in API/compute cost is acceptable. We're at ~$0.025/planset currently with Sonnet 4.6 + 2 reference images.
- **Latency:** 30-60 sec/planset is fine. We don't need sub-second.
- **Implementation environment:** Python 3.12, uv-managed env. Have access to:
   - pdfplumber, pypdfium2 (vector PDF reading + raster rendering)
   - PIL/Pillow (image manipulation)
   - OpenCV (cv2) + numpy (computer vision)
   - Anthropic SDK (Claude Sonnet 4.6, Opus 4.7, Haiku 4.5 — all vision-capable)
   - OpenAI SDK and Gemini SDK available if needed
- **Ground truth:** Currently 5 plansets with hand-labeled per-row orientation. Could collect 20-50 more if a method needs more.
- **No human-in-the-loop preferred** for production (Kyle wants autopilot), though a quick "confirm orientation per face?" step would be acceptable as a fallback.
- **Plansets are vector PDFs** (text extracts cleanly via pdfplumber), but panel rendering varies by CAD tool: rects, polygons, paths, grouped objects, hatched zones with overlay symbols.

---

## 7. What inputs/signals are available

For each planset PDF:
- Full text (page-by-page) via pdfplumber
- Full vector primitives (rects, polygons, lines, paths) via pdfplumber
- Rendered images at any DPI via pypdfium2
- Manufacturer panel dimensions (we look up from a known table once we have the SKU)
- Total panel count (text-extracted, sometimes unreliable on multi-string systems)
- The site plan page index (VLM Pass 1 reliably identifies it)
- Cluster geometry of detected panel rectangles (when vector extraction works): bounding boxes, centroids, spatial relationships
- Sometimes labels in the drawing like "(E)" (existing), "(N)" (new), "STRING 1: 12 MODULES" — extractable via regex on text
- Roof outline polygons (drawn as line paths in the PDF, extractable)

---

## 8. Methods explicitly NOT to propose (already tried or covered)

- Direct VLM prompting with prose orientation rules — exhausted at V3
- Sending more than 2 reference images — regression at V5
- Switching to Opus or Haiku for the VLM call — tested, worse
- Pure vector PDF rect extraction — only works for ~20% of plansets
- Higher DPI alone — already at 300dpi, no further orientation gain
- Manual review of every planset — Kyle wants autopilot

---

## 9. Hypotheses about why orientation is hard

1. **Roof face rotation breaks page-space aspect ratio.** A physically-portrait panel on a 70°-rotated roof face renders as a wide rectangle. VLM and vector extraction both read drawing-space, not physical roof-space.
2. **The orientation indicator in the drawing is the EAVE direction** — but eaves are not consistently labeled in plansets. A method that detects each face's eave line would unlock physical-orientation reasoning.
3. **Drawing scale varies per face.** A small accessory roof might be drawn at 2× the scale of the main roof. Panels there look bigger, with the same aspect, making single-image VLM count harder.
4. **Mixed-orientation jobs are RARE** (~10-20% of residential), so the VLM defaults to uniform because it's right more often than wrong. Penalizes detection of the minority case.

---

## 10. Deliverable requested

A writeup proposing **at least 3 distinct novel methods** to determine per-row orientation more reliably than the current 60% on this test set. For each method:

1. **Concept** — 2-3 sentences explaining the approach.
2. **Implementation sketch** — what Python libs / models / steps. Concrete enough that an implementing agent could prototype it.
3. **Expected accuracy improvement** — your best guess on what this might score on the test set, with reasoning.
4. **Cost/latency estimate** — rough API + compute cost per planset, expected latency.
5. **Risks / failure modes** — when does this method NOT work?
6. **Effort estimate** — small (hours), medium (days), large (weeks)?

Bonus: rank the methods by your recommendation order, with rationale.

Methods can combine techniques (e.g. "vector detection + classical CV rotation estimation + VLM verification" is a single method). They should NOT be the methods listed in § 8.

Examples of method directions worth considering (not exhaustive):
- Per-face cropping strategies that isolate each roof face before VLM examines it
- Detecting roof rotation programmatically (Hough line detection on the roof outline?) to correct page-space aspect to physical-space aspect
- Reading the drawing's North arrow / scale bar / dimension lines to infer rotation
- Fine-tuning a small dedicated orientation classifier on a small dataset
- Using a different VLM prompt strategy (e.g. asking VLM to draw bounding boxes + orientations rather than tags)
- Hybrid: vector + VLM as separate signals, ensemble vote per row
- Asking VLM to first describe the eave of each face in natural language, then judge orientation

End of synopsis.
