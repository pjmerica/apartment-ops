---
description: Surface stale inquiries, follow-ups due, and dead/gone listings in the pipeline
---

# /scan-pipeline

Health-check [pipeline.md](../../pipeline.md). Good listings go fast; bias toward acting now.

## Process

1. Read the Active table.
2. For each row, flag:
   - **Follow-up due:** status `inquired` with `Last Update` more than 5 days ago → nudge, or mark `ghosted`.
   - **Stale scored leads:** `scored` more than 7 days with no action → decide: tour or pass.
   - **Still live?** For leads at 3.3 or above not yet toured, re-check the listing. `python scripts/check_live.py` covers Craigslist. Gone → Closed as `gone`.
   - **Commute unverified:** suggest `/check-commute`.
3. Present a short action list, most urgent first:

| Lead | Status | Age | Action needed |
|---|---|:---:|---|

4. Offer to apply the status changes. On any change, update both [pipeline.md](../../pipeline.md) and [pipeline.csv](../../pipeline.csv). `python scripts/close_lead.py "<reason>" <link>` does both.

## Style
- Lead with what's urgent. Don't list healthy rows.
