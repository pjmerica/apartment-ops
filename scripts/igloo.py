"""Openigloo tenant ratings per building: a FLAG ONLY. the user (2026-12-06): "include openigloo ratings as a flag. Do not put it
into scoring yet." Nothing in score_new.py / rescore.py reads it for a grade.

    python scripts/igloo.py "570 Nostrand Ave, Brooklyn, NY"     # one-off lookups
    python scripts/igloo.py --pipeline [--dry]                    # add / refresh the Openigloo note on every Active lead

Openigloo keys buildings by NYC BIN + BBL, the same ids building_check.locate() gets from GeoSearch. Its site reads
https://data.openigloo.com/building_app/building/<BIN>-<BBL>/ for the average rating, review count, % who'd recommend,
% who approve of the landlord, good/bad tags and worst-landlord-list year. No bot check (probed 12/06).
Results are cached for a week in .gtfs/igloo_cache.json.

Where the flag shows up: the sweep CSV's `igloo` column and printout, each new lead's detail file, and a
"· [Openigloo](url) ..." segment at the end of the lead's pipeline Notes.
"""
import csv, datetime as dt, json, re, sys, time, urllib.error, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import building_check  # noqa: E402

API = 'https://data.openigloo.com/building_app/building/{}/'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
CACHE = HERE / '.gtfs' / 'igloo_cache.json'
KEEP_DAYS = 7
_cache = None


def _load():
    global _cache
    if _cache is None:
        try:
            _cache = {k: v for k, v in json.loads(CACHE.read_text(encoding='utf-8')).items()
                      if (dt.date.today() - dt.date.fromisoformat(v['day'])).days <= KEEP_DAYS}
        except (OSError, ValueError, KeyError):
            _cache = {}
    return _cache


def save():
    if _cache is not None:
        CACHE.parent.mkdir(exist_ok=True)
        CACHE.write_text(json.dumps(_cache), encoding='utf-8')


def by_ids(bin_, bbl):
    """Openigloo's record for one building, trimmed to what the flag needs."""
    slug = f'{bin_}-{bbl}'
    req = urllib.request.Request(API.format(slug), headers={'User-Agent': UA, 'Accept': 'application/json',
                                                             'Referer': 'https://www.openigloo.com/'})
    try:
        d = json.loads(urllib.request.urlopen(req, timeout=30).read())
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return {'status': 'not listed'}
        raise
    n = d.get('review_count') or 0
    pa = d.get('primary_address') or {}
    pct = d.get('response_percentages') or {}
    return {'status': 'rated' if n and d.get('average_rating') is not None else 'no reviews',
            'rating': d.get('average_rating'), 'reviews': n, 'recommend': pct.get('recommend_perc'), 'approve': pct.get('approve_perc'),
            'bad': (d.get('keywords') or {}).get('bad') or [], 'worst': d.get('latest_worst_landlords_year'),
            'url': f"https://www.openigloo.com/building/nyc/{slug}/{pa.get('slug', '')}".rstrip('/')}


def lookup(q, near=None):
    """Street address (+ optional (lat, lon) map pin) -> rating dict. Cached a week per address."""
    if not q or not re.match(r'\d', q.strip()):
        return {'status': 'no exact address'}
    c = _load()
    key = f"{q.lower()}|{'%.4f,%.4f' % near if near else ''}"
    if key in c:
        return c[key]['r']
    loc = building_check.locate(q, near)
    if loc and loc[1] in building_check.PLACEHOLDER_BIN:
        r = {'status': 'new building (no BIN yet), not on Openigloo'}
    else:
        r = by_ids(loc[1], loc[2]) if loc and loc[2] else {'status': 'no address match'}
    time.sleep(0.5)
    c[key] = {'day': dt.date.today().isoformat(), 'r': r}
    return r


def flag(r):
    """One short cell. No '|' or '·' (it sits inside a markdown table cell / the Notes segment)."""
    st = r.get('status')
    if st != 'rated':
        return {'not listed': 'building not on Openigloo', 'no reviews': 'no reviews yet'}.get(st, st or '')
    n, rating = r['reviews'], r['rating']
    s = f"{rating:.1f}★ ({n} review{'s' * (n != 1)}" + (f", {r['recommend']}% would recommend" if r.get('recommend') is not None else '') + ')'
    if n < 3:
        s += ', few reviews'
    if r['bad']:
        s += '; tenants flag ' + ', '.join(b.lower() for b in r['bad'][:3])
    if r.get('worst'):
        s = f"⚠ on Openigloo's worst-landlords list ({r['worst']}); " + s
    elif round(rating, 1) < 3 and n >= 3:            # on the shown value: a 2.96 shouldn't read "⚠ 3.0★"
        s = '⚠ ' + s
    return s


SEG = re.compile(r' ?· \[Openigloo\]\([^)]*\)[^·|]*')


def note_segment(r):
    """'· [Openigloo](url) 2.8★ (...)' for the pipeline Notes cell; '' when there is nothing to link."""
    return f" · [Openigloo]({r['url']}) {flag(r)}" if r.get('url') else (' · Openigloo: building not listed' if r.get('status') == 'not listed' else '')


def add_note(notes, extra):
    """Append a note to a Notes cell but keep the Openigloo segment last, so a refresh (SEG runs to the end of the cell)
    can't swallow it. sync_se_starts.py appends through this."""
    m = SEG.search(notes)
    if not m:
        return (notes + ' ' + extra).strip()
    return (notes[:m.start()].rstrip() + ' ' + extra).strip() + notes[m.start():]


def _pipeline(dry):
    """Add / refresh the Openigloo segment in Notes for every Active lead with a street address (pipeline.csv + .md + detail)."""
    import hoods
    ll = {}
    for f in sorted(HERE.glob('feb_sweep_*.csv'), key=lambda f: f.stat().st_mtime):
        for r in csv.DictReader(open(f, encoding='utf-8')):
            if r.get('latlon'):
                ll[r['link']] = tuple(map(float, r['latlon'].split(',')))
    rows = list(csv.reader(open(ROOT / 'pipeline.csv', encoding='utf-8', newline='')))
    H = {h: i for i, h in enumerate(rows[0])}
    new, counts = {}, {}
    for r in rows[1:]:
        if r[0] != 'Active' or 'My current place' in r[H['Address / Name']]:
            continue
        d = dict(zip(rows[0], r))
        q = hoods.street_address(d)
        if not q:
            counts['no street address'] = counts.get('no street address', 0) + 1
            continue
        try:
            res = lookup(q, ll.get(d['Link']))
        except Exception as e:
            print(f"  lookup failed ({type(e).__name__}) {q}")
            continue
        counts[res['status']] = counts.get(res['status'], 0) + 1
        seg = note_segment(res)
        notes = SEG.sub('', r[H['Notes']]).replace(' · Openigloo: building not listed', '').rstrip() + seg
        if notes != r[H['Notes']]:
            new[d['Link']] = (notes, res)
            r[H['Notes']] = notes
        print(f"  {flag(res)[:70]:<70} {d['Address / Name'][:50]}")
    save()
    print(f'{len(new)} Notes updated; lookups: {counts}')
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
            cells[-2] = f' {new[hit][0]} '                  # Notes is the Active table's last column
            lines[i] = '|'.join(cells)
    p.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    det = {r[H['Link']]: r[H['Detail']] for r in rows[1:]}
    for k, (_, res) in new.items():
        f = ROOT / det.get(k, '')
        if det.get(k) and f.is_file():
            write_detail(f, res)


def detail_line(r):
    return f"- Openigloo (tenant reviews, flag only, not scored): {flag(r)}" + (f" ({r['url']})" if r.get('url') else '')


def write_detail(f, r):
    """Put / replace the Openigloo line in a listing detail file, right under its building-check line."""
    t = f.read_text(encoding='utf-8')
    line = detail_line(r)
    if re.search(r'^- Openigloo .*$', t, re.M):
        t = re.sub(r'^- Openigloo .*$', lambda m: line, t, count=1, flags=re.M)
    elif re.search(r'^- Building check.*$', t, re.M):
        t = re.sub(r'^(- Building check.*)$', lambda m: m.group(1) + '\n' + line, t, count=1, flags=re.M)
    else:
        t = t.rstrip('\n') + '\n\n## Building reviews\n' + line + '\n'
    f.write_text(t, encoding='utf-8')


if __name__ == '__main__':
    if '--pipeline' in sys.argv:
        _pipeline('--dry' in sys.argv)
    else:
        for q in sys.argv[1:]:
            res = lookup(q)
            print(f"{q}: {flag(res)}" + (f"  {res['url']}" if res.get('url') else ''))
        save()
