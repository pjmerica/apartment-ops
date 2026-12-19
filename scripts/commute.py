"""Door-to-door weekday-AM commute to WORK (set below), computed from the real MTA subway schedule.

Replaces "estimate the route" with an actual routing run:
  - geocodes the address with NYC Planning's free GeoSearch API (no key),
  - walks to every station within ~1.3 km (haversine x 1.3 grid detour, 80 m/min, +2 min street-to-platform),
  - routes over the MTA GTFS static timetable (connection-scan, real transfers.txt times),
  - walks from the arrival station to WORK,
  - repeats for a door departure every 5 min from 8:00 to 8:55 and reports median / worst (waits included).

Usage:
    python scripts/commute.py "505 State St, Brooklyn" "Lefferts Pl & St James Pl, Brooklyn"
    python scripts/commute.py 40.6834,-73.9605          # raw lat,lon also works
The GTFS feed is downloaded once to scripts/.gtfs/ (git-ignored); delete it to refresh (MTA updates quarterly).
Finished routes are kept in scripts/.gtfs/routes.json by exact lat/lon (2026-12-15), so a listing seen in an earlier sweep
isn't routed again. The file resets itself when the timetable or anything in this script (WORK included) changes.
"""
import atexit, bisect, csv, hashlib, io, json, math, os, pickle, re, statistics, sys, urllib.parse, urllib.request, zipfile
from pathlib import Path

GTFS_URL = 'http://web.mta.info/developers/data/nyct/subway/google_transit.zip'
CACHE = Path(__file__).parent / '.gtfs'
WORK = (40.712772, -74.006058)   # YOUR work/school address as (lat, lon). Example: NYC City Hall. Look yours up with
                                  # https://geosearch.planninglabs.nyc/v2/search?text=<address> (coordinates are lon, lat)
WALK_M_PER_MIN, DETOUR, ACCESS_MIN = 80, 1.3, 2
MAX_WALK_M = 1300
DEPARTURES = [8 * 3600 + m * 60 for m in range(0, 60, 5)]   # leave the door 8:00..8:55


def dist_m(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))


def walk_s(a, b):
    return dist_m(a, b) * DETOUR / WALK_M_PER_MIN * 60


def secs(t):
    h, m, s = map(int, t.split(':'))
    return h * 3600 + m * 60 + s


def load():
    pkl = CACHE / 'network.pkl'
    if pkl.exists():
        return pickle.loads(pkl.read_bytes())
    CACHE.mkdir(exist_ok=True)
    zpath = CACHE / 'subway.zip'
    if not zpath.exists():
        print('downloading MTA GTFS ...', file=sys.stderr)
        urllib.request.urlretrieve(GTFS_URL, zpath)
    z = zipfile.ZipFile(zpath)
    rd = lambda n: csv.DictReader(io.TextIOWrapper(z.open(n), encoding='utf-8-sig'))
    stops, parent = {}, {}
    for r in rd('stops.txt'):
        if r['location_type'] == '1':
            stops[r['stop_id']] = (r['stop_name'], float(r['stop_lat']), float(r['stop_lon']))
        parent[r['stop_id']] = r['parent_station'] or r['stop_id']
    # weekday service = runs Mon-Fri and isn't a holiday variant (MTA names it "Weekday" today; don't depend on that)
    weekday = {r['service_id'] for r in rd('calendar.txt')
               if all(r[d] == '1' for d in ('monday', 'tuesday', 'wednesday', 'thursday', 'friday')) and '-H-' not in r['service_id']}
    route = {r['trip_id']: r['route_id'] for r in rd('trips.txt') if r['service_id'] in weekday}
    if not route:
        sys.exit(f'commute.py: no weekday service found in {zpath} — inspect calendar.txt')
    xfer = {}
    for r in rd('transfers.txt'):
        xfer.setdefault(r['from_stop_id'], []).append((r['to_stop_id'], int(r['min_transfer_time'] or 0)))
    conns, prev = [], None
    for r in rd('stop_times.txt'):
        trip = r['trip_id']
        if trip not in route:
            prev = None
            continue
        cur = (trip, parent[r['stop_id']], secs(r['arrival_time']), secs(r['departure_time']))
        if prev and prev[0] == trip and 7 * 3600 <= prev[3] <= 11 * 3600:
            conns.append((prev[3], cur[2], prev[1], cur[1], trip))
        prev = cur
    conns.sort()
    net = {'stops': stops, 'route': route, 'xfer': xfer, 'conns': conns}
    pkl.write_bytes(pickle.dumps(net))
    return net


def walkable(net, point):
    """{station id: walking seconds} for every station within MAX_WALK_M of a point. Kept for the last point asked about
    (commute() routes 12 departures from one address) and for WORK."""
    memo = net.setdefault('_walkable', {})
    if point not in memo:
        for k in [k for k in memo if k != WORK]:
            del memo[k]
        memo[point] = {sid: walk_s(point, (la, lo)) for sid, (_, la, lo) in net['stops'].items() if dist_m(point, (la, lo)) <= MAX_WALK_M}
    return memo[point]


def route_once(net, origin, t0):
    """Connection scan from `origin` leaving at t0. Returns (arrival_at_work_s, legs)."""
    stops, xfer, routes = net['stops'], net['xfer'], net['route']
    board, label, on_trip = {}, {}, {}
    finals = walkable(net, WORK)
    for sid, w in walkable(net, origin).items():
        board[sid] = t0 + w + ACCESS_MIN * 60
        label[sid] = ('walk-in', None, t0)
    best, arrive = float('inf'), {}
    # 2026-12-15: conns is sorted by departure, so start at the first train leaving at or after t0 (nothing earlier can be
    # boarded) instead of reading every train since 7:00
    conns = net['conns']
    if '_deps' not in net:
        net['_deps'] = [c[0] for c in conns]
    for i in range(bisect.bisect_left(net['_deps'], t0), len(conns)):
        dep, arr, a, b, trip = conns[i]
        if dep > best:
            break
        if trip not in on_trip:
            if board.get(a, float('inf')) > dep:
                continue
            on_trip[trip] = (a, label[a])
        elif label.get(a, ('',))[0] == 'walk-in' and board[a] <= dep:
            on_trip[trip] = (a, label[a])   # same train, closer walk-in station: board here instead
        if arr < arrive.get(b, float('inf')):
            arrive[b] = arr
            lab = ('ride', trip, on_trip[trip])
            for to, m in xfer.get(b, [(b, 180)]):
                if arr + m < board.get(to, float('inf')):
                    board[to] = arr + m
                    label[to] = lab if to == b else ('xfer', b, lab)
            label.setdefault(b, lab)
            if b in finals and arr + finals[b] + 60 < best:
                best, best_stop, best_lab = arr + finals[b] + 60, b, lab
    if best == float('inf'):
        return None, []
    legs, lab, stop = [], best_lab, best_stop
    while lab and lab[0] != 'walk-in':
        if lab[0] == 'xfer':
            lab = lab[2]
            continue
        _, trip, (from_stop, prev_lab) = lab
        legs.append(f"{routes[trip]} {stops[from_stop][0]}->{stops[stop][0]}")
        stop, lab = from_stop, prev_lab
    return best, list(reversed(legs))


ABBR = {'st': 'Street', 'ave': 'Avenue', 'av': 'Avenue', 'pl': 'Place', 'blvd': 'Boulevard', 'dr': 'Drive',
        'rd': 'Road', 'pkwy': 'Parkway', 'ter': 'Terrace', 'sq': 'Square', 'w': 'West', 'e': 'East',
        'n': 'North', 's': 'South', 'ct': 'Court', 'ln': 'Lane'}
BOROUGH = re.compile(r',\s*(manhattan|brooklyn|queens|bronx|new york|ny|nyc)\b.*$', re.I)


def osm_name(street):
    words = re.sub(r'[.,]', ' ', street).split()
    out = []
    for i, w in enumerate(words):
        lw = w.lower()
        if lw == 'st' and i == 0 and len(words) > 1 and not words[1][0].isdigit():
            out.append('Saint')                       # "St James Pl" -> Saint James Place
        elif lw in ABBR and not (lw in 'nsew' and i == len(words) - 1):
            out.append(ABBR[lw])
        elif re.fullmatch(r'\d+', w):
            n = int(w)
            suf = 'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')
            out.append(f'{n}{suf}')
        else:
            out.append(w.lower().capitalize() if not re.match(r'\d', w) else w.lower())
    return ' '.join(out)


def intersection(q):
    """'Lefferts Pl near St James Pl, Brooklyn' -> lat/lon of the shared OSM node (Overpass API)."""
    parts = re.split(r'\s+(?:&|and|near|at|x|/|by|off)\s+', BOROUGH.sub('', q), flags=re.I)
    if len(parts) != 2:
        return None
    a, b = (re.escape(osm_name(p)) for p in parts)
    oq = f'''[out:json][timeout:25];area["name"="New York"]["admin_level"="5"]->.a;
way(area.a)["highway"]["name"~"^{a}$",i]->.w1;way(area.a)["highway"]["name"~"^{b}$",i]->.w2;node(w.w1)(w.w2);out;'''
    req = urllib.request.Request('https://overpass-api.de/api/interpreter', data=urllib.parse.urlencode({'data': oq}).encode(),
                                 headers={'User-Agent': 'apartment-ops-commute/1.0'})
    try:
        els = json.load(urllib.request.urlopen(req, timeout=60))['elements']
    except Exception:
        return None
    if not els:
        return None
    return (statistics.mean(e['lat'] for e in els), statistics.mean(e['lon'] for e in els))


def geocode(q):
    if ',' in q and all(p.strip().lstrip('-').replace('.', '').isdigit() for p in q.split(',')):
        la, lo = map(float, q.split(','))
        return (la, lo), q
    if not re.match(r'\s*\d', q):                    # no house number -> try it as a cross-street pair first
        pt = intersection(q)
        if pt:
            return pt, q + ' [intersection]'
    url = 'https://geosearch.planninglabs.nyc/v2/search?size=1&text=' + urllib.parse.quote(q)
    f = json.load(urllib.request.urlopen(url, timeout=20))['features']
    if f and f[0]['properties'].get('confidence', 1) >= 0.8:
        lo, la = f[0]['geometry']['coordinates']
        return (la, lo), f[0]['properties'].get('label', q)
    # Intersections / landmarks: fall back to OpenStreetMap Nominatim ("W 72nd St & Columbus Ave" -> "and")
    req = urllib.request.Request('https://nominatim.openstreetmap.org/search?format=json&limit=1&countrycodes=us&q='
                                 + urllib.parse.quote(q.replace('&', 'and') + ', New York City'),
                                 headers={'User-Agent': 'apartment-ops-commute/1.0'})
    n = json.load(urllib.request.urlopen(req, timeout=20))
    if n:
        return (float(n[0]['lat']), float(n[0]['lon'])), n[0]['display_name'][:60] + ' [osm]'
    if f:
        lo, la = f[0]['geometry']['coordinates']
        return (la, lo), f[0]['properties'].get('label', q) + ' [low-confidence]'
    return None, 'not found'


_saved = None       # {'sig': ..., 'routes': {'lat,lon': result}}, loaded on first use


def saved_routes():
    global _saved
    if _saved is None:
        h = hashlib.sha1(Path(__file__).read_bytes())
        pkl = CACHE / 'network.pkl'
        h.update(str((pkl.stat().st_size, pkl.stat().st_mtime_ns) if pkl.exists() else '').encode())
        try:
            _saved = json.loads((CACHE / 'routes.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            _saved = {}
        if _saved.get('sig') != h.hexdigest():
            _saved = {'sig': h.hexdigest(), 'routes': {}}
        n = len(_saved['routes'])
        atexit.register(lambda: len(_saved['routes']) > n and _write_routes())
    return _saved['routes']


def _write_routes():
    tmp = CACHE / f'routes.{os.getpid()}.tmp'
    tmp.write_text(json.dumps(_saved), encoding='utf-8')
    os.replace(tmp, CACHE / 'routes.json')


def commute(net, q):
    origin, where = geocode(q)
    if not origin:
        return {'query': q, 'error': 'could not geocode'}
    routes, key = saved_routes(), f'{origin[0]},{origin[1]}'
    if key not in routes:
        r = _commute(net, q, origin, where)
        routes[key] = {k: v for k, v in r.items() if k not in ('query', 'resolved')}
    return {'query': q, 'resolved': where, **routes[key]}


def _commute(net, q, origin, where):
    runs = [(route_once(net, origin, t0), t0) for t0 in DEPARTURES]
    mins = [(arr - t0) / 60 for (arr, _), t0 in runs if arr]
    if not mins:
        return {'query': q, 'resolved': where, 'error': 'no subway route within walking range'}
    legs = statistics.mode([' + '.join(l) for (a, l), _ in runs if a])
    walk_only = walk_s(origin, WORK) / 60
    bike = dist_m(origin, WORK) * 1.35 / 250 + 3   # ~15 km/h + lock/unlock
    # the user (2026-11-10): "a commute is fine if I'm near a subway station, like on the line" -> report the walk to the
    # boarding station and whether it's one seat, so the rubric can credit a short walk onto a direct line
    first = legs.split(' + ')[0].split(' ', 1)[1].split('->')[0]
    near = [(la, lo) for name, la, lo in net['stops'].values() if name == first]
    station_walk = min(walk_s(origin, s) for s in near) / 60 if near else None
    last = legs.split(' + ')[-1].split('->')[-1]
    ends = [(la, lo) for name, la, lo in net['stops'].values() if name == last]
    work_walk = min(walk_s(s, WORK) for s in ends) / 60 if ends else None
    return {'query': q, 'resolved': where, 'median_min': round(statistics.median(mins)),
            'worst_min': round(max(mins)), 'route': legs, 'walk_min': round(walk_only), 'bike_min': round(bike),
            'work_walk_min': round(work_walk) if work_walk is not None else None,
            'station_walk_min': round(station_walk) if station_walk is not None else None, 'one_seat': ' + ' not in legs}


def verdict(m):
    return 'OK' if m <= 30 else ('BORDERLINE' if m <= 45 else 'FAIL')


if __name__ == '__main__':
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    net = load()
    print(f"{'address':<42} {'median':>6} {'worst':>5} {'walk':>4} {'bike':>4} {'to stn':>6} {'stn>work':>8}  verdict     route")
    for q in sys.argv[1:]:
        r = commute(net, q)
        if 'error' in r:
            print(f"{q[:42]:<42}  ERROR: {r['error']}")
            continue
        best = min(r['median_min'], r['walk_min'])
        print(f"{r['resolved'][:42]:<42} {r['median_min']:>6} {r['worst_min']:>5} {r['walk_min']:>4} {r['bike_min']:>4} {r['station_walk_min']!s:>6} {r['work_walk_min']!s:>8}  "
              f"{verdict(best):<10}  {r['route']}{'  [one seat]' if r['one_seat'] else ''}")
