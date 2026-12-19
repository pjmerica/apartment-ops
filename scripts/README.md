# scripts/

Everything runs with Python 3.10+ and the standard library. Playwright is needed only for headless pages and the Chrome notebooks: `pip install playwright`, then `playwright install chromium`. No API keys.

The run order is in [../SETUP.md](../SETUP.md) §7. Settings to change for a new person or city are in SETUP.md §5.

## The sweep

| File | Does |
|---|---|
| `feb_sweep.py` | The multi-source sweep:<br>• reads the direct sources;<br>• filters on start date, net rent, the real commute and scam signals;<br>• adds building and Openigloo flags;<br>• ranks the results and writes `feb_sweep_<mmdd>[_tag].csv`.<br>`--sources` picks sources (e.g. `secsv`, `zcsv`, `lbcsv` for the notebooks' CSVs). `--fill-gaps` re-fetches only what failed. `python feb_sweep.py -h` lists the options. |
| `sweep_cover.py` | Coverage log: every search page, listing page or area each scraper covered, in `sweep_cache/` (git-ignored). |
| `seen_listings.csv` | First-seen date and price per link, used for "new" and "price drop" flags. |
| `streeteasy_via_my_chrome.ipynb` | StreetEasy through the person's own Chrome:<br>• 4b: searches;<br>• 4c: coverage, then fills the gaps;<br>• 5: listing pages for available dates and fees. |
| `zillow_via_my_chrome.ipynb` | Zillow, the same way (4b / 4c). |
| `leasebreak_scrape_via_my_chrome.ipynb` | LeaseBreak, the same way:<br>• 3: searches;<br>• 3b: coverage;<br>• the filter cell: writes `listings_leasebreak_priced.csv`. |
| `chrome_pace.py` | Shared notebook helpers:<br>• waits for the person to clear a bot check, with no time limit, then stops after 3 in a row;<br>• saves every page as it's read, and resumes from the exact page;<br>• lets the stop button end a run cleanly;<br>• handles the Windows/Jupyter thread fix. |

## Scoring and the pipeline

| File | Does |
|---|---|
| `score_new.py <mmdd>` | Grades every new lead from that day's sweep CSVs by rule and writes detail files plus pipeline rows. Then it runs `archive_stale`, `sync_se_starts`, `rescore` and `hoods`. |
| `rescore.py` | Re-scores every lead from its saved grades when weights or modifiers change. `--dry` previews. |
| `match_zillow.py` | Zillow vs StreetEasy. Only an EXACT twin (address + unit + beds + price) is set aside; SAME UNIT / SAME BUILDING stay, flagged. |
| `sync_se_starts.py` | Copies StreetEasy available dates into pipeline rows. A pre-January date becomes "ask Jan". |
| `archive_stale.py` | Moves leads older than 10 days to Closed. Always-on sources are exempt. |
| `close_lead.py "<reason>" <link>…` | Closes leads in both pipeline files and their detail files. |
| `check_live.py [N]` | Checks whether the top Craigslist leads are still posted. |
| `still_available.py` | Reopens the top StreetEasy leads today's search didn't show (and Nooklyn's feed) in the notebook's Chrome, and closes the rented ones. Also the StreetEasy notebook's cell 6. `--list` shows what it would open. |
| `zillow_status.py` | Optional, Zillow notebook cell 5: reopens the top Zillow leads the search didn't show; a Zillow "Off market" page is flagged, never closed. |
| `time_on_market.py` | Builds `time_on_market.csv` (listed / rented / delisted dates) from every StreetEasy page opened. |
| `run_log.py` | How long each step takes (`run_times.csv`). The sweep, scoring and the Zillow match time themselves; `chrome_pace.py` times every Chrome run and each page (`page_times.csv`). Run it last for a summary; `--days 30` widens the window. |
| `hoods.py` | Fills "Neighborhood, Borough" through NYC GeoSearch. |

## Lookups

| File | Does |
|---|---|
| `commute.py "<address>"` | Door-to-door weekday-morning commute to the `WORK` address in commute.py over the real MTA timetable: median and worst of 12 departures, walks included. The GTFS feed is cached in `.gtfs/` (git-ignored). |
| `building_check.py "<address>"` | NYC Open Data grade: HPD violations, 311 complaints and bedbug filings → RED / AMBER / OK. |
| `igloo.py "<address>"` / `--pipeline` | Openigloo tenant rating. A flag only; never scored. |

## Data files

- `feb_sweep_<mmdd>*.csv`: each day's sweep output. `*_decwatch.csv` holds December starts set aside.
- `listings_streeteasy_*`, `listings_zillow_*`, `listings_leasebreak*`: the notebooks' raw output.
  - Matching `.areas.txt` / `.searches.txt` / `.progress.txt` files record coverage.
- `zillow_matches_<mmdd>.csv`: `match_zillow.py` output.
- `run_times.csv` / `page_times.csv`: how long each step and each Chrome page took. Git-ignored here (they're a record of when you ran things).
- `junehomes_neighborhoods.txt`, `streeteasy_area_slugs.txt`, `spareroom_area_codes.md`: area lists and how each site's search works.
