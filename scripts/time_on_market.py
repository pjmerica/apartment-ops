"""How long do apartments stay on the market? Builds scripts/time_on_market.csv from StreetEasy pages we already saved.

    python scripts/time_on_market.py          # rebuild the CSV and print the summary (no browsing, a few seconds)

Why (the user, 2026-12-16): "lets start collecting data for how long these are on the market".

Where the dates come from:
- streeteasy_pages/*.txt (cell 5 saves each listing page it opens): the "Price history" table, e.g.
  "10/20/2026 $2,650 Listed by X / 10/21/2026 $2,595 Price decreased by 2% / 10/26/2026 $2,595 Rented by X".
  It often goes back years, so one page can give several past rentals of the same apartment.
- streeteasy_pages/checked/*.txt: the same table from every page the rented check opens (since 2026-12-16). A page shows only its newest few
  events, so all saved copies of a page are combined.
- se_status_*.csv (the rented check, cell 6) and cell 5's detail files: "Rented 12/14/2026" for a listing whose page was saved earlier.

One row per stretch on the market ("spell"): it starts at "Listed" and ends at Rented, or at Delisted / No longer available.
A price change, In contract or Temporarily off market in between doesn't end it. The page shows only the newest few events, so a
spell whose "Listed" line is cut off is skipped.

Read the numbers with care:
- "Taken" = in contract or rented, whichever came first (days_to_taken). That is how long you would have had.
- outcome "still up" means it was on the market the last time we looked (last_checked): the real time is AT LEAST that many days. The
  summary's medians count those properly (Kaplan-Meier) and do not treat them as finished.
- A listing that shows up in a later search was still up that day. Missing from one proves nothing.
- "removed" is a listing taken down for any reason, and "paused" is temporarily off the market. Neither proves it rented.
- These are the apartments cell 5 opened: the best deals of each search, not a random sample of the market.
"""
import csv, datetime as dt, re, statistics
from pathlib import Path

S = Path(__file__).resolve().parent
OUT = S / 'time_on_market.csv'
FIELDS = ['link', 'address', 'hood', 'beds', 'listed', 'list_price', 'in_contract', 'ended', 'outcome', 'days', 'days_to_taken',
          'last_price', 'price_cuts', 'last_checked']
EVENT = re.compile(r'(\d{1,2}/\d{1,2}/\d{4})\s+\$([\d,]+)\s+(?:[↓↑]\s*)?'
                   r'(Listed|Rented|Delisted|No longer available|In contract|Temporarily off market|Price decreased|Price increased)')
STATUS = re.compile(r'(Rented|Delisted|In contract|Temporarily off market|No longer available)(?: on)? (\d{1,2}/\d{1,2}/\d{4})')
ENDS = {'Rented': 'rented', 'Delisted': 'removed', 'No longer available': 'removed'}
PAUSES = {'In contract': 'in contract', 'Temporarily off market': 'paused'}      # where it stood last; a later "Listed" reopens it


def day(s):
    m, d, y = map(int, s.split('/'))
    return dt.date(y, m, d)


def slug(link):
    """The file name cell 5 gives a saved page."""
    return re.sub(r'\W+', '_', link.split('?')[0].split('/building/')[-1])


def file_day(f):
    """The day a dated CSV (..._1216.csv) was made, from its name: copying or restoring the files changes their timestamps."""
    made, m = dt.date.fromtimestamp(f.stat().st_mtime), re.search(r'_(\d\d)(\d\d)$', f.stem)
    if not m:
        return made
    d = dt.date(made.year, int(m.group(1)), int(m.group(2)))
    return d if d <= made else d.replace(year=made.year - 1)


def events(text):
    """[(date, price, what)] oldest first, from the Price history table only (the photo captions below it repeat old dates)."""
    t = ' '.join(text.split())
    i = t.find('Price history')
    if i < 0:
        return []
    seg = re.split(r'Show more|Past listing photos|Sign in to take', t[i:], maxsplit=1)[0]
    found = [(day(d), int(p.replace(',', '')), what) for d, p, what in EVENT.findall(seg)]
    return list(reversed(found))                                # the page is newest first


def combined(copies):
    """Events from every saved copy of one page (oldest copy first), each once, in date order."""
    out = []
    for text in copies:
        out += [e for e in events(text) if e not in out]
    return sorted(out, key=lambda e: e[0])                      # stable: same-day events keep the page's order


def spells(evs):
    out, cur = [], None
    for d, price, what in evs:
        if what == 'Listed' and cur is None:
            cur = {'listed': d, 'list_price': price, 'in_contract': None, 'ended': None, 'outcome': 'still up', 'cuts': 0, 'last_price': price}
        if cur is None:
            continue                                            # its "Listed" line is cut off
        cur['last_price'] = price
        cur['cuts'] += what == 'Price decreased'
        if what in PAUSES:
            cur['outcome'] = PAUSES[what]
            cur['in_contract'] = d if what == 'In contract' else cur['in_contract']
        elif what == 'Listed':
            cur['in_contract'], cur['outcome'] = None, 'still up'          # back on the market: the contract fell through
        elif what in ENDS:
            cur['ended'], cur['outcome'] = d, ENDS[what]
            out.append(cur)
            cur = None
    return out + ([cur] if cur else [])


def later_status():
    """Newest 'Rented 12/14/2026'-type reading per page, and the last day each listing was read: {slug: (what, date, checked)}."""
    out = {}
    for f in sorted([*S.glob('listings_streeteasy_detail_*.csv'), *S.glob('se_status_*.csv')], key=lambda f: f.stat().st_mtime):
        for r in csv.DictReader(open(f, encoding='utf-8')):
            checked = dt.date.fromisoformat(r['checked']) if r.get('checked') else file_day(f)
            if r.get('state') == 'unreadable':
                continue
            m = STATUS.search(r.get('says') or (r.get('available') if str(r.get('available')).startswith('gone') else '') or '')
            out[slug(r['link'])] = (m.group(1) if m else None, day(m.group(2)) if m else None, checked)
    return out


def listing_info():
    """{slug: (link, address, hood, beds)} and {slug: last day it showed up in a search}, from every saved search."""
    out, sighted = {}, {}
    for f in sorted(S.glob('listings_streeteasy_*.csv'), key=lambda f: f.stat().st_mtime):
        if '_detail_' in f.name:
            continue
        for r in csv.DictReader(open(f, encoding='utf-8')):
            beds = {'studio': 'studio', '1BR': '1BR'}.get(r.get('beds', ''), r.get('beds', ''))
            out[slug(r['link'])] = (r['link'], r.get('address', ''), r.get('hood', ''), beds)
            sighted[slug(r['link'])] = max(file_day(f), sighted.get(slug(r['link']), dt.date.min))
    return out, sighted


def km_median(rows):
    """Median days until taken, counting every other row as 'at least this long'. None if fewer than half have been taken."""
    alive, obs = 1.0, [(r['days_to_taken'], True) if r['days_to_taken'] != '' else (r['days'], False) for r in rows]
    for t in sorted({d for d, hit in obs if hit}):
        alive *= 1 - sum(d == t and hit for d, hit in obs) / sum(d >= t for d, _ in obs)
        if alive <= 0.5:
            return t
    return None


def main():
    (info, sighted), status, rows, no_table = listing_info(), later_status(), [], 0
    pages = {}
    for f in [*(S / 'streeteasy_pages').glob('*.txt'), *(S / 'streeteasy_pages' / 'checked').glob('*.txt')]:
        pages.setdefault(re.sub(r'__\d{8}$', '', f.stem), []).append(f)
    for name, files in sorted(pages.items()):
        files.sort(key=lambda f: f.stat().st_mtime)
        evs = combined([f.read_text(encoding='utf-8') for f in files])
        no_table += not evs
        saved = dt.date.fromtimestamp(files[-1].stat().st_mtime)
        link, address, hood, beds = info.get(name, ('', name, '', ''))
        for sp in spells(evs):
            checked = saved
            if not sp['ended'] and name in status:          # what a later visit to the same page said
                what, when, seen = status[name]
                checked = max(saved, seen)
                if when and when >= sp['listed']:
                    if what in ENDS:
                        sp['ended'], sp['outcome'] = when, ENDS[what]
                    else:
                        sp['outcome'] = PAUSES[what]
                        sp['in_contract'] = when if what == 'In contract' else sp['in_contract']
            if sp['outcome'] == 'still up':                               # showing up in a later search proves it was still up that day
                checked = max(checked, sighted.get(name, checked))
            end = sp['ended'] or checked
            taken = (sp['in_contract'] or sp['ended']) if sp['outcome'] in ('rented', 'in contract') else None
            rows.append({'link': link, 'address': address, 'hood': hood, 'beds': beds, 'listed': sp['listed'], 'list_price': sp['list_price'],
                         'in_contract': sp['in_contract'] or '', 'ended': sp['ended'] or '', 'outcome': sp['outcome'], 'days': (end - sp['listed']).days,
                         'days_to_taken': (taken - sp['listed']).days if taken else '', 'last_price': sp['last_price'],
                         'price_cuts': sp['cuts'], 'last_checked': checked})
    rows.sort(key=lambda r: (r['listed'], r['link']), reverse=True)
    with open(OUT, 'w', newline='', encoding='utf-8') as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)

    print(f'{len(rows)} stretches on the market from {len({r["link"] or r["address"] for r in rows})} apartments -> {OUT.name}'
          + (f' ({no_table} saved pages had no readable price history)' if no_table else ''))
    now = [r for r in rows if r['listed'] >= dt.date(2026, 10, 1)]
    past = [r for r in rows if r['listed'] < dt.date(2026, 10, 1)]
    groups = [('This season (listed since Oct 1, 2026)', now), ('   studios', [r for r in now if r['beds'] == 'studio']),
              ('   1BRs', [r for r in now if r['beds'] == '1BR']), ('   had a price cut', [r for r in now if r['price_cuts']]),
              ('Past years, listed Nov-Feb', [r for r in past if r['listed'].month in (11, 12, 1, 2)]),
              ('Past years, listed May-Aug', [r for r in past if r['listed'].month in (5, 6, 7, 8)])]
    print(f"{'':<40}{'total':>6}{'taken':>7}{'removed':>9}{'paused':>8}{'still up':>10}   median days until taken")
    for name, g in groups:
        n = {k: sum(r['outcome'] == k for r in g) for k in ('removed', 'paused', 'still up')}
        done = [r['days_to_taken'] for r in g if r['days_to_taken'] != '']
        med = km_median(g)
        print(f"{name:<40}{len(g):>6}{len(done):>7}{n['removed']:>9}{n['paused']:>8}{n['still up']:>10}   "
              + (f'{med}' if med is not None else 'not enough taken yet') + (f'  (of the {len(done)} taken: {statistics.median(done):g})' if done else ''))


if __name__ == '__main__':
    main()
