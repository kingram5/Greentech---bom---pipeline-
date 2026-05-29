# Bootstrap — Greentech BOM Email Pipeline

Hand-off document for a new Claude agent picking up this project on a fresh PC.
Read top to bottom before touching anything. The "Architecture decisions" and
"Known limitations" sections are mandatory — they encode multi-day iteration
that you should not re-litigate.

**Owner:** Kyle Ingram (Greentech Renewables Account Manager)
**Channel:** Telegram (route_key `8380825972`) — Kyle expects terse, action-first
replies. Identify as Answer (his agent) on Telegram, Claude in the War Room.
**Personality rules:** `C:\Answer\identity\answer-core.md` is the canonical
voice guide. Read it before drafting anything.

---

## 1. Mission

Greentech receives planset PDFs from solar installers. Each planset describes
panels + racking + inverter + storage for a residential install. Kyle's job is
to translate each planset into a Greentech Bill of Materials and ship the order.

This pipeline does that automatically:

1. Installer emails a planset PDF to `meseeksingram@gmail.com` with subject
   `<Customer Name> - <PO #> / <Job Name>`
2. Pipeline polls Gmail, picks up the email, downloads the PDF
3. Reads panel SKU + wattage + count from cover-page text
4. Reads layout (panel count per face, per row, orientation) via Claude vision
   on the site-plan page
5. Expands to a BOM with racking math (Unirac NXT formulas)
6. Renders a "Bill of Materials" PDF in Greentech's house style
7. Emails the PDF to `kyle.ingram@greentechrenewables.com`

**Current scope:** panels + racking only. Inverter, storage, and BOS (Q-cables,
gateways, CTs, cell modems, disconnects, label kits) are EXPLICITLY EXCLUDED
from the BOM right now — Kyle is working on the swap rules + accessory
derivation rules. See § 11 Open Work.

---

## 2. Architecture overview

```
                     Gmail (meseeksingram@gmail.com)
                              │
                              ▼
         ┌───────────────────────────────────────┐
         │ planset_inbox_watcher.py              │
         │ - IMAP SINCE filter (server-side date)│
         │ - parses subject "Customer - PO / Job"│
         │ - downloads PDF attachment            │
         │ - persists processed UIDs to JSON     │
         └────────────────┬──────────────────────┘
                          │ PlansetEmail
                          ▼
         ┌───────────────────────────────────────┐
         │ planset_extractor.py                  │
         │ - pdfplumber text from pages 1..10    │
         │ - panel SKU (Jinko/JA/Longi/Qcell/    │
         │   Mission/AMPS) + wattage             │
         │ - inverter family (enphase/solaredge/ │
         │   tesla_string/duracell)              │
         │ - panel total count (tiered regex)    │
         └────────────────┬──────────────────────┘
                          │ PlansetSpecs
                          ▼
         ┌───────────────────────────────────────┐
         │ vlm_layout.py                         │
         │ - Pass 1 (low-DPI, 6 pages): locate   │
         │   the site-plan page                  │
         │ - Stage 2a (free): vector_layout.py — │
         │   pdfplumber rects, aspect filter,    │
         │   union-find clusters. Used when high │
         │   confidence vs text count.           │
         │ - Stage 2b (VLM Sonnet 4.6, 300dpi    │
         │   single page): count + face_         │
         │   breakdown + orientation, calibrated │
         │   with 2 reference images.            │
         └────────────────┬──────────────────────┘
                          │ face_breakdown
                          ▼
         ┌───────────────────────────────────────┐
         │ planset_pipeline.py:process_email     │
         │ - detect all-portrait → 10% buffer    │
         │ - inverter_for_bom = "enphase" (force │
         │   while scope is panels+racking only) │
         │ - apply scope=PANELS_AND_RACKING      │
         └────────────────┬──────────────────────┘
                          │ planset dict
                          ▼
         ┌───────────────────────────────────────┐
         │ bom.py:expand_bom                     │
         │ - Unirac NXT racking math             │
         │ - customer matrix SKU lookup          │
         │ - RFQ flag for unstocked design parts │
         └────────────────┬──────────────────────┘
                          │ lines (filtered + buffered)
                          ▼
         ┌───────────────────────────────────────┐
         │ bom_pdf.py:render_bom_pdf             │
         │ - Greentech house style, 8.5x11       │
         │ - title "Bill of Materials"           │
         │ - Greentech Renewables hero block     │
         └────────────────┬──────────────────────┘
                          │ PDF
                          ▼
         ┌───────────────────────────────────────┐
         │ bom_email_sender.py                   │
         │ - Gmail SMTP over SSL                 │
         │ - to kyle.ingram@greentechrenewables  │
         │ - [REVIEW] prefix on warnings         │
         └───────────────────────────────────────┘
```

---

## 3. First-time setup on a fresh PC

### 3.1 Install Git + clone

```powershell
# Install Git for Windows from https://git-scm.com if not present
git clone https://github.com/kingram5/Greentech---bom---pipeline-.git C:\greentech-bom-pipeline
cd C:\greentech-bom-pipeline
```

(Yes the repo slug really has triple hyphens + a trailing hyphen — that's how
the GitHub repo was named, don't "correct" it.) The clone destination above
is a fresh top-level folder; on Kyle's original PC the project lives at
`C:\Answer\projects\greentech-portal-automation\` as a subfolder of his
personal vault. Either layout works — paths in the rest of this doc assume
the project root, not a specific parent.

The repo's own `.gitignore` covers `.env`, runtime outputs under
`reports/planset-pipeline/`, and `.venv/` — credentials never get committed.

### 3.2 Install Python + uv

```powershell
# Install uv (fast Python installer + virtualenv manager)
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"

# uv will auto-fetch Python 3.12 on first sync; no separate install needed.
```

### 3.3 Install dependencies

```powershell
cd C:\Answer\projects\greentech-portal-automation
uv sync
```

If `uv sync` doesn't pick up `opencv-python-headless` and `anthropic` (both
added mid-development without being committed to pyproject), install
explicitly:

```powershell
uv pip install opencv-python-headless numpy anthropic
```

### 3.4 Configure credentials (`.env` at project root)

```env
GMAIL_IMAP_USER=meseeksingram@gmail.com
GMAIL_IMAP_PASSWORD=<16-char Gmail app password, no spaces>
GMAIL_SMTP_USER=meseeksingram@gmail.com
GMAIL_SMTP_PASSWORD=<same app password>
BOM_FROM_ADDRESS=meseeksingram@gmail.com
BOM_DEST_ADDRESS=kyle.ingram@greentechrenewables.com
ANTHROPIC_API_KEY=sk-ant-api03-<key>
```

**To regenerate the Gmail app password:**
1. Open https://myaccount.google.com/apppasswords while signed in as
   `meseeksingram@gmail.com` (NOT `kyle.ingram5@gmail.com`)
2. Name it "Greentech BOM Pipeline"
3. Paste the 16-char output into `.env` with the spaces stripped

**To regenerate the Anthropic key:**
1. https://console.anthropic.com → API Keys → Create
2. Paste into `.env`

`.env` is loaded by `scripts/run_planset_pipeline.py` and
`scripts/run_batch_local.py` via a tiny inline `_load_dotenv()` — no external
`python-dotenv` dependency.

### 3.5 Verify data assets

These four directories must exist with content:

| Path | What's in it | Used by |
|---|---|---|
| `data/practice-plansets/` | 12 test plansets (PDF) | Local batch runs |
| `data/customer-matrices/dawn-to-dusk.json` | Customer SKU swap matrix | `bom.py` expansion |
| `data/vlm-reference/synthia-portrait-axis-aligned.png` | VLM calibration image #1 | `vlm_layout.py` |
| `data/vlm-reference/steven-portrait-rotated-faces.png` | VLM calibration image #2 | `vlm_layout.py` |
| `data/Cost Price Qty.xlsx` | Greentech stock catalog | `catalog.py` |

If reference images are missing, regenerate:

```powershell
uv run python -c "import pypdfium2 as pdfium; from pathlib import Path; pdf = pdfium.PdfDocument('data/practice-plansets/synthia-buice.pdf'); page = pdf[2]; page.render(scale=4.17).to_pil().save('data/vlm-reference/synthia-portrait-axis-aligned.png', 'PNG', optimize=True); pdf.close()"

uv run python -c "import pypdfium2 as pdfium; from pathlib import Path; pdf = pdfium.PdfDocument('data/practice-plansets/steven-doyle.pdf'); page = pdf[2]; page.render(scale=4.17).to_pil().save('data/vlm-reference/steven-portrait-rotated-faces.png', 'PNG', optimize=True); pdf.close()"
```

---

## 4. Running the pipeline

### 4.1 Single poll cycle (most common)

Polls Gmail once, processes any new planset emails, exits.

```powershell
cd C:\Answer\projects\greentech-portal-automation
uv run python scripts/run_planset_pipeline.py
```

Flags:
- `--no-send` — build PDFs + log them but skip the outbound email. Use this
  for a first sanity check after any change.
- `--bypass-gate` — when CV/VLM panel count disagrees with text, still ship a
  BOM using a naive single-row layout (subject prefixed `[REVIEW]`).
- `--dest <email>` — override outbound recipient.
- `--loop <seconds>` — poll forever every N seconds.

### 4.2 Continuous loop (cron alternative)

```powershell
uv run python scripts/run_planset_pipeline.py --loop 300
```

If Kyle wants this as a Windows service later, NSSM is the cleanest path —
don't reach for Task Scheduler.

### 4.3 Local batch (skip Gmail intake)

For testing changes against the 12 practice plansets without round-tripping
through email:

```powershell
uv run python scripts/run_batch_local.py [--no-send]
```

The script hardcodes the 5-planset test batch. Edit `BATCH = [...]` in
`scripts/run_batch_local.py` to change the lineup.

### 4.4 A/B model comparison vs ground truth

```powershell
$env:PYTHONIOENCODING="utf-8"
uv run python scripts/compare_vlm_v2.py
```

Ground truth is hardcoded at the top of the script (Kyle's manual labels from
2026-05-28). Score is out of 10 (FULL=2, COUNT-only=1, FAIL=0 × 5 plansets).
Current peak: **8/10 with Sonnet 4.6 + 2 reference images + landscape-bias on
uncertainty**.

---

## 5. Key files

| Path | Role |
|---|---|
| `src/greentech_portal_automation/planset_inbox_watcher.py` | Gmail IMAP poller, subject parser, PDF download |
| `src/greentech_portal_automation/planset_extractor.py` | Text regex for panel SKU/wattage/count + inverter family |
| `src/greentech_portal_automation/vlm_layout.py` | Two-pass VLM extractor (locate → vector OR count) |
| `src/greentech_portal_automation/vector_layout.py` | Free-tier vector primitive extraction (pdfplumber rects) |
| `src/greentech_portal_automation/planset_pipeline.py` | Orchestrator: email → specs → layout → BOM → send |
| `src/greentech_portal_automation/bom.py` | Customer matrix + racking math + line expansion |
| `src/greentech_portal_automation/bom_pdf.py` | Reportlab "Bill of Materials" PDF renderer |
| `src/greentech_portal_automation/bom_email_sender.py` | Gmail SMTP outbound |
| `src/greentech_portal_automation/installer_map.py` | Display name → matrix slug (dawn-to-dusk, mayer-solar, etc.) |
| `src/greentech_portal_automation/catalog.py` | Loads `Cost Price Qty.xlsx` |
| `src/greentech_portal_automation/matrix.py` | Loads `data/customer-matrices/<slug>.json` |
| `scripts/run_planset_pipeline.py` | Single-cycle or loop entry point |
| `scripts/run_batch_local.py` | Local test runner over practice plansets |
| `scripts/compare_vlm_v2.py` | A/B benchmark vs ground truth |

---

## 6. Architecture decisions log

These were settled via iteration. Don't re-litigate without strong evidence.

### 6.1 VLM choice: Sonnet 4.6 (NOT Opus, NOT Haiku)

Tested 2026-05-28:
- **Opus 4.7** vision hallucinated MORE panels than Sonnet (Alvin 13 → Opus 53,
  Scott 20 → Opus 80). Counterintuitive — Opus is worse at fine-detail counting
  in dense planset drawings. Score: 3/10 vs Sonnet 6/10.
- **Haiku 4.5** got panel COUNT right 4/5 but hallucinated extra roof faces and
  orientation on Steven (29 actual → Haiku 29 but with 2 invented faces). Not
  reliable as primary. Hybrid (Haiku primary, Sonnet rescue) saves only ~$13
  per 1,000 plansets — not worth the complexity.

**Stay on Sonnet 4.6.**

### 6.2 Two-pass VLM with high-DPI count

V1 was single-call low-DPI scan of all 6 pages. V2 split into:
- Pass 1 (locate, scale=2.0 ~144 dpi, all pages): "which page is the site plan?"
- Stage 2b (count, scale=4.17 ~300 dpi, single page): "count panels per face."

Steven Doyle went from 9 (wrong) → 29 (correct) when bumped to high DPI. Big
win on count accuracy.

### 6.3 Vector-first hybrid (free path)

Before Stage 2b runs, try `vector_layout.extract_layout()` — extract rect
primitives via pdfplumber, filter by aspect ratio + dominant size, cluster by
proximity. When confidence is high (vector total within 2 of text count),
return without spending a VLM call.

Works perfectly on plansets where the CAD tool exports panels as individual
`rect` primitives (Steven Doyle's case). Fails on plansets that draw panels as
polygons or grouped objects (Synthia, Alvin, Scott, Unnamed — VLM fallback
handles those).

### 6.4 Reference-image calibration in the count prompt

Two labeled images included in every count call:
- `synthia-portrait-axis-aligned.png` — shows axis-aligned all-portrait
- `steven-portrait-rotated-faces.png` — shows rotated-face panels that are
  PHYSICALLY portrait despite looking landscape in page coordinates

These prevent VLM from defaulting to drawing-space orientation reading. Each
reference image is downscaled to 1500px max side via PIL to bound token cost
(~2K tokens per reference instead of 22K at full resolution).

A third reference (mixed-orientation, Scott Design) was tested and REGRESSED
the score (V5 7/10 vs V4 8/10). Do not add more references without empirical
backing. See `vlm_layout.py:_REFERENCE_PROMPT_*`.

### 6.5 Landscape default on uncertainty

The count prompt now instructs: "When in doubt, tag the row 'L'. Landscape
rows are ~50% longer than portrait, so resulting racking BOM oversizes rather
than undersizes. Only tag 'p' when you can clearly see the long edge running
up the slope."

This is Kyle's safety preference — never undersize racking. The reference
images anchor confident-portrait calls; ambiguous calls fall to landscape.

### 6.6 Portrait-only 10% buffer

When EVERY row in the final face_breakdown is tagged "p", `_build_items()`
multiplies length-driven racking categories (`rail`, `splice`, `attachment`,
`deck_screw`, `rail_bolt`) by 1.10 and rounds up. Compensates for the case
where VLM is confidently-wrong about portrait. Landscape-tagged jobs ship
unbuffered (already conservatively sized).

Email body includes a "Racking buffer applied" note when the buffer fires.
See `planset_pipeline.py:PORTRAIT_BUFFER` and `LENGTH_DRIVEN`.

### 6.7 Inverter-family routing forced to enphase

`process_email` sets `inverter_for_bom = "enphase"` unconditionally because
the panels+racking scope filter drops every inverter/MLPE/storage line anyway.
This is a SCOPE-LIMITED hack — when scope expands to include inverter/storage
(§ 11), this must be replaced with proper family routing based on
`specs.inverter_system` + a Duracell→Enphase mapping.

### 6.8 IMAP SINCE filter (not "ALL")

The Gmail mailbox has 3,400+ messages. The original code used `client.search(
None, "ALL")` and then fetched each to check the date client-side — caused
~5min hangs per cycle. Fixed to use IMAP `SINCE` filter with `lookback_hours`
rounded up to days. Now scans the last ~4 days in <2 seconds.

### 6.9 Confidence gate is SOFT, not blocking

Original design: if VLM panel count ≠ text panel count, flag and refuse to
ship. Problem: text count is often wrong on multi-string microinverter
plansets (Synthia text=8 vs drawing=17). Drawings are the source of truth per
Kyle's rule.

Current behavior: if `abs(VLM - text) > 2`, append a text/drawing divergence
warning to the email body but ship anyway. VLM count is used as authoritative.

---

## 7. Customer matrix (dawn-to-dusk.json)

Real SKUs as of 2026-05-28:

```json
{
  "microinverter": "ENP IQ8PLUS-72-M-US",
  "q_cable": "ENP Q-12-10-240",
  "rail": "UNIRC 185RLM1-US",
  "splice": "UNIRC RLSPLCM2-US",
  "attachment": "UNIRC SHBUTYLM2-US",
  "mid_clamp": "UNIRC CCLAMPD1-US",
  "end_clamp": "UNIRC CCLAMPD1-US",
  "ground_lug": "UNIRC NULGMLP1-US",
  "tesla_string_inverter": "TESLA 1538000-45-X",
  "mci_rsd": "TESLA 1879359-15-X",
  "optimizer": "SOLED U650"
}
```

Add new categories under `<slug>.json` as Kyle confirms swap rules. Lookup is
done by `matrix.load_customer_matrix_by_slug()`.

---

## 8. Known limitations

| Issue | State | Mitigation |
|---|---|---|
| Mixed-orientation plansets (Scott 5L+15p, Unnamed mostly p with 5L) | VLM still defaults to uniform tags | Portrait buffer absorbs some; flag in email body so Kyle can spot-check |
| Plansets where panels are polygons not rects | Vector layer fails on these | VLM fallback handles them at ~$0.02/planset |
| Inverter + storage scope NOT in BOM yet | Explicit scope filter | See § 11 Open Work |
| SMTP timeout mid-batch (Gmail intermittent) | 1 in 5 risk under burst send | Pipeline crashes that one; re-run picks it up. Add retry wrapper for prod volume. |
| Duracell microinverter brand | Treated as Enphase code path | Customer matrix swap; long-term: add Duracell-specific bom.py routing |
| End-cap pairing on Unirac NXT | Empirically 1:1 with end clamps | Hardcoded in bom.py; revisit if K2/other racking gets added |

---

## 9. Common errors + fixes

### "ANTHROPIC_API_KEY is not set"
The `.env` file is missing or not in the project root. Check
`C:\Answer\projects\greentech-portal-automation\.env`.

### "Gmail IMAP credentials are not configured"
Same — `.env` missing or the keys are wrong shape (must be
`GMAIL_IMAP_USER` and `GMAIL_IMAP_PASSWORD` not `GMAIL_USER`/`PASSWORD`).

### `ModuleNotFoundError: No module named 'cv2'`
`uv pip install opencv-python-headless numpy`

### `UnicodeEncodeError: 'charmap' codec can't encode character '✓'`
Windows cp1252 console can't print unicode. Either set
`$env:PYTHONIOENCODING="utf-8"` before running, or pipe to a file.

### SMTP TimeoutError 10060
Transient Gmail SMTP blip. Re-run the cycle — the email's UID is NOT marked
processed if `send_bom_email` raised. **Wrong:** if the pipeline crashed AFTER
the send but before persisting, the email might get re-sent next cycle.
Inspect `reports/planset-pipeline/processed_uids.json` to confirm.

### Pipeline hangs for >60 seconds with no output
Almost certainly IMAP. Confirm `planset_inbox_watcher.py` is using
`SEARCH SINCE <date>`, not `SEARCH ALL`. If you regress this, you're back to
fetching every email in the inbox.

### VLM returns drawing-space orientation (all landscape on rotated faces)
The reference image `steven-portrait-rotated-faces.png` is missing or
unreadable. Regenerate per § 3.5.

### `AttributeError: 'PlansetSpecs' object has no attribute '__dict__'`
Slotted dataclasses don't have `__dict__`. Use `dataclasses.asdict(specs)`.

---

## 10. Reproducing the score benchmark

Ground truth (Kyle, 2026-05-28):

| Planset | Total | Rows |
|---|---|---|
| alvin-perkins | 13 | 9p + 4p |
| scott-design | 20 | 5L + 15p |
| steven-doyle | 29 | 8p + 6p + 6p + 3p + 3p + 3p |
| synthia-buice | 17 | 3p + 3p + 3p + 4p + 4p |
| planset-unnamed | 30 | 6p + 9p + 4p + 1L + 4p + 2p + 4L |

Run `uv run python scripts/compare_vlm_v2.py` to score current extractor.
Target: ≥8/10 with Sonnet 4.6. Anything below 7 means a regression.

---

## 11. Open work (Kyle's directives, in order)

### 11.1 Inverter + storage + BOS extension

**Status:** Architecture agreed 2026-05-29. Three-layer model:
1. **VLM-reads-planset-BOM page** — extract what IS specified (panels qty,
   inverter brand/qty, storage brand/qty when listed). Plansets don't list
   accessories like Q-cables, cell modems, CTs reliably.
2. **Accessory derivation rules** — deterministic rules per inverter family:
   "given N panels + X inverters + Y batteries, the accessory pack is..."
3. **Customer matrix swap** — same as today, just expanded categories.

**Blocked on Kyle providing:**
- (A) Per-system accessory rules: Enphase microinverter, SolarEdge string,
      Tesla string — what's the standard accessory pack?
- (B) Storage accessory rules: PW3, Enphase IQ Battery, Sonnen Home
- (C) D2D-preferred SKU per category (just SKU codes)
- (D) Always-include / never-swap rules
- Easiest input format: screenshot of one complete D2D portal order — I can
  reverse-engineer the pattern from real shipped BOMs.

When this lands, also:
- Remove the forced `inverter_for_bom = "enphase"` override (§ 6.7)
- Remove the `PANELS_AND_RACKING` scope filter (§ 6.7)
- Build a `vlm_bom.py` second-pass that reads PV-1.1 directly via VLM

### 11.2 Mixed-orientation handling (Scott + Unnamed)

VLM consistently defaults to uniform orientation. The portrait buffer covers
the undersize risk but Kyle would prefer accurate detection. Next attempt:
multi-crop strategy — auto-detect each roof face on the layout page, crop to
just that face, ask VLM to judge orientation per-crop with no other faces
visible to confuse it. Higher VLM cost (one call per face) but eliminates the
"copy-paste uniform tag" failure mode.

### 11.3 Production hardening

- SMTP retry wrapper (3 attempts with 30s backoff)
- Health-check log line per cycle (count, sent, flagged, errored)
- Watchdog: if no successful cycle in 1 hour during business hours, alert
- Move to NSSM service so the loop survives reboots
- Atomic write of `processed_uids.json` (currently rewrites the whole file —
  rare race risk)

---

## 12. Quick smoke test (5 min)

```powershell
cd C:\Answer\projects\greentech-portal-automation
uv sync

# 1. Verify config
uv run python -c "import os; from pathlib import Path; 
[exec(open('.env').read())]; print('env ok' if os.getenv('ANTHROPIC_API_KEY') else 'env MISSING')"

# 2. Verify IMAP auth (15s)
uv run python -c "
import os, socket, imaplib
socket.setdefaulttimeout(15)
for line in open('.env'):
    k,_,v = line.strip().partition('='); os.environ[k] = v
c = imaplib.IMAP4_SSL('imap.gmail.com')
print('IMAP auth:', c.login(os.environ['GMAIL_IMAP_USER'], os.environ['GMAIL_IMAP_PASSWORD']))
c.logout()"

# 3. Verify VLM auth (and reference images load)
uv run python -c "
import os
for line in open('.env'):
    k,_,v = line.strip().partition('='); os.environ[k] = v
from anthropic import Anthropic
r = Anthropic().messages.create(model='claude-sonnet-4-6', max_tokens=20,
    messages=[{'role':'user','content':'reply with the word PONG'}])
print('VLM auth:', r.content[0].text)"

# 4. Dry-run the local batch (no email send)
uv run python scripts/run_batch_local.py --no-send

# 5. If all 5 PDFs build under reports/planset-pipeline/outbox-batch/, you're live.
```

---

## 13. Communicating with Kyle

- Telegram only for ops updates (route_key `8380825972`). Use the
  `mcp__answer-channel__reply` tool.
- Subject prefix `[REVIEW]` on any outbound BOM where the confidence gate fired
  a warning. Standard subject: `<Customer> BOM — <PO>`.
- When something breaks: state what broke, the cause, the fix in one line.
  No paragraphs.
- When asking for input: max 3 questions, with a recommendation. Kyle uses
  terse confirmations ("yes", "2", "ship it") — act immediately.
- Credentials shared in chat must be acknowledged AND noted as "rotate after
  testing" — they persist in chat history.

---

## 14. The not-obvious things

- **Kyle does NOT use Obsidian.** All references to "Obsidian vault" in older
  files are wrong. `C:\Answer\` is local markdown files only.
- **The inbox has 3,400+ messages.** Any IMAP code that scans all of them
  will hang the pipeline. Always use date filters.
- **VLM lies about orientation on rotated faces** unless the rotated-face
  reference image is in the prompt. Don't remove that reference.
- **The `Cost Price Qty.xlsx` catalog is read-only** in this pipeline. Stock
  quantities ("X in stock") are NOT shown on BOMs for unstocked SKUs per
  Kyle's 2026-05-28 directive — already in `bom_pdf.py`.
- **Gmail app passwords are 16 chars.** If the spaces aren't stripped, IMAP
  login fails silently with a generic auth error.
- **`process_email` returns `PipelineResult(ok=False, ...)` for layout
  failures BUT still marks the UID processed.** This is by design — Kyle
  doesn't want re-processing of bad emails on every cycle. To force a
  reprocess, edit `processed_uids.json` and remove the UID.
