"""Archive Active leads older than MAX_AGE days (user, 2026-11-16: 10 days; 2026-11-23: 8 days; 2026-12-10: "older than 10 days will be archived").

    python scripts/archive_stale.py          # move stale rows to Closed as "archived (>10 days old)"
    python scripts/archive_stale.py --dry    # list what would go

Age = days since the latest date in the Posted column (post date, first-seen date, or "updated M/D" if the lister renewed).
Kept regardless: the hand-kept 'My current place' row, Airbnb (always-on stays, not dated posts; re-checked every sweep),
and anything past 'scored' (inquired / toured / applied). Run by score_new.py before rescore.
"""
import csv, datetime as dt, re, sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
MAX_AGE = 10     # 2026-12-10 (user: "older than 10 days will be archived"); was 8 from 2026-11-23, 10 before
ALWAYS_ON = ('Airbnb', 'June Homes', 'Avalon', 'TF Cornerstone', 'Two Trees')   # standing inventory, not dated posts (landlord feeds added 12/06)


def latest_date(posted, today):
    ds = [dt.date(int(y), int(m), int(d)) for y, m, d in re.findall(r'(20\d\d)-(\d\d)-(\d\d)', posted)]
    for m, d in re.findall(r'(?<![\d-])(\d{1,2})/(\d{1,2})(?![\d/])', posted):
        x = dt.date(today.year, int(m), int(d))
        ds.append(x if x <= today else dt.date(today.year - 1, int(m), int(d)))
    return max(ds) if ds else None


def main():
    today = dt.date.today()
    rows = list(csv.reader(open(ROOT / 'pipeline.csv', encoding='utf-8', newline='')))
    H = {h: i for i, h in enumerate(rows[0])}
    g = lambda r, k: r[H[k]]
    stale = []
    for r in rows[1:]:
        if r[0] != 'Active' or g(r, 'Status') != 'scored' or g(r, 'Source') in ALWAYS_ON or 'My current place' in g(r, 'Address / Name'):
            continue
        d = latest_date(g(r, 'Posted'), today)
        if d and (today - d).days > MAX_AGE:
            stale.append((r, (today - d).days))
    for r, age in stale:
        print(f"archive  {age:>3}d  {g(r, 'Score')}  {g(r, 'Rent/mo'):<6} {g(r, 'Source'):<11} {g(r, 'Address / Name')[:55]}")
    print(f'{len(stale)} stale (>{MAX_AGE} days) of {sum(1 for r in rows[1:] if r[0] == "Active")} active')
    if '--dry' in sys.argv or not stale:
        return
    gone = [r for r, _ in stale]
    for r in gone:
        r[H['Table']], r[H['Status']], r[H['Last Update']] = 'Closed', f'archived (>{MAX_AGE} days old)', today.isoformat()
    csv.writer(open(ROOT / 'pipeline.csv', 'w', encoding='utf-8', newline='')).writerows(
        [rows[0]] + [r for r in rows[1:] if r not in gone] + gone)

    links = {g(r, 'Link') for r in gone}
    p = ROOT / 'pipeline.md'
    lines = [l for l in p.read_text(encoding='utf-8').splitlines() if not (l.startswith('|') and any(f']({k})' in l for k in links))]
    c = lines.index('## Closed')
    sep = next(i for i in range(c, len(lines)) if lines[i].startswith('|---'))
    lines[sep + 1:sep + 1] = [
        f"| {g(r, 'Address / Name')} | {g(r, 'Config')} | {g(r, 'Track')} | {g(r, 'Score')} | {g(r, 'Status')} | {today.isoformat()} | {g(r, 'Posted')} | "
        f"[link]({g(r, 'Link')}) | [detail]({g(r, 'Detail')}) | {g(r, 'Rent/mo')}, {g(r, 'Neighborhood')}, start {g(r, 'Start') or 'not stated'} "
        f"({g(r, 'Source')}). {g(r, 'Notes')} |" for r in gone]
    p.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    for r in gone:
        f = ROOT / g(r, 'Detail')
        if f.exists():
            t = f.read_text(encoding='utf-8')
            f.write_text(re.sub(r'- \*\*Status:\*\* scored\s*$', f'- **Status:** archived (>{MAX_AGE} days old, {today.isoformat()})', t, flags=re.M), encoding='utf-8')


if __name__ == '__main__':
    main()
