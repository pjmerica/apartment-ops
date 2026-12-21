"""Are the top leads still available? Run after score_new.py, before sending the user a list.

    python scripts/still_available.py              # StreetEasy leads scoring 3.3+ that today's search didn't show, + Nooklyn
    python scripts/still_available.py --min 3.0    # go further down the ranking
    python scripts/still_available.py --list       # only print which pages it would open
    python scripts/still_available.py --apply      # no browsing: just act on what has already been read

Why (2026-12-15): the #1 pick stayed on top for a week after it was rented. The notebook's cell 5 opens NEW listings
only, so nothing ever looked at a scored lead again. Missing from a search is not proof a listing is gone (the user found one
still up), so this opens the listing page itself and reads StreetEasy's own status line.

What it does with the answer:
- "Rented on <date>"                                     -> the lead is closed, with that text as the reason.
- Delisted / In contract / Temporarily off market / No longer available -> stays Active with a flag in Notes. The flag is
  removed if a later check shows it available again.
- Available, or a page it can't read                     -> nothing changes (unreadable pages are listed).

Next 10 (the user, 2026-12-16: "if majority of these end up being rented then I want it to go thru the next 10 too"): when more than half of the
top leads it could read today are no longer available (rented, in contract, delisted or paused), it also opens the next 10 by score.
Once a day; a re-run finishes a batch that was cut short.

Then the 15 listings nobody has looked at for the longest (the user, 2026-12-16), from time_on_market.csv: without a later look, a listing that
rented two weeks ago still counts as "still up". Once a day, about 5 minutes; --old 0 skips it. They don't have to be leads, but if one
is, the answer is used like any other.

The text of every page is kept in streeteasy_pages/checked/, and time_on_market.py runs at the end to add the new dates.

It needs the Chrome window from the StreetEasy notebook's cell 1 (port 9222), signed in. Same pace and rules as the notebook:
one page every 12-20 s, it waits for the user to clear any Press & Hold themselves, and stops after 3 checks in a row.
A lead that today's search or cell 5 already showed is not opened again. Results: scripts/se_status_<mmdd>.csv (saved after
every page, so a re-run carries on).
"""
import argparse, csv, datetime as dt, re, subprocess, sys
from pathlib import Path

S = Path(__file__).resolve().parent
sys.path.insert(0, str(S))
import chrome_pace, close_lead, hoods, igloo, time_on_market  # noqa: E402

ROOT = S.parent
PAUSE = (12, 20)
MAX_PAGES = 25
NEXT = 10                  # how much further to go when most of the top leads are gone
OLD = 15                   # listings not looked at for the longest, for time_on_market.csv
SEASON = '2026-10-01'      # only listings posted since then: older ones say nothing about this winter
FIELDS = ['link', 'state', 'says', 'checked', 'batch']      # batch: '' = a top lead, 'next' = one of the next 10, 'old' = longest unchecked
PAGES = S / 'streeteasy_pages' / 'checked'
GONE = r'Rented|Delisted|In contract|Temporarily off market|No longer available'
# The status block: 'Available  Available now  Days on market' / 'Unavailable  Rented on 10/26/2026  Days on market'.
# "Days on market" anchors it: the price history further down also says 'Rented 4/11/2021' about past tenancies.
BLOCK = re.compile(r'\b(Available|Unavailable)\s+(Available now|Available \S.{0,30}?|\d+/\d+/\d+|(?:' + GONE + r')(?: on)? \d+/\d+/\d+)\s+Days on market')
# The header badge: '$2,350 for rent ... See cost breakdown  In contract 10/26/2026  - ft²'. An in-contract page still says
# 'Available now' in the block, so the badge is read first.
BADGE = re.compile(r'(?:See cost breakdown|for rent)(?: Price (?:Drop|Increase) \$[\d,]+)?[^$]{0,60}?\b(' + GONE + r') (\d+/\d+/\d+)')
FLAG = re.compile(r'\s*⚠ StreetEasy says [^()]*\(checked \d{4}-\d\d-\d\d\)\.')


def read_status(body):
    """(state, what the page says). state: 'available', 'rented', 'off' or 'unreadable'."""
    t = ' '.join(body.split())
    badge, block = BADGE.search(t), BLOCK.search(t)
    if badge:
        says = f'{badge.group(1)} {badge.group(2)}'
    elif block and block.group(1) == 'Unavailable':
        says = block.group(2).replace(' on ', ' ')
    elif block:
        return 'available', block.group(2)
    else:
        return 'unreadable', ''
    return ('rented' if says.startswith('Rented') else 'off'), says


def norm(link):
    return link.split('?')[0].rstrip('/').lower()


def active(source):
    rows = [r for r in csv.DictReader(open(ROOT / 'pipeline.csv', encoding='utf-8')) if r['Table'] == 'Active' and r['Source'] == source]
    return sorted((r for r in rows if re.fullmatch(r'[\d.]+', r['Score'])), key=lambda r: -float(r['Score']))


def seen_today(today):
    """Links today's StreetEasy search showed, plus pages cell 5 or this script already read today."""
    out = set()
    for name in (f'listings_streeteasy_{today:%m%d}.csv', f'listings_streeteasy_detail_{today:%m%d}.csv', f'se_status_{today:%m%d}.csv'):
        if (S / name).exists():
            out |= {norm(r['link']) for r in csv.DictReader(open(S / name, encoding='utf-8'))}
    return out


def check_showing(page):
    try:
        return bool(page.query_selector('#px-captcha')) or 'Press & Hold' in page.inner_text('body')[:600]
    except Exception:
        return False


def save_page(link, body):
    PAGES.mkdir(parents=True, exist_ok=True)
    name = re.sub(r'\W+', '_', link.split('?')[0].split('/building/')[-1])
    (PAGES / f'{name}__{dt.date.today():%Y%m%d}.txt').write_text(body, encoding='utf-8')


def next_batch(top_rows, next_rows, todo_left, below):
    """Leads to open after the top ones, or []. top_rows / next_rows = today's readings of each batch; todo_left = top leads past the page cap."""
    read = [r for r in top_rows if r['state'] != 'unreadable']
    gone = [r for r in read if r['state'] != 'available']
    if 2 * len(gone) <= len(read) or len(next_rows) >= NEXT:
        return []
    return (todo_left + below)[:NEXT - len(next_rows)]


def longest_unchecked(skip, n):
    """The n listings still up when last seen, longest ago first. A listing today's search showed isn't opened."""
    f = S / 'time_on_market.csv'
    if n <= 0 or not f.exists():
        return []
    later = readings()                                     # read again since that CSV was built
    rows = [r for r in csv.DictReader(open(f, encoding='utf-8'))
            if r['outcome'] == 'still up' and r['listed'] >= SEASON and r['link'] and norm(r['link']) not in skip
            and r['last_checked'] < dt.date.today().isoformat() and later.get(norm(r['link']), ('available',))[0] == 'available'
            and not hoods.ruled_out(None, r['hood'])]
    return sorted(rows, key=lambda r: r['last_checked'])[:n]


def _browse(links, saver, port, pace, batch=''):
    """Returns True if it got through the list, False if it was stopped."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        ctx = p.chromium.connect_over_cdp(f'http://localhost:{port}').contexts[0]
        page = ctx.new_page()                              # its own tab; the user's tabs are left alone
        try:
            for i, link in enumerate(links, 1):
                try:
                    chrome_pace.open_page(page, link, check_showing, f'listing {i}/{len(links)}')
                    body = chrome_pace.settle(lambda: page.inner_text('body'))
                    state, says = read_status(body)
                    save_page(link, body)
                except chrome_pace.StopRun:
                    raise
                except Exception as e:
                    print(f'  [{i}/{len(links)}] load error {type(e).__name__}; a re-run tries it again  {link}', flush=True)
                    continue
                saver.add([{'link': link, 'state': state, 'says': says, 'checked': dt.date.today().isoformat(), 'batch': batch}], replace=True)
                print(f'  [{i}/{len(links)}] {state:<10} {says:<32} {link.split("/building/")[-1]}', flush=True)
                if i < len(links):
                    chrome_pace.pause(pace)
        except chrome_pace.StopRun as e:
            print(f'\nSTOPPED: {e}. Pages read so far are saved; run this again to check the rest.')
            return False
        finally:
            page.close()
    return True


def nooklyn():
    """Nooklyn's own feed carries a status per listing (no browser, no checks)."""
    import feb_sweep as fs
    out = []
    for r in active('Nooklyn'):
        try:
            st = fs._json(f"{fs.NK}/api/v3/web/listings.fetch?slug={r['Link'].rsplit('/', 1)[-1]}", referer=f'{fs.NK}/rentals')['listing'].get('status') or ''
        except Exception as e:
            print(f"  Nooklyn {r['Address / Name'][:40]}: could not read ({type(e).__name__})")
            continue
        print(f"  Nooklyn {st:<10} {r['Address / Name'][:50]}")
        if st == 'Rented':
            out.append((r['Link'], 'rented (Nooklyn feed)'))
    return out


def readings():
    """Newest reading per StreetEasy link, from this script's files and cell 5's detail files."""
    out = {}
    for f in sorted([*S.glob('listings_streeteasy_detail_*.csv'), *S.glob('se_status_*.csv')], key=lambda f: f.stat().st_mtime):
        for r in csv.DictReader(open(f, encoding='utf-8')):
            if 'state' in r:
                state, says, on = r['state'], r['says'], r['checked']
            else:                                          # cell 5: 'gone: Rented on 12/1/2026', or the badge in the raw text
                b = BADGE.search(r['raw'])
                says = r['available'][6:].replace(' on ', ' ') if r['available'].startswith('gone: ') else f'{b.group(1)} {b.group(2)}' if b else ''
                state = 'rented' if says.startswith('Rented') else 'off' if says else 'available' if r['available'] else 'unreadable'
                on = dt.date.fromtimestamp(f.stat().st_mtime).isoformat()
            if state != 'unreadable':
                out[norm(r['link'])] = (state, says, on)
    return out


def apply(extra=()):
    """Close rented leads, flag the other off-market ones, clear flags on leads that are available again."""
    read, close = readings(), list(extra)
    rows = list(csv.reader(open(ROOT / 'pipeline.csv', encoding='utf-8', newline='')))
    H = {h: i for i, h in enumerate(rows[0])}
    flagged = cleared = 0
    for r in rows[1:]:
        if r[0] != 'Active' or r[H['Source']] != 'StreetEasy' or norm(r[H['Link']]) not in read:
            continue
        state, says, on = read[norm(r[H['Link']])]
        if state == 'rented':
            close.append((r[H['Link']], f'rented (StreetEasy: {says})'))
            continue
        clean = FLAG.sub('', r[H['Notes']])
        new = igloo.add_note(clean, f'⚠ StreetEasy says {says} (checked {on}).') if state == 'off' else clean
        if new != r[H['Notes']]:
            flagged += state == 'off'
            cleared += state != 'off'
            r[H['Notes']] = new
            print(f"  {'flagged: ' + says if state == 'off' else 'available again'}  {r[H['Score']]}  {r[H['Address / Name']][:50]}")
    if flagged or cleared:
        csv.writer(open(ROOT / 'pipeline.csv', 'w', encoding='utf-8', newline='')).writerows(rows)
    for link, why in close:
        close_lead.main(why, {link})
    if flagged or cleared:                                 # rescore.py rebuilds pipeline.md's Active rows from the CSV
        subprocess.run([sys.executable, '-X', 'utf8', str(S / 'rescore.py')], check=True, stdout=subprocess.DEVNULL)
    print(f'{len(close)} rented and closed, {flagged} flagged, {cleared} flags cleared')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--min', type=float, default=3.3, help='lowest score to check (default 3.3 = the "tour" line)')
    ap.add_argument('--max', type=int, default=MAX_PAGES, help='most pages to open')
    ap.add_argument('--old', type=int, default=OLD, help='how many of the longest-unchecked listings to open (0 = none)')
    ap.add_argument('--list', action='store_true')
    ap.add_argument('--apply', action='store_true')
    ap.add_argument('--port', type=int, default=9222)
    a = ap.parse_args()
    today = dt.date.today()
    if not a.apply:
        seen = seen_today(today)
        want = [r for r in active('StreetEasy') if float(r['Score']) >= a.min]
        todo = [r for r in want if norm(r['Link']) not in seen]
        print(f'{len(want)} StreetEasy leads score {a.min}+: {len(want) - len(todo)} already seen today, {len(todo)} to open'
              + (f' (first {a.max} now)' if len(todo) > a.max else ''))
        if a.list:
            for r in todo[:a.max]:
                print(f"  {r['Score']}  {r['Address / Name'][:45]:<45} {r['Link']}")
            old = longest_unchecked(seen | {norm(r['Link']) for r in todo}, a.old)
            print(f'then the {len(old)} listings not looked at for the longest:')
            for r in old:
                print(f"  last seen {r['last_checked']}  {r['address'][:45]:<45} {r['link']}")
            return
        saver = chrome_pace.DaySaver(S / f'se_status_{today:%m%d}.csv', FIELDS)
        go = lambda links, batch: chrome_pace.run_in_thread(_browse, links, saver, a.port, PAUSE, batch)
        batch = lambda b: [r for r in saver.rows if (r.get('batch') or '') == b]
        try:
            done = not todo or go([r['Link'] for r in todo[:a.max]], '')
            below = [r for r in active('StreetEasy') if float(r['Score']) < a.min and norm(r['Link']) not in seen]
            more = next_batch(batch(''), batch('next'), todo[a.max:], below) if done and saver.rows else []
            if more:
                ok = [r for r in batch('') if r['state'] != 'unreadable']
                print(f"\n{sum(r['state'] != 'available' for r in ok)} of the {len(ok)} top leads read today are no longer available, "
                      f"so checking the next {len(more)} too (scores {more[0]['Score']} to {more[-1]['Score']})", flush=True)
                done = go([r['Link'] for r in more], 'next')
            old = longest_unchecked(seen | {norm(r['link']) for r in saver.rows}, a.old - len(batch('old'))) if done else []
            if old:
                print(f"\nnow the {len(old)} listings not looked at for the longest (last seen {old[0]['last_checked']} to {old[-1]['last_checked']}), "
                      'to learn when they went', flush=True)
                go([r['link'] for r in old], 'old')
        except Exception as e:
            print(f'StreetEasy pages not checked ({type(e).__name__}): open Chrome with cell 1 of the StreetEasy notebook, then run this again.')
        apply(nooklyn())
    else:
        apply()
    print()
    time_on_market.main()                                  # adds today's dates


if __name__ == '__main__':
    main()
