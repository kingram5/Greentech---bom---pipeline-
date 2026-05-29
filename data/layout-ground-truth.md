# Panel Layout Ground Truth

Kyle-confirmed roof layouts for the 6-planset validation batch. Used to validate
row/face detection in `detect_panel_gaps.py`. Notation: each face lists its rows
as panel counts, e.g. `[3, 5]` = a row of 3 above/beside a row of 5.

Row notation: `4p` = 4 panels portrait, `5L` = 5 panels landscape. Orientation
can differ row-to-row within the same face.

| Planset | Modules | Faces | Rows (per face) | Total rows | Notes |
|---------|---------|-------|-----------------|-----------|-------|
| 1064077 (Ramirez) | 8 | 1 | [3, 5] | 2 | Tesla 3800 + Longi. Raster site plan. |
| 1115803 (Eddi Brown) | 31 | 2 | Roof1 [4p,7p,5p,1p]; Roof2 [5L,3p,6p] | 7 | K2. Roof1=17, Roof2=14. |
| Brenda Molina | 63 | 7 | see per-section table below | 16 | Isometric 3D view. Duracell micros. |
| Jerad Temple | 45 | 7 | see per-section table below | 27 | Isometric 3D. Very fragmented — many 1-panel rows. |
| Lucas Andrew | 30 | 4 | see per-section table below | 14 | Isometric 3D. Detector got 10rows/27p — WRONG (truth 14/30). |
| Stanley Wilson | 46 | 6 | see per-section table below | 19 | Isometric 3D. Detector 9rows/46p — count right, rows wrong (truth 19). |

## Detection notes
- Total ground-lug count rule (Kyle, Alexe Perez): **1 ground lug per row of panels.**
- Combo SKU NULGMLP1-US = microbolts (1/panel) + ground lugs (1/row). Racking-mfr
  gating deferred — current focus is correct row/face detection only.
- **Orange/colored dots on the site plan = ROOF ATTACHMENTS (feet), NOT MLPE/optimizers.**
  Attachment count != panel count (e.g. 1115803 = 75 K2 multimounts vs 31 panels).
- Orientation is per-row: a single face can mix landscape + portrait rows.
- Brenda's planset is an **isometric 3D view** (not flat top-down) — hard to auto-detect.
  Red bars on it = Duracell dual microinverters (1 per 2 panels). **Non-standard, do
  NOT build detection rules around red bars** (Kyle).

## Brenda Molina — per-section detail (63 modules, 7 sections, 16 rows total)
| Section | Modules | Rows | Row breakdown |
|---------|---------|------|---------------|
| 1 | 15 | 2 | [7p, 8p] |
| 2 | 8 | 1 | [8p] (perspective made it look like 2) |
| 3 | 3 | 1 | [3p] |
| 4 | 2 | 1 | [2L] |
| 5 | 5 | 3 | [2p, 2p, 1p] |
| 6 | 12 | 3 | [3p, 4p, 5p] |
| 7 | 18 | 5 | [1p, 1p, 2p, 8p, 6p] |

Total: 63 modules, **16 rows** → 16 ground lugs.

## Jerad Temple — per-section detail (45 modules, 7 sections, 27 rows total)
| Section | Modules | Rows | Row breakdown |
|---------|---------|------|---------------|
| 1 | 4 | 1 | [4p] |
| 2 | 11 | 7 | [1L, 1L, 3p, 1p, 1L, 2p, 2p] |
| 3 | 13 | 4 | [1L, 4p, 5p, 3p] |
| 4 | 7 | 7 | [1p, 1p, 1p, 1L, 1p, 1L, 1p] |
| 5 | 3 | 2 | [2p, 1p] |
| 6 | 4 | 4 | [1p, 1p, 1p, 1p] |
| 7 | 3 | 2 | [2p, 1L] |

Total: 45 modules, **27 rows** → 27 ground lugs.
Note: string legend totaled 47; section sums = 45. Trusting section data.
Key learning: a "row" can be a single panel — isolated panels still get a ground lug.

## Lucas Andrew — per-section detail (30 modules, 4 sections, 14 rows total)
| Section | Modules | Rows | Row breakdown |
|---------|---------|------|---------------|
| 1 | 4 | 4 | [1p, 1p, 1p, 1p] |
| 2 | 2 | 1 | [2p] |
| 3 | 4 | 2 | [1L, 3p] |
| 4 | 20 | 7 | [1L, 1L, 2p, 2p, 5p, 6p, 3p] |

Total: 30 modules, **14 rows** → 14 ground lugs.
Detector output (detect_panel_gaps, p4): 10 rows / 27 panels — undercounts panels
AND mis-clusters rows (global Y-banding merges faces; phantom 100-300in gaps).

## Stanley Wilson — per-section detail (46 modules, 6 sections, 19 rows total)
| Section | Modules | Rows | Row breakdown |
|---------|---------|------|---------------|
| 1 | 7 | 2 | [4p, 3p] |
| 2 | 6 | 4 | [1L, 2L, 1L, 2L] |
| 3 | 7 | 4 | [2p, 1L, 1L, 3p] |
| 4 | 6 | 3 | [2L, 2L, 2L] |
| 5 | 11 | 3 | [4p, 4p, 3p] |
| 6 | 9 | 3 | [3p, 3p, 3p] |

Total: 46 modules, **19 rows** → 19 ground lugs.
Detector output (p4): 9 rows / 46 panels — panel COUNT correct, rows wrong (phantom cross-face gaps).

---

## SUMMARY — all 6 plansets
| Planset | Modules | Faces | Rows (=ground lugs) | Template |
|---------|---------|-------|---------------------|----------|
| 1064077 | 8 | 1 | 2 | Flat, K2 |
| 1115803 | 31 | 2 | 7 | Flat, K2 |
| Brenda | 63 | 7 | 16 | Isometric 3D (Sonnen/Duracell) |
| Jerad | 45 | 7 | 27 | Isometric 3D (Sonnen/Duracell) |
| Lucas | 30 | 4 | 14 | Isometric 3D (Sonnen/Duracell) |
| Stanley | 46 | 6 | 19 | Isometric 3D (Sonnen/Duracell) |

### Detection findings
1. **Two planset families:** flat top-down (1064077, 1115803 — K2) vs isometric 3D
   (Brenda/Jerad/Lucas/Stanley — Sonnen/Duracell battery jobs, same design software).
2. **The current vector detector (detect_panel_gaps) does NOT work for rows.** It uses
   global Y-banding which merges panels from different roof faces (phantom 70-300in gaps
   in the output flag this). Panel COUNT is sometimes right (Stanley 46✓) sometimes not
   (Lucas 27 vs 30).
3. **Isometric perspective** skews panel rects into parallelograms — axis-aligned row
   clustering is fundamentally wrong for these.
4. **A "row" can be a single panel.** Fragmented roofs (Jerad: 27 rows / 45 modules,
   Section 4 = 7 single-panel rows) drive high ground-lug counts.
5. **Orientation is per-row** (L vs portrait can mix within one face).
6. Roof-section labels ("ROOF SECTION N / MODULE: X") give per-face module counts via
   text, but NOT row counts.

### Implication for detection
- Per-face clustering (connected-components by spatial proximity) is required before
  row counting — global Y-banding is a dead end.

### CV detector results (detect_panels_cv.py)
Color-mask the panel grid → extract enclosed cells → cluster faces → cluster rows.
| Planset | Truth (panels/faces/rows) | CV detected | Verdict |
|---------|---------------------------|-------------|---------|
| 1064077 | 8 / 1 / 2 [3p,5p] | 8 / 1 / 2 | EXACT on count+rows ✓ (orientation flips L/p) |
| 1115803 | 31 / 2 / 7 | 32 / 2 / 13 | after tilt-fix: face2 near-perfect, face1 fragments |

After adding per-face tilt correction:
- 1064077: 8/1/2 still exact (rows [3,5]).
- 1115803: 32 panels (truth 31, +1). Face 2 (Roof1) = [4p,7p,6p] vs truth [4p,7p,5p,1p]
  — tilt correction fixed the portrait face. Face 1 (Roof2) still fragments: steep tilt
  + MIXED orientation (landscape [5L] row among portrait rows) contaminates the median
  tilt estimate, so rows split.
Open problems: (a) orientation L/p unreliable (minAreaRect doesn't preserve up-axis);
(b) steeply-tilted faces need ROW-AXIS detection, not just tilt angle.

### ROOT CAUSE confirmed (1115803 Roof #2)
Diagnostic (rotated coords) + tight crop confirm: 1115803 is a HIP roof. Roof #1 and
Roof #2 are different planes. Panels on both report the same edge angle (~-18.9°), but
the ROW DIRECTION differs — Roof #1's rows run one way, Roof #2's rows run along its
long narrow diagonal strip (perpendicular). A single rotation by edge-angle aligns
Roof #1's rows horizontally (worked: [4p,7p,6p]) but turns Roof #2's rows into columns
(fragmented).
**Fix needed:** per-face ROW-AXIS detection — after tilt-aligning, decide whether rows
run along rotated-x or rotated-y by which axis yields tightly-packed rows (panels
adjacent along-row, small gaps). Then cluster across the perpendicular axis.
**Risk:** 1115803 Roof #2 is also a hard detection case (long narrow strip, staggered
panels, 1 double-height merge → 15 detected vs 14 truth). Don't overfit to it; validate
row-axis detection against MORE raster examples.

### RESULT after row-axis auto-detection (per-face, pick axis by adjacency packing)
| Planset | Truth rows | Detected rows | Notes |
|---------|-----------|---------------|-------|
| 1064077 | 2 [3,5] | 2 [3L,5L] | row count exact ✓ (orientation L/p still flips) |
| 1115803 | 7 (4+3) | 6 (3+3) | face1 fixed 10→3 rows ✓; face2 3 vs 4 (1-panel row merged) |
Catastrophic fragmentation GONE. Row count (= ground lugs) now within 1 of truth on the
hard hip-roof planset. Remaining: (a) trailing single-panel rows merge into neighbors;
(b) panel-per-row distribution imperfect on steep faces (face1 9,5,1 vs 5,3,6 — but row
COUNT right); (c) orientation L/p unreliable; (d) +1 panel from a double-height merge.
**Need more raster examples to tune without overfitting to 1115803.**

## NEW BATCH (2026-05-24) — 1221963 + 1230224
### 1221963 (Brooks) — SCANNED PDF, outlined panels, 48 modules, 5 faces
Pure scan (no text/vectors); site plan found via CV page-scan = p6 (ATTACHMENT PLAN).
| Section | Modules | Rows | Truth breakdown |
|---------|---------|------|-----------------|
| 1 | 12 | 2 | [6p, 6p] |
| 2 | 9 | 3 | [3p, 4p, 2p] |
| 3 | 4 | 1 | [4p] |
| 4 | 12 | 3 | [1p, 5p, 6p] |
| 5 | 11 | 2 | [5p, 6p] |
Truth: 48 modules, 5 faces, **11 rows**.
CV detected: **48 panels (EXACT)**, 6 faces, 10 rows. Errors: 1 spurious single-panel
face; a couple rows merged. Off by 1 face, 1 row. Strong result on a real scan.

### 1230224 (Betancourt) — VECTOR PDF, SOLID-FILLED panels, 31 modules
Third rendering style: panels are solid blue-filled blocks, NOT outlined white cells.
CV enclosed-cell approach fails (no white interior) → whole array reads as one merged
1.1M-px blob. **Needs a filled-panel detection mode** (Kyle approved building it).
Also: layout-page finder grabbed the "TYPICAL ROOF PLAN" notes page (p6) over the real
S-01 layout (p3) — need to exclude pages containing "TYPICAL".

## THREE rendering styles identified
1. Outlined white cells (1064077, 1115803, 1221963) — enclosed-cell CV works.
2. Solid-filled blocks (1230224) — needs fill-mask + grid-line subdivision.
3. Isometric 3D (Brenda/Jerad/Lucas/Stanley) — out of scope per Kyle.

**Key finding:** 1064077's array is viewed nearly flat → CV nails it. 1115803 is drawn
with **tilted/perspective roof faces** (panels are parallelograms), which (a) makes
some skewed cells fail detection (27 vs 31) and (b) over-fragments rows — a tilted
landscape row of 5 splits into five 1-panel rows because Y varies along the row.
So "flat top-down" is rarer than hoped; most plansets carry some face tilt.
**Next:** per-face tilt correction — estimate each face's rotation (median panel
minAreaRect angle), rotate centroids to axis-align, THEN cluster rows.

### DIRECTION (Kyle, 2026-05-24)
- **Build for flat top-down only.** Isometric 3D is extremely rare in commercial —
  do NOT build detection for it. If an isometric example shows up, run the same
  flat-roof rules against it and accept whatever comes out.
- **CATCH surfaced:** the two flat examples in this batch (1064077, 1115803) are
  **raster** on the site-plan page (panels are images / non-rect vectors), so the
  vector-rect detector can only render them — it can't row-count them. Conversely the
  isometric four ARE vector (that's why detect_panel_gaps could process them).
- **Tool scope is RESIDENTIAL plansets exclusively** (Kyle, 2026-05-24). All 6 samples
  fit. "Commercial application" earlier referred to the tool's business use, NOT
  commercial solar. Commercial flat-roof arrays are NOT a target.
- **The split that actually matters is VECTOR vs RASTER, not flat vs isometric:**
  - Vector residential plansets (e.g. the original 20-planset Unirac/"Ai project"
    batch — Alexe Perez etc.) → panels are vector rects → detect_panel_gaps counts
    them fine, just needs PER-FACE CLUSTERING to fix rows.
  - Raster residential plansets (1064077, 1115803 in this batch) → panels are images
    → vector detector can only render; row counting needs a CV/contour approach.
- The isometric four are vector but rare → out of scope per Kyle; flat-roof rules get
  applied to them as-is if one ever appears.
- **Next decision (awaiting Kyle):** which source dominates his real residential
  workflow — vector (Unirac-style) or raster (1064077-style)? That picks the first
  build: per-face clustering (vector) vs CV (raster).
