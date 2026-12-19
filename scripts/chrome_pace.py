"""Shared helpers for the notebooks that read pages in the user's own Chrome (StreetEasy, Zillow, LeaseBreak).

Added 2026-11-30, after a StreetEasy run stopped on a Press & Hold and the only way to get the rest was to re-run.

What this gives each notebook:
- open_page(): opens a page. If the site's bot check shows, it beeps and waits for as long as it takes you to clear it
  in the Chrome window (no 5-minute cut-off), then opens the same page again, as a person would, and carries on.
  It never touches, solves or works around a check. If a check shows on CHECK_LIMIT page loads in a row, it stops:
  the site has flagged the session, and pushing on risks the connection being flagged for normal browsing too.
- DaySaver: today's CSV is rewritten after every page, so a stop, an error or a kernel crash loses nothing.
- Progress: every finished page and area/search is written down, so re-running the cell picks up at the exact page.
- run_in_thread(): the Windows/Jupyter worker-thread fix. The stop button ends the run cleanly after the current page
  (before this, stopping the cell left the worker thread still browsing in the background).
- Timing (2026-12-19, the user: "start tracking how long everything takes"): every page opened is a row of page_times.csv
  (load seconds, seconds waiting on a check), and every run ends with one row in run_times.csv ('chrome <run>') that splits
  its time into loading, settling, human-pace pauses, waiting on checks and reading. Timing never stops a run.
"""
import csv
import os
import random
import sys
import threading
import time
import traceback
from pathlib import Path

STOP = threading.Event()
CHECK_LIMIT = 3            # a check on this many page loads in a row = flagged session: stop for the day
REMIND_EVERY = 120         # seconds between reminder beeps while waiting for you
LOAD_LIMIT = 3             # this many pages in a row that won't load = something is wrong with the window: stop, don't burn through the list
_state = {'checks_in_a_row': 0, 'errors_in_a_row': 0}
_stats = {}                # this run's time split; reset by run_in_thread, written to run_times.csv when the run ends
PAGE_LOG = Path(__file__).with_name('page_times.csv')
# which run this is, from the file its DaySaver / Progress writes (the notebooks needed no change)
LABELS = [('listings_streeteasy_detail_', 'StreetEasy detail pages (cell 5)'), ('listings_streeteasy_', 'StreetEasy search'),
          ('listings_zillow_', 'Zillow search'), ('listings_leasebreak', 'LeaseBreak search'),
          ('se_status_', 'StreetEasy rented check (cell 6)'), ('z_status_', 'Zillow still-up check (cell 5)')]


def _add(key, v):
    _stats[key] = _stats.get(key, 0) + v


def _label(fn, args):
    for a in args:
        p = getattr(a, 'path', None)
        if p is not None:
            name = Path(p).name
            return next((lab for pre, lab in LABELS if name.startswith(pre)), name)
    return getattr(fn, '__name__', 'run')


def _page_row(where, load, wait, checks):
    try:
        new = not PAGE_LOG.exists()
        with PAGE_LOG.open('a', newline='', encoding='utf-8') as fh:
            w = csv.writer(fh)
            if new:
                w.writerow(['date', 'time', 'run', 'page', 'load_s', 'check_wait_s', 'checks'])
            now = time.localtime()
            w.writerow([time.strftime('%Y-%m-%d', now), time.strftime('%H:%M:%S', now), _stats.get('label', ''), where,
                        f'{load:.1f}', f'{wait:.0f}', checks])
    except Exception:
        pass


def _record_run():
    """One run_times.csv row for the run that just ended: where its time went."""
    s = _stats
    if not s.get('pages') and not s.get('checks'):
        return
    try:
        import run_log
        total = time.time() - s['t0']
        reading = max(0.0, total - s.get('load', 0) - s.get('settle', 0) - s.get('pause', 0) - s.get('check_wait', 0))
        m = lambda k: f"{s.get(k, 0) / 60:.1f}"
        run_log.record(f"chrome {s['label']}", s['t0'], units=f"{s['pages']} pages",
                       active=(total - s.get('check_wait', 0)) / 60,
                       detail=f"loading {m('load')} min, settling {m('settle')}, human-pace pauses {m('pause')}, "
                              f"{s.get('checks', 0)} checks waited on {m('check_wait')}, reading/scrolling {reading / 60:.1f}; "
                              'active = minus the check waits')
    except Exception as e:
        print(f'    (run time not recorded: {type(e).__name__})', flush=True)


class StopRun(Exception):
    """The run should end now (stop button, or the check keeps coming back). Everything read so far is already saved."""


def beep():
    try:
        import winsound
        winsound.Beep(880, 400)
        winsound.Beep(660, 400)
    except Exception:
        pass


def wait_until_cleared(page, showing, where):
    """Block until showing(page) is False on two polls in a row. Returns False if the stop button was pressed."""
    print(f'\n>>> {where}: the site wants a check (Press & Hold / "verify you are human"). Clear it in the Chrome window.'
          '\n    Waiting until you do (no time limit). The stop button ends the run; everything read so far is saved.', flush=True)
    beep()
    t0 = last = time.time()
    clear_polls = 0
    while clear_polls < 2:
        if STOP.is_set():
            return False
        time.sleep(2)
        clear_polls = clear_polls + 1 if not showing(page) else 0
        if time.time() - last > REMIND_EVERY:
            beep()
            last = time.time()
            print(f'    still waiting for the check to be cleared ({int(time.time() - t0) // 60} min)', flush=True)
    print('    cleared: opening the same page again and carrying on', flush=True)
    return True


def _goto(page, url, where, timeout):
    """page.goto(url), plus two lessons from 2026-12-16, when all 64 areas failed at once with just "load error: Error".
    - The signed-in tab's main frame id differed from its tab id (Chrome 159; what causes it isn't known, a preloaded page alone
      doesn't). Playwright assumes they match, shows such a tab with an empty address, and fails every call with "Frame has been
      detached". The run moves to a new tab in the same window.
    - The notebooks print only the error's type, so the message is printed here. LOAD_LIMIT failures in a row end the run."""
    try:
        try:
            resp = page.goto(url, wait_until='domcontentloaded', timeout=timeout)
        except Exception as e:
            if 'Frame has been detached' not in str(e) and page.url:
                raise
            print(f'    {where}: this Chrome tab can not be controlled. Carrying on in a new tab.', flush=True)
            page._impl_obj = page.context.new_page()._impl_obj        # the caller keeps using the same `page`
            resp = page.goto(url, wait_until='domcontentloaded', timeout=timeout)
    except Exception as e:
        _state['errors_in_a_row'] += 1
        print(f"    {where}: {(str(e).strip() or type(e).__name__).splitlines()[0][:200]}", flush=True)
        if _state['errors_in_a_row'] >= LOAD_LIMIT:
            raise StopRun(f'{LOAD_LIMIT} pages in a row would not load (the reason is printed above), so something is wrong with the '
                          'Chrome window or the connection') from e
        raise
    _state['errors_in_a_row'] = 0
    return resp


def open_page(page, url, showing, where, settle_s=4, timeout=60000):
    """page.goto(url), handling the bot check as described at the top. Returns the HTTP response.
    Raises StopRun on the stop button or when the check keeps coming back; other load errors propagate."""
    load = wait = 0.0
    checks = 0
    while True:
        if STOP.is_set():
            raise StopRun('stop button pressed')
        t = time.time()
        resp = _goto(page, url, where, timeout)
        load += time.time() - t
        _add('load', time.time() - t)
        time.sleep(settle_s)
        _add('settle', settle_s)
        if not showing(page):
            _state['checks_in_a_row'] = 0
            _add('pages', 1)
            _page_row(where, load, wait, checks)
            return resp
        _state['checks_in_a_row'] += 1
        checks += 1
        _add('checks', 1)
        if _state['checks_in_a_row'] >= CHECK_LIMIT:
            raise StopRun(f'the check showed on {CHECK_LIMIT} page loads in a row, so the site has flagged this session. '
                          'Stop for today and try again tomorrow')
        t = time.time()
        cleared = wait_until_cleared(page, showing, where)
        if cleared:
            time.sleep(3)  # let the unlocked page finish loading before we open it again
        wait += time.time() - t
        _add('check_wait', time.time() - t)
        if not cleared:
            raise StopRun('stop button pressed')


def pause(rng):
    """Human-pace sleep between pages; returns early when the stop button is pressed."""
    t0 = time.time()
    end = t0 + random.uniform(*rng)
    while time.time() < end and not STOP.is_set():
        time.sleep(0.5)
    _add('pause', time.time() - t0)


def settle(call, tries=3, wait=3):
    """Run a page read; if the page is mid-navigation (e.g. right after a check was cleared), wait and try again."""
    for i in range(tries):
        try:
            return call()
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(wait)


def run_in_thread(fn, *args, **kw):
    """Run a sync-Playwright function in a worker thread (Playwright's event loop must stay off Jupyter's on Windows).
    The stop button sets STOP; the worker finishes the page it is on, and its rows are already saved."""
    STOP.clear()
    _state['checks_in_a_row'] = _state['errors_in_a_row'] = 0
    _stats.clear()
    _stats.update(label=_label(fn, args), t0=time.time())
    box, done = {}, threading.Event()

    def worker():
        try:
            import asyncio
            if sys.platform.startswith('win'):
                asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
                asyncio.set_event_loop(asyncio.ProactorEventLoop())
            box['ok'] = fn(*args, **kw)
        except BaseException as e:
            traceback.print_exc()
            if 'connect_over_cdp' in str(e) and 'Timeout' in str(e):
                # 12/19: three frozen background tabs (old LeaseBreak / Zillow / StreetEasy) made every connect time out
                print('\n>>> Could not attach to Chrome. Usually an old tab in the debug window has frozen: close the old '
                      'StreetEasy / Zillow / LeaseBreak tabs (keep one open), then run the cell again.', flush=True)
            box['err'] = e
        finally:
            done.set()

    threading.Thread(target=worker, daemon=True).start()
    # Wait on an Event, not Thread.join(): a KeyboardInterrupt inside join() can leave the thread looking finished
    # while it is still browsing (seen in testing 2026-11-30), and the cell would end with the worker still running.
    try:
        while not done.wait(0.5):
            pass
    except KeyboardInterrupt:
        print('\nstop button: finishing the current page, then stopping (everything read so far is saved) ...', flush=True)
        STOP.set()
        if not done.wait(120):
            print('    still waiting on a slow page load; it stops by itself after that page (nothing is lost)', flush=True)
    _record_run()
    if 'err' in box:
        raise box['err']
    return box.get('ok')


class DaySaver:
    """Keeps a CSV on disk current: rows are added (deduped by key) and the file is rewritten after every page.
    Writes go to <name>.tmp first and then replace the file, so a crash mid-write can't leave a half-written CSV."""

    def __init__(self, path, fields, key=lambda r: r['link'], fresh=False):
        self.path, self.fields, self.key = Path(path), fields, key
        self.rows = [] if fresh or not self.path.exists() else list(csv.DictReader(self.path.open(encoding='utf-8')))
        self.index = {key(r): i for i, r in enumerate(self.rows)}

    def add(self, rows, replace=False):
        """Add rows and save. replace=True overwrites an existing row with the same key (a fresher read of the page)."""
        added = 0
        for r in rows:
            k = self.key(r)
            if k in self.index:
                if replace:
                    self.rows[self.index[k]] = r
                continue
            self.index[k] = len(self.rows)
            self.rows.append(r)
            added += 1
        self.save()
        return added

    def save(self):
        tmp = self.path.with_name(self.path.name + '.tmp')
        with tmp.open('w', newline='', encoding='utf-8') as fh:
            w = csv.DictWriter(fh, fieldnames=self.fields, extrasaction='ignore')
            w.writeheader()
            w.writerows(self.rows)
        for _ in range(5):
            try:
                os.replace(tmp, self.path)
                return
            except PermissionError:      # the CSV is open in Excel or similar
                time.sleep(1)
        print(f'    could not replace {self.path.name} (open in another program?); the rows are safe in {tmp.name}', flush=True)


class Progress:
    """Finished units of work, one per line ('item' or 'item<TAB>value'), appended as they finish so a re-run skips them.
    Items: an area/search name when it is fully done, and 'name@N' for each finished results page."""

    def __init__(self, path):
        self.path = Path(path)
        self.items = {}
        if self.path.exists():
            for line in self.path.read_text(encoding='utf-8').splitlines():
                if line.strip():
                    k, _, v = line.partition('\t')
                    self.items[k.strip()] = v.strip()

    def __contains__(self, item):
        return item in self.items

    def get(self, item, default=''):
        return self.items.get(item, default)

    def mark(self, item, value=''):
        self.items[item] = str(value)
        with self.path.open('a', encoding='utf-8') as fh:
            fh.write(f'{item}\t{value}\n' if str(value) else f'{item}\n')
