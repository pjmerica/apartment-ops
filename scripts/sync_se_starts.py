"""Copy StreetEasy availability dates (notebook cell 5's listings_streeteasy_detail_*.csv) into Active pipeline rows.

    python scripts/sync_se_starts.py          # update pipeline.csv, pipeline.md and detail files, then run rescore.py
    python scripts/sync_se_starts.py --dry    # print what would change

Why (2026-11-23): the StreetEasy sweep ran before cell 5 finished, so every StreetEasy lead was scored "start not stated",
including the two top-ranked ones, which StreetEasy lists as available now. Pre-January starts get the same treatment as
LeaseBreak's: Start "now (ask Jan)" / "Dec 1 (ask Jan)" and a C lease grade ("a Jan start has to be agreed") instead of B-.
In-window dates get "Jan 15, 2027" and A-. The no-fee / broker-fee step from the original grade is kept. score_new.py runs this.
"""
import csv, datetime as dt, re, subprocess, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import igloo  # noqa: E402  (add_note keeps the Openigloo segment last in Notes)

ROOT = Path(__file__).parent.parent
S = ROOT / 'scripts'
W0, W1 = dt.date(2027, 1, 1), dt.date(2027, 3, 31)
ORDER = ['A', 'A-', 'B+', 'B', 'B-', 'C+', 'C', 'C-', 'D', 'F']
step = lambda g, n: ORDER[max(0, min(len(ORDER) - 1, ORDER.index(g) + n))]
LEASE_ROW = re.compile(r'^\| (Lease terms / fees|Roommate / building situation) \| (\d+) \| ([A-F][+-]?) \| ([\d.]+) \| (.*) \|$')
EARLY_NOTE = '- Listed start is before January: ask whether they will start Jan 1 or Feb 1.'


def graded(s, label, via=''):
    """(date, Start text, lease grade before fee adjustment, evidence phrase) for a start date."""
    if s < W0:
        return s, f'{label} (ask Jan)', 'C', f'starts {label}{via}; a Jan start has to be agreed'
    if s <= W1:
        return s, f'{s:%b} {s.day}, 2027', 'A-', f'starts {s.isoformat()}{via}'
    return s, f'{s:%b} {s.day}, {s.year} (after March)', 'C-', f'starts {s.isoformat()}{via}, after the Jan-Mar window'


def se_start(d):
    """graded() from a StreetEasy detail row (cell 5), or None."""
    av, ds = (d.get('available') or '').strip().lower(), d.get('available_date') or ''
    if not ds or av.startswith('gone'):
        return None
    s = dt.date.fromisoformat(ds)
    return graded(s, 'now' if av == 'now' else f'{s:%b} {s.day}')


def zillow_twin_starts():
    """StreetEasy link -> available date, from an EXACT Zillow twin (same address, unit, beds, price) that shows one.
    11/30: closing the Zillow copy of a duplicate threw its date away (two units lost their Jan 1 / Jan 3 starts), and the
    StreetEasy card has none, so the StreetEasy lead was scored 'start not stated' and passed."""
    files = sorted(S.glob('zillow_matches_*.csv'), key=lambda f: f.stat().st_mtime)
    if not files:
        return {}
    exact = {r['zillow_link']: r['streeteasy_link'] for r in csv.DictReader(open(files[-1], encoding='utf-8')) if r['status'] == 'EXACT'}
    if not exact:
        return {}
    sys.path.insert(0, str(S))
    import feb_sweep                                     # its zillow_csv() parses Zillow's availability field
    return {exact[z['link']]: z['start'] for z in feb_sweep.zillow_csv()
            if z['link'] in exact and z.get('start') and not z.get('assumed_start')}


def main():
    dry = '--dry' in sys.argv
    detail = {}
    for f in sorted(S.glob('listings_streeteasy_detail_*.csv'), key=lambda f: f.stat().st_mtime):
        for d in csv.DictReader(open(f, encoding='utf-8')):
            detail[d['link']] = d
    rows = list(csv.reader(open(ROOT / 'pipeline.csv', encoding='utf-8', newline='')))
    H = {h: i for i, h in enumerate(rows[0])}
    ztwin = zillow_twin_starts()
    changed = {}
    for r in rows[1:]:
        link = r[H['Link']]
        # 11/30: scored AND passed rows (a passed lead whose date turns up gets re-scored and can come back to Active)
        if 'streeteasy.com' not in link or r[H['Status']] not in ('scored', 'passed'):
            continue
        got = se_start(detail[link]) if link in detail else None      # StreetEasy's own listing page wins
        if not got and link in ztwin and r[H['Start']].startswith('not stated'):
            s = ztwin[link]
            got = graded(s, f'{s:%b} {s.day}', ' (from the identical Zillow listing)')
            if 'identical Zillow listing' not in r[H['Notes']]:
                r[H['Notes']] = igloo.add_note(r[H['Notes']], "Start date from the identical Zillow listing (StreetEasy's card shows none); confirm.")
        if not got or r[H['Start']] == got[1]:
            continue
        print(f"{r[H['Score']]}  {r[H['Start']]:<12} -> {got[1]:<16} {r[H['Address / Name']][:50]}")
        changed[link] = got
        r[H['Start']] = got[1]
        if got[0] < W0 and 'ask whether they will start' not in r[H['Notes']]:
            r[H['Notes']] = igloo.add_note(r[H['Notes']], 'Listed start is before January: ask for Jan 1 or Feb 1.')
    print(f'{len(changed)} StreetEasy start dates updated')
    if dry or not changed:
        return
    csv.writer(open(ROOT / 'pipeline.csv', 'w', encoding='utf-8', newline='')).writerows(rows)

    p = ROOT / 'pipeline.md'
    lines = p.read_text(encoding='utf-8').splitlines()
    a, c = lines.index('## Active'), lines.index('## Closed')
    for i in range(a, c):
        hit = next((k for k in changed if f']({k})' in lines[i]), None)
        if hit and lines[i].startswith('|'):
            cells = lines[i].split('|')
            cells[6] = f' {changed[hit][1]} '          # Active table: | name | config | track | score | rent | START | ...
            lines[i] = '|'.join(cells)
    p.write_text('\n'.join(lines) + '\n', encoding='utf-8')

    det = {r[H['Link']]: r[H['Detail']] for r in rows[1:]}
    for link, (s, start_s, g0, phrase) in changed.items():
        f = ROOT / det.get(link, '')
        if not det.get(link) or not f.exists():
            continue
        out = []
        for l in f.read_text(encoding='utf-8').splitlines():
            if l.startswith('- **Lease:** starts '):
                l = re.sub(r'starts .*? →', f'starts {start_s} →', l, count=1)
            m = LEASE_ROW.match(l)
            if m:
                ev = m.group(5)
                g = g0
                if ', no fee' in ev:
                    g = step(g, -1)
                if ', broker fee' in ev:
                    g = step(g, 1)
                ev = re.sub(r'start not stated|starts [^,;|]*(?:; a Jan start has to be agreed)?', phrase, ev, count=1)
                l = f'| {m.group(1)} | {m.group(2)} | {g} | {m.group(4)} | {ev} |'      # rescore.py recomputes the points
            out.append(l)
            if l.startswith('### Friction') and s < W0 and EARLY_NOTE not in f.read_text(encoding='utf-8'):
                out.append(EARLY_NOTE)
        f.write_text('\n'.join(out) + '\n', encoding='utf-8')
    if '--no-rescore' not in sys.argv:
        subprocess.run([sys.executable, '-X', 'utf8', str(S / 'rescore.py')], check=False)


if __name__ == '__main__':
    main()
