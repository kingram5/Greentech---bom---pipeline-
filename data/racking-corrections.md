# Unirac NXT racking corrections (Kyle, 2026-05-27)

Ground-truth racking quantities per job, to derive/fix the NXT formulas in `bom.py`.
Collecting all 5, then deriving formulas that fit every job (no single-job overfit).

## Known layout assumptions used in the batch (may be wrong — Kyle confirming)
- Claudia: 12 mod, rows [6,6]
- Keith: 15 mod, rows [5,5,5]
- Ivan: 28 mod, rows [8,8,7,5]
- Gladys: 15 mod, rows [8,7]
- Jesus: 17 mod (new only), rows [9,8]

## Corrections

### Claudia Harper — 12 modules, **1 row of 12** (NOT 2x6 — my layout assumption was wrong)
RESOLVED ✓ — with the correct single-row layout, the existing formulas produce Kyle's exact numbers.
The ONLY real bugs were (a) my wrong row layout, (b) deck screws not emitted for Unirac NXT.
| part | correct | engine (1 row of 12) |
|------|---------|----------------------|
| Rails | 6 | 6 ✓ |
| Splices | 4 | 4 ✓ |
| Attachments | 18 | 18 ✓ |
| Decking screws | 72 | 72 ✓ (FIXED: added unirac_nxt deck_screw = 4 × attachments) |
| Combo clamps | 26 | 26 ✓ (22 mid + 4 end, merged) |
| MLPE/Ground lugs | 13 | 13 ✓ (panels + rows = 12 + 1) |

**Conclusion: racking formulas are correct.** Errors were layout assumptions + the missing deck-screw line (now fixed in `bom.py`, deck_screw=attachments×4 for unirac_nxt). For the other 4 jobs, the fix is the REAL row layout, not formula changes.

### Keith Yuede — 15 modules
_pending_

### Ivan Gurrola — 28 modules, **15 rows** [2,2,2,2,1,1,3,1,1,1,2,2,3,3,2] (fragmented layout)
PARTIAL ✓ + 1 architectural gap.
| part | correct | engine (with this layout) |
|------|---------|----------------------------|
| Mid clamps | 26 | 26 ✓ (2×(N-1) per row) |
| End clamps | 60 | 60 ✓ (4 per row × 15) |
| Combo total | 86 | 86 ✓ |
| Ground lugs | 43 | 43 ✓ (panels + rows = 28+15) |
| Deck screws | 320 | 320 ✓ (= attach × 4 = 80×4) |
| Rails | **18** | engine 30 ✗ (2 per module-row × 15) |
| Splices | **0** | engine likely 0 ✓ (all rows ≤ 4 panels) |
| Attachments | **80** | engine 86 ✗ |

**RESOLVED ✓ — engine was already correct.** Re-ran Ivan with the real 15-row layout: every number matches Kyle exactly (rails 18, splices 0, attach 80, mid 26, end 60, lug 43, deck screws 320). Insight: `ceil(2 × row_length / rail_length)` is mathematically equivalent to Kyle's `ROUNDUP(rails_per_line × 2)` — the offcut reuse is captured by doing ×2 *before* the ceiling on a per-row basis. NXT default attach spacing was already 72" (the 48" in `RACKING_ATTACHMENT_SPACING_IN` is only for `unirac_nxt_combo`, which my inputs don't use). The "rail-run per roof plane" theory was a red herring — per-row formula already produces the right totals via that ceiling identity. **No formula patches needed**; just need real per-job row layouts.

### Gladys Mesa — 15 modules
_pending_

### Jesus Hernandez — 17 modules (new only)
_pending_

## Working hypotheses (verify across all 5)
- deck_screws = 4 × attachments
- ground_lug: current = panels + rows; Claudia wants 13 for 12 panels / 2 rows → maybe panels + 1, or panels + rows - 1
- combo_clamp: current = mid+end (28); Claudia wants 26 (= 2×panels + 2?)
- attachment: current formula +2 over; Claudia wants 18 for 12 mod / 2 rows of 6
