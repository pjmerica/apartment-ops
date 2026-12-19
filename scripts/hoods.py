"""Fill the pipeline Neighborhood column as "<neighborhood>, <borough>" from each lead's location.

    python scripts/hoods.py          # Active rows: pipeline.csv, pipeline.md, and the detail file's Neighborhood line
    python scripts/hoods.py --dry    # print old -> new, change nothing

Then it closes Active leads in a neighborhood the user has ruled out (RULED_OUT below; feb_sweep.py drops new ones with the same test).

Location: the lead's lat/lon from any scripts/feb_sweep_*.csv (reverse geocode), else the street address in its name
(forward geocode). Both use NYC GeoSearch (geosearch.planninglabs.nyc, NYC Planning's public geocoder), cached in
scripts/.gtfs/hood_cache.json. Rows with neither keep their current text. Run by score_new.py at the end of a run.
the user 2026-11-23: "in the ranking too can you have a column that has the neighborhood it is in and the borough".
"""
import csv, json, re, sys, time, urllib.parse, urllib.request
from pathlib import Path

ROOT = Path(__file__).parent.parent
S = ROOT / 'scripts'
CACHE = S / '.gtfs' / 'hood_cache.json'
API = 'https://geosearch.planninglabs.nyc/v2/'
# already "Neighborhood, Borough" (no digits / unit junk) -> keep; vague ones ("Brooklyn", "LIC / Astoria / Sunnyside", "MN") get looked up
GOOD = re.compile(r"[A-Za-z][A-Za-z'./ -]+, (?:Manhattan|Brooklyn|Queens|Bronx|Staten Island)")


# GeoSearch's planning areas are coarse: it calls most of Astoria "Long Island City" (33rd St & Broadway 11/23, the Astoria
# rent-stabilized post 11/26). So when a Craigslist / Listings Project / Airbnb title names exactly one neighborhood in the
# looked-up borough, that name wins. Keyword-stuffed titles ("BUSHWICK Ridgewood Bed-Stuy") name several and are skipped.
TITLE_HOODS = {
    'Brooklyn': {'Brooklyn Heights': r'brooklyn heights', 'Cobble Hill': r'cobble hill', 'Carroll Gardens': r'carroll gardens',
                 'Boerum Hill': r'boerum hill', 'Park Slope': r'park slope', 'Prospect Heights': r'prospect heights',
                 'Prospect Lefferts Gardens': r'prospect lefferts|\bPLG\b', 'Crown Heights': r'crown heights',
                 'Fort Greene': r'fort greene', 'Clinton Hill': r'clinton hill', 'Williamsburg': r'williamsburg',
                 'Greenpoint': r'greenpoint', 'Bushwick': r'bushwick', 'Bedford-Stuyvesant': r'bed-?\s?stuy|bedford[- ]stuyvesant',
                 'Flatbush': r'(?<!east )flatbush', 'Sunset Park': r'sunset park', 'Gowanus': r'gowanus', 'Red Hook': r'red hook',
                 'Windsor Terrace': r'windsor terrace', 'Ditmas Park': r'ditmas'},
    'Queens': {'Astoria': r'astoria', 'Sunnyside': r'sunnyside', 'Long Island City': r'long island city|\bLIC\b',
               'Jackson Heights': r'jackson heights', 'Woodside': r'woodside', 'Ridgewood': r'ridgewood', 'Forest Hills': r'forest hills'},
    'Manhattan': {'Hamilton Heights': r'hamilton heights', 'Morningside Heights': r'morningside', 'Washington Heights': r'washington heights',
                  'East Village': r'east village', 'West Village': r'west village', 'Lower East Side': r'lower east side|\bLES\b',
                  'Upper West Side': r'upper west side|\bUWS\b', 'Upper East Side': r'upper east side|\bUES\b',
                  "Hell's Kitchen": r'hell.?s kitchen', 'Murray Hill': r'murray hill', 'Kips Bay': r'kips bay'},
}


# GeoSearch names that aren't what anyone calls the place (Sterling St & Empire Blvd came back "Prospect", 11/26)
ALIAS = {'Prospect, Brooklyn': 'Prospect Lefferts Gardens, Brooklyn',
         'Cypres Hills, Brooklyn': 'Cypress Hills, Brooklyn'}      # 12/19: NYC GeoSearch's own misspelling


STREET_AFTER = r'(?!\s+(?:ave|avenue|blvd|boulevard|st|street|pl|place|rd|road|pkwy|parkway|dr|drive|ter|terrace|expy)\b)'


def title_hood(title, borough):
    # "Flatbush Ave", "Astoria Blvd", "Bushwick Ave" are streets, not the neighborhood (11/27, before Zillow addresses arrive)
    hits = [h for h, pat in TITLE_HOODS.get(borough, {}).items() if re.search(f'(?:{pat}){STREET_AFTER}', title, re.I)]
    return f'{hits[0]}, {borough}' if len(hits) == 1 else None


# Neighborhoods you never want to see: a hard filter on every source. feb_sweep.py drops these listings, and score_new.py closes
# any that still get through. Each is a map polygon, corners as (lat, lon) at street centers, plus a name pattern for listings
# that only give a label. EMPTY by default. Two worked examples are below; copy them into RULED_OUT / RULED_OUT_NAMES to use them.
RULED_OUT = {}
RULED_OUT_NAMES = {}
EXAMPLE_RULED_OUT = {
    'East Village': [(40.7344, -73.9899), (40.7270, -73.9715), (40.7190, -73.9735),             # E 14th St from 4th Ave to the river
                     (40.7199, -73.9788), (40.7213, -73.9837), (40.7220, -73.9861), (40.7233, -73.9899), (40.7241, -73.9927),   # E Houston St
                     (40.7255, -73.9921), (40.7269, -73.9915), (40.7285, -73.9907), (40.7305, -73.9907)],                       # Bowery / 4th Ave
    'Kips Bay': [(40.7388, -73.9833), (40.7348, -73.9735), (40.7425, -73.9705), (40.7458, -73.9785)],    # E 23rd to E 34th, 3rd Ave to the river
}
EXAMPLE_RULED_OUT_NAMES = {'East Village': r'east village|alphabet city', 'Kips Bay': r'kips bay'}
# A Craigslist post with no address is pinned at its ZIP code's center. These two centers fall inside a ruled-out area, but the ZIPs also cover
# Union Square / Greenwich Village / Gramercy (10003) and Murray Hill (10016), so such a pin proves nothing: the text decides.
ZIP_CENTERS = {(40.7313, -73.9892): '10003 (East Village, Union Square, Gramercy)', (40.7443, -73.9781): '10016 (Murray Hill, Kips Bay)'}


def _inside(la, lo, poly):
    hit = False
    for (y1, x1), (y2, x2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > la) != (y2 > la) and lo < (x2 - x1) * (la - y1) / (y2 - y1) + x1:
            hit = not hit
    return hit


def zip_center(latlon):
    if not latlon:
        return None
    la, lo = (float(v) for v in (latlon.split(',') if isinstance(latlon, str) else latlon))
    return ZIP_CENTERS.get((round(la, 4), round(lo, 4)))


def ruled_out(latlon, hood='', title=''):
    """The ruled-out neighborhood the place is in (e.g. 'East Village'), else None. latlon = the listing's own location, never a neighborhood's center.

    The map point decides first, then the source's own label. A two-area label (LeaseBreak's "Murray Hill / Kips Bay") only counts with
    a point inside. A title counts when the source gives no label and the title names just that one area (an East 9th St listing was pinned in Midtown)."""
    if zip_center(latlon):
        if 'East Village' in RULED_OUT and re.search(r'east village|(?:saint|st\.?) marks|\bEV\b', title, re.I) \
                and zip_center(latlon).startswith('10003'):
            return 'East Village'
    elif latlon:
        la, lo = (float(v) for v in (latlon.split(',') if isinstance(latlon, str) else latlon))
        for name, poly in RULED_OUT.items():
            if _inside(la, lo, poly):
                return name
    label = (hood or '')[:60]
    for name, pat in RULED_OUT_NAMES.items():
        if '/' not in label and re.search(pat, label, re.I):
            return name
        if label in ('', 'Manhattan', 'Manhattan, Manhattan') and (title_hood(title, 'Manhattan') or '').startswith(name) \
                and not re.search(r'(?:near|by|to|from|of|off)(?: the)? (?:' + pat + ')', title, re.I):
            return name
    return None


def _get(url):
    try:
        f = json.load(urllib.request.urlopen(url, timeout=20)).get('features') or []
    except Exception:
        return None
    p = f[0]['properties'] if f else {}
    if p.get('neighbourhood') and p.get('borough'):
        return f"{p['neighbourhood']}, {p['borough']}"
    return None


def lookup(latlon, addr, cache):
    if latlon:
        lat, lon = (round(float(v), 4) for v in latlon.split(','))
        key = f'{lat},{lon}'
        if key not in cache:
            cache[key] = _get(f'{API}reverse?point.lat={lat}&point.lon={lon}&size=1'); time.sleep(0.1)
        if cache[key]:
            return cache[key]
    if addr:
        key = 'q:' + addr.lower()
        if key not in cache:
            cache[key] = _get(f'{API}search?size=1&text=' + urllib.parse.quote(addr)); time.sleep(0.1)
        return cache[key]
    return None


def street_address(r):
    """'21 Essex Street #5' / '160 East Broadway Lower East Side, Manhattan ...' -> a geocodable address, else ''."""
    name = re.sub(r'^\d+(?:\.\d+)? (?:MONTHS?|MONTH MIN)[^$]*\$[\d,]+/mo\s*', '', r['Address / Name'])
    m = re.match(r'(\d+[\w-]*\s+(?:[NSEW]\.?\s|North |South |East |West )?[\w\' .-]{2,40}?'
                 r'(?:Street|St|Avenue|Ave|Boulevard|Blvd|Place|Pl|Road|Rd|Broadway|Bowery|Drive|Dr|Lane|Terrace|Parkway|Pkwy|Court|Ct|Way)\b)',
                 name)
    if not m or r['Source'] == 'Airbnb':
        return ''
    boro = next((b for b in ('Brooklyn', 'Queens', 'Bronx') if b in r['Neighborhood'] + r['Address / Name']), 'Manhattan')
    return f"{m.group(1)}, {'New York' if boro == 'Manhattan' else boro}, NY"


def points():
    """Each link's own location, newest sweep last."""
    ll = {}
    for f in sorted(S.glob('feb_sweep_*.csv'), key=lambda f: f.stat().st_mtime):
        for r in csv.DictReader(open(f, encoding='utf-8')):
            if r.get('latlon'):
                ll[r['link']] = r['latlon']
    return ll


def close_ruled_out(dry=False):
    """Close Active leads in a neighborhood the user ruled out. One the user has already contacted or toured is only reported."""
    import close_lead
    ll, out = points(), {}
    for r in csv.DictReader(open(ROOT / 'pipeline.csv', encoding='utf-8')):
        if r['Table'] != 'Active' or 'My current place' in r['Address / Name']:
            continue
        pt = ll.get(r['Link'])
        # the Neighborhood column of a ZIP-center pin was looked up from that same pin, so it says nothing either
        area = ruled_out(pt, '' if zip_center(pt) else r['Neighborhood'], r['Address / Name'])
        if area and r['Status'] != 'scored':
            print(f"in {area}, left alone because it is '{r['Status']}': {r['Address / Name'][:60]}")
        elif area:
            out.setdefault(area, {})[r['Link']] = f"{r['Score']}  {r['Neighborhood']:<26} {r['Source']:<11} {r['Address / Name'][:50]}"
    for area, links in out.items():
        if dry:
            print(*(f'would close ({area})  {v}' for v in links.values()), sep='\n')
        else:
            close_lead.main(f'passed ({area}: area ruled out)', set(links))
    print(f"{sum(map(len, out.values()))} leads in ruled-out neighborhoods")


def main():
    dry = '--dry' in sys.argv
    label(dry)
    close_ruled_out(dry)


def label(dry):
    cache = json.loads(CACHE.read_text(encoding='utf-8')) if CACHE.exists() else {}
    ll = points()
    rows = list(csv.reader(open(ROOT / 'pipeline.csv', encoding='utf-8', newline='')))
    H = {h: i for i, h in enumerate(rows[0])}
    new = {}
    for r in rows[1:]:
        if r[0] != 'Active' or 'My current place' in r[H['Address / Name']]:
            continue
        d = dict(zip(rows[0], r))
        own_label = d['Source'].startswith(('StreetEasy', 'LeaseBreak'))
        if GOOD.fullmatch(d['Neighborhood']) and own_label:
            continue            # the listing's own "Neighborhood, Borough" label (StreetEasy / LeaseBreak) beats GeoSearch's coarse planning areas
        cur_boro = d['Neighborhood'].rsplit(', ', 1)[-1] if GOOD.fullmatch(d['Neighborhood']) else None
        titled = d['Source'] in ('Craigslist', 'Listings Project', 'Airbnb')    # free-text titles; Zillow's are street addresses
        hood = (cur_boro and titled and title_hood(d['Address / Name'], cur_boro)) or (
            None if GOOD.fullmatch(d['Neighborhood']) else lookup(ll.get(d['Link']), street_address(d), cache))
        if hood and titled and not cur_boro:
            hood = title_hood(d['Address / Name'], hood.rsplit(', ', 1)[-1]) or hood
        hood = ALIAS.get(hood or d['Neighborhood'], hood)
        if hood and hood != d['Neighborhood']:
            new[d['Link']] = hood
            print(f"{d['Neighborhood'][:34]:<34} -> {hood:<34} {d['Address / Name'][:44]}")
            r[H['Neighborhood']] = hood
    CACHE.parent.mkdir(exist_ok=True)
    CACHE.write_text(json.dumps(cache, indent=0), encoding='utf-8')
    print(f'{len(new)} neighborhoods updated')
    if dry or not new:
        return
    csv.writer(open(ROOT / 'pipeline.csv', 'w', encoding='utf-8', newline='')).writerows(rows)
    p = ROOT / 'pipeline.md'
    lines = p.read_text(encoding='utf-8').splitlines()
    a, c = lines.index('## Active'), lines.index('## Closed')
    for i in range(a, c):
        hit = next((k for k in new if f']({k})' in lines[i]), None)
        if hit and lines[i].startswith('|'):
            cells = lines[i].split('|')
            cells[8] = f' {new[hit]} '                      # Active table: | name | config | track | score | rent | start | end | NEIGHBORHOOD |
            lines[i] = '|'.join(cells)
    p.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    det = {r[H['Link']]: r[H['Detail']] for r in rows[1:]}
    for k, hood in new.items():
        f = ROOT / det.get(k, '')
        if det.get(k) and f.exists():
            f.write_text(re.sub(r'^- \*\*Neighborhood:\*\* .*$', f'- **Neighborhood:** {hood}', f.read_text(encoding='utf-8'), count=1,
                                flags=re.M), encoding='utf-8')


if __name__ == '__main__':
    main()
