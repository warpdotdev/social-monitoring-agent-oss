# Google Search Console Exports

## Directory naming convention

`{property}_{range}_{start}_to_{end}`

- **property** — GSC property (e.g. `example.com`)
- **range** — duration of the export (`6mo`, `3mo`, `28d`, etc.)
- **start / end** — ISO dates for the period

## Exports

Store your own GSC exports here following the naming convention above. **Do not
commit real production exports** — they may contain sensitive URLs (including auth
callback URLs with tokens) and confidential business data.

### example.com_28d_2026-01-01_to_2026-01-28 (synthetic sample)

- **Period:** 28 days (2026-01-01 → 2026-01-28)
- **Source:** synthetic placeholder data for illustration
- **Files:** Queries.csv, Pages.csv

A real export from GSC (Performance on Search → Export) contains all CSVs:
Queries.csv, Pages.csv, Countries.csv, Devices.csv, Chart.csv, Filters.csv,
Search appearance.csv.
