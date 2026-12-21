"""Score every NEW lead from a sweep day by rule (rubric as of 2026-11-10) and add it to the pipeline.
usage: score_new.py 1111   -> reads scripts/feb_sweep_1111*.csv (not decwatch), skips links already in pipeline.csv"""
import csv, datetime as dt, json, re, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
S = ROOT / 'scripts'
# 2026-12-13: was one Claude session's scratchpad (gone in the next session); the candidate dump is debug output only
SCR = Path(tempfile.gettempdir()) / 'apartment-ops'
SCR.mkdir(exist_ok=True)
sys.path.insert(0, str(S))
import commute  # noqa: E402
import run_log  # noqa: E402  (12/19: how long each step takes -> run_times.csv)
_T0 = time.time()
import igloo  # noqa: E402  (12/06: Openigloo rating, a flag only -- never read for a grade)
import hoods  # noqa: E402
import feb_sweep  # noqa: E402
from feb_sweep import cl_room  # noqa: E402  (12/16: one shared rule for "is this post a room?")
# 12/16 (the user: don't be hasty to eliminate): one of these on its own is ordinary ad wording ("won't last", "while I'm traveling").
# The lead is kept and the wording goes in its notes. Two of them, or any other flag (odd payment, no viewing, far below market), still drops it.
SOFT_FLAGS = {'urgency hype', 'absentee owner', 'off-platform contact', 'every box ticked: may be bait', 'asks a deposit to hold it'}
FEEDS = ('Nooklyn', 'TF Cornerstone', 'Two Trees', 'Zumper', 'MySpaceNYC', 'CityRealty')     # 12/06 sources with their own available date + description

TAG = sys.argv[1]
T = dt.date(2026, int(TAG[:2]), int(TAG[2:]))
TODAY = T.isoformat()
W0 = dt.date(2027, 1, 1)
PTS = {'A': 100, 'A-': 92.5, 'B+': 82.5, 'B': 75, 'B-': 67.5, 'C+': 62.5, 'C': 50, 'C-': 42.5, 'D': 25, 'F': 0}
ORDER = ['A', 'A-', 'B+', 'B', 'B-', 'C+', 'C', 'C-', 'D', 'F']
Q = [('Commute', 30), ('Apartment quality', 20), ('Value at price', 35), ('Neighborhood', 5), ('Amenities', 5), ('Lease terms / fees', 5)]
V = [('Commute', 30), ('Price vs. market', 30), ('Livability floor', 20), ('Bath ratio / privacy', 10), ('Roommate / building situation', 10)]
STUDIO = [(2400, 'A'), (2600, 'A-'), (2800, 'B+'), (2950, 'B'), (3100, 'C+'), (3200, 'C')]
ONEBR = [(2600, 'A'), (2800, 'A-'), (3000, 'B+'), (3150, 'B'), (3200, 'C+')]
up = lambda g, n=1: ORDER[max(0, ORDER.index(g) - n)]
down = lambda g, n=1: ORDER[min(len(ORDER) - 1, ORDER.index(g) + n)]
price_grade = lambda rent, one: next((g for cap, g in (ONEBR if one else STUDIO) if rent <= cap), 'C')
HOOD = [(r'west village|greenwich village|soho|noho|nolita|tribeca|east village|lower east side|\bles\b|saint marks|st\.? marks', 'A', 'downtown Manhattan core'),
        (r'chelsea|gramercy|flatiron|nomad|union sq|stuy ?town|stuyvesant town|peter cooper|chinatown|two bridges|little italy', 'A-', 'Chelsea / Gramercy / Flatiron / Chinatown'),
        (r'fort greene|clinton hill|boerum|downtown brooklyn|dumbo|brooklyn heights|cobble|vinegar', 'A-', "preferred Brooklyn corridor"),
        (r"hell'?s kitchen|midtown west|upper west|lincoln sq|manhattan valley|financial district|fulton/seaport|battery park|fidi", 'B', "Hell's Kitchen / UWS / FiDi"),
        (r'williamsburg|greenpoint|prospect heights|park slope|carroll gardens|gowanus', 'B+', 'Williamsburg / Greenpoint / Prospect Heights'),
        (r'midtown|murray hill|kips bay|turtle bay|upper east|yorkville|lenox hill', 'B-', 'Midtown / East Side'),
        (r'long island city|hunters point|astoria|sunnyside', 'B-', 'LIC / Astoria / Sunnyside'),
        (r'crown heights|plg|prospect lefferts', 'B-', 'Crown Heights'),
        # 2026-11-30 (user): "treat bedstuy like any other area". Was C+ "(deprioritized)" since 7/15; now graded like its
        # neighbor Crown Heights.
        (r'bed-?\s?stuy|bedford[- ]stuyvesant|stuyvesant heights', 'B-', 'Bed-Stuy'),
        (r'harlem|morningside|hamilton|washington heights|inwood', 'C+', 'Upper Manhattan'),
        (r'bushwick|ridgewood', 'C+', 'Bushwick / Ridgewood')]

# ------------------------------------------------------------------ candidates
_pipe = list(csv.DictReader(open(ROOT / 'pipeline.csv', encoding='utf-8')))
known = {r['Link'] for r in _pipe}
# 11/16: Craigslist reposts the same ad under a new post ID; same title + same rent = a repost, not a new lead
sys.path.insert(0, str(S))
from archive_stale import latest_date as _latest, MAX_AGE as _MAX_AGE, ALWAYS_ON as _ALWAYS_ON   # skip candidates posted / first seen > MAX_AGE days ago
import datetime as _dt
_today = _dt.date.today()
_norm = lambda s: re.sub(r'[^a-z0-9]', '', s.lower())[:40]
known_cl = {(_norm(r['Address / Name']), re.sub(r'\D', '', r['Rent/mo'])) for r in _pipe if r['Source'] == 'Craigslist'}
_lbf = S / 'listings_leasebreak_priced.csv'     # written by the LeaseBreak notebook; absent until its first run
lbraw = {r['link']: r for r in csv.DictReader(open(_lbf, encoding='utf-8'))} if _lbf.exists() else {}
seraw = {}
for f in sorted(list(S.glob('listings_streeteasy_*.csv')) + list(S.glob('listings_zillow_*.csv')), key=lambda f: f.stat().st_mtime):
    if '_detail_' not in f.name:
        seraw.update({r['link']: r for r in csv.DictReader(open(f, encoding='utf-8'))})
# 2026-11-27: Zillow vs StreetEasy (match_zillow.py). Only EXACT twins are skipped; SAME UNIT / SAME BUILDING stay, flagged.
zmatch = {}
for f in sorted(S.glob('zillow_matches_*.csv'), key=lambda f: f.stat().st_mtime):
    zmatch.update({r['zillow_link']: r for r in csv.DictReader(open(f, encoding='utf-8'))})
# 12/06: a feed can list many identical units in one building (Nooklyn: 15+ identical 1BRs in one Bronx building). One lead per
# source + building + size + net rent. The sibling units are NOT dropped: they're listed with links in the lead's name, notes
# and detail file, and a later sweep treats them as part of that lead instead of re-adding them.
_street = lambda name: re.sub(r'\s*#.*$', '', name).strip().lower()
_ukey = lambda src, name, cfg, rent: (src, _street(name), 'studio' if cfg.lower().startswith('studio') else '1br', re.sub(r'\D', '', str(rent)))
known_units = {_ukey(r['Source'], r['Address / Name'], r['Config'], r['Rent/mo'].split(' ')[0]) for r in _pipe if r['Source'] in FEEDS}
groups = {}
rows, seen = [], set()
for f in sorted(S.glob(f'feb_sweep_{TAG}*.csv')):
    if 'decwatch' in f.name:
        continue
    rows += list(csv.DictReader(open(f, encoding='utf-8')))
SKIP = re.compile(r'just-posted', re.I)
import building_check  # noqa: E402
_BC = S / '.gtfs' / 'building_cache.json'
try:
    _bcache = {k: v for k, v in json.loads(_BC.read_text(encoding='utf-8')).items() if (_today - _dt.date.fromisoformat(v[0])).days <= 7}
except (OSError, ValueError):
    _bcache = {}


def _bldg(r):
    """building_check grade for a candidate the sweep didn't grade (same cache file + key as feb_sweep.py)."""
    key = f"{r['bldg_q']}|{r['latlon']}"
    if key not in _bcache:
        try:
            _bcache[key] = [TODAY, building_check.short(building_check.check(r['bldg_q'], near=tuple(map(float, r['latlon'].split(','))) if r['latlon'] else None))]
            _BC.write_text(json.dumps(_bcache), encoding='utf-8')
        except Exception as e:
            return f'check failed ({type(e).__name__})'
    return _bcache[key][1]


# 12/16: Zumper, MySpaceNYC and CityRealty repeat some units found elsewhere, so a unit can come up on either side first. the user's rule:
# the same listing only when address, unit, size and price are all identical (and the unit is stated). Same building at the same price is
# kept and flagged. Compared only with leads we keep, so a unit is never lost because its copy was dropped for something else.
from match_zillow import norm_addr  # noqa: E402
REPEATS = ('Zumper', 'MySpaceNYC', 'CityRealty')
_boro = lambda hood: next((b for b in ('Brooklyn', 'Queens', 'Bronx') if b in hood), 'Manhattan')


def _twin(name, cfg, rent, hood):
    a = norm_addr(re.sub(r'(#\s*\S+).*$', r'\1', name))
    return a and (a[0], a[1], _boro(hood), '0' if cfg.lower().startswith('studio') else '1', re.sub(r'\D', '', str(rent).split(' ')[0].split('.')[0])) + (a[2],)


twins, near_twins, gone = {}, {}, {}


def _hard_flag(flags):
    """Reposting is a broker habit: the rubric says flag it, not drop it, so it never counts here (12/16)."""
    f = [x for x in flags.split('; ') if x and not x.startswith('reposted')]
    return len(f) > 1 or bool(f and f[0] not in SOFT_FLAGS)



def _remember(k, link, rented=False):
    if k:
        if not rented:
            near_twins.setdefault(k[:-1], link)
        if k[-1]:
            (gone if rented else twins).setdefault(k, link)


for x in _pipe:
    if x['Table'] == 'Active' or 'rented' in x['Status'].lower():
        _remember(_twin(x['Address / Name'], x['Config'], x['Rent/mo'], x['Neighborhood']), x['Link'], x['Table'] != 'Active')

# 12/16: Listings Project ads never give an address, so all of them were skipped here ("no exact location") and never shown. They're scored
# from the middle of the neighborhood now, with a flag that says so.
NO_ADDRESS = ('Listings Project',)
feb_sweep.load_geocache()
for r in rows:
    if r['source'] in NO_ADDRESS and r['loc'] != 'exact' and r['commute_min'].isdigit() and (at := feb_sweep.hood_point(r['hood'])):
        r['latlon'], r['estimated'] = f'{at[0]:.5f},{at[1]:.5f}', True

cands, why = [], {}
building_check.warm(_bcache, [(r['bldg_q'], r['latlon']) for r in rows if not r['building'] and re.match(r'\d', r.get('bldg_q') or '')
                              and r['link'] not in known and r['loc'] == 'exact' and r['commute_min'].isdigit() and int(r['commute_min']) <= 45
                              and not _hard_flag(r['scam_flags']) and zmatch.get(r['link'], {}).get('status') != 'EXACT'
                              and (r['source'] in _ALWAYS_ON or not (_d := _latest(r['posted'] or r['first_seen'], _today)) or (_today - _d).days <= _MAX_AGE)])
_BC.write_text(json.dumps(_bcache), encoding='utf-8')
for r in sorted(rows, key=lambda r: (r['source'] in REPEATS, int(r['deal_cost']))):
    if r['link'] in seen or r['link'] in known:
        continue
    seen.add(r['link'])
    age_d = _latest(r['posted'] or r['first_seen'], _today)
    bad = (f'older than {_MAX_AGE} days' if r['source'] not in _ALWAYS_ON and age_d and (_today - age_d).days > _MAX_AGE else
           'repost of a pipeline lead' if r['source'] == 'Craigslist' and (_norm(r['title'].replace('|', '/')), str(r['gross'])) in known_cl else
           'same listing as a StreetEasy one (address, unit, beds, price identical)' if r['source'] == 'Zillow' and zmatch.get(r['link'], {}).get('status') == 'EXACT' else
           'in a neighborhood the user ruled out' if hoods.ruled_out(r['latlon'], r['hood'], r['title']) else
           'scam flag' if _hard_flag(r['scam_flags']) else 'RED building' if r['building'].startswith('RED') else
           'hidden address' if SKIP.search(r['link']) else 'no exact location' if r['loc'] != 'exact' and not r.get('estimated') else
           'commute > 45' if not r['commute_min'].isdigit() or int(r['commute_min']) > 45 else '')   # 11/17: was 40, hid cheap Queens 1BRs inside the 45-min hard filter
    tk = _twin(r['addr'], r['config'], r['net'], r['hood']) if r['source'] in REPEATS + ('StreetEasy', 'Nooklyn') else None
    if not bad and tk and tk in twins:
        bad = 'same listing as one we have (address, unit, size, price identical)'
    if not bad and tk and tk in gone and r['source'] in REPEATS:      # a fresh StreetEasy / Nooklyn listing can mean it's back on the market
        bad = 'copy of a unit already marked rented'
    if not bad and tk and tk[:-1] in near_twins:
        r['near_twin'] = near_twins[tk[:-1]]
    uk = _ukey(r['source'], r['title'], r['config'], r['net']) if r['source'] in FEEDS else None
    if not bad and uk in known_units:
        bad = 'another unit of a pipeline lead (same building, size and rent)'
    # 12/07: the sweep only grades the ~50 rows it prints, so a lead further down reached scoring ungraded
    # (a RED building scored 2.89). Grade it here, same week-long cache as the sweep.
    if not bad and not r['building'] and re.match(r'\d', r.get('bldg_q') or ''):
        r['building'] = _bldg(r)
        if r['building'].startswith('RED'):
            bad = 'RED building'
    if bad:
        why[bad] = why.get(bad, 0) + 1
        continue
    if uk and uk in groups:
        groups[uk].setdefault('siblings', []).append({'title': r['title'], 'link': r['link']})
        why['grouped into a same-building lead'] = why.get('grouped into a same-building lead', 0) + 1
        continue
    if uk:
        groups[uk] = r
    r['lbraw'] = lbraw.get(r['link'], {}).get('raw', ''); r['lbend'] = lbraw.get(r['link'], {}).get('moveout', '')
    r['seraw'] = seraw.get(r['link'], {}).get('raw', '')
    cands.append(r)
    _remember(tk, r['link'])
print(len(cands), 'new candidates; skipped:', why, flush=True)
run_log.record('score: load + filter', _T0, units=f'{len(cands)} candidates')    # 12/19: each part of scoring is timed
_t = time.time()

from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    br = p.chromium.launch(headless=True, channel='chromium')
    for r in cands:
        r['page'] = ''
        try:
            if r['source'] == 'Craigslist':
                pg = br.new_page()
                pg.goto(r['link'], wait_until='domcontentloaded', timeout=45000); time.sleep(1.0)
                live = pg.query_selector('#postingbody') is not None
                attrs = ' | '.join(x.inner_text().strip() for x in pg.query_selector_all('.attrgroup span'))
                when = [t.get_attribute('datetime')[:10] for t in pg.query_selector_all('time.date.timeago')]
                body = ' '.join(pg.inner_text('#postingbody').split()) if live else ''
                r['page'] = f"LIVE={live} POSTED={when} ADDR={pg.inner_text('.mapaddress') if pg.query_selector('.mapaddress') else ''} ATTRS={attrs} BODY={body[:1500]}"
                pg.close(); time.sleep(0.8)
            elif r['source'] == 'Airbnb':
                pg = br.new_page(locale='en-US')
                pg.goto(r['link'] + '?adults=1&check_in=2027-02-01&check_out=2027-08-01', wait_until='domcontentloaded', timeout=60000); time.sleep(7)
                body = ' '.join(pg.inner_text('body').split())
                typ = re.search(r'Entire [^·]{0,60}·?\s*\d+ guests?[^·]*·[^·]*·[^·]*·[^·]*', body)
                rating = re.search(r'([\d.]+) · (\d+) reviews', body)
                amen = sorted(set(re.findall(r'\b(Kitchen|Washer|Dryer|Elevator|Patio|Backyard|Dishwasher)\b', body)))
                r['page'] = f"H1={pg.inner_text('h1') if pg.query_selector('h1') else ''} TYPE={typ.group(0) if typ else ''} RATING={rating.groups() if rating else ''} AMEN={amen}"
                pg.close(); time.sleep(1.5)
        except Exception as e:
            r['page'] = f'ERR {type(e).__name__}'
            try:
                br.close()
            except Exception:
                pass
            br = p.chromium.launch(headless=True, channel='chromium')
    br.close()
run_log.record('score: reopen Craigslist / Airbnb posts', _t, units=f"{sum(bool(r['page']) for r in cands)} pages")
_t = time.time()
cands = [r for r in cands if not (r['source'] == 'Craigslist' and 'LIVE=False' in r['page'])]      # dead posts
(SCR / f'new_candidates_{TAG}.json').write_text(json.dumps(cands, indent=1), encoding='utf-8')

# ------------------------------------------------------------------ grade
NET = commute.load()


def commute_grade(c):
    eff = min(c['median_min'], c['walk_min'])
    walk = c['walk_min'] < c['median_min']
    g = 'A' if eff <= 15 else 'A-' if eff <= 18 else 'B+' if eff <= 22 else 'B' if eff <= 30 else 'C' if eff <= 35 else 'D' if eff <= 45 else 'F'
    ev = f"walkable: {c['walk_min']} min on foot (subway {c['median_min']})" if walk else f"{c['median_min']} min subway median ({c['route']})"
    if not walk and c['one_seat'] and (c['station_walk_min'] or 99) <= 5 and g in ('B+', 'B', 'C', 'D'):
        g2 = {'B+': 'A-', 'B': 'A-', 'C': 'B', 'D': 'C'}[g]
        ev += f"; one seat from a station {c['station_walk_min']} min away: {g} → {g2}"; g = g2
    elif not walk:
        ev += f"; {'one seat' if c['one_seat'] else 'with a transfer'}, station {c['station_walk_min']} min away"
    return g, ev


L = []
for c in cands:
    text = ' '.join([c['title'], c['hood'], c.get('addr', ''), c['link'], c['page'], c['seraw'], c['lbraw'], c.get('desc', '')])
    low, src = text.lower(), c['source']
    if re.search(r'hire (?:me|us|a broker)\b|agree to hire|register with us|hire our agency|if i find you', low):
        continue                                             # broker-for-hire ad
    if src == 'Craigslist' and 'ATTRS=' in c['page']:
        at, _, bo = c['page'].split('ATTRS=', 1)[1].partition(' BODY=')
        if cl_room(c['title'], at, bo):
            continue
    if src == 'Airbnb':
        studio = bool(re.search(r'\bstudio\b', c['title'], re.I)) or '· Studio ·' in c['page']
    else:
        studio = c['config'] == 'studio' or bool(re.search(r'\bstudio\b', c['title'], re.I))
        # 11/23: a Craigslist "0BR" attribute on a post titled "Spacious 1-Bedroom" (separate bedroom + living room) -> trust the title
        if studio and not re.search(r'\bstudio\b', c['title'], re.I) and re.search(r'\b(?:1|one)[- ]?(?:bed(?:room)?|br)\b', c['title'], re.I):
            studio = False
    one = not studio
    rent = int(c['net'])
    track = 'Q' if rent >= 2600 else 'V'
    q, qev = ('B' if one else 'C+'), ['real 1BR' if one else 'studio']
    for pat, lab in [(r'renovat|brand[- ]new|newly|new construction|new development', 'renovated/new'), (r'dishwasher', 'dishwasher'),
                     (r'w/d in unit|washer/dryer in|in-unit (?:laundry|washer)|washer and dryer in', 'in-unit W/D'),
                     (r'balcony|backyard|terrace|private patio|private outdoor|roof deck', 'outdoor space')]:
        if re.search(pat, low):
            q = up(q); qev.append(lab)
    ft = re.search(r'(\d{3,4}) ?(?:ft2|ft²|sq ?ft)', low)
    if ft and int(ft.group(1)) >= (750 if one else 550):
        q = up(q); qev.append(f'{ft.group(1)} ft²')
    elif ft and int(ft.group(1)) < 300:
        q = down(q); qev.append(f'only {ft.group(1)} ft²')
    if 'railroad' in low:
        q = down(q); qev.append('railroad layout')
    if src == 'Airbnb':
        rt = re.search(r"RATING=\('([\d.]+)', '(\d+)'\)", c['page'])
        if rt and float(rt.group(1)) >= 4.7 and int(rt.group(2)) >= 20:
            q = up(q); qev.append(f'{rt.group(1)}★ over {rt.group(2)} reviews')
        elif rt and float(rt.group(1)) < 4.5:
            q = down(q); qev.append(f'only {rt.group(1)}★')
    if ORDER.index(q) < ORDER.index('A-'):
        q = 'A-'
    if c['building'].startswith('AMBER'):
        qev.append('AMBER building')
    qev_s = ', '.join(qev) + ('' if src in ('Craigslist', 'Airbnb') or c.get('desc') else '; condition not stated on the search card')
    pg_ = price_grade(rent, one)
    pev = f"${rent:,} {'1BR' if one else 'studio'} on the in-budget price scale = {pg_}"
    if src == 'StreetEasy' and 'base rent' in c['seraw']:
        pg_ = down(pg_); pev += f', one notch down (base rent excludes fees) = {pg_}'
    # 12/07: CL's "broker fee details" can read "Landlord Pays Broker Fee" (FARE Act) -- that's no fee to the tenant
    broker = 'broker fee apartment' in low or bool(re.search(r'broker fee details: \| (?!no|landlord pays)', low))
    if broker:
        pg_ = down(pg_); pev += f', one notch down (broker fee) = {pg_}'
    nb, nbev = 'B-', 'not identified from the listing'
    for pat, gg, lab in HOOD:
        if re.search(pat, low):
            nb, nbev = gg, lab
            break
    am = [lab for pat, lab in [(r'dishwasher', 'dishwasher'), (r'laundry in bldg|laundry room|laundry in the building|washer|w/d', 'laundry'),
                               (r'elevator', 'elevator'), (r'balcony|backyard|terrace|patio|roof', 'outdoor/roof'), (r'\bgym\b|doorman|concierge', 'gym/doorman')]
          if re.search(pat, low)]
    am_g = ['C', 'C+', 'B', 'B+', 'A-'][min(len(am), 4)]
    start, pend, rec = c['start'], 'APPLICATION PENDING' in c['lbraw'], 0
    if src.startswith('LeaseBreak'):
        s0 = dt.date.fromisoformat(start)
        e0 = dt.date.fromisoformat(c['lbend']) if c['lbend'] and c['lbend'] != 'None' else None
        early = s0 < W0
        lease_g = 'C-' if pend else ('C' if early else 'B')
        lease_ev = ('application already pending; ' if pend else '') + f'starts {s0.isoformat()}' + ('; a Jan start has to be agreed' if early else '')
        s_eff = max(s0, W0)
        months = (e0 - s_eff).days / 30.4 if e0 else 0
        term = (0.15 if e0.month in (11, 12, 1, 2, 3) else 0.05) if e0 and months >= 10 else (-0.10 if e0 and e0.month in (6, 7, 8, 9, 10) else 0)
        term_why = f'{s_eff.isoformat()} → {e0.isoformat() if e0 else "?"} ({months:.0f} mo)'
        start_s = f'{s0:%b} {s0.day}' + (' (ask Jan)' if early else ', 2027')
        end_s = f'{e0:%b} {e0.day}, {e0.year}' if e0 else 'not stated'
    elif src == 'Airbnb':
        lease_g, lease_ev = 'B', 'monthly stay from Feb 1'
        term, term_why, start_s, end_s = -0.10, 'Feb 1 → Aug 1 (6 mo), summer re-hunt', 'Feb 1, 2027', 'Aug 1, 2027 (6-mo stay)'
    elif src in FEEDS and start[:1].isdigit():
        # 12/06: Nooklyn / TF Cornerstone / Two Trees: own lease; a unit vacant now has to be moved to a Jan start
        s0 = dt.date.fromisoformat(start)
        early = s0 < W0
        lease_g, lease_ev = ('B' if early else 'A-'), 'own lease, ' + (f'available {s0.isoformat()}; a Jan start has to be agreed' if early else f'starts {s0.isoformat()}')
        if 'no-fee' in low or 'no fee' in low:
            lease_g = up(lease_g); lease_ev += ', no fee'
        if broker:
            lease_g = down(lease_g); lease_ev += ', broker fee'
        term, term_why = 0.15, 'own lease, assumed 12 mo from a Jan-Mar start, ends in winter'
        start_s = 'available now (ask Jan)' if s0 <= T else (f'{s0:%b} {s0.day} (ask Jan)' if early else f'{s0:%b} {s0.day}, 2027')
        end_s = 'own lease, term not stated'
        if c.get('first_seen', '').startswith('before'):
            rec = -0.10
    elif src == 'June Homes':
        lease_g, lease_ev = 'C+', 'flex membership, not a lease'
        term, term_why, start_s, end_s = 0, 'flexible membership, no fixed term', (start if start.startswith('2027') else 'flexible (available ' + start + ')'), 'flexible'
    else:
        dated = start.startswith('2027')
        s0 = dt.date.fromisoformat(start) if re.match(r'20\d\d-', start) else None
        # 12/16: free now / in December on Craigslist, Listings Project and Zillow is "ask Jan" like everywhere else (StreetEasy: sync_se_starts.py)
        early = bool(s0 and s0 < W0 and src != 'StreetEasy')
        sub = c['lease'] == 'sublet' and src in ('Craigslist', 'Listings Project')
        over = c['lease'] == 'takeover' and bool(c.get('end'))          # a takeover that says when its lease ends
        label = '' if not early else 'now' if s0 <= T else f'{s0:%b} {s0.day}'
        lease_g, lease_ev = (('C', f'starts {label}; a Jan start has to be agreed') if early else
                             ('B' if sub else 'A-', f'starts {start}') if dated else ('C+' if sub else 'B-', 'start not stated'))
        lease_ev = ('sublet, ' if sub else 'own lease, ') + lease_ev
        if 'no-fee' in low or 'no fee' in low:
            lease_g = up(lease_g); lease_ev += ', no fee'
        if broker:
            lease_g = down(lease_g); lease_ev += ', broker fee'
        term, term_why = 0.15, 'own lease, assumed 12 mo from a Jan-Mar start, ends in winter'
        start_s, end_s = (f'{s0:%b} {s0.day}, 2027' if dated else f'{label} (ask Jan)' if early else 'not stated'), 'own lease, term not stated'
        if sub or over:
            kind = 'sublet' if sub else 'lease takeover'
            e0 = dt.date.fromisoformat(c['end']) if c.get('end') else None
            s_eff = max(s0 or W0, W0)
            months = (e0 - s_eff).days / 30.4 if e0 else 0
            term = (0.15 if e0.month in (11, 12, 1, 2, 3) else 0.05) if e0 and months >= 10 else (-0.10 if e0 and e0.month in (6, 7, 8, 9, 10) else 0)
            term_why = f'{kind} {s_eff.isoformat()} → {e0.isoformat()} ({months:.0f} mo)' if e0 else 'sublet, end date not stated'
            end_s = f'{e0:%b} {e0.day}, {e0.year} ({kind})' if e0 else 'sublet, end date not stated'
        if src == 'Craigslist':
            ds = re.findall(r'20\d\d-\d\d-\d\d', c['page'].split('ADDR=')[0])
            if ds:
                age = (T - max(dt.date.fromisoformat(d) for d in ds)).days
                rec = 0.10 if age <= 3 else 0 if age <= 14 else -0.10 if age <= 30 else -0.20
        elif c.get('first_seen', '').startswith('before'):
            rec = -0.10
    fr = []
    if c.get('estimated'):
        fr.append('No address in the ad: the commute is an ESTIMATE from the middle of the neighborhood. Ask for the cross streets.')
    zm = zmatch.get(c['link'], {}) if src == 'Zillow' else {}
    if zm.get('status') == 'SAME UNIT':
        fr.append(f"Possible duplicate of StreetEasy {zm['streeteasy_link']}: {zm['why']}. Check before contacting both.")
    elif zm.get('status') == 'SAME BUILDING':
        fr.append(f"Same building as StreetEasy {zm['streeteasy_link']} ({zm['why']}).")
    if src == 'Zillow' and 'lowest listed price' in c['title']:
        fr.append('Zillow building card: the price is the cheapest unit of this size; pick the actual unit on the building page.')
    if c.get('warn'):
        fr.append('⚑ ' + c['warn'] + '.')
    if re.search(r'massive deal|🔥|won.t last|act fast', low):
        fr.append('Hype wording: scam-check before anything else.')
    if c.get('near_twin'):
        fr.append(f"Same building, size and rent as {c['near_twin']}: may be the same unit. Check before contacting both.")
    if c['scam_flags']:
        fr.append(f"⚑ Wording: {c['scam_flags']}. Scam-check before anything else.")
    if end_s == 'sublet, end date not stated':
        fr.append('Sublet with no end date given: ask how long.')
    if src in ('Craigslist', 'Listings Project', 'Zillow') and start_s.endswith('(ask Jan)'):
        fr.append('Listed start is before January: ask whether they will start Jan 1 or Feb 1.')
    if src.startswith('LeaseBreak') and dt.date.fromisoformat(start) < W0:
        fr.append('Listed start is before January: ask whether they will start Jan 1 or Feb 1.')
    if pend:
        fr.append('Card says APPLICATION PENDING, so it may already be taken.')
    if term < 0:
        fr.append('Ends in summer (re-hunt at peak prices).')
    if broker:
        fr.append('Broker fee.')
    if src == 'StreetEasy' and 'base rent' in c['seraw']:
        fr.append('Base rent excludes fees; ask what they are.')
    if c['building'].startswith('AMBER'):
        fr.append(f"AMBER building: {c['building']}.")
    if rent < 2300 and one:
        fr.append('Very cheap for a 1BR: verify it is real before anything else.')
    g_, n_ = int(float(c['gross'] or 0)), int(float(c['net'] or 0))
    if g_ > n_ > 0 and src not in ('Airbnb', 'June Homes'):
        # 12/06: a months-free deal renews off the gross (the sweep ranks on this already; the lead never said it)
        fr.append(f"${n_:,} is net of free months: the lease renews at the ${g_:,} gross (year 2 +${g_ - n_:,}/mo).")
    if c.get('siblings'):
        fr.append(f"{len(c['siblings'])} more unit(s) in this building at the same rent and size: "
                  + ', '.join('#' + re.sub(r'^[^#]*#(\S+).*$', r'\1', x_['title']) for x_ in c['siblings'][:12]) + ' (links in the detail file).')
    if not fr:
        fr.append('Start date not stated.' if start_s == 'not stated' else 'Nothing major on paper; confirm details on a viewing.')
    name = re.sub(r'\s+—.*$', '', c['title']) if src in ('StreetEasy', 'Zillow') else (re.sub(r'^[\d.]+ ?(?:MONTHS?|MONTH MIN)[^$]*\$[\d,]+/mo\s*', '', c['title']) if src.startswith('LeaseBreak') else c['title'])
    name = re.sub(r'[_🔥✨=❤️*]+', ' ', name).replace('|', '/').strip()[:70]
    name = re.sub(r'\s+', ' ', name)
    sib = c.get('siblings') or []
    if sib:
        name += f' (+{len(sib)} identical unit{"s" * (len(sib) > 1)})'
    cc = commute.commute(NET, c['latlon'] or c.get('addr'))
    if 'error' in cc:
        continue
    try:                                                     # Openigloo: flag only, never part of the grade
        ig = igloo.lookup(c.get('bldg_q') or '', tuple(map(float, c['latlon'].split(','))) if c.get('latlon') else None)
    except Exception as e:
        ig = {'status': f'lookup failed ({type(e).__name__})'}
    cg, cev = commute_grade(cc)
    grades = ([(cg, cev), (q, qev_s), (pg_, pev), (nb, nbev), (am_g, ', '.join(am) or 'none stated'), (lease_g, lease_ev)] if track == 'Q' else
              [(cg, cev), (pg_, pev), (q, qev_s), ('A', 'entire unit, own bath'), (lease_g, lease_ev)])
    dims = Q if track == 'Q' else V
    rws = [(d, w, gr, w * PTS[gr] / 100, ev) for (d, w), (gr, ev) in zip(dims, grades)]
    total = sum(r[3] for r in rws)
    base = round(total / 25, 2)
    cfg = 0.30 if one else 0          # 12/08 (user: "make 1BR more of a boost"): was +0.20
    score = round(base + rec + cfg + term, 2)
    call = 'tour' if score >= 3.3 else 'look' if score >= 2.6 else 'pass'
    slug = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')[:40] + '-' + re.sub(r'[^a-z0-9]', '', c['link'].lower())[-6:]
    hood_s = (c['hood'] if c['hood'] and 'Why can' not in c['hood'] else nbev)
    x = dict(name=name, config=('1BR' if one else 'Studio') + (' (furnished)' if src in ('Airbnb', 'June Homes') else ''), track=track, rent=rent,
             rent_s=f'${rent:,}' + (f' net (${int(c["gross"]):,} gross)' if c['gross'] != c['net'] else ''), hood=hood_s, source=src.replace(' (Chrome)', ''),
             link=c['link'], fee='broker fee' if broker else ('no fee' if 'no fee' in low or 'no-fee' in low else 'not stated'), bldg=c['building'] or 'not checked (no exact address)',
             posted=c.get('posted') or c.get('first_seen') or '', found=c.get('first_seen') or TODAY, rec=rec, cfg=cfg, term=term, term_why=term_why, start_s=start_s, end_s=end_s, c=cc,
             score=score, base=base, total=total, call=call, status='scored' if call != 'pass' else 'passed', friction=fr,
             detail=f'listings/{TODAY}-{slug}.md', rows=rws)
    x['igloo_seg'] = igloo.note_segment(ig)
    L.append(x)
    tbl = '\n'.join(f'| {d} | {w} | {gr} | {p_:g} | {ev} |' for d, w, gr, p_, ev in rws)
    (ROOT / x['detail']).write_text(f"""# {x['name']} — {x['config']}

- **Source:** {x['source']}
- **Link:** {x['link']}
- **Scored:** {TODAY}, graded by rule from the listing text (rubric as of 2026-11-10)
- **Rent:** {x['rent_s']}
- **Broker fee:** {x['fee']}
- **Lease:** starts {start_s} → ends {end_s}
- **Neighborhood:** {x['hood']}

## Config
- {x['config']}, private bath, live alone
- Building check (`scripts/building_check.py`): {x['bldg']}
{igloo.detail_line(ig)}

## Commute to work (`scripts/commute.py`, MTA weekday timetable)
- Subway: **{cc['median_min']} min median** (worst {cc['worst_min']}) via {cc['route']}{' — one seat' if cc['one_seat'] else ''}; station {cc['station_walk_min']} min walk
- Walking the whole way: {cc['walk_min']} min · Bike: ~{cc['bike_min']} min

## Evaluation
- **Track:** {track}
- **Score:** **{score:.2f}** = base {base:.2f}, recency {rec:+.2f} ({x['posted']}), config {cfg:+.2f} ({'real 1BR' if cfg else 'studio'}), lease term {term:+.2f} ({term_why}) → **{call}**
- **Status:** {x['status']}

### Score breakdown (Track {track})

| Dim | Wt | Grade | Pts | Evidence |
|---|--:|:--:|--:|---|
{tbl}

**Total: {total:g} / 100 = {base:.2f}** (× 4 ÷ 100), then the modifiers above.

### Friction / red flags
""" + '\n'.join(f'- {f_}' for f_ in fr) + "\n\n### Notes\n- Rule-graded; confirm details on a viewing.\n"
        + ("- LeaseBreak/StreetEasy/Zillow pages block Claude's browser, so details beyond the search card are \"not stated\" until you open the listing.\n" if src.startswith(('LeaseBreak', 'StreetEasy', 'Zillow')) else ''), encoding='utf-8')
    if c.get('siblings'):
        with open(ROOT / x['detail'], 'a', encoding='utf-8') as fh:
            fh.write('\n## Same building, size and rent (grouped into this lead, not dropped)\n'
                     + ''.join(f"- {x_['title']}: {x_['link']}\n" for x_ in c['siblings']))

# ------------------------------------------------------------------ pipeline
def ccell(x):
    c = x['c']
    return f"**{c['median_min']} min**" + (' one-seat' if c['one_seat'] else '') + f", stn {c['station_walk_min']} min" + (f"; walk {c['walk_min']}" if c['walk_min'] < c['median_min'] else '') + ' ✅v MTA timetable'


igloo.save()
act = [x for x in L if x['status'] == 'scored']
pas = sorted((x for x in L if x['status'] == 'passed'), key=lambda x: -x['score'])
p = ROOT / 'pipeline.md'
lines = p.read_text(encoding='utf-8').splitlines()
a, c_ = lines.index('## Active'), lines.index('## Closed')
arows = [l for l in lines[a:c_] if l.startswith('|') and not l.startswith('| Address') and not l.startswith('|---')]
pick = [l for l in arows if 'MY PICK' in l]
rest = [l for l in arows if l not in pick] + [
    f"| {x['name']} | {x['config']} | {x['track']} | {x['score']:.2f} | {x['rent_s'].split(' (')[0]} | {x['start_s']} | {x['end_s']} | {x['hood']} | {ccell(x)} | {x['source']} | {x['posted']} | {x['found']} | scored | {TODAY} | [link]({x['link']}) | [detail]({x['detail']}) | {x['friction'][0]}{x['igloo_seg']} |"
    for x in act]
first = next(i for i in range(a, c_) if lines[i].startswith('|---')) + 1
last = max(i for i in range(a, c_) if lines[i].startswith('|'))
lines[first:last + 1] = pick + sorted(rest, key=lambda l: -float(l.split('|')[4]))
c_ = lines.index('## Closed')
sep = next(i for i in range(c_, len(lines)) if lines[i].startswith('|---'))
lines[sep + 1:sep + 1] = [
    f"| {x['name']} | {x['config']} | {x['track']} | {x['score']:.2f} | passed | {TODAY} | {x['posted']} | [link]({x['link']}) | [detail]({x['detail']}) | {x['rent_s'].split(' (')[0]}, {x['hood']}, {x['c']['median_min']} min, start {x['start_s']}, ends {x['end_s']} ({x['source']}). {x['friction'][0]} |"
    for x in pas]
p.write_text('\n'.join(lines) + '\n', encoding='utf-8')
with open(ROOT / 'pipeline.csv', encoding='utf-8', newline='') as f:
    rows_ = list(csv.reader(f))
hdr = rows_[0]; H = {h: i for i, h in enumerate(hdr)}


def crow(x, table):
    r = [''] * len(hdr); c = x['c']
    for k, v in {'Table': table, 'Address / Name': x['name'], 'Config': x['config'], 'Track': x['track'], 'Score': f"{x['score']:.2f}", 'Rent/mo': '$' + str(x['rent']),
                 'Start': x['start_s'], 'End': x['end_s'], 'Neighborhood': x['hood'],
                 'Commute': f"{c['median_min']} min{' one-seat' if c['one_seat'] else ''}, station {c['station_walk_min']} min, walk {c['walk_min']} (MTA timetable)",
                 'Source': x['source'], 'Posted': x['posted'], 'Found': x['found'], 'Status': x['status'], 'Last Update': TODAY, 'Link': x['link'], 'Detail': x['detail'],
                 # 12/06: the Openigloo segment has to be in the CSV too (rescore.py rebuilds pipeline.md rows from it)
                 'Notes': x['friction'][0] + (x['igloo_seg'] if x['status'] == 'scored' else '')}.items():
        r[H[k]] = v
    return r


actives = [r for r in rows_[1:] if r[0] == 'Active']; closeds = [r for r in rows_[1:] if r[0] != 'Active']
pk = [r for r in actives if 'My current place' in r[1]]
rs = sorted([r for r in actives if r not in pk] + [crow(x, 'Active') for x in act], key=lambda r: -float(r[H['Score']]))
with open(ROOT / 'pipeline.csv', 'w', encoding='utf-8', newline='') as f:
    csv.writer(f).writerows([hdr] + pk + rs + [crow(x, 'Closed') for x in pas] + closeds)
print(f'{len(L)} scored: {len(act)} active, {len(pas)} passed')
for x in sorted(L, key=lambda x: -x['score']):
    c = x['c']
    print(f"{x['score']:.2f} {x['call']:<5} {x['rows'][0][2]:<2} {c['median_min']:>2}m{'*' if c['one_seat'] else ' '} ${x['rent']:<5} {x['config'][:6]:<6} {x['source'][:10]:<10} {x['start_s'][:16]:<16} {x['name'][:44]:<44} {x['link']}")

run_log.record('score: grade + write pipeline', _t, units=f'{len(L)} graded')

# The grading above uses the 2026-11-10 weights and commute rule; rescore.py holds the current ones, so always finish with it.
import subprocess


def _step(name, *args, **kw):
    t = time.time()
    subprocess.run([sys.executable, '-X', 'utf8', str(S / args[0]), *args[1:]], check=False, **kw)
    run_log.record(f'score: {name}', t)


# 2026-11-23: StreetEasy start dates come from notebook cell 5, which can finish after the sweep. Pull them in first.
_step('StreetEasy start dates', 'sync_se_starts.py', '--no-rescore')
_step('rescore', 'rescore.py')
# the user: anything over MAX_AGE days old (10 since 2026-12-10; 8 from 2026-11-23) gets archived. `--no-archive` skips it for one run, e.g. when
# scoring a single new source would otherwise archive a big batch the user hasn't seen yet (12/06: 58 leads incl. the top 4).
if '--no-archive' not in sys.argv:
    _step('archive stale', 'archive_stale.py')
else:
    _step('archive stale (dry)', 'archive_stale.py', '--dry', stdout=subprocess.DEVNULL)
# 2026-11-23 (user): Neighborhood column as "<neighborhood>, <borough>"
_step('neighborhoods', 'hoods.py')
run_log.record('score', _T0, units=f'{len(L)} scored', detail=f'score_new.py {TAG}, incl. rescore / archive / neighborhoods')

# 12/19: the list printed above is from before rescore.py; this one has the scores the pipeline shows now
with open(ROOT / 'pipeline.csv', encoding='utf-8') as f:
    fin = [r for r in csv.DictReader(f) if r['Found'] == TODAY and r['Table'] == 'Active']
print(f'\nfinal scores (after rescore), new today: {len(fin)} active, {sum(float(r["Score"] or 0) >= 3.3 for r in fin)} at 3.3+')
for r in sorted(fin, key=lambda r: -float(r['Score'] or 0))[:30]:
    print(f"{r['Score']}  {r['Rent/mo']:<6} {r['Config'][:6]:<6} {r['Source'][:10]:<10} {r['Neighborhood'][:28]:<28} {r['Address / Name'][:44]:<44} {r['Link']}")
