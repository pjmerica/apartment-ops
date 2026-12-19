---
description: Find live listings matching profile.md and surface a curated shortlist
argument-hint: <optional focus, e.g. "brooklyn rooms" or "1BR under 3k">
---

# /find-apartments

Surface real, live listings worth evaluating. **Don't score here.** That's `/evaluate-listing` or `scripts/score_new.py`. The goal is a clean shortlist to triage.

**Input ($ARGUMENTS):** an optional focus. Without one, show a balanced mix across the tracks.

## Process

### Step 1: Criteria
Take the budget, commute maximum, configuration, bath floor and lease window from [profile.md](../../profile.md). Hard filters are in [rubric.md](../../rubric.md).

### Step 2: Sweep
1. **Run `python scripts/feb_sweep.py`.**
   - It covers the direct sources: Craigslist, Listings Project, June Homes, Avalon, Airbnb monthly stays, Nooklyn, TF Cornerstone, Two Trees, Zumper, MySpaceNYC and CityRealty.
   - It filters on start date, net rent, the real commute and scam signals.
   - It tags each row: in-pipeline, price drop, building grade (RED/AMBER/OK) and Openigloo rating (a flag only).
   - Read **NEW since last run** and **PRICE DROPS** first.
2. **Check the COVERAGE block** at the end.
   - If it shows gaps, run `python scripts/feb_sweep.py --fill-gaps` with the same `--sources` / `--tag`.
   - Never present a shortlist as complete while coverage shows gaps. Say what's missing.
3. **Fold in the walled sites.** StreetEasy, Zillow and LeaseBreak come from the user's own Chrome (the `*_via_my_chrome.ipynb` notebooks; the user clears every bot check).
   - When a notebook finishes, run its CSV source: `--sources secsv --tag se`, `zcsv --tag z` (then `python scripts/match_zillow.py`), `lbcsv --tag lb`.
   - Run one sweep at a time; they share `seen_listings.csv`.
4. **Score:** `python scripts/score_new.py <mmdd>` grades the day's new leads into the pipeline.

**Never invent a listing.** For a site you can't read, hand the user a pre-filtered search URL instead of guessing at its contents.

### Step 3: Present the shortlist

| # | Listing (link) | Config | Track | Rent | Neighborhood, Borough | Commute (walk to station) | Start | Source | Age | Why it might fit |
|---|---|---|:---:|---|---|---|---|---|---|---|

Group the results as **strong leads**, **maybe** and **long shots**. Note fee vs no-fee. Flag scam-shaped posts. Skip anything already in the pipeline.

### Step 4: Recommend
Name the 1–3 leads to evaluate first.
