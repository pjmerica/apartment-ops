"""Re-score every lead from its saved grades when the rubric weights change.

    python scripts/rescore.py            # apply WEIGHTS below to every listings/*.md with a standard breakdown table
    python scripts/rescore.py --dry      # print the new ranking, change nothing

Each detail file keeps the letter grade per dimension and the modifiers (recency / config / lease term) on its Score line.
This recomputes points, base and score from those, rewrites the table + Score/Status lines, and rebuilds the matching rows
in pipeline.csv and pipeline.md (moving leads between Active and Closed when they cross 2.6). Grades are never changed here.
Edit WEIGHTS, then mirror the change in rubric.md's tables + changelog.
"""
import csv, re, sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
PTS = {'A': 100, 'A-': 92.5, 'B+': 82.5, 'B': 75, 'B-': 67.5, 'C+': 62.5, 'C': 50, 'C-': 42.5, 'D': 25, 'F': 0}
# 2026-11-11 (user: "let's make money/cheaper a bigger factor"): Value 35 -> 45 on Q, Price 30 -> 40 on V
# 2026-12-08 (user: "make the model a little more price sensitive"): Value 45 -> 50 on Q, Price 40 -> 45 on V,
# split like the 11/11 bump: Commute 25 -> 23 and Quality / Livability 15 -> 12
WEIGHTS = {
    'Q': {'Commute': 23, 'Apartment quality': 12, 'Value at price': 50, 'Neighborhood': 5, 'Amenities': 5, 'Lease terms / fees': 5},
    'V': {'Commute': 23, 'Price vs. market': 45, 'Livability floor': 12, 'Bath ratio / privacy': 10, 'Roommate / building situation': 10},
}
# Commute (2026-11-12, the user: "I don't mind the walk from the train to the office, but I care a lot about how far my home
# is from the subway"). Weighted minutes = subway median + (home->station walk - HOME_FREE) - WORK_DISCOUNT x (station->office
# walk): the home walk counts double past 4 min and gives time back under 4; the office-side walk counts half.
# Then the usual scale, the one-seat bump (station <= 5 min), and "walk the whole way if that's faster".
HOME_FREE, WORK_DISCOUNT = 4, 0.5
SUB = re.compile(r'- Subway: \*\*(\d+) min median\*\* \(worst \d+\) via (.+?)( — one seat)?; station (\d+) min walk')
WALK = re.compile(r'- Walking the whole way: (\d+) min')
_work_walk = {}


def work_walk(route):
    """Minutes on foot from the route's last station to the office (GTFS stop coordinates)."""
    name = route.split(' + ')[-1].split('->')[-1].strip()
    if name not in _work_walk:
        sys.path.insert(0, str(Path(__file__).parent))
        import commute
        if 'net' not in _work_walk:
            _work_walk['net'] = commute.load()
        ends = [(la, lo) for n, la, lo in _work_walk['net']['stops'].values() if n == name]
        _work_walk[name] = round(min(commute.walk_s(s, commute.WORK) for s in ends) / 60) if ends else 0
    return _work_walk[name]


def commute_grade(median, route, one_seat, home, walk_all):
    scale = lambda m: 'A' if m <= 15 else 'A-' if m <= 18 else 'B+' if m <= 22 else 'B' if m <= 30 else 'C' if m <= 35 else 'D'
    if walk_all <= median:
        return scale(walk_all), f'walkable: {walk_all} min on foot (subway {median})'
    ww = work_walk(route)
    eff = median + (home - HOME_FREE) - WORK_DISCOUNT * ww
    g = scale(eff)
    ev = (f'{median} min subway ({route}); home→station {home} min, station→office {ww} min; '
          f'weighted {eff:g} min (home walk counts double past {HOME_FREE}, office walk half)')
    if one_seat and home <= 5 and g in ('B+', 'B', 'C', 'D'):
        g2 = {'B+': 'A-', 'B': 'A-', 'C': 'B', 'D': 'C'}[g]
        ev += f'; one seat from a station {home} min away: {g} → {g2}'
        g = g2
    else:
        ev += '; one seat' if one_seat else '; with a transfer'
    return g, ev


# 2026-11-23 (user: "we will also give a boost to a mid feb start"): a lease starting Feb 7-21 2027 gets +0.15.
# Read from pipeline.csv's Start column. Airbnb is exempt: its start is just the check-in date the sweep searched.
# 2026-12-09 (user: "increment the february start to boost the score more"): mid-Feb 0.15 -> 0.25, and any other
# February start (Feb 1 = a clean handoff when the current lease ends Jan 31, the example BRIDGE_END in feb_sweep.py) now gets 0.15 instead of 0.
MID_FEB, MID_FEB_BONUS, FEB_BONUS = (7, 21), 0.25, 0.15
# 2026-12-13 (user: "we should have a boost for any mar 1st starts", then "naw give it +.25"): a March 1 start gets +0.25.
MAR1_BONUS = 0.25


def start_mod(start, source):
    if 'Airbnb' in source:
        return 0.0, ''
    if re.search(r'\bMar(?:ch)?\.? 0?1(?!\d)|2027-03-01', start or ''):
        return MAR1_BONUS, 'Mar 1 start'
    m = re.search(r'Feb(?:ruary)?\.? (\d{1,2})(?!\d)|2027-02-(\d\d)', start or '')
    d = int(m.group(1) or m.group(2)) if m else 0
    if MID_FEB[0] <= d <= MID_FEB[1]:
        return MID_FEB_BONUS, f'mid-Feb start, Feb {d}'
    return (FEB_BONUS, f'Feb start, Feb {d}') if 1 <= d <= 29 else (0.0, '')


ROW = re.compile(r'^\| ([^|]+?) \| (\d+) \| ([A-F][+-]?) \| ([\d.]+) \| (.*) \|$')
MOD = lambda name, s: float((re.search(name + r' ([+\-−]?\d\.\d\d)', s) or [0, '0'])[1].replace('−', '-'))


def rescore_file(path, start=('', '')):
    """Return (score, base, status) after rewriting the file, or None if it has no standard table."""
    lines = path.read_text(encoding='utf-8').splitlines()
    track = next((re.search(r'\*\*Track:\*\* ([QV])', l).group(1) for l in lines if re.search(r'\*\*Track:\*\* [QV]', l)), None)
    si = next((i for i, l in enumerate(lines) if l.startswith('- **Score:**') and ' = base ' in l), None)
    if track is None or si is None:
        return None
    w = WEIGHTS[track]
    sub = next((SUB.match(l) for l in lines if SUB.match(l)), None)
    wk = next((WALK.match(l) for l in lines if WALK.match(l)), None)
    if sub and wk:                                   # regrade the commute row from the saved route
        cg, cev = commute_grade(int(sub.group(1)), sub.group(2), bool(sub.group(3)), int(sub.group(4)), int(wk.group(1)))
        for i, l in enumerate(lines):
            if l.startswith('| Commute |'):
                lines[i] = f'| Commute | 0 | {cg} | 0 | {cev} |'
    total, n = 0, 0
    for i, l in enumerate(lines):
        m = ROW.match(l)
        if m and m.group(1) in w:
            pts = w[m.group(1)] * PTS[m.group(3)] / 100
            total += pts; n += 1
            lines[i] = f'| {m.group(1)} | {w[m.group(1)]} | {m.group(3)} | {pts:g} | {m.group(5)} |'
    if n != len(w):
        return None
    base = round(total / 25, 2)
    s = lines[si]
    st, st_why = start_mod(*start)
    s = re.sub(r', start [+\-−]\d\.\d\d \([^)]*\)', '', s)
    if st:
        s = re.sub(r'\s*→ \*\*', f', start {st:+.2f} ({st_why}) → **', s, count=1)
    score = round(base + MOD('recency', s) + MOD('config', s) + MOD('lease term', s) + st, 2)
    call = 'tour' if score >= 3.3 else 'look' if score >= 2.6 else 'pass'
    s = re.sub(r'\*\*Score:\*\* \*\*[\d.]+\*\* = base [\d.]+', f'**Score:** **{score:.2f}** = base {base:.2f}', s)
    lines[si] = re.sub(r'→ \*\*\w+\*\*\s*$', f'→ **{call}**', s)
    for i, l in enumerate(lines):
        if l.startswith('**Total:'):
            lines[i] = f'**Total: {total:g} / 100 = {base:.2f}** (× 4 ÷ 100), then the modifiers above.'
        elif l.startswith('- **Status:**') and re.search(r'\*\*Status:\*\* (scored|passed)\s*$', l):
            lines[i] = f"- **Status:** {'scored' if call != 'pass' else 'passed'}"
    if '--dry' not in sys.argv:
        path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return score, base, ('scored' if call != 'pass' else 'passed')


def main():
    res = {}
    starts = {r['Detail']: (r['Start'], r['Source']) for r in csv.DictReader(open(ROOT / 'pipeline.csv', encoding='utf-8'))}
    for f in sorted((ROOT / 'listings').glob('*.md')):
        r = rescore_file(f, starts.get(f'listings/{f.name}', ('', '')))
        if r:
            res[f'listings/{f.name}'] = r
    with open(ROOT / 'pipeline.csv', encoding='utf-8', newline='') as fh:
        rows = list(csv.reader(fh))
    hdr, H = rows[0], {h: i for i, h in enumerate(rows[0])}
    g = lambda r, k: r[H[k]]
    changed = []
    for r in rows[1:]:
        if g(r, 'Detail') in res and g(r, 'Status') in ('scored', 'passed'):       # leave inquired/toured/scam-closed rows alone
            score, _, status = res[g(r, 'Detail')]
            old = g(r, 'Score')
            r[H['Score']], r[H['Status']], r[H['Table']] = f'{score:.2f}', status, ('Active' if status == 'scored' else 'Closed')
            changed.append((score, old, r))
    act = [r for r in rows[1:] if r[0] == 'Active']
    pick = [r for r in act if 'My current place' in g(r, 'Address / Name')]
    num = lambda r: float(g(r, 'Score')) if re.fullmatch(r'[\d.]+', g(r, 'Score')) else 0
    out = [hdr] + pick + sorted((r for r in act if r not in pick), key=lambda r: -num(r)) + [r for r in rows[1:] if r[0] != 'Active']
    for score, old, r in sorted(changed, key=lambda t: -t[0]):
        print(f"{score:.2f} (was {old}) {g(r, 'Table'):<6} {g(r, 'Rent/mo'):<6} {g(r, 'Config')[:6]:<6} {g(r, 'Start')[:16]:<16} {g(r, 'Source')[:10]:<10} {g(r, 'Address / Name')[:46]}")
    if '--dry' in sys.argv:
        return
    with open(ROOT / 'pipeline.csv', 'w', encoding='utf-8', newline='') as fh:
        csv.writer(fh).writerows(out)

    # pipeline.md: rebuild the rows for every re-scored lead from the CSV (it carries all columns for both tables)
    links = {g(r, 'Link') for _, _, r in changed}
    p = ROOT / 'pipeline.md'
    lines = [l for l in p.read_text(encoding='utf-8').splitlines() if not (l.startswith('|') and any(k and f']({k})' in l for k in links))]
    cc = lambda r: re.sub(r'^(\d+ min)', r'**\1**', g(r, 'Commute').replace(' (MTA timetable)', '').replace(' VERIFIED MTA timetable', '')) + ' ✅v MTA timetable'
    arow = lambda r: (f"| {g(r, 'Address / Name')} | {g(r, 'Config')} | {g(r, 'Track')} | {g(r, 'Score')} | {g(r, 'Rent/mo')} | {g(r, 'Start') or '—'} | {g(r, 'End') or '—'} | "
                      f"{g(r, 'Neighborhood')} | {cc(r)} | {g(r, 'Source')} | {g(r, 'Posted')} | {g(r, 'Found')} | {g(r, 'Status')} | {g(r, 'Last Update')} | "
                      f"[link]({g(r, 'Link')}) | [detail]({g(r, 'Detail')}) | {g(r, 'Notes')} |")
    crow = lambda r: (f"| {g(r, 'Address / Name')} | {g(r, 'Config')} | {g(r, 'Track')} | {g(r, 'Score')} | {g(r, 'Status')} | {g(r, 'Last Update')} | {g(r, 'Posted')} | "
                      f"[link]({g(r, 'Link')}) | [detail]({g(r, 'Detail')}) | {g(r, 'Rent/mo')}, {g(r, 'Neighborhood')}, {g(r, 'Commute')}, start {g(r, 'Start') or 'not stated'}, "
                      f"ends {g(r, 'End') or 'not stated'} ({g(r, 'Source')}). {g(r, 'Notes')} |")
    # 2026-11-26: every Active row is rebuilt from the CSV (they already matched, 82 of 83), so a new column reaches all rows.
    # The hand-kept 'My current place' row stays as written.
    a, c = lines.index('## Active'), lines.index('## Closed')
    keep = [l for l in lines[a:c] if l.startswith('|') and not l.startswith('| Address') and not l.startswith('|---')]
    pk = [l for l in keep if 'MY PICK' in l]
    new_act = [arow(r) for r in out[1:] if r[0] == 'Active' and 'My current place' not in g(r, 'Address / Name')]
    first = next(i for i in range(a, c) if lines[i].startswith('|---')) + 1
    last = max(i for i in range(a, c) if lines[i].startswith('|'))
    lines[first:last + 1] = pk + sorted(new_act, key=lambda l: -float(l.split('|')[4]))
    c = lines.index('## Closed')
    sep = next(i for i in range(c, len(lines)) if lines[i].startswith('|---'))
    lines[sep + 1:sep + 1] = [crow(r) for s_, _, r in sorted(changed, key=lambda t: -t[0]) if r[0] == 'Closed']
    p.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(f'{len(changed)} leads re-scored; {sum(1 for _, _, r in changed if r[0] == "Active")} active')


if __name__ == '__main__':
    main()
