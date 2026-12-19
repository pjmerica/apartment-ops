# SETUP: building an apartment-ops repo

How to build an AI-assisted apartment hunt like this one for a new person or city. It's written for an AI coding agent (Claude Code or similar) doing the setup together with the person who is hunting.

Start here, then fill in [profile.md](profile.md) with the person. Every number in the scripts and the example [rubric.md](rubric.md) is a working default from a real NYC hunt; change them to fit.

## 1. The pattern

- **The agent finds, filters, scores and tracks. The person decides.**
  - Nothing is contacted automatically. The person does every inquiry, viewing and application.
- **One profile → one rubric → one pipeline.**
  - The profile says what they want.
  - The rubric says how a listing is graded.
  - The pipeline holds every lead with its score and status.
  - Every lead also gets a saved detail file, so it survives the posting being taken down.
- **Hard filters drop a listing before it's scored:** budget, commute, lease dates, scam signals.
- **Scoring:**
  - Each dimension gets an A–F grade with written evidence.
  - The grades are weighted into a 0–4 score.
  - The score maps to tour, look or pass.
- **Scripts do the repeatable work:**
  - sweeping sources;
  - routing the real transit commute;
  - pulling building records;
  - grading by rule;
  - re-scoring when weights change.
- **The docs hold the judgment, and the reason for every rule change.**

## 2. Prerequisites

| Need | Why |
|---|---|
| Git | History. Commit after every run; the log is the audit trail for scores. |
| Python 3.10+ | Every script. Standard library only, except Playwright. |
| `pip install playwright` then `playwright install chromium` | Headless reads of sites that allow them, and the connection to the person's own Chrome. |
| Google Chrome | The person's own browser, for bot-protected sites (the notebooks). |
| Jupyter (VS Code's notebook support is fine) | Runs the Chrome notebooks. |
| Claude Code | The slash commands in `.claude/commands/` and project memory. |

No API keys are needed. Every data source here is public and keyless:
- the MTA GTFS timetable;
- NYC Planning GeoSearch;
- NYC Open Data;
- OpenStreetMap Nominatim and Overpass (fallback geocoding for cross streets);
- Openigloo's public building pages.

## 3. Skeleton

```
<repo>/
├── CLAUDE.md            operating rules for the agent (loaded every session)
├── HANDOFF.md           (create once the hunt runs) current state, for the next agent to pick up
├── README.md            one-page overview for people
├── SETUP.md             this file
├── profile.md           who is hunting, what they want, hard constraints (source of truth)
├── rubric.md            tracks, weights, grade scales, modifiers, thresholds, CHANGELOG
├── pipeline.md          every lead: Active + Closed tables
├── pipeline.csv         the same rows as pipeline.md, for a spreadsheet / data-grid view
├── <plan>.md           (optional) the hunt plan: timeline, cadence, money prep
├── market-reference.md  rent benchmarks behind the price grade
├── listings/            one detail file per lead + _TEMPLATE.md
├── scripts/             sweep, commute, building check, scoring, Chrome notebooks
└── .claude/commands/    slash-command workflows
```

## 4. Step by step

### 4.1 Interview the person → `profile.md`

Ask these questions, and date every answer. Preferences drift, and the dates explain old scores.

- **Budget ceiling:**
  - Gross or net-effective? Net counts "months free" concessions; this repo uses $3,200 net.
  - Is a broker fee acceptable?
- **The anchor:**
  - The work or school address.
  - The longest door-to-door commute they'll take, and the allowed modes. Here: 45 min, subway, walk or bike.
- **Configuration:**
  - Room, studio or 1BR? Roommates OK?
  - The lowest bathroom ratio they'll accept.
- **Dates:**
  - Lease-start window, minimum term, and anything they're moving out of. Here a bridge lease ends Jan 31, so starts are Jan 1 – Mar 31.
- **Places:**
  - Neighborhoods they want and avoid.
  - Must-haves versus nice-to-haves: laundry, dishwasher, light, elevator, outdoor space, pets, furnished.
- **Display:**
  - How they want leads shown. Here every lead in chat carries its direct link, source, "Neighborhood, Borough", age, commute and walk to the station.
- **Income:** only if they want affordable-housing lotteries checked. Keep it out of any public copy.

### 4.2 Write `rubric.md`

- **Tracks.**
  - This repo uses a "barbell": Track V (value: cheap, graded mostly on price) and Track Q (quality: a splurge, graded on the apartment).
  - The person wanted one extreme or the other, never the mediocre middle.
  - One track is fine if the person has a single goal.
- **Dimensions.**
  - Use 5–6 per track, with weights that sum to 100.
  - Grade each A–F (A = 4.0 … F = 0) with evidence.
  - Points = weight × grade ÷ 4; score = total × 4 ÷ 100.
- **Hard filters** are separate from grades. They drop a listing outright.
- **Modifiers** go on top of the base score. Here:
  - recency;
  - a real 1BR, +0.30;
  - lease term;
  - start date: +0.25 for Feb 7–21 or Mar 1, +0.15 for other February starts.
- **Thresholds.**
  - Here: ≥ 3.3 tour, 2.6–3.3 look, < 2.6 pass.
  - An F on a hard-constraint dimension (commute, bath ratio) is a pass regardless.
- **Changelog.**
  - Record every change with the date, the person's words in quotes, and what moved.
  - The person will retune weights often. The changelog is how a later agent knows why a score is what it is.

### 4.3 Set up `pipeline.md` + `pipeline.csv`

CSV columns:

`Table, Address / Name, Config, Track, Score, Rent/mo, Start, End, Neighborhood, Commute, Source, Posted, Found, Status, Last Update, Link, Detail, Notes`

- **`Table`** is `Active` or `Closed`.
  - Never delete a row. Move it to Closed with a reason: passed (< 2.6), archived (too old), gone, duplicate, or a hard filter.
- **Keep the .md and the .csv in sync.**
  - The scripts write both.
  - When editing by hand, edit both in the same change.
- **Status order:** scored → inquired → toured → applied → signed.

### 4.4 Create `listings/`

- One file per lead, named `listings/<YYYY-MM-DD>-<slug>.md`, from `_TEMPLATE.md`.
- **Keep the breakdown table format exactly:** `| Dim | Wt | Grade | Pts | Evidence |`.
- Keep the modifiers on the `**Score:**` line.
- `rescore.py` rebuilds every score from those saved grades whenever weights change. If the format drifts, it silently skips the file.

### 4.5 Write `CLAUDE.md`

Start from this repo's copy and edit it. Keep these:
- the file map;
- the hard filters and thresholds;
- "verify every commute with the script, never guess";
- "no invented listings";
- "never contact listers";
- "update pipeline.md and pipeline.csv together";
- the tone rules.

Add the person's own rules as they come up, with dates.

### 4.6 Add slash commands (`.claude/commands/`)

| Command | Does |
|---|---|
| `/find-apartments` | Runs the sweep, checks coverage, presents a shortlist. Doesn't score. |
| `/evaluate-listing <url>` | Fetch → hard filters → track → commute → score → detail file + pipeline row. |
| `/check-commute` | `commute.py` for one or more addresses. |
| `/scan-pipeline` | Stale, dead, and follow-up-due leads. |

### 4.7 Set up memory

- Claude Code's project memory lives in `~/.claude/projects/<project>/memory/`, indexed in `MEMORY.md`, one fact per file.
- It holds what the repo doesn't:
  - how the person likes to work;
  - quirks of each source;
  - mistakes not to repeat.
- It stays on the local machine and isn't part of the repo.

## 5. Scripts: what to copy, what to change

The plumbing is reusable as-is. The scoring code encodes this person's rubric, so expect to rewrite the grade functions.

| Script | Does | Change for a new person / city |
|---|---|---|
| `commute.py` | Geocodes the address (NYC GeoSearch, then Nominatim/Overpass for cross streets), walks to every station within ~1.3 km, routes over the MTA GTFS timetable, and walks to work. Reports the median and worst of 12 departures, 8:00–8:55. | `WORK` lat/lon. GTFS URL. The geocoder (GeoSearch is NYC-only). |
| `feb_sweep.py` | The multi-source sweep, in this order:<br>1. scrapes the direct sources and reads the notebook CSVs (`--sources secsv,zcsv,lbcsv`);<br>2. filters on start date, net rent, commute and scam signals;<br>3. adds the building check and Openigloo flags;<br>4. ranks by `deal_cost`;<br>5. writes `feb_sweep_<mmdd>.csv`;<br>6. tracks first-seen dates and price drops in `seen_listings.csv`. | `--start` / `--end` / `--max-net` defaults. Sources and their areas. `SCAM` patterns. `BRIDGE_END` and the timing cost (specific to this person's bridge lease). |
| `sweep_cover.py` | Logs every page each scraper covered. `--fill-gaps` re-fetches only what failed. | Nothing. |
| `chrome_pace.py` | Shared notebook helpers:<br>• when a bot check appears, it beeps and waits for the person;<br>• it stops after 3 checks in a row;<br>• it saves every page as it's read and resumes from the exact page;<br>• it handles the Windows/Jupyter thread fix. | Nothing. |
| `streeteasy_via_my_chrome.ipynb`, `zillow_via_my_chrome.ipynb`, `leasebreak_scrape_via_my_chrome.ipynb` | Read those sites through the person's own Chrome (see §6). | `CHROME` path, `DEBUG_PROFILE`, `AREAS` / searches, max price, date window. |
| `match_zillow.py` | Zillow vs StreetEasy duplicates. Only an exact address + unit + beds + price match is set aside. | Nothing. |
| `score_new.py <mmdd>` | Grades every new lead by rule and writes the detail files and pipeline rows. Then runs `archive_stale`, `sync_se_starts`, `rescore` and `hoods`. | Price scales (`STUDIO`, `ONEBR`), the date window `W0`, neighborhood grades, the dimensions. |
| `rescore.py` | Re-scores everything from the saved grades. | `WEIGHTS`, the modifiers. Mirror every change in rubric.md's changelog. |
| `archive_stale.py` | Closes leads older than `MAX_AGE` days. | `MAX_AGE`, and `ALWAYS_ON` (sources whose listings are always available and never expire). |
| `sync_se_starts.py` | Copies StreetEasy available dates into pipeline rows. A pre-window date becomes "ask Jan". | The window. |
| `building_check.py` | HPD violations, 311 complaints and bedbug filings per building → RED / AMBER / OK. RED leads are dropped; AMBER leads are flagged. | NYC Open Data only. Other cities need their own code-enforcement data, or skip it. |
| `igloo.py` | Openigloo tenant rating per building. A flag only; never feeds the score. | NYC only. |
| `hoods.py` | Fills "Neighborhood, Borough". | NYC GeoSearch. |
| `still_available.py`, `check_live.py`, `close_lead.py` | Check whether the top StreetEasy / Nooklyn leads (first) and Craigslist posts (second) are still available; close the rented ones. `still_available.py` uses the StreetEasy notebook's Chrome (its cell 6) and also opens the listings nobody has looked at for the longest. | `--min` score, `--old` count. |
| `time_on_market.py` | How long listings stay up: listed / rented / delisted dates from every StreetEasy page opened. | Nothing. |
| `zillow_status.py` | Optional: reopens the top Zillow leads the search didn't show and flags any Zillow calls off the market (flags only, never closes). Cell 5 of the Zillow notebook. | `--min` score. |
| `run_log.py` | How long each step takes, in `run_times.csv`. The sweep and scoring time themselves; `chrome_pace.py` times every Chrome run (loading, pauses, check waits) and each page (`page_times.csv`). Run it last for a summary. | Nothing. |

## 6. Sources: three kinds

**1. Direct.** The agent fetches these itself, either plain HTTP or headless browsing the site allows:
- Craigslist;
- Listings Project;
- June Homes;
- Avalon, Nooklyn, TF Cornerstone and Two Trees (public unit feeds);
- Zumper, MySpaceNYC and CityRealty (public JSON feeds);
- Airbnb monthly stays;
- SpareRoom. Type the borough ("Brooklyn, NY") into its search form; its URL parameter is ignored.

**2. The person's own Chrome (the notebooks):**
- **Which sites:** StreetEasy and Zillow (PerimeterX), and LeaseBreak (Cloudflare).
- **How it works:**
  - Cell 1 restarts Chrome with `--remote-debugging-port=9222` on a separate profile.
  - The person signs in and clears any check themselves.
  - Playwright connects over CDP and reads pages slowly, at a person's pace.
- **Rules:**
  - The person clears every bot check. The code never touches, solves or works around one.
  - After 3 checks in a row, stop for the day.
  - Keep page counts small.
  - No rotating sessions, proxies or fingerprint tricks to get past limits. This repo tried rotating sessions once; it was removed as circumvention.
  - Don't edit a notebook while the person is running it.

**3. Blocked or not worth it:**
- Reddit returns 403 without OAuth.
- Facebook Marketplace: automating a logged-in account breaks Meta's terms, so the person pastes links.
- Flip is defunct.
- RentHop, Apartments.com and Redfin are bot-walled and mostly duplicates.

**Before declaring a source dead, suspect the query format.** SpareRoom looked dead twice until the location was typed into the form.

**Respect robots.txt and each site's terms.** Personal, low-volume use only. Openigloo disallows `/api`, so look up one building per lead and never crawl it.

## 7. The daily run

```bash
# 1. The person runs the notebooks in their Chrome:
#    StreetEasy cells 4b -> 4c -> 5;  Zillow 4b -> 4c;  LeaseBreak 3 -> 3b -> the filter cell
#    (that last cell writes scripts/listings_leasebreak_priced.csv)

# 2. Meanwhile, the agent sweeps the direct sources:
python scripts/feb_sweep.py
#    Read the COVERAGE block at the end. If it shows gaps:
python scripts/feb_sweep.py --fill-gaps

# 3. As each notebook finishes, fold it in (one sweep at a time: they share seen_listings.csv):
python scripts/feb_sweep.py --sources secsv --tag se
python scripts/feb_sweep.py --sources zcsv --tag z
python scripts/match_zillow.py
python scripts/feb_sweep.py --sources lbcsv --tag lb

# 4. Grade the new leads. This also archives old leads, syncs start dates, re-scores and fills neighborhoods:
python scripts/score_new.py <mmdd>

#    Then reopen the top StreetEasy leads the search didn't show and close the rented ones (needs the notebook's Chrome; or run its cell 6):
python scripts/still_available.py
#    Last: how long each step took tonight
python scripts/run_log.py

# 5. Report the new leads above the threshold (link, source, neighborhood, commute, walk, age, flags), then commit.
```

## 8. Lessons learned (don't re-learn these)

**Rules about listings:**
- **Never invent a listing, price or address.** If a page won't load, say so.
- **Never guess a commute.** Hand estimates ran 3–8 minutes optimistic. Use the timetable router's median.
  - Weight the walk from home to the station more heavily than the walk from the station to the office. People mind the first walk more.
- **Dedupe only on an exact match** (address + unit + beds + price). Near matches stay in, flagged. Dropping a real listing is worse than showing a duplicate.
- **Scam pattern:** far below market, urgency ("act fast", "best deal"), an unverified "rent-stabilized" claim, and off-platform contact or payment.
  - An exact address and furnished photos aren't proof.
  - Flag it; don't silently drop it. Be suspicious of the same poster's other posts.
- **Compare net-effective rent:** gross × (12 − free months) ÷ 12. Note that the year-2 renewal is priced off the gross.
- **Broker fees are real money** (about 1–1.5 months' rent). Grade them.

**Running the pipeline:**
- **Age out leads** after about 10 days. Good apartments go fast, and stale leads clutter the list.
- **Coverage before conclusions.** Record what every scraper covered and re-fetch only the gaps. Never call a shortlist complete while coverage shows gaps.
- **Commit after every run.**

**Windows gotchas:**
- Pass Windows Python `C:/...` paths, not `/c/...`.
- Shell heredoc patches turned `\b` into a literal backspace three times. Edit with a file editor and test regexes after patching. `feb_sweep.py` refuses to run if it finds a control character.
- Jupyter on Windows: run Playwright's sync API in a worker thread with its own ProactorEventLoop (`chrome_pace.run_in_thread`).

## 9. Privacy before publishing

Several files hold personal details:
- `profile.md` and the phase plan;
- `CLAUDE.md`;
- the pipeline;
- the git history.

Those details include the person's name, income, workplace, where they live now and when they move. Generalize or remove them before a copy goes public, and commit with a no-reply email address.
