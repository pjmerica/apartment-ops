# apartment-ops

A template for running an apartment hunt with an AI coding agent such as [Claude Code](https://claude.com/claude-code).

**How the work splits:**
- **The agent** sweeps listing sites, drops what can't work, scores what's left against a written rubric, and tracks every lead in one pipeline.
- **You** make every decision and do all the outreach.

It was built for, and used on, a real New York City hunt. The scripts are NYC-specific: the MTA subway timetable, NYC Open Data building records, and NYC listing sites. The pattern carries over to any city.

**To set one up, start with [SETUP.md](SETUP.md).** It's written so an agent can follow it with you.

## How it works

1. **Profile.** [profile.md](profile.md) is what you want: budget, commute, size, dates, neighborhoods, must-haves.
2. **Rubric.** [rubric.md](rubric.md) is how a listing is judged:
   - hard filters that drop a listing outright;
   - A–F grades per dimension with evidence;
   - a weighted 0–4 score with modifiers;
   - thresholds: ≥ 3.3 tour, 2.6–3.3 look, < 2.6 pass.
   - The example uses a "barbell": a cheap track and a splurge track, scored differently, never the mediocre middle.
3. **Sweep.** `scripts/feb_sweep.py` reads the sources it can reach directly:
   - Craigslist, Listings Project, June Homes, Airbnb monthly stays;
   - the Avalon, Nooklyn, TF Cornerstone and Two Trees unit feeds;
   - Zumper, MySpaceNYC and CityRealty listings.
   - StreetEasy, Zillow and LeaseBreak are read through notebooks that run in **your own Chrome**. You clear every bot check by hand.
4. **Filter and check.**
   - Each listing gets the lease-start window, net-effective rent, and a **real door-to-door commute** routed over the MTA timetable (`scripts/commute.py`). No estimates.
   - It's also checked for scam signals, building violations and complaints (`scripts/building_check.py`), and the tenant rating (a flag only).
5. **Score and track.**
   - `scripts/score_new.py` grades new leads into [pipeline.md](pipeline.md) / [pipeline.csv](pipeline.csv), with a detail file per lead in `listings/`.
   - `scripts/rescore.py` re-scores everything when you change the weights.
   - Old leads age out.
6. **Slash commands** in `.claude/commands/`: `/find-apartments`, `/evaluate-listing <url>`, `/check-commute`, `/scan-pipeline`.

## Requirements

- Python 3.10+ (standard library), plus `pip install playwright` and `playwright install chromium`.
- Google Chrome and Jupyter, for the notebooks.
- No API keys. Every data source is public and keyless.

## Principles

- **The agent assists; you decide.** Nothing is contacted automatically.
- **No invented listings.** Real, live postings only. Missing details are "not stated".
- **Never guess a commute.** Route it over the real timetable.
- **Keep listings unless certain.** A duplicate is set aside only on an exact address + unit + beds + price match.
- **Respect the sites.**
  - Low-volume, human-paced reads for personal use.
  - No bot-check circumvention, no rotating sessions or proxies.
  - Follow each site's terms and robots.txt.
  - Don't republish scraped listing data. `.gitignore` keeps sweep output out of the repo.

## Privacy

Your profile, pipeline and listing files describe you: budget, income, workplace, where you live and when you move.
- Keep a hunt with real data in a **private** repo.
- If you publish a copy, strip those details first, or uncomment the personal-data lines in `.gitignore`.
- Commit with a no-reply email.
