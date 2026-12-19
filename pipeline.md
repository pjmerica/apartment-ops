# Pipeline

Single source of truth for every apartment/room lead. One row per listing. `scripts/score_new.py` adds rows; `scripts/rescore.py`, `close_lead.py` and `archive_stale.py` move them. **Every edit here needs the same edit in `pipeline.csv`**: same rows, same columns.

## How to use

1. **Add a row** for every lead worth evaluating. `Link` is **the direct post URL, never a search-results page**. Save the listing as a file under `listings/` (linked from `Detail`) so it survives the post being taken down.
2. **Classify the track** (V or Q) per [rubric.md](rubric.md). Apply the hard filters first; a lead that fails one isn't added.
3. **Score** on that track, apply the modifiers, and record the final number in `Score`. Verify the commute with `scripts/commute.py`.
4. **Set the status** from the legend. Move rows between tables as the status changes; never delete.
5. **Date** every status change in `Last Update`. "Inquired" with no reply after 5 days → follow up or mark `ghosted`.

### Status legend

| Status | Meaning |
|--------|---------|
| `scored` | Scored against the rubric, decision pending |
| `inquired` | Reached out to the broker / lister / roommate |
| `touring` | Viewing scheduled or done |
| `applied` | Application submitted |
| `approved` | Approved, lease pending |
| `signed` | Lease signed |
| `rejected` | Application denied, or the place went to someone else |
| `withdrawn` | Passed after inquiring or touring |
| `ghosted` | No response > 5 days after last contact |
| `passed` | Scored below 2.6 or hard-filtered |
| `gone` | Listing taken down / rented |
| `archived (>N days old)` | Aged out (`archive_stale.py`) |

A row whose name contains `My current place` and whose status contains `MY PICK` is kept by hand: the scripts never re-score, archive or live-check it.

### Track legend

- `V` = Value (cheap tier)
- `Q` = Quality (splurge tier)

## Active

Sorted by score. `Posted` = the date on the listing (or first seen); `Found` = the first day a sweep saw it.

| Address / Name | Config | Track | Score | Rent/mo | Start | End | Neighborhood | Commute | Source | Posted | Found | Status | Last Update | Link | Detail | Notes |
|---|---|:---:|:---:|---|---|---|---|---|---|:---:|:---:|---|:---:|:---:|:---:|---|

## Closed

Terminal states. Keep them for pattern-matching: what toured well, what fell through, what was passed on and why.

| Address / Name | Config | Track | Score | Outcome | Closed On | Posted | Link | Detail | Notes |
|---|---|:---:|:---:|---|:---:|:---:|:---:|:---:|---|

## Calibration log

Note when the rubric or this tracker's structure changes, so historical scores stay interpretable.

- <YYYY-MM-DD>: <change>.
