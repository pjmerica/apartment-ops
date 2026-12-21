"""Building background check from NYC Open Data — free, no key, no bot walls.

    python scripts/building_check.py "<street address>, Brooklyn" "<street address>, Manhattan"

Per address (GeoSearch -> BIN/BBL), it pulls:
  - HPD housing-code violations: OPEN by class (C = immediately hazardous, B = hazardous, A = non-hazardous),
    plus what the last 2 years were about (heat/hot water, pests, mold/leaks, lead),
  - HPD complaints filed in the last 12 months (tenants calling 311), top categories,
  - the latest annual bedbug filing (infested units / building units).
Rent stabilization isn't in Open Data — ask the landlord, or request the unit's rent history from DHCR.

Grades (per-unit rates, so big buildings aren't penalized for size): RED = open class C >= 2 per 10 units, or
bedbug-infested units >= 2% of the building (any, under 20 units), or heat complaints >= 1 per 4 units last 12 mo;
AMBER = open class C >= 0.5 per 10 units, or complaints >= 0.5 per unit last 12 mo; else OK. Rough screen, not a verdict —
a 300-unit building will always have *something*; per-unit rates are what to compare.
"""
import datetime as dt, functools, json, math, re, sys, time, urllib.error, urllib.parse, urllib.request
from collections import Counter

OD = 'https://data.cityofnewyork.us/resource/'
VIOL, COMPL, BEDBUG = 'wvxf-dwi5', 'ygpa-z7cr', 'wz6d-d3jb'
TOPICS = [(r'heat|hot water', 'heat/hot water'), (r'roach|mice|rodent|rat\b|vermin|bedbug|bed bug|infestation', 'pests'),
          (r'mold|leak|water damage|plaster', 'mold/leaks'), (r'lead', 'lead paint')]


def _get(dataset, **params):
    url = OD + dataset + '.json?' + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={'User-Agent': 'apartment-ops-building-check/1.0'})
    # 12/06: Open Data threw intermittent 500/503s mid-sweep ("bldg check failed (HTTPError)" on ~1 row in 3), so retry
    for wait in (3, 8, 20, None):
        try:
            return json.load(urllib.request.urlopen(req, timeout=30))
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or wait is None:
                raise
        time.sleep(wait)


# NYC gives a new building with no BIN yet a borough placeholder BIN (1000000 .. 5000000). Querying by it pools every such
# building in the borough: on 12/06 two new Brooklyn buildings both came back "RED, 684 open class C, 13 units",
# and a new Bronx one "RED, 348 open C". For those, look the lot up by BBL instead.
PLACEHOLDER_BIN = {'1000000', '2000000', '3000000', '4000000', '5000000'}


@functools.lru_cache(maxsize=None)          # the building check and the Openigloo lookup ask for the same address
def locate(q, near=None):
    """address -> (label, bin, bbl) via NYC GeoSearch; None if it isn't a confident street-address match.
    near=(lat, lon): a listing's map pin — take the closest candidate within 400 m, so a Craigslist address with no borough
    (Washington St, say, is in both Manhattan and Brooklyn) can't land on the wrong borough's building."""
    url = f"https://geosearch.planninglabs.nyc/v2/search?size={5 if near else 1}&text=" + urllib.parse.quote(q)
    cands = []
    for f in json.load(urllib.request.urlopen(url, timeout=20))['features']:
        p = f['properties']
        pad = (p.get('addendum') or {}).get('pad') or {}
        if p.get('confidence', 0) < 0.8 or not pad.get('bin'):
            continue
        lo, la = f['geometry']['coordinates']
        d = _dist_m((la, lo), near) if near else 0
        if d <= 400:
            cands.append((d, p.get('label', q), pad['bin'], pad.get('bbl', '')))
    return min(cands)[1:] if cands else None


def _dist_m(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))


def check(q, near=None):
    loc = locate(q, near)
    if not loc:
        return {'query': q, 'error': 'no confident address match'}
    label, bin_, bbl = loc
    by_lot = bin_ in PLACEHOLDER_BIN
    if by_lot and not bbl:
        return {'query': q, 'error': 'new building with no BIN or BBL'}
    key = f"bbl = '{bbl}'" if by_lot else f"bin = '{bin_}'"
    two_yrs = (dt.date.today() - dt.timedelta(days=730)).isoformat()
    one_yr = (dt.date.today() - dt.timedelta(days=365)).isoformat()
    # bin goes inside $where: a bin= param is ANDed onto the whole clause, and the OR would escape it
    viol = _get(VIOL, **{'$limit': 5000, '$where': f"{key} AND (inspectiondate >= '{two_yrs}' OR violationstatus = 'Open')",
                                   '$select': 'class,violationstatus,novdescription,inspectiondate,buildingid'})
    open_c = Counter(v.get('class') for v in viol if v.get('violationstatus') == 'Open')
    topics = Counter(label_ for v in viol if v.get('inspectiondate', '') >= two_yrs
                     for pat, label_ in TOPICS if re.search(pat, v.get('novdescription', ''), re.I))
    try:
        bbugs = _get(BEDBUG, **{'$where': key, '$order': 'filing_date DESC', '$limit': 1})
    except urllib.error.HTTPError:
        bbugs = []                      # (by lot) the bedbug filings may not carry a BBL column: treat as no filing
    units = int(bbugs[0]['of_dwelling_units']) if bbugs and bbugs[0].get('of_dwelling_units', '').isdigit() else None
    infested = int(bbugs[0].get('infested_dwelling_unit_count') or 0) if bbugs else None
    bid = viol[0].get('buildingid') if viol else (bbugs[0].get('building_id') if bbugs else None)
    compl = _get(COMPL, **{'$limit': 5000, '$where': f"building_id = '{bid}' AND received_date >= '{one_yr}'",
                                            '$select': 'complaint_id,major_category'}) if bid else []
    n_compl = len({c['complaint_id'] for c in compl})
    cats = Counter(c.get('major_category', '').title() for c in compl)
    heat = sum(n for k, n in cats.items() if 'heat' in k.lower())

    u = units or 10                     # unknown size -> grade as if 10 units (conservative for small buildings)
    bb_bad = (infested or 0) >= (1 if u < 20 else 0.02 * u)
    if open_c['C'] / u * 10 >= 2 or bb_bad or heat / u >= 0.25:
        grade = 'RED'
    elif open_c['C'] / u * 10 >= 0.5 or n_compl / u >= 0.5:
        grade = 'AMBER'
    else:
        grade = 'OK'
    return {'query': q, 'label': label, 'bin': bin_, 'bbl': bbl, 'units': units, 'grade': grade, 'by_lot': by_lot,
            'open_A': open_c['A'], 'open_B': open_c['B'], 'open_C': open_c['C'],
            'topics_2yr': dict(topics), 'complaints_12mo': n_compl, 'top_complaints': cats.most_common(3),
            'bedbug_infested': infested, 'bedbug_filed': bbugs[0]['filing_date'][:10] if bbugs else None}


def summary(r):
    if 'error' in r:
        return f"{r['query']}: {r['error']}"
    t = ', '.join(f'{k} {v}' for k, v in r['topics_2yr'].items()) or 'none'
    tc = ', '.join(f'{k} {v}' for k, v in r['top_complaints']) or 'none'
    bb = 'no filing' if r['bedbug_infested'] is None else f"{r['bedbug_infested']} infested ({r['bedbug_filed']})"
    return (f"{r['grade']:<5} {r['label']} — {r['units'] or '?'} units | open viol C/B/A {r['open_C']}/{r['open_B']}/{r['open_A']} | "
            f"2-yr topics: {t} | 311 last 12 mo: {r['complaints_12mo']} ({tc}) | bedbugs: {bb}")


def short(r):
    """One-cell version for the sweep CSV / printout."""
    if 'error' in r:
        return 'no address match'
    return (f"{r['grade']} (open C {r['open_C']}, 311/12mo {r['complaints_12mo']}, {r['units'] or '?'} units"
            + (f", bedbugs {r['bedbug_infested']}" if r['bedbug_infested'] else '') + (', new building: checked by lot' if r.get('by_lot') else '') + ')')


def warm(cache, wanted, workers=4):
    """Grade every (address, 'lat,lon' or '') not in the cache yet, 4 at a time (12/16: one at a time took 2 s each). The cache is the
    week-long one feb_sweep.py and score_new.py share: 'address|lat,lon' -> [day, short grade]. A check that fails isn't cached."""
    from concurrent.futures import ThreadPoolExecutor
    todo = [w for w in dict.fromkeys(wanted) if w[0] and '|'.join(w) not in cache]

    def one(w):
        try:
            return w, short(check(w[0], near=tuple(map(float, w[1].split(','))) if w[1] else None))
        except Exception:
            return w, None                      # the caller's own check tries it again and reports the error
    with ThreadPoolExecutor(workers) as pool:
        for w, g in pool.map(one, todo):
            if g:
                cache['|'.join(w)] = [dt.date.today().isoformat(), g]


if __name__ == '__main__':
    for q in sys.argv[1:]:
        try:
            print(summary(check(q)))
        except Exception as e:
            print(f'{q}: FAILED ({type(e).__name__}: {e})')
