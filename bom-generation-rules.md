# Solar BOM Generation Rules

A reference for generating a residential solar Bill of Materials (BOM) from a planset or system specification. This document captures the quantity-derivation logic for panels, racking, inverter systems (Enphase / SolarEdge / Tesla), and storage.

**Source:** Kyle Ingram (Greentech Renewables Account Manager), 2026-05-22.
**Status:** Authoritative v2 spec for system-BOM-expansion in `greentech-portal-automation`. To be implemented as a post-resolution expansion layer (after primary SKU resolution, before audit write).

## Purpose and scope

Given a small set of inputs that can be read off a planset, these rules deterministically produce material quantities. The agent's job when reading a planset is to extract the inputs in the next section, then apply the formulas. Costs are quantity × unit price; this document is about getting the quantities right.

---

## Inputs to extract from a planset

| Input | Description | Typical source on a planset |
|-------|-------------|-----------------------------|
| Panel SKU / wattage | Module model and its nameplate watts | Module spec table, datasheet callout |
| Array layout | One or more "row groups," each = N rows of M panels in a given orientation | Roof plan / array layout page |
| Orientation | `landscape` or `portrait` per row group | Array layout — long edge horizontal = landscape |
| Inverter system | Enphase, SolarEdge, or Tesla | Electrical / single-line diagram |
| Battery target (kWh) | Desired usable storage; 0 if no battery | Storage spec / customer scope |
| Racking manufacturer | IronRidge XR-10, Unirac SolarMount, Unirac NXT | Structural / attachment detail page |

A "row group" is a contiguous block of identical rows. A planset with two differently-sized roof faces becomes two row groups. Total panels = sum over all row groups of (rows × panels-per-row).

### Physical constants

- Module length (landscape long dimension): 74 in
- Module width (portrait short dimension): 41.1 in
- Panel-to-panel gap: 0.5 in
- Attachment spacing (max distance between roof attachments): 72 in
- Rail length: depends on racking system (see Racking section)

---

## Panels

```
total_panels   = sum of (rows * panels_per_row) across all row groups
system_watts   = total_panels * panel_wattage
system_kW      = system_watts / 1000
```

Panels are a single BOM line: quantity = total_panels.

---

## Racking

Racking quantities are computed per row group and summed. All racking systems use the same component categories; only the SKUs, unit prices, and rail length differ between manufacturers.

### Rail-length by manufacturer

| System | Rail length |
|--------|-------------|
| IronRidge XR-10 | 14 ft |
| Unirac SolarMount | 14 ft |
| Unirac NXT | 15.4 ft |

### Per-row-group geometry

```
module_dim     = (orientation == landscape) ? 74 : 41.1      # inches
row_length_in  = panels_per_row * module_dim
                 + (panels_per_row - 1) * 0.5                # 0.5" gap between panels, none on the ends
row_length_ft  = row_length_in / 12
```

### Rails and splices

The key insight: rails are derived from total row length, not from panel count. Each row has two parallel rail runs (one near the top edge of the modules, one near the bottom). Each run is assembled from straight rail pieces; pieces are joined by splices.

```
pieces_per_run   = ROUNDUP(row_length_ft / rail_length_ft)
rails_per_row    = pieces_per_run * 2          # two runs per row
splices_per_row  = (pieces_per_run - 1) * 2    # splices join consecutive pieces within each run
```

Multiply each by the number of rows in the group, then sum across all groups.

**Worked example — 4 rows of 10 portrait modules on IronRidge XR-10 (14 ft rail):**

- row_length_in = 10 × 41.1 + 9 × 0.5 = 415.5 in → 34.625 ft
- pieces_per_run = ROUNDUP(34.625 / 14) = 3
- rails_per_row = 3 × 2 = 6 → total rails = 6 × 4 = 24
- splices_per_row = (3 - 1) × 2 = 4 → total splices = 4 × 4 = 16

Note that switching to a longer rail (Unirac NXT, 15.4 ft) can reduce piece count and therefore rails/splices for the same layout.

### Attachments (roof feet / mounts)

Attachments anchor the rails to the roof structure. They are spaced no farther apart than 72 in along each rail run, with one extra at the end.

```
attach_per_row = (ROUNDUP(row_length_in / 72) + 1) * 2     # *2 for the two rail runs
```

Multiply by rows, sum across groups.

**Worked example (same 4×10 portrait group):**

- attach_per_row = (ROUNDUP(415.5 / 72) + 1) × 2 = (6 + 1) × 2 = 14
- total attachments = 14 × 4 = 56

### Clamps

```
mid_clamps_per_row = (panels_per_row - 1) * 2     # between adjacent modules, on both rails
end_clamps_per_row = 4                            # one at each end of each of the two rails
```

### Ground lugs

```
ground_lugs = 1 per row    (summed across all groups)
```

**Unirac NXT combo SKU exception** (added 2026-05-22 per Kyle): The Unirac "NXT MLPE & GROUND LUG CLMP" SKU is a combo part — it functions as **both an MLPE clamp AND a ground lug**. On Unirac NXT jobs, the quantity for this combo SKU is:

```
nxt_mlpe_ground_lug_combo = micro_bolts + ground_lugs    # sum of both, not just one
```

Detect this case when the customer matrix maps a single SKU to BOTH `mlpe` and `ground_lug` categories on Unirac NXT racking. Emit a single combined line (do NOT emit separate MLPE and ground_lug lines that resolve to the same SKU).

### Fasteners

```
rail_bolts   = total_rails              # one bolt per rail (T-bolt connecting rail to attachment)
deck_screws  = total_attachments * 4    # structural screws securing each attachment to the deck
micro_bolts  = total_attachments        # one micro-mount bolt per attachment
```

### Racking BOM line items

Rails, Splices, Mid clamps, End clamps, Attachments, Ground lugs, Rail bolts, Deck screws, Micro bolts — each with the quantity above and the manufacturer-specific SKU/price.

---

## Inverter systems

The system choice (Enphase / SolarEdge / Tesla) is mutually exclusive. Each has its own quantity rules. `total_panels`, `system_kW`, and `battery_target_kWh` feed all three.

### Enphase (microinverter architecture)

```
microinverters (IQ8HC)   = total_panels                       # 1 per module
q_cables                 = ROUND(total_panels * 1.10)         # 10% buffer for jumpers/extensions
q_seal_caps              = q_cables - microinverters          # seal unused connectors
q_term_caps              = q_cables - microinverters          # terminate trunk ends (same qty as seals)
iq_combiner_with_gateway = 1
cell_modem               = 1
```

Cable SKU depends on orientation (landscape vs portrait Q-cable); for mixed arrays choose per dominant orientation or split.

### SolarEdge (Nexis hybrid architecture)

```
power_optimizers (U650)  = total_panels                       # 1 per module
hybrid_inverter          = (system_watts <= 28000) ? 1 : 2    # one inverter up to 28 kW
ct_225A                  = 1
cell_modem               = 1
```

### Tesla (Powerwall 3 architecture)

The PW3 is both inverter and battery in one unit. Every Tesla system has at least one PW3.

```
pw3_base   = MAX(1, ROUNDUP(system_kW / 15))   # one PW3 per 15 kW of DC input, min 1
gateway    = 1                                  # one per system regardless of size
mci_rsd    = ROUNDUP(total_panels / 3)          # rapid-shutdown device, 1 per 3 modules
```

Tesla storage (expansion packs) is covered in the Storage section.

---

## Storage

Storage is only included when `battery_target_kWh > 0`. Each inverter brand has a different battery architecture.

### Enphase storage

The IQ Battery 10C is a 10 kWh system built from 2× 5 kWh battery blocks plus 1 cover. Storage is sized in whole 10C units.

```
"10C" units         = ROUNDUP(battery_target_kWh / 10)
battery_blocks_5kWh = "10C" units * 2          # the BOM lists individual 5 kWh blocks
battery_covers      = "10C" units              # one cover per 10C unit
meter_collar        = 1                         # battery jobs only
meter_socket_jumper = 1                         # battery jobs only
```

No-battery Enphase jobs have zero meter collar and zero jumper.

### SolarEdge (Nexis) storage

The Nexis battery block is 5 kWh. A wall-mount bracket serves every 2 blocks.

```
battery_blocks_5kWh = ROUNDUP(battery_target_kWh / 5)
battery_link        = 1                                    # battery jobs only
meter_collar        = 1                                    # battery jobs only
wall_mount_bracket  = ROUNDUP(battery_blocks_5kWh / 2)     # 1 per 2 blocks
```

No-battery SolarEdge jobs have zero battery link, zero meter collar, zero wall-mount bracket.

### Tesla storage

The base PW3 already contains 13.5 kWh of storage and its cost is captured in the inverter line — it is not a separate cost line, but it should still appear in the storage section at $0 so the storage capacity is visible.

A PW3 is treated as covering up to 14 kWh of storage demand (the unit is nominally 13.5 kWh but demand up to 14 kWh rounds to a single unit). Demand beyond what the base PW3s cover is met with Expansion packs — 13.5 kWh of battery, no inverter.

```
base_coverage   = pw3_base * 14                                     # kWh of demand covered by base PW3s
pw3_expansions  = MAX(0, ROUNDUP((battery_target_kWh - base_coverage) / 13.5))
total_storage   = (pw3_base + pw3_expansions) * 13.5 kWh
```

Because `pw3_base` is driven by system kW, a large system may already cover the storage target with its base units (zero expansions). A small system with a large storage target adds expansions.

**Worked examples:**

- 10 kW system, 10 kWh target: pw3_base = 1, base_coverage = 14, expansions = 0. Total storage = 13.5 kWh.
- 10 kW system, 30 kWh target: pw3_base = 1, base_coverage = 14, expansions = ROUNDUP(16/13.5) = 2. Total = 40.5 kWh.
- 25 kW system, 10 kWh target: pw3_base = 2, base_coverage = 28, expansions = 0. Total = 27 kWh.

---

## Putting it together: BOM sections

A complete BOM has four groups:

1. **Panels** — one line, qty = total_panels.
2. **Inverters** — brand-specific lines (microinverters/optimizers/PW3s, combiner/inverter/gateway, cabling, modems, RSD).
3. **Racking** — rails, splices, mid clamps, end clamps, attachments, ground lugs, rail bolts, deck screws, micro bolts.
4. **Storage** — only if battery target > 0; brand-specific battery blocks plus covers/links/brackets/meter collars.

Each line item: quantity (from the rules above) × unit_price (from the current distributor catalog) = extended cost. Sum all four groups for the equipment subtotal. Dividing any cost by system_watts yields the dollars-per-watt (PPW) for that line.

---

## Reading-a-planset checklist

1. Find the module spec — record SKU and wattage.
2. Find the array layout — record each row group as (orientation, rows, panels-per-row).
3. Find the single-line diagram — identify the inverter brand and any battery.
4. Find the structural/attachment detail — identify the racking manufacturer.
5. Record the storage target in kWh (0 if none).
6. Apply the formulas above in order: panels → racking (per group, summed) → inverter → storage.
7. Sanity-check: total panels from the BOM must equal the module count shown on the planset; system kW must match the planset's stated system size.

---

## Assumptions and caveats

- The 0.5 in panel gap and 72 in attachment spacing are defaults; a planset may specify different values, in which case substitute them.
- The Q-cable 1.10 multiplier is a buffer convention, not a code requirement; adjust if the planset shows explicit cabling.
- These rules assume flush-mount pitched-roof residential installs. Ground mounts, ballasted flat roofs, and commercial string-inverter designs follow different logic and are out of scope.
- Unit prices change frequently. Quantities are stable; always pull prices from the current distributor catalog.
- When a planset's stated counts disagree with these formulas, the planset wins — treat the discrepancy as a sign the planset uses a different convention worth recording.
