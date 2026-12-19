# apartment-ops: instructions for Claude

This repo is an AI-assisted apartment hunt. Read this file before any non-trivial action. The pattern: evaluate opportunities against a rubric, track them in one pipeline, and let the user decide.

> **Setting this up for the first time?** Follow [SETUP.md](SETUP.md). Fill in [profile.md](profile.md) with the user before running any sweep.

## What this repo is

A pipeline for **evaluating** apartment and room leads, not spraying inquiries. Quality over volume. Nothing is contacted automatically; the user makes every decision and does every viewing and application.

**Current goal:** <one line: what the user is hunting for, the lease-start window, and the target date>

## Files (source of truth)

| File | Purpose |
|---|---|
| [profile.md](profile.md) | Who is hunting, what they want, hard constraints. |
| [rubric.md](rubric.md) | Scoring tracks, weights, thresholds, modifiers, changelog. |
| [pipeline.md](pipeline.md) | Every lead, scored, with status. Active + Closed tables. |
| [pipeline.csv](pipeline.csv) | CSV mirror of the pipeline. **Must be updated whenever `pipeline.md` is.** |
| [market-reference.md](market-reference.md) | Rent benchmarks for the price grade. |
| [listings/](listings/) | One saved detail file per lead. Survives the posting being taken down. |
| [scripts/](scripts/) | The sweep, commute router, building check, scoring. See [scripts/README.md](scripts/README.md). |

## Core conventions

**Tracks.** <If using the barbell: the user wants EITHER cheap-and-scrappy (Track V) OR a splurge place they love (Track Q), never the mediocre middle. Classify every listing into one track before scoring.>

**Hard filters auto-drop, no scoring:**
- Rent share > **$<ceiling>/mo**, measured **net-effective**: gross × (12 − free months) ÷ 12.
- Commute to **<work address>** > **<N> min**, or needs <modes not allowed>.
- Shared apartment below **<bath ratio floor>**.
- Lease start outside **<window>**, or a sublet shorter than ~5 months.
- Scam signals: far below market, wire deposit, no viewing, absentee owner.
- Older than **<N> days** (posted / first seen / renewed). Archived by `scripts/archive_stale.py`. Always-on inventory is exempt.

**Commute is make-or-break.**
- Always verify per listing with `python scripts/commute.py "<address or cross streets>"`.
- It routes the real weekday-morning MTA timetable door-to-door: the median of 12 departures, with waits and transfers.
- **Never guess a commute.** Hand estimates run optimistic.

**Decision thresholds:**
- ≥ 3.3 → tour it (priority).
- 2.6 – 3.3 → worth a look / inquire.
- < 2.6 → pass.
- An F on Commute or Bath ratio → pass, whatever the total.

**Verify listings are live.** Fetch the listing before adding it; don't trust memory or a cached page. Note broker fees, and flag no-fee listings.

**No invented listings, ever.** If you can't find a real, live posting, say so. Fabricating an address or price is the worst failure mode.

**Dedupe only when certain.** Set a listing aside as a duplicate only on an exact address + unit + beds + price match. Near matches stay in, flagged.

## How to update these files

- **`profile.md`:** whenever the user changes budget, commute tolerance, configuration or timeline. Date it.
- **`rubric.md`:** when the user pushes back on weights or thresholds. Add a dated changelog entry quoting them.
- **`pipeline.md`:** on every status change. Move rows between Active and Closed; never delete. **Update `pipeline.csv` to match immediately.**
- **`listings/`:** a detail file for every lead worth tracking.

## Workflow defaults

| When the user… | Do |
|---|---|
| Says "find me apartments" / "find more" | Run `/find-apartments`: the sweep, then coverage, then a shortlist. It doesn't score. |
| Shares a listing URL or address | Run `/evaluate-listing <url-or-address>`. |
| Wants commutes checked | Run `/check-commute`. |
| (Periodically) | Run `/scan-pipeline`: stale inquiries, follow-ups due, dead listings. |

**Reporting a lead:** give its direct link, source, "Neighborhood, Borough", commute, walk to the station, start date, age and any flags.

## What NOT to do

- Don't invent listings or fabricate prices or addresses. Fetch and verify.
- Don't contact brokers, listers or roommates for the user. They do all outreach.
- Don't add leads that fail hard filters "just to track them".
- Don't average two tracks. Pick one.
- Don't guess commute times.
- **Don't get around bot checks.** Bot-protected sites are read only through the user's own Chrome (the notebooks in `scripts/`), and the user clears every check by hand. No rotating sessions, proxies or fingerprint tricks.
- Don't edit a notebook while the user is running it.
