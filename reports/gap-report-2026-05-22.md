# BOM Harness Gap Report — 2026-05-22

**Status:** All 11 fixtures run end-to-end. 0 expand_bom errors. Remaining diffs are quantity-level (formula refinement or BOM noise), not blocking spec gaps.

## What was built this session

| Module | Purpose | Tests |
|--------|---------|-------|
| `bom_pdf_parser.py` | Parse Greentech quote PDFs → structured line items | 4 |
| `catalog.py` | Load Cost Price Qty xlsx (1015 SKUs) + categorize SKUs by description | 15 |
| `harness.py` | Run pairs through `expand_bom`, diff vs BOM, emit gap report | — |
| `bom.py` patches | Added `tesla_string` inverter system, `k2_crossrail` racking, panel dim passthrough, K2 48" attachment spacing, deck_screw/micro_bolt removed (bundled) | 6 |

## Headline numbers

```
orders:           11
expand_bom_errors: 0   (was 10 at session start)
unit tests:       31 passing
```

## What's correct now (per Kyle's confirmation)

- Tesla string inverter formula: 1 inverter per 14.2 kW DC, 1 gateway/system, RSD = ceil(modules/3)
- K2 racking: 172"/14.33ft rail length, 48" attachment spacing, Cross Clamp = mid+end combined, end caps default-on per-account, splice line skipped (bundled in Splice Foot XL)
- Panel dimensions sourced per-planset (no more universal 41.1"/74" assumption)
- deck_screw/micro_bolt no longer emitted (bundled in attachment SKU)

## Sample diff (1063652 — Tesla 7600 + K2, KC branch)

```
[panels]    module: 16=16 ✓
[inverter]  tesla_string_inverter: 1=1 ✓
            mci_rsd: 6=6 ✓
            gateway: math=1, BOM=0 (installer supplies, expected)
[racking]   attachment: math=36, BOM=38   (off by 2)
            mid_clamp:  math=36, BOM=38   (off by 2)
            rail_bolt:  math=36, BOM=38   (matches attachment, Kyle's rule)
            rail:       math=12, BOM=10   (row-group guess off — likely 1x16, not 2x8)
            ground_lug: math=2, BOM=3     (installer +1 extra, common)
            splice:     math=0, BOM=6     (BOM data error per Kyle)
            end_cap:    math=8, BOM=0     (BOM omitted; spec keeps emitting by default)
```

## Top diff reasons across 11 orders

| Count | Section | Category | Status | Likely cause |
|-------|---------|----------|--------|--------------|
| 10x | racking | end_cap | EXTRA_IN_MATH | Most BOMs omit end caps; spec emits by default (correct per Kyle) |
| 8x | inverter | gateway | EXTRA_IN_MATH | Installer supplies gateway; spec emits by default (correct per Kyle) |
| 8x | racking | rail_bolt | QTY_MISMATCH | Tracks attachment count for K2 (correct rule); diffs trace back to row-group guesses |
| 7x | racking | rail | QTY_MISMATCH | Row-group guesses imperfect (planset image-only or layout-ambiguous) |
| 6x | racking | mid_clamp / ground_lug | QTY_MISMATCH | Same row-group sensitivity + ground-lug "+1 extra" custom |
| 3x | inverter | mci_rsd | QTY_MISMATCH | Strings vs ceil-of-3 — needs config-specific rule |

## What unblocks the next round

1. **Better planset extraction** (Hermes' job) — most remaining racking diffs trace back to row-group guesses I made because plansets are image-heavy. Hermes reading the actual roof layout will eliminate the off-by-2 chain.
2. **Per-account / per-installer overrides** — end caps, extra ground lugs, gateway omissions are policy decisions that belong in the customer matrix, not the math.
3. **Enphase q_cable/q_seal/q_term/cell_modem rules** — Kyle holds these; "ask when ready" per his 2026-05-22 message.

## Reproduction

```
cd C:\Answer\projects\greentech-portal-automation
$env:PYTHONPATH = 'src'
python scripts/run_bom_harness.py
python scripts/print_gap_summary.py
python scripts/print_order_detail.py 1063652
```

Full JSON detail at `reports/gap-report.json`.
