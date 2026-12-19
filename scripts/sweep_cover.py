"""Coverage tracking + gap filling for feb_sweep.py's own scrapers (Craigslist, June Homes, Listings Project, Avalon,
Airbnb, and since 12/06 Nooklyn, TF Cornerstone, Two Trees), the same idea as cell 4c in the Chrome notebooks (user, 2026-11-30: "check we hit all areas, then hit the ones
that weren't").

Each source splits its work into units (a search page, a listing page, an Avalon building, an Airbnb area). Every unit
is written to scripts/sweep_cache/<mmdd>_<source>.jsonl as soon as it finishes: ok (with its rows), empty, or failed.
- A normal run fetches everything fresh and records each unit.
- At the end, coverage_report() lists per source what was fetched, what came back empty and what failed or was never
  reached (e.g. the source crashed half way).
- `python feb_sweep.py --fill-gaps` (same --sources / --tag) re-uses today's finished units and fetches ONLY the failed
  or missing ones, then rebuilds the shortlist from the full set.
It also checks the Chrome notebooks' own progress files, so the sweep warns when StreetEasy / Zillow / LeaseBreak
didn't cover every area today (run that notebook's 4c / 3b).
"""
import ast
import datetime as dt
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
CACHE_DIR = HERE / 'sweep_cache'
REUSE = {'on': False}          # set by feb_sweep --fill-gaps
_CACHES = {}


def _enc(o):
    if isinstance(o, (dt.date, dt.datetime)):
        return {'__date__': o.isoformat()}
    raise TypeError(type(o).__name__)


def _dec(d):
    if '__date__' in d and len(d) == 1:
        v = d['__date__']
        return dt.datetime.fromisoformat(v) if 'T' in v else dt.date.fromisoformat(v)
    if isinstance(d.get('latlon'), list):
        d['latlon'] = tuple(d['latlon'])
    return d


class UnitCache:
    """Today's units of work for one source. get() returns cached rows only in --fill-gaps mode."""

    def __init__(self, source, label=None):
        self.source, self.label = source, label or source
        self.path = CACHE_DIR / f'{dt.date.today():%m%d}_{source}.jsonl'
        self.units, self.expected, self.order = {}, [], []
        if REUSE['on'] and self.path.exists():
            for line in self.path.read_text(encoding='utf-8').splitlines():
                if line.strip():
                    u = json.loads(line, object_hook=_dec)
                    self.units[u['key']] = u          # the last record for a key wins (a retry that worked)
        else:
            CACHE_DIR.mkdir(exist_ok=True)
            self.path.write_text('', encoding='utf-8')   # a normal run starts today's record fresh
        self.reused = 0
        _CACHES[source] = self

    def expect(self, keys):
        """Units this source should cover (known up front), so a crash shows what was never reached."""
        for k in keys:
            if k not in self.expected:
                self.expected.append(k)

    def get(self, key):
        u = self.units.get(key)
        if REUSE['on'] and u and u['status'] in ('ok', 'empty'):
            self.reused += 1
            self.order.append(key)
            return u['rows']
        return None

    def _write(self, rec):
        self.units[rec['key']] = rec
        self.order.append(rec['key'])
        with self.path.open('a', encoding='utf-8') as fh:
            fh.write(json.dumps(rec, default=_enc) + '\n')

    def put(self, key, rows):
        self._write({'key': key, 'status': 'ok' if rows else 'empty', 'rows': rows})
        return rows

    def fail(self, key, err):
        self._write({'key': key, 'status': 'failed', 'rows': [], 'error': f'{type(err).__name__}: {str(err)[:120]}'})

    def summary(self):
        st = {}
        for k, u in self.units.items():
            st.setdefault(u['status'], []).append(k)
        missing = [k for k in self.expected if k not in self.units]
        return st, missing


def coverage_report(out=print):
    """Print what every scraper covered this run. Returns the number of failed + missing units."""
    gaps = 0
    out('\nCOVERAGE (sweep scrapers; cache in scripts/sweep_cache/):')
    for name, c in _CACHES.items():
        st, missing = c.summary()
        ok, empty, failed = (len(st.get(s, [])) for s in ('ok', 'empty', 'failed'))
        total = ok + empty + failed + len(missing)
        line = f'  {c.label:<18} {ok + empty}/{total} units fetched'
        if c.reused:
            line += f' ({c.reused} re-used from earlier today)'
        if empty:
            line += f', {empty} empty (end of results, or nothing that fits)'
        if failed:
            line += f', {failed} FAILED: ' + ', '.join(st['failed'][:6]) + (' ...' if failed > 6 else '')
        if missing:
            line += f', {len(missing)} NEVER REACHED: ' + ', '.join(missing[:6]) + (' ...' if len(missing) > 6 else '')
        out(line)
        gaps += failed + len(missing)
    return gaps


# ---------- the Chrome notebooks' own coverage (read-only) ----------

def _nb_assign(nb, name):
    """The AST value assigned to `name` in a notebook's code cells, or None."""
    try:
        cells = json.loads((HERE / nb).read_text(encoding='utf-8'))['cells']
    except Exception:
        return None
    for c in cells:
        if c['cell_type'] != 'code':
            continue
        try:
            tree = ast.parse(''.join(c['source']))
        except SyntaxError:
            continue
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(getattr(t, 'id', None) == name for t in node.targets):
                return node.value
    return None


def _done_units(progress_file):
    if not progress_file.exists():
        return None
    return {ln.split('\t')[0].strip() for ln in progress_file.read_text(encoding='utf-8').splitlines()
            if ln.strip() and '@' not in ln.split('\t')[0]}


def notebook_coverage(sources, out=print):
    """For the CSV sources in this run, compare today's notebook progress with the notebook's own area/search list."""
    day = f'{dt.date.today():%m%d}'
    checks = []
    if 'secsv' in sources:
        v = _nb_assign('streeteasy_via_my_chrome.ipynb', 'AREAS')
        want = ast.literal_eval(v) if v is not None else None
        checks.append(('StreetEasy notebook', 'cell 4c', want, HERE / f'listings_streeteasy_{day}.areas.txt'))
    if 'zcsv' in sources:
        v = _nb_assign('zillow_via_my_chrome.ipynb', 'SEARCHES')
        want = [k.value for k in v.keys] if isinstance(v, ast.Dict) else None
        checks.append(('Zillow notebook', 'cell 4c', want, HERE / f'listings_zillow_{day}.searches.txt'))
    if 'lbcsv' in sources:
        b, s = _nb_assign('leasebreak_scrape_via_my_chrome.ipynb', 'BOROUGHS'), _nb_assign('leasebreak_scrape_via_my_chrome.ipynb', 'SIZES')
        try:
            want = [f'{bv} {sv}' for bv in ast.literal_eval(b).values() for sv in ast.literal_eval(s).values()]
        except Exception:
            want = None
        checks.append(('LeaseBreak notebook', 'cell 3b', want, HERE / f'listings_leasebreak_{day}.progress.txt'))
    gaps = 0
    for label, cell, want, prog in checks:
        done = _done_units(prog)
        if done is None:
            out(f'  {label:<18} no progress file for today ({prog.name}): not run today, or run with the pre-11/30 '
                'notebook code, so coverage is unknown')
            continue
        if not want:
            out(f'  {label:<18} {len(done)} areas/searches finished today (could not read the notebook\'s list)')
            continue
        missing = [w for w in want if w not in done]
        if missing:
            gaps += len(missing)
            out(f'  {label:<18} {len(want) - len(missing)}/{len(want)} covered today; NOT YET: {", ".join(missing[:8])}'
                f'{" ..." if len(missing) > 8 else ""}  -> run the notebook\'s {cell}')
        else:
            out(f'  {label:<18} {len(want)}/{len(want)} covered today')
    return gaps
