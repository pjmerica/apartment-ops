---
description: Door-to-door transit time from one or more addresses to the work address (WORK in scripts/commute.py)
argument-hint: <address(es), or "pipeline" to check all active leads>
---

# /check-commute

Realistic door-to-door commute to the user's work address (set as `WORK` in `scripts/commute.py` and in [profile.md](../../profile.md)), by subway + walk/bike.

**Input ($ARGUMENTS):** one or more addresses or cross streets, or `pipeline` to check every Active lead in [pipeline.md](../../pipeline.md).

## Process

**Run `python scripts/commute.py "<addr1>" "<addr2>" ...`.**
- **Input:** addresses, cross streets ("Lefferts Pl near St James Pl, Brooklyn") or `lat,lon`.
- **What it does:**
  - geocodes the address (NYC GeoSearch; OpenStreetMap for intersections);
  - walks to every station within ~1.3 km;
  - routes the real weekday-morning MTA timetable, transfers included.
- **What it reports:** the median and worst door-to-door time for departures 8:00–8:55, the walk to the station, one-seat rides, and walking and bike times.

**If it errors,** say so and use WebSearch for current routing. Don't guess line connections.

**Present a table:**

| Address | Station (walk) | Route | Median / worst | Verdict |
|---|---|---|:---:|:---:|

**Verdict:**
- ✅ at or under the target;
- ⚠️ between the target and the maximum;
- ❌ over the maximum, or it needs a mode that isn't allowed (hard fail).

Run against `pipeline`, list any Active lead that's now ❌, so it can be re-scored or closed.

## Style
- Realistic, not best-case.
- Report the median. Mention it when a route depends on a train with poor frequency.
