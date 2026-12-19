"""Check that the top Active Craigslist leads are still posted.

    python scripts/check_live.py          # top 25 Active rows' Craigslist links
    python scripts/check_live.py 40       # top 40

Prints live/GONE plus posted/updated dates. Close dead ones with scripts/close_lead.py "gone (post deleted)" <link>.
LeaseBreak / StreetEasy pages block automated browsers, so they are not checked here.
"""
import csv, re, sys
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).parent.parent
N = int(sys.argv[1]) if len(sys.argv) > 1 else 25
act = [r for r in csv.DictReader(open(ROOT / 'pipeline.csv', encoding='utf-8'))
       if r['Table'] == 'Active' and 'My current place' not in r['Address / Name']]
gone = []
with sync_playwright() as p:
    br = p.chromium.launch(headless=True, channel='chromium')
    pg = br.new_page()
    for r in [r for r in act[:N] if 'craigslist' in r['Link']]:
        try:
            resp = pg.goto(r['Link'], wait_until='domcontentloaded', timeout=45000)
            body = pg.inner_text('body')[:4000]
            dead = (resp is not None and resp.status == 404) or re.search(
                r'deleted|expired|has been removed|no longer|flagged for removal', body, re.I)
            posted = re.search(r'posted:?\s*([\d-]+ [\d:]+)', body)
            upd = re.search(r'updated:?\s*([\d-]+ [\d:]+)', body)
            st = 'GONE' if dead else 'live'
            if dead:
                gone.append(r['Link'])
            print(f"{st:5} {r['Score']} {r['Rent/mo']:6} posted {posted.group(1) if posted else '?'} "
                  f"upd {upd.group(1) if upd else '-'} | {r['Address / Name'][:50]}")
        except Exception as e:
            print('ERR  ', r['Score'], type(e).__name__, r['Address / Name'][:50])
    br.close()
if gone:
    print('\nclose with:\n  python scripts/close_lead.py "gone (post deleted)" ' + ' '.join(gone))
