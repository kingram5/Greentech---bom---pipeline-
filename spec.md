# Greentech Portal Automation — SKU Resolution & Routing Spec

**Status:** Draft for Kyle review
**Purpose:** Define the resolution model for customer PO lines so the portal can decide between Quick Order, Build Quote, and Request a Quote with auditability.

---

## 1) Resolver schema

The customer matrix should be parsed once into JSON and treated as the source of truth for line resolution.

### Proposed top-level shape

```json
{
  "customer": "Mayer",
  "customer_id": "mayer",
  "version": "2026-05-21T10:41:00Z",
  "category_defaults": {
    "inverter": {
      "sku": "XG-5000",
      "confidence": 0.7
    }
  },
  "blocked_skus": ["OLD-SKU-123"],
  "bundle_rules": [
    {
      "trigger": {
        "sku_prefix": "RSD",
        "category": "rapid_shutdown"
      },
      "expands_to": ["optimizer", "rail", "clamp"],
      "mode": "post_process"
    }
  ],
  "lines": [
    {
      "source_label": "400W Qcells",
      "primary_sku": "Q.PEAK-DUO-G11+-400",
      "aliases": ["Qcells 400W", "Q PEAK DUO G11 400"],
      "category": "module",
      "preferred_alternates": ["Q.PEAK-DUO-G11+-405", "Q.PEAK-DUO-G11+-395"],
      "successor_sku": "Q.PEAK-DUO-G11+-405",
      "blocked": false,
      "notes": "Primary customer preference"
    }
  ]
}
```

### Required fields per matrix row

- `source_label`
- `primary_sku`
- `aliases`
- `category`
- `preferred_alternates`

### Optional fields per matrix row

- `successor_sku`
- `blocked`
- `notes`

### Schema rules

- `aliases` must be normalized strings used for fuzzy/description matching.
- `preferred_alternates` is a customer-approved substitution list for that row.
- `successor_sku` is used when the primary SKU is discontinued.
- `blocked_skus` overrides everything else; never auto-select a blocked SKU.
- `category_defaults` must exist for a category before the resolver may use layer 3.

---

## 2) Confidence rules

Use a five-layer tree. Return on the first hit.

### Layer 1 — Exact SKU match in customer matrix

- Condition: PO line exactly matches a `primary_sku` in the customer matrix.
- Confidence: `1.0`
- Action: Auto-fill Quick Order, unless the SKU is blocked or discontinued.

### Layer 2 — Alias/description match in customer matrix

- Condition: PO text matches a known alias or normalized description in the customer matrix.
- Example: `400W Qcells` → `Q.PEAK-DUO-G11+-400`
- Confidence: `0.9`
- Action: Auto-fill Quick Order.

### Layer 3 — Customer category default

- Condition: The customer has a `category_default` entry for the product category.
- Example: customer usually buys the same 5kW inverter.
- Confidence: `0.7`
- Action: Fill the portal, then pause at Submit Quote for human confirmation.
- Hard rule: if no `category_default` exists for that category, do **not** fall through to Layer 4. Route straight to Request a Quote.

### Layer 4 — Global stock match, no matrix entry

- Condition: Global stock contains a plausible SKU, but the customer matrix has no entry.
- Confidence: `0.5`
- Action: Only allowed when the customer already has a `category_default` for that category.
- Flag: `no_matrix_entry`
- Hard rule: never use Layer 4 for a customer’s first order in a category.

### Layer 5 — No match

- Condition: No matrix match, no category default, no acceptable global stock path.
- Confidence: `0.0`
- Action: Park for human review and ping Kyle.

### Thresholds

- `>= 0.9` → auto-fill Quick Order
- `0.7 to 0.89` → fill, then pause at Submit Quote for human confirm
- `< 0.7` → park + ping Kyle

### Additional routing rule

- **New product line for this customer** is a hard route to **Request a Quote**.
- This is not a threshold derivative.
- If the customer lacks a `category_default` for that category, stop there.
- Do not let Layer 4 rescue it.

---

## 3) Audit record fields

Every resolved line item must emit one audit record.

### Required fields

- `timestamp`
- `customer`
- `po_source`
- `line_index`
- `resolution_layer`
- `confidence`
- `sku_resolved`
- `alternates_considered`
- `reasoning`
- `routing_decision`
- `flags`

### Suggested shape

```json
{
  "timestamp": "2026-05-21T10:41:00Z",
  "customer": "Mayer",
  "po_source": "email:invoice_10492.pdf",
  "line_index": 3,
  "resolution_layer": 2,
  "confidence": 0.9,
  "sku_resolved": "Q.PEAK-DUO-G11+-400",
  "alternates_considered": ["Q.PEAK-DUO-G11+-405"],
  "reasoning": "Alias match on '400W Qcells'; primary SKU in matrix and not blocked.",
  "routing_decision": "Quick Order",
  "flags": ["alias_match"]
}
```

### Audit rules

- Store the exact layer hit.
- Store every alternate that was considered, even if not chosen.
- Include a human-readable reasoning string.
- Do not hide stock-outs inside resolution. If the SKU is correct but unavailable, record that separately.
- Preserve the original PO source reference so a reviewer can trace the decision later.

---

## 4) UI routing state machine

The portal should move the user into one of three flows based on the confidence band and the customer/category state.

### States

- `REQUEST_A_QUOTE`
- `BUILD_QUOTE`
- `QUICK_ORDER`
- `PAUSE_FOR_CONFIRMATION`
- `PARK_FOR_HUMAN`

### State transitions

#### Request a Quote

Fire when:
- the customer is new to the product category, or
- no `category_default` exists, or
- the resolver returns `< 0.7`, or
- Layer 5 is hit.

#### Build Quote

Fire when:
- confidence is `0.7 to 0.89`, and
- the customer has a category default, and
- the line is not blocked.

Result:
- fill the quote fields
- stop at the Submit Quote screen
- wait for human confirmation

#### Quick Order

Fire when:
- confidence is `>= 0.9`, and
- the SKU is not blocked, and
- the SKU is not discontinued without a successor path

Result:
- fill Quick Order automatically
- do not pause unless the portal throws an exception

#### Park for Human

Fire when:
- confidence is `< 0.7`, or
- a conflict exists between PO text and matrix data, or
- the system cannot resolve a safe alternate

Result:
- do not submit
- ping Kyle

### Hard rule

If the customer is new to a category, the system must route to `REQUEST_A_QUOTE` even if global stock exists.

---

## 5) Bundle expansion rules

Bundle expansion is a separate post-process. Do not mix it into SKU resolution.

### v1 scope: narrow hard-bundle rule only

v1 implements **one bundle pattern**: flashings → decking screws. All other companion-parts logic (inverter accessories, racking add-ons, gateways, etc.) is handled by the **Mode B companion-parts checklist** at the Build Quote pause screen (see section 4.5 below).

### Hard-bundle encoding (Mode A — flashings → screws only in v1)

Bundle mappings are **manufacturer-level** (same across all customers), so they live in a **global lookup file**, not inline on customer matrix rows. This avoids duplicate-drift across customer matrices.

**Source of truth:** `C:\Answer\projects\greentech-portal-automation\data\flashing-bundles.json`

**Shape:**
```json
{
  "bundles": [
    {
      "flashing_sku": "004BUTYLM-US",
      "manufacturer": "Unirac",
      "screw_sku": "HW-RD1430-01-M1",
      "qty_per_flashing": 4
    }
  ]
}
```

**Customer matrix rows hold only the flashing SKU reference** (the standard `primary_sku` + `category: "flashing"`). The resolver, on encountering a flashing-category SKU, does a global lookup by `primary_sku` against `flashing-bundles.json` and expands if a match exists.

**Current data (v1):** 3 flashing SKUs across 3 manufacturers (Unirac, Pegasus, IronRidge). 2 unique screw SKUs. Loaded into the JSON file 2026-05-21.

### Hard-bundle rules

- `bundle` field is **optional** per row. If absent, no expansion happens.
- Currently only flashing rows carry `bundle`. Other categories may add it in v2 once Kyle confirms rules.
- `qty_per_unit` is an integer multiplier (3, 4, or 6 for flashings; varies by flashing SKU).
- `child_sku` must exist in global stock for the expansion to fire. If out of stock, flag the bundle for review but **do not invalidate the parent flashing line**.
- Expansion is deterministic — no confidence score on bundled children. Confidence is inherited from the parent.

### Companion-parts checklist (Mode B — Build Quote pause screen)

For non-deterministic companion parts (Enphase DC cables, Tesla gateways, SolarEdge accessories, etc.), the portal displays a static checklist at the Build Quote pause screen. Kyle ticks what applies, the agent appends those line items, then submits.

- Checklist lives in a hand-curated YAML file: `companion-parts-checklist.yaml`.
- Pattern is `{trigger_category|trigger_sku_prefix} → suggested_companion_skus[]`.
- No auto-add. Kyle's tick/untick choices are logged to the audit trail.
- Over time, Kyle's selections become training data for graduating items into Mode A in v2.

### Expansion rules (apply to both modes)

- Expand only after a line is resolved.
- Keep the original line as the parent record.
- Emit child audit records for each expanded component.
- Do not let bundle logic alter the confidence of the parent resolution.
- If a bundle component is unavailable, flag the bundle for review without invalidating a perfect parent SKU match.

### Ordering

1. Resolve SKU
2. Decide routing state
3. Expand hard bundle (Mode A) if applicable
4. Show companion-parts checklist (Mode B) at Build Quote pause
5. Append Kyle's checked items
6. Write audit trail (parent + all children)

### Outstanding from Kyle (non-blocking)

- Send the 3 flashing-SKU → screw-SKU → qty mappings so the matrix `bundle` field can be populated. Format flexible.

---

## 6) Kyle's answers (2026-05-21)

- **Mayer pre-approved alternates per SKU family?** No — no pre-defined list exists. On a stock-out, **ping Kyle** to confirm an alternate. Do not auto-pick from `preferred_alternates` without explicit confirmation. (`preferred_alternates` in the schema becomes a *suggestion pool for Kyle's review*, not an auto-substitution list.)
- **Where do bundle rules live today?** Not formally encoded. Kyle clarified (2026-05-21): one deterministic hard bundle exists (flashings → screws, 3/4/6 screws per flashing depending on SKU, 3 different screw part numbers). Everything else (Enphase / Tesla / SolarEdge accessories) is sales judgment, not rule-driven. **v1 scope: encode the flashings → screws rule (Mode A) inline on flashing matrix rows; everything else handled via Mode B companion-parts checklist at Build Quote pause.** See section 5 for full encoding. Outstanding: Kyle to send the 3 flashing-SKU → screw-SKU → qty mappings.
- **`successor_sku` mandatory for discontinued?** No. On a discontinued SKU hit, **flag and ping Kyle** rather than auto-routing to a successor. Remove `successor_sku` from required field considerations; keep as optional hint.
- **Category default scope?** Customer only. No branch/location dimension.
- **Audit storage?** Kyle deferred — Claude's call. **Decision: JSONL file in the vault.** Append-only, one record per line, path TBD (proposed: `C:\Answer\projects\greentech-portal-automation\audit\YYYY-MM.jsonl`). No DB. Greppable, version-controllable, zero infra. Migrate to DB only when query patterns demand it.
- **Stock source of truth?** Cached daily Excel — `COST PRICE QTY.xlsx`, **auto-emailed to `meseeksingram@gmail.com`** (Kyle's personal Gmail). Confirmed 2026-05-21. The resolver needs a Gmail watcher to pull the attachment and save it to a known local path; then mtime-watch the local file as planned. Suggested local path: `C:\Answer\projects\greentech-portal-automation\data\stock\latest.xlsx`. **Outstanding from Kyle (non-blocking):** sender address, subject line pattern, exact attachment filename, time-of-day the email arrives — for filtering precision. Hermes will stub on `*.xlsx attachments` until these land.

### Deferred (to default in implementation, tweak in v2)

- `preferred_alternates` editability — default: Kyle-only edit, sales can suggest via flagged note.
- Blocked SKU policy — default: hard park (no exceptions). Explicit-customer-request can be a flagged human-review path.
- Surface confidence to user — default: internal only. Surface to admin/Kyle view but not customer-facing.

### Open for Kyle (post-Excel-automation)

- Confirm the final path Hermes' watcher should monitor for `COST PRICE QTY.xlsx`.
- Confirm the refresh cadence (daily morning? on-demand?).

---

## v1 scope summary

- Resolve primary SKU per the 5-layer tree.
- Customer matrix → JSON, parsed once on mtime change.
- 5-layer confidence tree with hard threshold routing.
- On stock-out: park + ping Kyle (no auto-substitution).
- On discontinued SKU: flag + ping Kyle.
- **Hard bundle (Mode A): flashings → screws only, inline on matrix rows.**
- **Companion-parts checklist (Mode B) at Build Quote pause** for all other accessory patterns.
- Audit trail to JSONL file per month, with parent + child records for bundles.
- Stock source: `COST PRICE QTY.xlsx`, auto-emailed daily to `meseeksingram@gmail.com`. Gmail watcher pulls attachment → saves to local path → resolver mtime-watches local file.

---

## Notes

- Keep resolution deterministic where possible.
- Use confidence only where the matrix is ambiguous.
- Never auto-override a matrix hit from a single PO.
- Separate resolution, routing, stock validation, and bundle expansion (bundle expansion deferred to v2).
