"""Are the top Zillow leads still up? Cell 5 of the Zillow notebook runs this (the user, 2026-12-16).

    python scripts/zillow_status.py              # Zillow leads scoring 3.3+ that today's Zillow search didn't show
    python scripts/zillow_status.py --min 3.0    # go further down the ranking
    python scripts/zillow_status.py --list       # only print which pages it would open

Zillow blocks automated browsers, so this uses the Chrome window from the notebook's cell 1 (port 9222), at the same pace: one page
every 12-20 s, the user clears any Press & Hold themselves, and it stops after 3 checks in a row. Not being in today's search proves nothing:
the search is newest first and stops at listings from an earlier run. So this opens the listing itself.

The wording (OFF, UP) was checked on the first run's real pages on 2026-12-19. A page that says "Off market" gets a flag in the lead's
Notes; nothing is closed (same rule as StreetEasy's "Delisted": only a page that says Rented closes a lead). Every page's text is kept in
scripts/zillow_pages/, plus the full page when it isn't clearly available, so the wording can be corrected if Zillow changes it.
Results: scripts/z_status_<mmdd>.csv, saved after every page, so running it again carries on.
"""
import argparse, csv, datetime as dt, re, subprocess, sys
from pathlib import Path

S = Path(__file__).resolve().parent
sys.path.insert(0, str(S))
import chrome_pace, igloo  # noqa: E402
from still_available import active, norm  # noqa: E402

ROOT = S.parent
PAGES = S / 'zillow_pages'
PAUSE = (12, 20)
MAX_PAGES = 25
FIELDS = ['link', 'state', 'says', 'checked']
TOP = 3000          # read only the top of the page: other people's listings are further down
# 2026-12-19, checked on the first run's 12 real pages (scripts/zillow_pages/):
#   gone:  "... More | Off market | See all 5 photos | Price Unknown | <address>"
#   up:    "... Apartment for rent | See all 10 photos | $3,100/mo | ... | Available Wed Feb 3 2027",
#          "Available now". The weekday form ("Available Wed Feb 3 2027") was missing, so those read "unclear".
OFF = re.compile(r'\boff[- ]market\b|\bno longer (?:available|listed|for rent|on zillow)\b|\bnot currently (?:for rent|listed|available)\b'
                 r'|\b(?:this|the) (?:rental|listing|home|unit|property) (?:is|was|has been) (?:no longer|not|rented|removed|unavailable|off)\b[^.]{0,30}', re.I)
UP = re.compile(r'\brequest (?:a|to) (?:tour|apply)\b|\bcheck availability\b|\bapply now\b|\bsend message\b|\bdate available\b'
                r'|\bavailable (?:now|(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]* )?[A-Z][a-z]{2,8}\.? \d{1,2})\b|\bapartment for rent\b', re.I)
# Off market stays a flag, like StreetEasy's "Delisted" / "Temporarily off market": only a page that says Rented closes a lead.
FLAG = re.compile(r'\s*⚠ Zillow page says [^()]*\(checked \d{4}-\d\d-\d\d(?:; not confirmed)?\)\.')


def read_status(body):
    """(state, the words it went by). state: 'available', 'off' or 'unclear'."""
    t = ' '.join(body.split())[:TOP]
    if m := OFF.search(t):
        return 'off', m.group(0)[:60]
    if m := UP.search(t):
        return 'available', m.group(0)[:60]
    return 'unclear', ''


def check_showing(page):
    try:
        return bool(page.query_selector('#px-captcha')) or 'Press & Hold' in page.inner_text('body')[:800]
    except Exception:
        return False


def _browse(links, saver, port):
    from playwright.sync_api import sync_playwright
    PAGES.mkdir(exist_ok=True)
    with sync_playwright() as p:
        page = p.chromium.connect_over_cdp(f'http://localhost:{port}').contexts[0].new_page()       # its own tab
        try:
            for i, link in enumerate(links, 1):
                try:
                    resp = chrome_pace.open_page(page, link, check_showing, f'Zillow listing {i}/{len(links)}', settle_s=5)
                    body = chrome_pace.settle(lambda: page.inner_text('body'))
                    state, says = ('off', f'HTTP {resp.status}') if resp is not None and resp.status in (404, 410) else read_status(body)
                    f = PAGES / f"{re.sub(r'[^A-Za-z0-9]+', '_', link.split('zillow.com/')[-1]).strip('_')[:90]}__{dt.date.today():%Y%m%d}"
                    f.with_suffix('.txt').write_text(body, encoding='utf-8')
                    if state != 'available' or i == 1:
                        f.with_suffix('.html').write_text(page.content(), encoding='utf-8')
                except chrome_pace.StopRun:
                    raise
                except Exception as e:
                    print(f'  [{i}/{len(links)}] load error {type(e).__name__}; a re-run tries it again  {link}', flush=True)
                    continue
                saver.add([{'link': link, 'state': state, 'says': says, 'checked': dt.date.today().isoformat()}], replace=True)
                print(f'  [{i}/{len(links)}] {state:<10} {says:<40} {link.split("zillow.com/")[-1][:70]}', flush=True)
                if i < len(links):
                    chrome_pace.pause(PAUSE)
        except chrome_pace.StopRun as e:
            print(f'\nSTOPPED: {e}. Pages read so far are saved; run this again to check the rest.')
        finally:
            page.close()


def apply(read):
    """Flag the leads whose page reads as off the market; clear the flag when a later page reads as available. Closes nothing."""
    rows = list(csv.reader(open(ROOT / 'pipeline.csv', encoding='utf-8', newline='')))
    H = {h: i for i, h in enumerate(rows[0])}
    changed = 0
    for r in rows[1:]:
        s = read.get(norm(r[H['Link']])) if r[0] == 'Active' and r[H['Source']] == 'Zillow' else None
        if not s or s['state'] == 'unclear':
            continue
        clean = FLAG.sub('', r[H['Notes']])
        new = igloo.add_note(clean, f"⚠ Zillow page says \"{s['says']}\" (checked {s['checked']}).") if s['state'] == 'off' else clean
        if new != r[H['Notes']]:
            r[H['Notes']] = new
            changed += 1
            print(f"  {'flagged' if s['state'] == 'off' else 'flag cleared'}  {r[H['Score']]}  {r[H['Address / Name']][:50]}")
    if changed:
        csv.writer(open(ROOT / 'pipeline.csv', 'w', encoding='utf-8', newline='')).writerows(rows)
        subprocess.run([sys.executable, '-X', 'utf8', str(S / 'rescore.py')], check=True, stdout=subprocess.DEVNULL)    # rebuilds pipeline.md's rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--min', type=float, default=3.3)
    ap.add_argument('--max', type=int, default=MAX_PAGES)
    ap.add_argument('--list', action='store_true')
    ap.add_argument('--port', type=int, default=9222)
    a = ap.parse_args()
    day = f'{dt.date.today():%m%d}'
    search = S / f'listings_zillow_{day}.csv'
    shown = {norm(r['link']) for r in csv.DictReader(open(search, encoding='utf-8'))} if search.exists() else set()
    if not shown:
        print("no Zillow search saved today, so every top Zillow lead is opened (run 4b first to open fewer)")
    out = S / f'z_status_{day}.csv'
    done = {norm(r['link']) for r in csv.DictReader(open(out, encoding='utf-8'))} if out.exists() else set()
    want = [r for r in active('Zillow') if float(r['Score']) >= a.min]
    todo = [r for r in want if norm(r['Link']) not in shown | done]
    print(f'{len(want)} Zillow leads score {a.min}+: {len(want) - len(todo)} seen today, {len(todo)} to open' + (f' (first {a.max} now)' if len(todo) > a.max else ''))
    if a.list:
        for r in todo[:a.max]:
            print(f"  {r['Score']}  {r['Address / Name'][:45]:<45} {r['Link']}")
        return
    saver = chrome_pace.DaySaver(out, FIELDS) if todo or done else None
    if todo:
        try:
            chrome_pace.run_in_thread(_browse, [r['Link'] for r in todo[:a.max]], saver, a.port)
        except Exception as e:
            print(f'Zillow pages not checked ({type(e).__name__}): open Chrome with cell 1, then run this again.')
    if saver:
        n = [r['state'] for r in saver.rows]
        apply({norm(r['link']): r for r in saver.rows})
        print(f"today: {n.count('available')} still up, {n.count('off')} look off the market (flagged, not closed), {n.count('unclear')} unclear"
              + (' (tell Claude: the wording may have changed; the pages are in scripts/zillow_pages/)' if 'unclear' in n else '') + '.')


if __name__ == '__main__':
    main()
