"""Move Active leads to Closed in pipeline.csv + pipeline.md (and mark their detail files).

    python scripts/close_lead.py "gone (post deleted)" <link> [<link> ...]
"""
import csv, datetime as dt, re, sys
from pathlib import Path

ROOT = Path(__file__).parent.parent


def main(status, links):
    today = dt.date.today().isoformat()
    rows = list(csv.reader(open(ROOT / 'pipeline.csv', encoding='utf-8', newline='')))
    H = {h: i for i, h in enumerate(rows[0])}
    g = lambda r, k: r[H[k]]
    closed = [r for r in rows[1:] if r[0] == 'Active' and g(r, 'Link') in links]
    if not closed:
        sys.exit('no Active row has that link')
    for r in closed:
        r[H['Table']], r[H['Status']], r[H['Last Update']] = 'Closed', status, today
        r[H['Notes']] = f'{status} ({today}). ' + g(r, 'Notes')
    csv.writer(open(ROOT / 'pipeline.csv', 'w', encoding='utf-8', newline='')).writerows(
        [rows[0]] + [r for r in rows[1:] if r not in closed] + closed)

    p = ROOT / 'pipeline.md'
    lines = p.read_text(encoding='utf-8').splitlines()
    a, c = lines.index('## Active'), lines.index('## Closed')
    lines = lines[:a] + [l for l in lines[a:c] if not any(f']({k})' in l for k in links)] + lines[c:]
    c = lines.index('## Closed')
    sep = next(i for i in range(c, len(lines)) if lines[i].startswith('|---'))
    lines[sep + 1:sep + 1] = [
        f"| {g(r, 'Address / Name')} | {g(r, 'Config')} | {g(r, 'Track')} | {g(r, 'Score')} | {status} | {today} | {g(r, 'Posted')} | "
        f"[link]({g(r, 'Link')}) | [detail]({g(r, 'Detail')}) | {g(r, 'Rent/mo')}, {g(r, 'Neighborhood')} ({g(r, 'Source')}). {g(r, 'Notes')} |"
        for r in closed]
    p.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    for r in closed:
        f = ROOT / g(r, 'Detail')
        if f.exists():
            f.write_text(re.sub(r'- \*\*Status:\*\* scored\s*$', f'- **Status:** {status} ({today})', f.read_text(encoding='utf-8'), flags=re.M),
                         encoding='utf-8')
        print('closed:', g(r, 'Score'), g(r, 'Address / Name'))


if __name__ == '__main__':
    main(sys.argv[1], set(sys.argv[2:]))
