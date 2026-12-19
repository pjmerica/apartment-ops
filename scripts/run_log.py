"""How long each step of the daily run takes (the user, 2026-12-19: "lets start tracking how long everything takes now and document it").

    python scripts/run_log.py                  # read tonight's notebook runs from their files, then print the summary
    python scripts/run_log.py --days 30        # summary over a longer window (default 14 days)
    python scripts/run_log.py --notebooks 1217 # (re)read one day's notebook runs only

Every timed step is one row of scripts/run_times.csv: date, step, started, ended, minutes, active_minutes, units, detail.
- Scripts time themselves: feb_sweep.py (each source's fetch, each later step, the whole run), score_new.py (and its parts),
  match_zillow.py.
- Every run in the user's Chrome (all three notebooks, still_available.py = StreetEasy cell 6, zillow_status.py = Zillow cell 5)
  is timed by chrome_pace.py since 12/19: one 'chrome <run>' row that splits the run into loading, settling, human-pace
  pauses, waiting on checks and reading, plus one row per page in page_times.csv.
- Before that, the notebook runs were read from the files they leave ('notebook <step>' rows, still read each night):
    StreetEasy search (4b/4c)     listings_streeteasy_<mmdd>.areas.txt   created at the first finished page, written at each one after
    StreetEasy detail (cell 5)    streeteasy_pages/*.txt                 one file per page, its time = when the page was read
    StreetEasy rented (cell 6)    streeteasy_pages/checked/*__<date>.txt one file per page
    Zillow search (4b/4c)         listings_zillow_<mmdd>.searches.txt    like the StreetEasy areas file
    Zillow still-up (cell 5)      zillow_pages/*__<date>.txt             one file per page
    LeaseBreak search             listings_leasebreak_<mmdd>.progress.txt
  minutes = first to last saved page, so the first page's own load (~30 s) is missing. For the page-per-file steps,
  active_minutes leaves out any gap over BREAK minutes between pages (a stopped run picked up later); a Press & Hold wait
  shorter than that stays in, because it's part of what the run costs.
"""
import argparse, csv, datetime as dt, os, statistics, sys, threading, time
from contextlib import contextmanager
from pathlib import Path

S = Path(__file__).resolve().parent
LOG = S / 'run_times.csv'
FIELDS = ['date', 'step', 'started', 'ended', 'minutes', 'active_minutes', 'units', 'detail']
BREAK = 10          # minutes: a longer gap between two saved pages is a break, not run time
_lock = threading.Lock()
_fmt = lambda t: dt.datetime.fromtimestamp(t).strftime('%Y-%m-%d %H:%M:%S') if t else ''


def _rows():
    return list(csv.DictReader(open(LOG, encoding='utf-8'))) if LOG.exists() else []


def _write(rows):
    tmp = LOG.with_suffix('.tmp')
    with tmp.open('w', encoding='utf-8', newline='') as fh:
        w = csv.DictWriter(fh, FIELDS)
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, LOG)


def record(step, t0, t1=None, units='', detail='', active=None, date=None):
    """One finished step. t0 / t1 are time.time() values; t1 defaults to now. Never raises: timing must not break a run."""
    try:
        t1 = time.time() if t1 is None else t1
        row = {'date': date or dt.date.fromtimestamp(t0 or t1).isoformat(), 'step': step, 'started': _fmt(t0), 'ended': _fmt(t1),
               'minutes': f'{(t1 - t0) / 60:.1f}' if t0 else '', 'active_minutes': '' if active is None else f'{active:.1f}',
               'units': str(units), 'detail': detail}
        with _lock:
            new = not LOG.exists()
            with LOG.open('a', encoding='utf-8', newline='') as fh:
                w = csv.DictWriter(fh, FIELDS)
                if new:
                    w.writeheader()
                w.writerow(row)
    except Exception as e:
        print(f'run_log: could not record {step!r} ({type(e).__name__}: {e})', file=sys.stderr)


@contextmanager
def timed(step, detail=''):
    """with timed('score'): ...  -> one row when the block ends (also when it fails)."""
    t0 = time.time()
    try:
        yield
    finally:
        record(step, t0, detail=detail)


# ------------------------------------------------------------------ notebook runs, read from their files
def _span(paths):
    """(start, end, active minutes, pages) from one-file-per-page saves."""
    ts = sorted(p.stat().st_mtime for p in paths)
    if not ts:
        return None
    active = sum(b - a for a, b in zip(ts, ts[1:]) if b - a <= BREAK * 60) / 60
    return ts[0], ts[-1], active, len(ts)


def _progress(path):
    """(start, end, pages) from an appended progress file: created at the first finished page, written at the last."""
    if not path.exists():
        return None
    s = path.stat()
    lines = [ln for ln in path.read_text(encoding='utf-8', errors='ignore').splitlines() if '@' in ln.split('\t')[0]]
    return s.st_ctime, s.st_mtime, len(lines)


def notebook_runs(mmdd):
    """Rows for one day's notebook runs (the day in the files' names). Replaces that day's earlier notebook rows."""
    year = dt.date.today().year if int(mmdd[:2]) <= dt.date.today().month else dt.date.today().year - 1
    day = dt.date(year, int(mmdd[:2]), int(mmdd[2:]))
    ymd = f'{day:%Y%m%d}'
    out = []
    for step, path, what in [('notebook StreetEasy search', S / f'listings_streeteasy_{mmdd}.areas.txt', 'area pages'),
                             ('notebook Zillow search', S / f'listings_zillow_{mmdd}.searches.txt', 'search pages'),
                             ('notebook LeaseBreak search', S / f'listings_leasebreak_{mmdd}.progress.txt', 'search pages')]:
        p = _progress(path)
        if p:
            out.append((step, p[0], p[1], None, p[2], f'{what}; from the first finished page to the last (first load not counted)'))
    detail = [f for f in (S / 'streeteasy_pages').glob('*.txt') if dt.date.fromtimestamp(f.stat().st_mtime) == day]
    for step, files, what in [('notebook StreetEasy detail pages (cell 5)', detail, 'listing pages'),
                              ('notebook StreetEasy rented check (cell 6)', list((S / 'streeteasy_pages' / 'checked').glob(f'*__{ymd}.txt')), 'listing pages'),
                              ('notebook Zillow still-up check (cell 5)', list((S / 'zillow_pages').glob(f'*__{ymd}.txt')), 'listing pages')]:
        sp = _span(files)
        if sp:
            out.append((step, sp[0], sp[1], sp[2], sp[3], f'{what}; active = gaps over {BREAK} min left out'))
    rows = [r for r in _rows() if not (r['step'].startswith('notebook ') and r['date'] == day.isoformat())]
    for step, t0, t1, active, n, why in out:
        rows.append({'date': day.isoformat(), 'step': step, 'started': _fmt(t0), 'ended': _fmt(t1), 'minutes': f'{(t1 - t0) / 60:.1f}',
                     'active_minutes': '' if active is None else f'{active:.1f}', 'units': str(n), 'detail': why})
    rows.sort(key=lambda r: (r['date'], r['started'] or r['ended']))
    _write(rows)
    return len(out)


# ------------------------------------------------------------------ summary
def summary(days=14):
    rows = [r for r in _rows() if r['date'] >= (dt.date.today() - dt.timedelta(days=days)).isoformat()]
    if not rows:
        print('no timings recorded yet')
        return
    mins = lambda r: float(r['active_minutes'] or r['minutes'] or 0)
    steps = {}
    for r in rows:
        steps.setdefault(r['step'], []).append(r)
    print(f"{'step':<48} {'runs':>4} {'last':>6} {'typical':>8}  last run")
    for step in sorted(steps, key=lambda s: (not s.startswith(('notebook', 'chrome')), s.startswith('sweep'), s)):
        rs = sorted(steps[step], key=lambda r: r['started'] or r['ended'])
        last = rs[-1]
        print(f"{step[:48]:<48} {len(rs):>4} {mins(last):>5.1f}m {statistics.median(mins(r) for r in rs):>7.1f}m  "
              f"{last['date']} {last['units'] + ' ' if last['units'] else ''}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--days', type=int, default=14)
    ap.add_argument('--notebooks', metavar='MMDD', help="read this day's notebook runs only")
    a = ap.parse_args()
    if a.notebooks:
        print(f'{notebook_runs(a.notebooks)} notebook runs read for {a.notebooks}')
        return
    for back in (1, 0):                                  # a run that starts in the evening often ends after midnight
        notebook_runs(f'{dt.date.today() - dt.timedelta(days=back):%m%d}')
    summary(a.days)


if __name__ == '__main__':
    main()
