"""Compare every scraped Zillow listing with every StreetEasy listing, and set aside ONLY certain duplicates.

    python scripts/match_zillow.py          # writes scripts/zillow_matches_<mmdd>.csv and prints a summary
    python scripts/match_zillow.py --dry    # summary only

the user 2026-11-27: "scrape both first. Then keep the listings and check. Don't be hasty to eliminate any listing, and make
100% sure they are the same listing before filtering out."

So nothing is deleted here. Every Zillow listing gets one status:
  EXACT        same borough + house number + street + unit + beds, and Zillow's price equals StreetEasy's (gross or net).
               The only status score_new.py sets aside; the StreetEasy lead's detail file gets an "Also on Zillow" line.
  SAME UNIT    address and unit match but beds or price differ (or one side doesn't state beds). Kept, flagged to check.
  SAME BUILDING  same address, different or missing unit (building cards never have one). Kept, flagged as information.
  NONE         nothing on StreetEasy at that address. Kept.
Address spellings that differ ("Adam Clayton Powell Jr Blvd" / "Adam C Powell Blvd") end up NONE: a missed match keeps a
listing, it never drops one.

StreetEasy side: every listings_streeteasy_*.csv from the last 10 days, the notebook's detail files (net prices), and every
StreetEasy row in pipeline.csv.
"""
import csv, datetime as dt, re, sys, time
from pathlib import Path

ROOT = Path(__file__).parent.parent
S = ROOT / 'scripts'
sys.path.insert(0, str(S))
from feb_sweep import se_borough, zip_borough  # noqa: E402

SUFFIX = {'street': 'st', 'st': 'st', 'avenue': 'ave', 'ave': 'ave', 'av': 'ave', 'place': 'pl', 'pl': 'pl', 'boulevard': 'blvd',
          'blvd': 'blvd', 'road': 'rd', 'rd': 'rd', 'drive': 'dr', 'dr': 'dr', 'lane': 'ln', 'ln': 'ln', 'terrace': 'ter',
          'ter': 'ter', 'parkway': 'pkwy', 'pkwy': 'pkwy', 'court': 'ct', 'ct': 'ct', 'square': 'sq', 'sq': 'sq', 'plaza': 'plz',
          'plz': 'plz', 'way': 'way', 'loop': 'loop', 'row': 'row'}
DIRECTION = {'east': 'e', 'west': 'w', 'north': 'n', 'south': 's', 'e': 'e', 'w': 'w', 'n': 'n', 's': 's'}
# 11/30: StreetEasy writes some units as 'FLAT-506' (a StreetEasy 'FLAT-506' = Zillow's 'APT 506' was missed)
UNIT = re.compile(r'\s+(?:#\s*|(?:apt|apartment|unit|ste|suite|rm|room|flat)\.?[\s-]+#?\s*)([\w/-]+)\s*$', re.I)
UNIT_WORD = re.compile(r'^(?:flat|apt|apartment|unit)(?=\d)')    # '#FLAT-506' -> 'flat506' -> '506'


def norm_addr(s):
    """'123 Example Street #5' / '123 Example St APT 5, New York, NY 10002' -> ('123', 'example st', '5'); None if no house number."""
    s = (s or '').split(',')[0].strip().lower()
    m = re.match(r'(\d+(?:-\d+)?[a-z]?)\s+(.+)', s)
    if not m:
        return None
    num, rest = m.group(1).replace('-', ''), m.group(2)
    unit = ''
    u = UNIT.search(' ' + rest)
    if u:
        unit, rest = u.group(1), (' ' + rest)[:u.start()].strip()
    words = [w.strip('.') for w in rest.split()]
    if not words:
        return None
    if words[0] in DIRECTION and len(words) > 1:
        words[0] = DIRECTION[words[0]]
    words = ['st' if w == 'saint' else re.sub(r'^(\d+)(?:st|nd|rd|th)$', r'\1', w) for w in words]
    if words[-1] in SUFFIX:
        words[-1] = SUFFIX[words[-1]]
    return num, ' '.join(words), UNIT_WORD.sub('', re.sub(r'[^a-z0-9]', '', unit))


def beds_of(v):
    v = str(v or '').strip().lower()
    if v.startswith('studio') or v in ('0', '0br', '0.0'):
        return '0'
    m = re.match(r'(\d)', v)
    return m.group(1) if m else ''


def num(v):
    try:
        return int(float(re.sub(r'[^\d.]', '', str(v)) or 'x'))
    except ValueError:
        return None


def load_streeteasy():
    cutoff = time.time() - 10 * 86400
    net = {}
    for f in sorted(S.glob('listings_streeteasy_detail_*.csv'), key=lambda f: f.stat().st_mtime):
        for d in csv.DictReader(open(f, encoding='utf-8')):
            if d.get('net_effective'):
                net[d['link']] = num(d['net_effective'])
    se = {}
    for f in sorted(S.glob('listings_streeteasy_*.csv'), key=lambda f: f.stat().st_mtime):
        if '_detail_' in f.name or f.stat().st_mtime < cutoff:
            continue
        for r in csv.DictReader(open(f, encoding='utf-8')):
            a = norm_addr(r['address'])
            if a:
                prices = {p for p in (num(r['price']), num(r['net_price']), net.get(r['link'])) if p}
                se[r['link']] = dict(link=r['link'], addr=r['address'], key=a, boro=se_borough(r['hood']), beds=beds_of(r['beds']), prices=prices)
    for r in csv.DictReader(open(ROOT / 'pipeline.csv', encoding='utf-8')):
        if r['Source'] == 'StreetEasy' and r['Link'] not in se:
            a = norm_addr(r['Address / Name'])
            if a:
                boro = r['Neighborhood'].rsplit(', ', 1)[-1] if ', ' in r['Neighborhood'] else ''
                se[r['Link']] = dict(link=r['Link'], addr=r['Address / Name'], key=a, boro=boro if boro in ('Manhattan', 'Brooklyn', 'Queens', 'Bronx') else '',
                                     beds=beds_of('0' if r['Config'].lower().startswith('studio') else r['Config']), prices={num(r['Rent/mo'])} - {None})
    return se


def match(z, se_by_addr):
    """-> (status, StreetEasy row or None, why)"""
    a = norm_addr(z['street'] or z['address'])
    if not a:
        return 'NONE', None, 'no house number on the Zillow listing, so no address to compare'
    zb, zbeds, zp = zip_borough(z['zip']), beds_of(z['beds']), num(z['price'])
    cands = [s for s in se_by_addr.get(a[:2], []) if not (zb and s['boro'] and s['boro'] != zb)]
    if not cands:
        return 'NONE', None, ''
    same_unit = [s for s in cands if a[2] and s['key'][2] == a[2]]
    for s in same_unit:
        if zbeds and s['beds'] == zbeds and zp in s['prices']:
            return 'EXACT', s, f"same address, unit {a[2].upper()}, {'studio' if zbeds == '0' else zbeds + 'BR'}, ${zp}"
    if same_unit:
        s = same_unit[0]
        diff = []
        if not (zbeds and s['beds'] == zbeds):
            diff.append(f"beds Zillow {zbeds or '?'} vs StreetEasy {s['beds'] or '?'}")
        if zp not in s['prices']:
            diff.append(f"price Zillow ${zp} vs StreetEasy {'/'.join('$' + str(p) for p in sorted(s['prices'])) or '?'}")
        return 'SAME UNIT', s, 'same address and unit, but ' + '; '.join(diff)
    s = cands[0]
    return 'SAME BUILDING', s, (f"same building; Zillow unit {a[2].upper() or 'not stated'}, StreetEasy has "
                                + ', '.join(sorted({c['key'][2].upper() or '?' for c in cands})))


def main():
    files = sorted(S.glob('listings_zillow_*.csv'), key=lambda f: f.stat().st_mtime)
    if not files:
        sys.exit('no listings_zillow_*.csv yet: run zillow_via_my_chrome.ipynb first')
    zrows = list(csv.DictReader(open(files[-1], encoding='utf-8')))
    se = load_streeteasy()
    by_addr = {}
    for s in se.values():
        by_addr.setdefault(s['key'][:2], []).append(s)
    out, counts = [], {}
    for z in zrows:
        status, s, why = match(z, by_addr)
        counts[status] = counts.get(status, 0) + 1
        out.append({'status': status, 'zillow_link': z['link'], 'zillow_address': z['street'] or z['address'], 'zillow_beds': z['beds'],
                    'zillow_price': z['price'], 'streeteasy_link': s['link'] if s else '', 'streeteasy_address': s['addr'] if s else '',
                    'streeteasy_beds': s['beds'] if s else '', 'streeteasy_price': '/'.join(str(p) for p in sorted(s['prices'])) if s else '',
                    'why': why})
    print(f"{len(zrows)} Zillow listings from {files[-1].name} vs {len(se)} StreetEasy listings: "
          + ', '.join(f'{k} {v}' for k, v in sorted(counts.items())))
    for o in out:
        if o['status'] in ('EXACT', 'SAME UNIT'):
            print(f"  {o['status']:<10} {o['zillow_address'][:40]:<40} {o['why']}\n             Zillow {o['zillow_link']}\n             StreetEasy {o['streeteasy_link']}")
    if '--dry' in sys.argv:
        return
    tag = re.search(r'_(\d{4})', files[-1].name).group(1)
    path = S / f'zillow_matches_{tag}.csv'
    with open(path, 'w', newline='', encoding='utf-8') as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0]) if out else ['status']); w.writeheader(); w.writerows(out)
    print(f'-> {path.name}')
    # an EXACT twin that is already a pipeline lead: note the Zillow link on its detail file (a second way to reach the lister)
    det = {r['Link']: r['Detail'] for r in csv.DictReader(open(ROOT / 'pipeline.csv', encoding='utf-8'))}
    today = dt.date.today().isoformat()
    for o in out:
        f = ROOT / det.get(o['streeteasy_link'], '') if o['status'] == 'EXACT' and det.get(o['streeteasy_link']) else None
        if f and f.is_file() and o['zillow_link'] not in f.read_text(encoding='utf-8'):
            f.write_text(f.read_text(encoding='utf-8').rstrip('\n') + f"\n- Also on Zillow: {o['zillow_link']} ({o['why']}; matched {today})\n", encoding='utf-8')


if __name__ == '__main__':
    import run_log
    with run_log.timed('zillow match', detail='match_zillow.py'):
        main()
