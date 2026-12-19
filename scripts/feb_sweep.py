"""February-hunt sweep: every source we can reach, filtered to what the user can actually sign.

One command replaces the ad-hoc per-session scraping:
    python scripts/feb_sweep.py                      # default window Jan 1 - Mar 31 2027
    python scripts/feb_sweep.py --start 2027-01-15 --end 2027-02-21 --max-net 3200

Sources: Craigslist (every studio/1BR post in MNH/BRK/QNS/BRX apa+sub, read from the search's own result list; detail pages),
June Homes (entire studios/1BRs), Listings Project (sublets + rentals), Avalon (own unit feed, net-effective),
Airbnb (6-month stays from Feb 1); StreetEasy / Zillow / LeaseBreak from the Chrome notebooks' CSVs (secsv / zcsv / lbcsv).
Nooklyn (Brooklyn brokerage API), TF Cornerstone + Two Trees (landlords' own unit feeds), added 2026-12-06.
Zumper (landlord + broker feeds) and MySpaceNYC (Brooklyn no-fee brokerage), public JSON, added 2026-12-16.

Per listing it:
  - parses the START date (CL availability attribute > first date of a range > date after a start keyword),
    and an END date for sublets; drops starts outside the window and terms under 5 months,
  - computes net-effective rent from "N months free" concessions (the rent ceiling applies to NET),
    which is why Craigslist is searched up to $3,800 gross,
  - routes the real weekday-AM commute with scripts/commute.py (CL map pin; hood centroid otherwise),
    drops > 45 min / NJ, flags > 35,
  - scores scam signals (see SCAM below), dedupes reposts (same title, or same map pin + price) and marks pipeline rows,
  - ranks by deal_cost: net + commute + lease type + half the renewal jump on months-free deals + Jan-overlap / Feb-gap cost
    - $150 for a 1BR and -$100 / +$100 for a long winter-ending / short summer-ending lease,
  - tracks first-seen date + price per link (seen_listings.csv) to flag NEW listings and price drops,
  - runs building_check.py (HPD violations, 311, bedbugs) on shortlisted rows with a street address.
  - adds the Openigloo tenant rating (igloo.py) to those rows as a flag only: it never changes the ranking.
Writes scripts/feb_sweep_<date>.csv and prints the shortlist + in-scope medians for the trough tracker.
"""
import argparse, csv, datetime as dt, json, random, re, statistics, sys, time, urllib.parse, urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
# a stray backspace/form-feed in a regex silently never matches (bit us twice: studio label, broker filter)
if any(ch in Path(__file__).read_text(encoding='utf-8') for ch in (chr(8), chr(11), chr(12))):
    sys.exit('feb_sweep.py contains a control character, likely a broken regex escape; fix before running')
import commute  # noqa: E402
import hoods  # noqa: E402  (12/16: neighborhoods the user has ruled out)
import sweep_cover  # noqa: E402  (11/30: per-unit coverage record + --fill-gaps, like the notebooks' cell 4c)
import run_log  # noqa: E402  (12/19: how long each source / step / run takes -> run_times.csv)

HERE = Path(__file__).parent
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36'
MONTHS = {m: i for i, m in enumerate(['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'], 1)}
MON = r'(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)'
DATE = rf'(?:{MON}\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\.?(?:,?\s+(20\d\d))?|(\d{{1,2}})/(\d{{1,2}})(?:/(20)?(\d\d))?)'
RANGE = re.compile(rf'{DATE}\s*(?:-{{1,3}}|–|—|to|through|thru|until)\s*{DATE}', re.I)
# 12/16: "January 15-30, 2027 (15 nights)" names the month once. Only where the second number clearly ends the date, so that
# "Jan 1 - 15 min to work" isn't read as a range, and never for an open house
DAYSPAN = re.compile(rf'{MON}\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:-{{1,3}}|–|—|to)\s*(\d{{1,2}})(?:st|nd|rd|th)?(?=\s*(?:,?\s*20\d\d|[);(]|\.(?!\d)|$))', re.I | re.M)
_VISIT = re.compile(r'open house|showing|viewing|\btours?\b|\bvisit', re.I)
START_KW = re.compile(rf'(?:available|availability|starting|start(?:s|ing)?|move[- ]?in|beginning|from|as of)\s*(?:date)?\s*(?:on|for|:|-)?\s*{DATE}', re.I)
# 11/26: "1.5 month Free" was read as 5 months free (net $1,983 instead of ~$2,975), so decimals and "half a" count now
FREE = re.compile(r'(\d+(?:\.\d+)?|one|two|three|half a)\s*(?:\(\d\)\s*)?months?\s*(?:of\s*)?free', re.I)
WORDNUM = {'one': 1, 'two': 2, 'three': 3, 'half a': 0.5}

# Scam signals. Learned: Chelsea 1BR (7/18, below-market furnished + exact addr) and the
# Clinton Hill "stabilized, crazy deal, act fast" studio (10/21) both fooled the scorer.
SCAM = [
    (r'act fast|crazy deal|won.?t last|steal\b|unicorn', 'urgency hype'),
    (r'crypto|bitcoin|wire transfer|western union|zelle|cash ?app|money ?gram|gift card', 'odd payment'),
    (r'out of (?:the )?(?:country|town|state)|travel(?:l)?ing|missionary|deployed|abroad|overseas', 'absentee owner'),
    (r'keys? (?:will be )?(?:mailed|shipped|sent)|deposit (?:to|before) view|deposit before|no viewing|after (?:the )?payment is received', 'no-viewing'),
    (r'deposit to hold', 'asks a deposit to hold it'),          # 12/16: ordinary on its own (SOFT_FLAGS in score_new.py)
    (r'international(?:s)? (?:ok|accommodation)|no credit check|bad/no credit|easy approval|fast approval', 'mill/bait wording'),
    (r'text me at|email me at|whats ?app', 'off-platform contact'),
    # not a scam, but not an apartment either: a broker selling a search contract (5 of 11 posts opened 11/4 + 11/10)
    (r'hire (?:me|us|a broker)\b|agree to hire|register with us|hire our agency|if i find you', 'broker-for-hire ad'),
]


def year_for(month, day):
    """The year a date written without one means: the next time it comes round, except that one up to 60 days back is this
    past one. 12/16: 'available Dec 14' became Dec 2027 and the ad was dropped as out of the window; it means available now."""
    back = dt.date.today() - dt.timedelta(days=60)
    y = back.year if (month, day) >= (back.month, back.day) else back.year + 1
    return dt.date(y, month, day)


def parse_date(groups):
    """groups = the 7 capture groups of DATE."""
    mon, d, y, m2, d2, _, y2 = groups
    try:
        if mon:
            m, day = MONTHS[mon[:3].lower()], int(d)
            return dt.date(int(y), m, day) if y else year_for(m, day)
        if m2:
            m, day = int(m2), int(d2)
            if not (1 <= m <= 12 and 1 <= day <= 31):
                return None
            return dt.date(2000 + int(y2), m, day) if y2 else year_for(m, day)
    except ValueError:
        return None


def dates_from(text, attr_avail=None):
    """Return (start, end). START wins from the CL attribute, then a range, then a start keyword."""
    start = end = None
    r = RANGE.search(text)
    if r:
        start, end = parse_date(r.groups()[:7]), parse_date(r.groups()[7:])
    else:
        for k in DAYSPAN.finditer(text):
            if int(k.group(3)) > int(k.group(2)) and not _VISIT.search(text[max(0, k.start() - 50):k.start()]):
                mon = k.group(1)
                try:
                    start, end = (year_for(MONTHS[mon[:3].lower()], int(k.group(i))) for i in (2, 3))
                except ValueError:
                    continue
                break
    if attr_avail:
        m = re.match(rf'{MON}\s+(\d{{1,2}})', attr_avail, re.I)
        if m:
            start = year_for(MONTHS[m.group(1)[:3].lower()], int(m.group(2)))
        elif attr_avail.lower() == 'now':
            start = dt.date.today()
    if not start:
        k = START_KW.search(text)
        if k:
            start = parse_date(k.groups())
    if start and end and end <= start:
        end = None
    return start, end


GROSS = re.compile(r'gross(?: rent| price)?(?: is| of)?\s*:?\s*\$\s?([\d,]{4,})|\$\s?([\d,]{4,})\s*(?:/ ?mo(?:nth)?\s*)?(?:is (?:the )?)?gross', re.I)
TERM = re.compile(r'\b(1[2-9]|2[0-6])[- ]?(?:months?|mo)\.?(?: lease| term)', re.I)


def stated_gross(text, price):
    """The gross rent an ad states next to a lower headline price ('Gross rent: $3,150' under a $2,520 ad), else 0."""
    for m in GROSS.finditer(text):
        g = int((m.group(1) or m.group(2)).replace(',', ''))
        if price * 1.02 < g < price * 1.5:
            return g
    return 0


def concession(text, gross):
    m = FREE.search(text)
    if not m or not gross:
        return 0, gross
    n = WORDNUM.get(m.group(1).lower(), None) or float(m.group(1))
    if not 0 < n <= 3:
        return 0, gross                          # "12 months free" style noise: ignore rather than zero the rent
    n = int(n) if n == int(n) else n
    if stated_gross(text, gross):
        return n, gross                          # 12/16: the ad's price is already net of the free months (1889 Atlantic was discounted twice)
    t = TERM.search(text)
    term = int(t.group(1)) if t else 12          # 3 months free on a 15-month lease is 12/15 of the rent, not 9/12
    return n, round(gross * (term - n) / term)


# 2026-12-16: holiday and winter sublets often give their end in words ("Jan-April", "until the end of Feb", "2 month").
# They used to disappear with the "private room" rule; now they're read, so a short one is dropped for being short.
_MON_END = re.compile(rf'(?:through|thru|until|till?|to|-|–|—|/|,|&|and)\s*(?:the\s+)?(?:(?:end|middle|mid|beginning|early|late)[- ]\s*(?:of\s+)?)?{MON}\b(?!\.?\s*\d)(?!\s*(?:start|move|avail|1st|lease))', re.I)
_MON_UNTIL = re.compile(rf'(?:through|thru|until|till?)\s+(?:the\s+)?(?:(?:end|middle|mid|beginning|early|late)[- ]\s*(?:of\s+)?)?{MON}\b(?!\.?\s*\d)', re.I)
_MON_SPAN = re.compile(rf'{MON}[\w, ]{{0,12}}?\s*(?:to|-|–)\s*(?:the\s+)?(?:(?:end|middle|mid|beginning|early|late)[- ]\s*(?:of\s+)?)?{MON}\b(?!\.?\s*\d)', re.I)
_DATE_UNTIL = re.compile(rf'(?:through|thru|until|till?|ending|ends)\s+(?:on\s+)?{DATE}', re.I)
_STAY = re.compile(r'(?<!min )(?<!minimum )\b(\d{1,2})(?:\s*(?:-|–|to)\s*(\d{1,2}))?[- ]?(night|day|week|month|mo)s?\b(?!\s*(?:\w+ )?(?:min|free|security|deposit|rent\b|of rent|\+|or more|or longer))', re.I)


_SOMEONE = re.compile(r"(?:someone|somebody|tenant|renter|subletter|subtenant)\b[^.!?]{0,40}? for (?:about |around |just )?(\d{1,2})(?:\s*(?:-|–|to)\s*(\d{1,2}))? ?(week|month)s?\b(?! or (?:more|longer))", re.I)


# 12/16: a takeover ad states when the lease it hands over ends ("The lease ends July 31, 2027", "my current lease which lasts through May 31st")
_LEASE_END = re.compile(rf'\blease\b[^.!?]{{0,40}}?\b(?:ends?|ending|expires?|through|until|till)\s+(?:on\s+)?{DATE}', re.I)


# "February 5-26 sublet": two days of one month in a title (12/16: it got in as an open-ended sublet)
_DAY_RANGE = re.compile(r'\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? (\d{1,2})(?:st|nd|rd|th)? ?(?:-|–|to) ?(\d{1,2})(?:st|nd|rd|th)?\b(?! ?(?:br|bed|bath|min|month|\w*\d))', re.I)


def stay_end(title, body, start):
    """The last day a sublet's own words give, or None. `start` = the first day the user would take it."""
    m = _DAY_RANGE.search(title)
    if m and int(m.group(2)) < int(m.group(3)) <= 31 and not re.search(r'move', title, re.I):
        mon = MONTHS[m.group(1)[:3].lower()]
        return dt.date(start.year + (mon < start.month), mon, min(int(m.group(3)), 28 if mon == 2 else 30))
    def month_end(name):
        m = MONTHS[name[:3].lower()]
        y = start.year + (m < start.month)
        return (dt.date(y, m, 28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)
    for text, pats in ((title, (_DATE_UNTIL, _MON_END)), (body[:900], (_DATE_UNTIL, _MON_UNTIL, _MON_SPAN))):
        for pat in pats:
            hits = list(pat.finditer(text))
            for m in hits[::-1] if pat is _MON_END else hits:          # 'mid-Dec to Jan', 'Dec, Jan, Feb': the last month is the end
                e = parse_date(m.groups()[-7:]) if pat is _DATE_UNTIL else month_end(m.groups()[-1])
                if e and e > start:
                    return e
    m = _STAY.search(title) or re.search(r'(?:available|sublet|sublease|rent(?:ing|al)?)(?: \w+){0,3} for (?:about |around )?(\d{1,2})(?:\s*(?:-|–|to)\s*(\d{1,2}))?[- ]?(night|day|week|month)s?\b(?! or (?:more|longer))', body[:900], re.I)
    if m:
        n = int(m.group(2) or m.group(1))
        return start + dt.timedelta(days=round(n * {'n': 1, 'd': 1, 'w': 7, 'm': 30.4}[m.group(3)[0].lower()]))
    return None


# the user (2026-10-22): "I mostly just want the best deal" — a full lease is only a small edge.
# So rank by one comparable $/mo number: net rent + commute cost + a small non-lease penalty.
LEASE_PENALTY = {'full lease': 0, 'takeover': 50, 'flex membership': 100, 'sublet': 100, 'airbnb monthly': 100}
COMMUTE_COST_PER_MIN = 20     # $/mo per median minute over 15 (≈ what the user's 30% commute weight implies)


# Timing (2026-10-28): the current lease (BRIDGE_END) ends Jan 31, so a Jan 1 start double-pays January and a March 1 start
# needs a February bridge stay. Both are real money — amortized over a 12-month lease. Assumes no deal with the
# sublessor (an early exit or month-to-month would zero these out).
BRIDGE_END = dt.date(2027, 1, 31)
BRIDGE_RENT = 2000            # rent at your current place, $/mo (prices a lease that starts before you can move)
GAP_PER_DAY = 95              # ≈ a $2,850/mo Airbnb monthly stay
# the user 2026-11-23: "give a boost to a mid feb start" -> Feb 7-21 starts rank $100/mo better (rescore.py: +0.15)
MID_FEB = (dt.date(2027, 2, 7), dt.date(2027, 2, 21))
MID_FEB_BONUS = 100
# A months-free deal renews off the GROSS rent, so year 2 jumps by (gross - net). Count half of it (≈ a 2-year stay).
RENEWAL_WEIGHT = 0.5


def timing_cost(start, flexible=False):
    """$/mo (over 12 months) of double rent before Feb 1 or bridge housing after it."""
    if not isinstance(start, dt.date):
        return 0
    free_day = BRIDGE_END + dt.timedelta(days=1)
    if MID_FEB[0] <= start <= MID_FEB[1]:
        return -MID_FEB_BONUS                      # the user 2026-11-23: boost a mid-Feb start (no gap charge)
    if start < free_day:
        return 0 if flexible else round((free_day - start).days * BRIDGE_RENT / 30.4 / 12)
    return round((start - free_day).days * GAP_PER_DAY / 12)


def deal_cost(net_rent, commute_min, lease, gross=None, timing=0):
    extra = max(0, commute_min - 15) * COMMUTE_COST_PER_MIN if isinstance(commute_min, int) else 300
    renewal = RENEWAL_WEIGHT * max(0, (gross or net_rent) - net_rent) if lease in ('full lease', 'takeover') else 0
    return round(net_rent + extra + LEASE_PENALTY[lease] + renewal + timing)


def effective_commute(x):
    """Minutes the commute 'costs': the faster of subway and walking, minus ~5 for a one-seat ride from a station
    <= 5 min away (the user 2026-11-10: "a commute is fine if I'm near a subway station, like on the line")."""
    m = x['commute_min']
    if not isinstance(m, int):
        return m
    if isinstance(x.get('walk_min'), int) and x['walk_min'] <= m:
        return x['walk_min']                       # walking the whole way is faster
    # the user 2026-11-12: the walk from HOME to the station matters a lot, the walk from the station to the office barely.
    # Home walk counts double past 4 min (and gives time back under 4); the office-side walk counts half. Same as rescore.py.
    if isinstance(x.get('station_walk'), int):
        m += x['station_walk'] - 4
    if isinstance(x.get('work_walk'), int):
        m -= round(0.5 * x['work_walk'])
    if x.get('one_seat') is True and isinstance(x.get('station_walk'), int) and x['station_walk'] <= 5:
        m -= 5
    return max(0, m)


# the user (2026-11-10): a real 1BR clearly beats a studio, and a long lease ending Nov-Mar (next hunt in the winter trough)
# beats a short one ending in summer. Mirrors the rubric's config + lease-term modifiers, in $/mo (negative = better).
CONFIG_ADJ = {'1br': -150, 'studio': 0}


def term_adj(start, end, lease, w0):
    s = start if isinstance(start, dt.date) and start >= w0 else w0       # the start the user would actually take
    if not isinstance(end, dt.date):
        if lease != 'full lease':
            return 0                                                     # sublet/takeover with no end listed: unknown
        end = s + dt.timedelta(days=365)                                 # own lease, term not stated: assume 12 months
    if (end - s).days / 30.4 >= 10:
        return -100 if end.month in (11, 12, 1, 2, 3) else -35
    return 100 if end.month in (6, 7, 8, 9, 10) else 0


def lease_type(source, text):
    """the user prefers their own full lease over a sublet (2026-10-22) — label it so it can rank, not filter."""
    if source in ('Avalon', 'TF Cornerstone', 'Two Trees'):
        return 'full lease'
    if source == 'June Homes':
        return 'flex membership'
    if source == 'Airbnb':
        return 'airbnb monthly'
    if re.search(r'lease (?:take ?over|assignment|transfer)|take over (?:my|the|our) lease|takeover', text, re.I):
        return 'takeover'
    if source.startswith('LeaseBreak') or re.search(r'\bsub-?le(?:t|ase)|sublets?\b', text, re.I):
        return 'sublet'
    if source == 'Listings Project':
        return 'sublet'
    return 'full lease'


# a start before January is "ask Jan" for these instead of a drop (12/16; the feeds, LeaseBreak and StreetEasy set it themselves)
ASK_JAN = ('Craigslist', 'Listings Project', 'Zillow')

# Warnings that are shown but never re-rank or hide a row (the user 11/10: "don't push it to the bottom, just flag it").
WARN = [
    # the user called two Craigslist "rent-stabilized" posts scams (Clinton Hill 10/21, East Village 1BR 11/10)
    (r'rent[- ]?stabili[sz]', 'stabilized claim: verify, bait pattern'),
]


def warn_flags(text):
    out = [label for pat, label in WARN if re.search(pat, text, re.I)]
    if re.search(r'income[- ]restricted|household income minimum', text, re.I):      # 12/16: income-restricted city units
        m = re.search(r'\b1 (?:person|people)\D{0,14}\$?\s?(\d\d\d?,\d{3})\s*(?:-|–|to)\s*\$?\s?(\d\d\d?,\d{3})', text, re.I)
        out.append('income-restricted city unit: ' + (f'one person must earn ${m.group(1)}-${m.group(2)}' if m else 'check the income range') + '; approval takes paperwork')
    return out


_ADDR = re.compile(r"(?<![\d-])(\d{1,4}(?:-\d{1,3})?)\s+((?:(?:West|East|North|South|[WENS]\.?)\s+)?(?:[A-Z][a-z'.]+(?:\s+[A-Z][a-z'.]+){0,2}|\d{1,3}(?:st|nd|rd|th)))\s+(?:Street|St|Avenue|Ave|Place|Pl|Road|Rd|Boulevard|Blvd|Parkway|Pkwy)\b")


def other_address(addr, text):
    """An address in the ad's text that isn't the one on its map, or ''. 12/16: an ad's map pin and the address in its text were 6 commute minutes apart."""
    m = re.match(r'\s*(\d+(?:-\d+)?)\b', addr or '')
    found = list(dict.fromkeys(f'{a} {b}' for a, b in _ADDR.findall(text)))
    return found[0] if m and len(found) == 1 and found[0].split()[0] != m.group(1) else ''


def scam_flags(text, price, config, reposts):
    flags = [label for pat, label in SCAM if re.search(pat, text, re.I)]
    if reposts > 2:
        flags.append(f'reposted x{reposts}')
    return flags


# ---------------------------------------------------------------- sources
# 2026-12-16 (the user: "try to find missing posts"): Craigslist is read from the result list its own search page loads, not from
# the cards on screen. The page keeps only part of the list in view, so reading it after scrolling gave 144 of 244 posts, and
# keyword searches ("jan|feb") skipped every post that didn't use those words. Every studio/1BR post in the price range is
# on the list now; only the ones that can fit (age, commute) are opened.
CL_AREAS = ['mnh', 'brk', 'que', 'brx']       # the Bronx is small (about 30 posts) and the commute filter judges it
CL_PRICE = (1500, 3800)                       # gross asking price
CL_SAVED = HERE / 'sweep_cache' / 'craigslist_saved.json'
CL_ROW_V = 1          # bump when the row built in _cl_post() changes
CL_REREAD_DAYS = 7    # an unchanged post (same price, title and date) is reopened after this many days. 12/19: was 3. Rereading
                      # 380 posts after 3 days found 6 small text edits (tour links, "showings full") and cost 17 min (446 opened)
CL_PIN_SLACK = 55     # minutes: a map pin can be a few blocks off, so only a pin far outside the 45-min limit is skipped unopened


def _cl_cards(j):
    """Craigslist search response -> cards. Fields are positional; tagged lists are 13 = post id, 6 = link words, 5 = [beds, ft2]."""
    d, out = j['data'], []
    dec = d['decode']
    for it in d['items']:
        tag = {x[0]: x[1:] for x in it if isinstance(x, list) and x}
        if 13 not in tag or 6 not in tag:
            continue
        loc = str(it[4]).split('~')
        out.append({'href': f'https://www.craigslist.org/view/d/{tag[6][0]}/{tag[13][0]}', 'price': it[3],
                    'title': next((x for x in reversed(it) if isinstance(x, str)), ''),
                    'date': dt.datetime.fromtimestamp(dec['minPostedDate'] + it[1]).date().isoformat(),
                    'lat': float(loc[1]) if len(loc) > 2 else None, 'lon': float(loc[2]) if len(loc) > 2 else None})
    return d['totalResultCount'], out


def _cl_search(pg, area, cat, lo, hi):
    """Every post of one area + category between two prices. A response holds at most 360, so a bigger one is split by price."""
    url = f'https://newyork.craigslist.org/search/{area}/{cat}?min_price={lo}&max_price={hi}&max_bedrooms=1'
    with pg.expect_response(lambda r: '/postings/search/full' in r.url, timeout=45000) as ri:
        pg.goto(url, wait_until='domcontentloaded', timeout=45000)
    total, cards = _cl_cards(ri.value.json())
    time.sleep(random.uniform(2.5, 4.5))
    if total > len(cards) and hi - lo >= 50:
        mid = (lo + hi) // 2
        (t1, c1), (t2, c2) = _cl_search(pg, area, cat, lo, mid), _cl_search(pg, area, cat, mid + 1, hi)
        return t1 + t2, c1 + c2
    return total, cards                          # when there are few matches the list is padded with nearby ones; they're filtered like any other


def craigslist(br, relaunch=None):
    def fresh():
        # the whole browser sometimes dies mid-run (11/10, 11/11), not just the tab: relaunch it rather than lose the source
        nonlocal br
        try:
            return br.new_page(user_agent=UA)
        except Exception:
            if not relaunch:
                raise
            print('craigslist: browser died, relaunching', file=sys.stderr)
            br = relaunch()
            return br.new_page(user_agent=UA)

    pg = fresh()
    # 11/30: every search and every post is a unit in today's coverage record (sweep_cover); --fill-gaps redoes only
    # the ones that failed or were never reached
    sc, pc = sweep_cover.UnitCache('cl_search', 'craigslist search'), sweep_cover.UnitCache('cl_post', 'craigslist posts')
    searches = [(a, c) for a in CL_AREAS for c in ('apa', 'sub')]
    sc.expect([f'{a}/{c}' for a, c in searches])
    cards = {}
    for a, c in searches:
        key = f'{a}/{c}'
        got = sc.get(key)
        if got is None:
            for attempt in (1, 2):
                try:
                    total, got = _cl_search(pg, a, c, *CL_PRICE)
                    if total > len(got):
                        print(f'craigslist: {key} lists {total} posts but returned {len(got)}', file=sys.stderr)
                    sc.put(key, got)
                    break
                except Exception as e:                   # a dead tab loses one search, not the source
                    print(f'craigslist: search {key} failed ({type(e).__name__}), reopening tab', file=sys.stderr)
                    sc.fail(key, e)
                    pg, got = fresh(), []
                    time.sleep(5)
        for x in got:
            cards.setdefault(x['href'], {**x, 'cat': c})

    # which posts to open: skip only what the list itself rules out (another city, too old, pin far past the commute limit)
    from archive_stale import MAX_AGE
    today, net, skipped, todo = dt.date.today(), commute.load(), {}, []
    for x in cards.values():
        far = None
        if x['lat'] is not None:
            m = commute.commute(net, f"{x['lat']},{x['lon']}").get('median_min') if x['lon'] >= -74.05 else 999
            far = m is None or m > CL_PIN_SLACK
        why = ('another city' if re.search(r'hoboken|jersey|\bnj\b|ithaca|boston|virginia|\bdc\b|new haven|philadelphia', x['title'], re.I) else
               f'older than {MAX_AGE} days' if (today - dt.date.fromisoformat(x['date'])).days > MAX_AGE else
               'price' if not CL_PRICE[0] <= x['price'] <= CL_PRICE[1] else 'too far' if far else '')
        if why:
            skipped[why] = skipped.get(why, 0) + 1
        else:
            todo.append(x)
    print(f'craigslist: {len(cards)} posts listed, {len(todo)} to read; skipped from the list: {skipped}', file=sys.stderr)

    try:
        d = json.loads(CL_SAVED.read_text(encoding='utf-8'), object_hook=sweep_cover._dec)
        saved = d['rows'] if d.get('v') == CL_ROW_V else {}
    except (OSError, ValueError):
        saved = {}
    sig = lambda x: f"{x['price']}|{x['title']}|{x['date']}"
    pid = lambda x: x['href'].rsplit('/', 1)[-1]

    def remember():
        keep = {pid(x) for x in todo}
        CL_SAVED.write_text(json.dumps({'v': CL_ROW_V, 'rows': {k: v for k, v in saved.items() if k in keep}}, default=sweep_cover._enc), encoding='utf-8')

    pc.expect([x['href'] for x in todo])
    out, failed, opened, reused = [], 0, 0, 0
    for x in todo:
        href, s = x['href'], saved.get(pid(x))
        got = pc.get(href)
        if got is not None:
            out += got
            continue
        if s and s['sig'] == sig(x) and (today - dt.date.fromisoformat(s['read'])).days < CL_REREAD_DAYS:
            out += pc.put(href, [s['row']])
            reused += 1
            continue
        if opened and opened % 60 == 0:              # long-lived tabs bloat and crash after a few hundred posts
            remember()
            try:
                pg.close()
            except Exception:
                pass
            pg = fresh()
        opened += 1
        try:
            pg.goto(href, wait_until='domcontentloaded', timeout=30000); time.sleep(0.8)
            row = {**_cl_post(pg, href), 'cat': x['cat']}
            # 12/16: a renewed post keeps its first date on the page; the list carries the renewal date, and the user's age rule counts renewals
            if row['posted'] and x['date'] > row['posted'] and 'updated' not in row['posted']:
                row['posted'] += f" updated {int(x['date'][5:7])}/{int(x['date'][8:10])}"
        except Exception as e:                       # a dead tab/browser loses one post, not the source
            failed += 1
            pc.fail(href, e)
            if 'closed' in str(e).lower():
                pg = fresh()
            continue
        saved[pid(x)] = {'sig': sig(x), 'read': today.isoformat(), 'row': row}
        out += pc.put(href, [row])
    remember()
    print(f'craigslist: {opened} posts opened, {reused} unchanged since the last read', file=sys.stderr)
    if failed:
        print(f'craigslist: {failed} posts could not be read (python feb_sweep.py --fill-gaps retries just those)', file=sys.stderr)
    return out


def _cl_post(pg, href):
    if True:
        t = lambda s: ' '.join(pg.query_selector(s).inner_text().split()) if pg.query_selector(s) else ''
        mp = pg.query_selector('#map')
        lat = mp.get_attribute('data-latitude') if mp else None
        lon = mp.get_attribute('data-longitude') if mp else None
        attrs = t('.mapAndAttrs')
        av = re.search(r'available ([a-z]{3} \d{1,2}|now)', attrs, re.I)
        tm = pg.query_selector('time.date.timeago')
        return ({'source': 'Craigslist', 'link': href, 'title': t('#titletextonly'), 'price': t('.price'),
                    'hood': t('.postingtitletext small').strip('() '), 'addr': t('.mapaddress'), 'attrs': attrs,
                    'body': t('#postingbody'), 'attr_avail': av.group(1) if av else None,
                    'posted': tm.get_attribute('datetime')[:10] if tm else '',
                    'latlon': (float(lat), float(lon)) if lat and lon else None})


# 2026-12-16: "private room" is a checkbox label Craigslist prints on whole apartments too. Dropping on those words alone threw
# out 123 of 311 posts on 12/15. A post is a room only if its bath is shared or its own wording says so.
_WHOLE = re.compile(r'\b(?:1|one)[- ]?(?:bed(?:room)?|br|bdrm|bd)\b|\b1b1b\b|studio|\bentire\b|whole (?:apartment|place|unit)|\bapartment\b|\bapt\b|\bloft\b', re.I)
_SHARE = re.compile(r"(?<!no )(?<!without )\b(?:room|house|flat|apartment)[- ]?mates?\b|\b(?:bed)?room (?:is )?(?:available )?in (?:a|an|my|our|this)\b(?! (?:quiet|charming|beautiful|prewar|lovely)? ?building)"
                    r"|single room in|\bshar(?:e|ed|ing) (?:the |a |our |one )?(?:bath|kitchen|apartment|living|common|space)|\b(?:open|spare|extra) (?:bed)?room\b"
                    r"|\b(?:private|furnished) (?:bed)?room (?:is )?(?:for rent|available)|\broom is available|have a room|\bmy roommate|fill (?:an?|the|our)\b.{0,20}\b(?:bed)?room"
                    r"|\bother (?:bed)?rooms?\b|(?:bed)?room in (?:a |an |my |our )?[\w ,-]{0,40}?\b(?:[2-9]|two|three|four|five)[- ]?(?:bed|br\b|bdrm)", re.I)


CL_WEEKLY = re.compile(r'rent period: (?:weekly|daily|nightly)|\$ ?[\d,]{3,6} ?(?:is )?(?:per|a|/) ?(?:week|night)\b', re.I)


def cl_bait(attrs, title, price):
    """12/16: scripted ads tick every Craigslist box ('private room' on a whole apartment, furnished, cats, dogs, W/D or garage or EV charging) and
    copy a real condo's sales text at about half its rent (a DUMBO condo at $2,750, a landmark hotel apartment at $2,500). The old 'private
    room' drop hid most of them by accident. 36 of 487 posts matched on 12/16; ordinary ads tick two or three boxes. From $3,000 up
    the price alone isn't proof, so the label there is a soft one: the lead is kept and the wording goes in its notes."""
    boxes = all(re.search(p, attrs, re.I) for p in ('private room', 'cats are ok', 'dogs are ok', r'(?<!un)furnished',
                                                              'w/d in unit|attached garage|wheelchair accessible|ev charging'))
    return ((['every box ticked: scripted bait ad'] if price < 3000 else ['every box ticked: may be bait']) if boxes else []) + (
        ['disguised spelling'] if len(re.findall(r'[A-Za-z]![a-z]', title)) > 1 else [])      # "D!st!nct!ve Furn!shed", not "GEM!IN UNIT"


def cl_room(title, attrs, body):
    """Why a Craigslist post isn't a whole studio/1BR ('' = it is one, or nothing says it isn't)."""
    if re.search(r'shared ?ba', attrs, re.I):
        return 'shared bath'
    if re.search(r'room not private', attrs, re.I):
        return 'not a home or not private'                    # 12/16: a storefront renting wall space reached the shortlist
    if re.search(r'\bnights? (?:per|a|each) week|weeknights only|weekdays only', body, re.I):
        return 'part-week share'                              # "accommodations 2-3 nights per week"
    if re.search(r'\b[2-9]BR\b', f'{attrs} {title}', re.I) or re.search(r'\b(?:[2-9]|two|three|four)[- ]?(?:bed(?:room)?s?|bdrms?)\b', title, re.I):
        return '2+ bedrooms'
    no_mates = bool(re.search(r'no roommates?', f'{title} {body}', re.I))
    share = None if no_mates else _SHARE.search(f'{title} . {body[:1500]}')
    if re.search(r'\brooms?\b(?! to\b)', re.sub(r'(?:living|dining|laundry|bath|storage|bike|bonus|two|three|[2-4]) ?rooms?', '', title, flags=re.I), re.I) and not _WHOLE.search(title):
        return 'room (title)'
    if share and re.search(r'private room', attrs, re.I):
        return f'room ("{share.group(0)[:40]}")'
    return ''


JUNE_SAVED = HERE / 'sweep_cache' / 'june_places.json'


def june_places(rows, most=3500):
    """12/16: June's search cards only name the neighborhood, so every June unit was skipped at scoring for having no exact location.
    The unit's page has the street address and map point. They don't change, so each page is read once and kept."""
    try:
        saved = json.loads(JUNE_SAVED.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        saved = {}
    read = 0
    for r in rows:
        if r['link'] not in saved and int(re.sub(r'\D', '', r['price'])) <= most:
            try:
                req = urllib.request.Request(r['link'], headers={'User-Agent': UA})
                h = urllib.request.urlopen(req, timeout=30).read().decode('utf-8', 'replace')
                home = json.loads(re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', h, re.S).group(1))['props']['pageProps']['home']
                at = re.search(r'"latitude":([\d.]+),"longitude":(-[\d.]+)', h)
                saved[r['link']] = {'address': home['address'], 'at': [float(at.group(1)), float(at.group(2))] if at else None}
                read += 1
                time.sleep(0.6)
            except Exception as e:
                print(f"june homes: no address read for {r['link']} ({type(e).__name__})", file=sys.stderr)
        p = saved.get(r['link'])
        if p:
            m = re.match(r'([^,]+), [^,]+, NY', p['address'])
            r['addr'] = r['geocode'] = p['address']
            r['latlon'] = tuple(p['at']) if p['at'] else None
            if m and m.group(1) not in r['title']:
                r['title'] = f"{m.group(1)}: {r['title']}"
    JUNE_SAVED.write_text(json.dumps(saved, indent=0), encoding='utf-8')
    print(f'june homes: {read} new unit pages read for their address', file=sys.stderr)


def june_homes(pg):
    out = {}
    uc = sweep_cover.UnitCache('june', 'june homes')        # 11/30: each results page is a unit (sweep_cover)
    uc.expect([f'{q} page 1' for q in ['bedrooms=0', 'bedrooms=1']])
    for q in ['bedrooms=0', 'bedrooms=1']:
        for page in range(1, 8):
            key = f'{q} page {page}'
            got = uc.get(key)
            if got is None:
                try:
                    pg.goto(f'https://junehomes.com/residences/new-york-city-ny?{q}&page={page}', wait_until='domcontentloaded', timeout=45000)
                    time.sleep(3.5)
                    for _ in range(5):
                        pg.mouse.wheel(0, 2500); time.sleep(0.6)
                    links = pg.eval_on_selector_all('a[href*="/residences/new-york-city-ny/"]', 'els=>els.map(e=>[e.href,e.innerText])')
                except Exception as e:
                    print(f'june homes: {key} failed ({type(e).__name__}); --fill-gaps retries it', file=sys.stderr)
                    uc.fail(key, e)
                    break                                   # later pages of this size are unknown until this one loads
                got = []
                for h, txt in links:
                    txt = ' '.join(txt.split())
                    # 12/16: units free today say "Available now" and were skipped; June's dates flex, so they count too
                    txt = re.sub(r'Available now\b', f'Available from {dt.date.today():%m/%d/%Y}', txt, flags=re.I)
                    m = re.search(r'Available from (\d{1,2})/(\d{1,2})/(\d{4}) #\d+ (.+?) From \$([\d,]+)/mo (\d+) ft.*?(Studio|1 Bed)', txt)
                    if m and h not in out and h not in {r['link'] for r in got}:
                        mo, d, y, hood, price, ft, kind = m.groups()
                        got.append({'source': 'June Homes', 'link': h, 'title': f'June Homes {kind} #{h.rstrip("/").split("/")[-1]} ({ft} ft2)',
                                    'price': '$' + price, 'hood': hood.title(), 'addr': '', 'attrs': f'{ft} ft2 furnished no-fee',
                                    'body': f'available from {mo}/{d}/{y}. furnished, no broker fee.', 'posted': '',
                                    'start': dt.date(int(y), int(mo), int(d)), 'flexible_start': True, 'latlon': None})
                uc.put(key, got)
            new = [r for r in got if r['link'] not in out]
            for r in new:
                out[r['link']] = r
            if not new:
                break
    print(f'june homes: {len(out)} entire units', file=sys.stderr)
    june_places(out.values())
    return list(out.values())


_NOT_A_ROOM = re.compile(r'\b(?:living|dining|game|event|laundry|bath|meeting|storage|media|mail|package|dressing|bike|tv|sun|bonus) ?rooms?\b|\bRooms for (?:Sublet|Rent)\b', re.I)


def lp_room(slug, head):
    """Why a Listings Project post isn't a whole studio/1BR ('' = it is). 12/16: 'bedroom in' dropped 'one bedroom in Chinatown',
    'room' dropped anything whose first lines mention a living room."""
    s = f'{slug} . {head}'
    if re.search(r'(?<!1 )(?<!1\.)\b[2-9] ?br\b|(?<!1 )(?<!1\.)\b[2-9][ -]?bed|\b(?:two|three|four|five)[ -]bed|\b[2-9]b[1-9]b\b', s, re.I):
        return '2+ bedrooms'
    one = re.search(r'\b(?:1|one)[ -]?(?:br|bed(?:room)?|bd(?:rm)?)\b|\bstudio\b|\b1b1b\b', s, re.I)
    if one:
        return 'room' if _SHARE.search(s) or re.match(r'(?:private |furnished |sunny |large )*room\b', slug, re.I) else ''
    return 'room' if re.search(r'\brooms?\b|bedroom in|\bshared?\b', _NOT_A_ROOM.sub('', s), re.I) else ''


LP_SAVED = HERE / 'sweep_cache' / 'listings_project_saved.json'
LP_ROW_V = 2              # bump when the row built in listings_project() changes
LP_REREAD_DAYS = 7        # a fresh batch is posted every Wednesday, so a link lives about a week
# every listing link on a search page, with the text of the card around it
LP_CARDS = ('els=>{const out={};for(const a of els){const h=a.href;if(out[h])continue;let c=a;while(c.parentElement){'
            'const n=new Set([...c.parentElement.querySelectorAll(\'a[href*="/listings/"]\')].map(x=>x.href)).size;if(n>1)break;'
            'c=c.parentElement}out[h]=c.innerText}return Object.entries(out)}')
_LP_DATE = r'[A-Z][a-z]+ \d{1,2}, \d{4}'
_LP_CARD = re.compile(rf'\$([\d,]+)(?:\.\d\d)?(?:/(month|week|day))? ({_LP_DATE})(?: - ({_LP_DATE}))? (.+?) \| [A-Z][\w /]+? for (?:Sublet|Rent)')
_LP_STAYS_ON = re.compile(r'take ?over|lease assign|assignment|extend|extension|renew|long(?:er)?[- ]?term', re.I)
_LP_TAKEOVER = re.compile(r'(?<!not )\b(?:open to|option (?:of|for)|possib\w+ (?:of|for)|or|full|offering)\b[^.]{0,25}\blease (?:take ?over|assignment)|\btake over (?:my|the|our) lease', re.I)


def lp_card(text):
    """Price, dates and place from one search card, or None when it doesn't read like the others (then the post is opened)."""
    m = _LP_CARD.search(' '.join(text.split()))
    if not m:
        return None
    price = int(m.group(1).replace(',', ''))
    return {'price': round(price * 52 / 12) if m.group(2) == 'week' else price, 'unit': m.group(2) or '',
            'start': parse_card_date(m.group(3)), 'end': parse_card_date(m.group(4)), 'place': m.group(5).strip()}


def parse_card_date(s):
    return dt.datetime.strptime(s, '%B %d, %Y').date() if s else None


def lp_skip(slug, text, c):
    """Why a post can't pass the filters, from its card alone ('' = open it). Same limits as the filters in main(), so nothing
    they would keep is skipped (checked on all 374 posts of 12/16)."""
    if c is None:
        return ''
    w0, w1 = dt.date(2027, 1, 1), dt.date(2027, 3, 31)
    if c['unit'] == 'day':
        return 'price per day'
    if c['price'] > CL_PRICE[1]:
        return 'price'
    if c['start'] > w1:
        return 'starts after the window'
    if lp_room(slug, '') == '2+ bedrooms':
        return '2+ bedrooms'
    if c['end'] and (c['end'] - max(c['start'], w0)).days < 150 and not _LP_STAYS_ON.search(text):
        return 'under 5 months'
    return ''


def listings_project(pg):
    # 11/30: list pages and listing pages are units in today's coverage record (sweep_cover); --fill-gaps redoes failures
    # 12/16: every post was reopened on every run (374 posts, 10-16 min). The search card already shows price and dates, so posts
    # that can't pass are skipped from the card, and a post already read this week is reused while its card is unchanged.
    lc, dc = sweep_cover.UnitCache('lp_list', 'listings project list'), sweep_cover.UnitCache('lp_post', 'listings project posts')
    paths = ['real-estate/new-york-city/sublets', 'real-estate/new-york-city/apartments-for-rent']
    lc.expect([f'{p.split("/")[-1]} page 1' for p in paths])
    cards = {}
    for path in paths:
        for page in range(1, 61):            # 12/16: was 24, and the sublets ran to page 38
            key = f'{path.split("/")[-1]} page {page}'
            got = lc.get(key)
            if got is None or (got and isinstance(got[0], str)):          # a list saved by the older code has links only
                try:
                    pg.goto(f'https://www.listingsproject.com/{path}?page={page}', wait_until='domcontentloaded', timeout=45000); time.sleep(1.5)
                    got = lc.put(key, [[h, t] for h, t in pg.eval_on_selector_all('a[href*="/listings/"]', LP_CARDS) if h not in cards])
                except Exception as e:
                    print(f'listings project: {key} failed ({type(e).__name__}); --fill-gaps retries it', file=sys.stderr)
                    lc.fail(key, e)
                    break
            new = {h: t for h, t in got if h not in cards}
            if not new:
                break
            cards.update(new)

    today, skipped, todo = dt.date.today(), {}, []
    for h, text in cards.items():
        slug = ' '.join(h.rstrip('/').split('/')[-1].split('-')[:10])
        c = lp_card(text)
        if why := lp_skip(slug, text, c):
            skipped[why] = skipped.get(why, 0) + 1
        else:
            todo.append((h, slug, c, ' '.join(text.replace('Featured Listing', '').split())))
    try:
        d = json.loads(LP_SAVED.read_text(encoding='utf-8'), object_hook=sweep_cover._dec)
        saved = d['rows'] if d.get('v') == LP_ROW_V else {}
    except (OSError, ValueError):
        saved = {}

    out, opened, reused = [], 0, 0
    dc.expect([t[0] for t in todo])
    for h, slug, c, sig in todo:
        got, s = dc.get(h), saved.get(h)
        if got is not None:
            out += got
            continue
        if s and s['sig'] == sig and (today - dt.date.fromisoformat(s['read'])).days < LP_REREAD_DAYS:
            out += dc.put(h, s['rows'])
            reused += 1
            continue
        try:
            pg.goto(h, wait_until='domcontentloaded', timeout=30000); time.sleep(0.6)
            txt = ' '.join(pg.inner_text('main' if pg.query_selector('main') else 'body').split())
        except Exception as e:
            dc.fail(h, e)
            continue
        opened += 1
        txt = txt.split(' Similar Listings ')[0]             # 12/16: other people's ads below it were read as part of this post
        rows = lp_row(h, slug, txt, c)
        out += dc.put(h, rows)
        saved[h] = {'sig': sig, 'read': today.isoformat(), 'rows': rows}
    LP_SAVED.write_text(json.dumps({'v': LP_ROW_V, 'rows': {k: v for k, v in saved.items() if k in cards}}, default=sweep_cover._enc), encoding='utf-8')
    print(f'listings project: {len(cards)} posts listed; skipped from the card: {skipped}; {opened} opened, {reused} unchanged since last read; '
          f'{len(out)} entire units', file=sys.stderr)
    return out


def lp_row(h, slug, txt, c):
    """[row] for a post that is an entire studio/1BR, else []."""
    # 12/16: a price with no unit ("$3,000") was skipped; it's read as monthly and flagged. "/day" is a short stay, so it stays out
    m = re.search(r'(?:Sublets|Apartments for Rent|Rentals?) (\$[\d,]+)(?:/(month|week)|(?![\d,/]))', txt)
    hood = re.search(r'Neighborhood (.{2,60}?), (New York|Brooklyn|Queens|Manhattan)', txt)
    place = c['place'] if c else f'{hood.group(1)}, {hood.group(2)}' if hood else ''      # 12/16: "Chinatown, NYC" ran on into the ad text
    if not m or not place or lp_room(slug, txt[m.end():m.end() + 300]):                # the cookie banner hides the title from txt[:800]
        return []
    price = int(m.group(1).strip('$').replace(',', ''))
    if m.group(2) == 'week':
        price = round(price * 52 / 12)
    avail = re.search(rf'Available ({MON} \d{{1,2}}, 20\d\d)(?:\s*-\s*({MON} \d{{1,2}}, 20\d\d))?', txt, re.I)
    at = txt.find(hood.group(0)) if hood else m.start()
    row = {'source': 'Listings Project', 'link': h, 'title': slug, 'price': f'${price}', 'hood': place, 'addr': '', 'attrs': '',
           'body': (avail.group(0) + '. ' if avail else '') + txt[at:][:2500] + ('' if m.group(2) else ' | price unit not stated: confirm it is per month'),
           'posted': '', 'latlon': None}
    row['desc'] = row['body'][:700]
    # 12/16: an Astoria 1BR "also open to lease takeover" was dropped for its February end date
    if c and c['end'] and (c['end'] - max(c['start'], dt.date(2027, 1, 1))).days < 150 and _LP_TAKEOVER.search(txt):
        row.update(start=c['start'], end=None, flag=f"listed as a sublet to {c['end']:%b} {c['end'].day}, but open to a lease takeover: ask for the lease and its end date")
    return [row]


AVALON = {'AVB-NY037': 'AVA DoBro', 'AVB-NY026': 'AVA Fort Greene', 'AVB-NY039': 'Avalon Willoughby Square',
          'AVB-NY011': 'Avalon Riverview (LIC)', 'AVB-NY834': 'AVA High Line', 'AVB-NY815': 'Avalon Bowery Place',
          'AVB-NY533': 'Avalon Clinton', 'AVB-NY525': 'Avalon Midtown West', 'AVB-NY823': 'Avalon Morningside Park',
          'AVB-NY829': 'Avalon West Chelsea'}


def avalon(pg):
    """AvalonBay's own unit feed: exact address, sqft, available date, NET-EFFECTIVE price incl. required fees + promos."""
    out = []
    uc = sweep_cover.UnitCache('avalon')                    # 11/30: each building is a unit (sweep_cover)
    uc.expect([f'{cid} {name}' for cid, name in AVALON.items()])
    for cid, name in AVALON.items():
        got = uc.get(f'{cid} {name}')
        if got is not None:
            out += got
            continue
        q = {'arcSite': 'avalon-communities', 'communityId': cid, 'isMoveInDateFlexible': True, 'showFavorites': False,
             'sortBy': 'LowestPrice', 'unitHasPromotion': False}
        try:
            pg.goto('https://www.avaloncommunities.com/pf/api/v3/content/fetch/community-units?query='
                    + urllib.parse.quote(json.dumps(q, separators=(',', ':'))) + '&_website=avalon-communities', timeout=45000)
            d = json.loads(pg.inner_text('body'))
        except Exception as e:
            uc.fail(f'{cid} {name}', e)
            continue
        n0 = len(out)
        promos = '; '.join(p['promotionTitle'] for p in d.get('unitsSummary', {}).get('promotions', []))
        for u in d.get('units', []):
            if u.get('bedroomNumber', 9) > 1 or not u.get('startingAtPricesUnfurnished'):
                continue
            pr = u['startingAtPricesUnfurnished']['prices']
            avail = (u.get('availableDateUnfurnished') or '')[:10]
            a = u['address']
            out.append({'source': 'Avalon', 'link': u['url'],
                        'title': f"{name} #{u['unitName']} {'studio' if u['bedroomNumber'] == 0 else '1BR'} ({u['squareFeet']} ft2)",
                        'price': f"${pr['totalNetEffectivePrice']}", 'gross': pr.get('totalPrice'), 'hood': name, 'addr': a['addressLine1'],
                        'attrs': f"{'0BR' if u['bedroomNumber'] == 0 else '1BR'} {u['squareFeet']} ft2 no-fee "
                                 f"{u['startingAtPricesUnfurnished'].get('leaseTerm')}-mo term quoted",
                        'body': f'promotions: {promos}', 'posted': '', 'latlon': None, 'geocode': f"{a['addressLine1'].split(' Apartment')[0]}, {a['city']}",
                        'start': dt.date.fromisoformat(avail) if avail else None, 'flexible_start': True, 'flex_days': 30})
        uc.put(f'{cid} {name}', out[n0:])
    print(f'avalon: {len(out)} studio/1BR units', file=sys.stderr)
    return out


# ---- 2026-12-06 (user: "yeah build that"): three sources from the 12/02 probe, each a public JSON feed, no bot checks.
def _json(url, body=None, referer=None):
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                 method='POST' if body is not None else 'GET',
                                 headers={'User-Agent': UA, 'Accept': 'application/json', 'Content-Type': 'application/json',
                                          **({'Referer': referer} if referer else {})})
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.loads(r.read())


NK = 'https://nooklyn.com'
NK_SEARCH = {'amenity_list': [], 'kitchen_list': [], 'outdoor_list': [], 'laundry_list': [], 'exposure_list': [], 'address': '',
             'min_baths': 0, 'bed_list': [0, 1], 'liked': False, 'market_as': '', 'move_in': '', 'order': '', 'pets': '',
             'platform_listing': False, 'min_ppsf': None, 'max_ppsf': None, 'min_price': None, 'max_price': None,
             'min_square_feet': None, 'max_square_feet': None, 'network': None, 'page': 1, 'neighborhood_id_list': [],
             'region_id_list': [], 'subway_id_list': [], 'subway_stop_list': [], 'building_id_list': [], 'management_company_uuid_list': []}


NK_SAVED = HERE / 'sweep_cache' / 'nooklyn_saved.json'
NK_ROW_V = 1          # bump when the row built in nooklyn() changes, so saved rows are rebuilt from the site
NK_REFRESH = 40       # oldest saved listings reopened per sweep, so a detail that changed without a price change can't stay stale


def nk_saved():
    try:
        d = json.loads(NK_SAVED.read_text(encoding='utf-8'), object_hook=sweep_cover._dec)
    except (OSError, ValueError):
        return {}
    return d['rows'] if d.get('v') == NK_ROW_V else {}


def nk_sig(x):
    """What the search result says about a listing. Any change (price, months free, size) means its page gets reopened."""
    return json.dumps([x.get('price'), x.get('bedrooms'), x.get('concessions')], sort_keys=True)


def nk_reopen(keep, saved):
    """Slugs whose page has to be opened: new, changed in the search results, an Active lead, or among the oldest saved."""
    slug = lambda x: x['url'].rsplit('/', 1)[-1]
    need = {slug(x) for x in keep if saved.get(slug(x), {}).get('sig') != nk_sig(x)}
    pc = HERE.parent / 'pipeline.csv'
    if pc.exists():
        need |= {r['Link'].rsplit('/', 1)[-1] for r in csv.DictReader(open(pc, encoding='utf-8')) if r['Table'] == 'Active' and r['Source'] == 'Nooklyn'}
    today = dt.date.today().isoformat()
    rest = sorted((s for s in map(slug, keep) if s not in need and saved[s]['read'] < today), key=lambda s: saved[s]['read'])
    return need | set(rest[:NK_REFRESH])


def nooklyn(max_net=3200, gross_cap=3800):
    """Nooklyn: a Brooklyn-heavy brokerage. On 12/02, 42 of the 43 in-budget units on page 1 weren't on StreetEasy.
    Uses the site's own API: listings.search (100 per page, price in cents, and months-free concessions with their net),
    then per listing listings.fetch (available date, description, amenities, move-in costs) and listings.price_history
    (first-listed date, for the 8-day rule). A unit available now gets today's date as a flexible start, so it lands in
    the shortlist as "ask for Jan" (same as Avalon's vacant units).
    2026-12-15: every listing in the search still becomes a row, but a page already read is only reopened when nk_reopen()
    says so (14 min -> about 2). Safe because the search returns only listings marked Available, and across the 12/06-12/15
    sweeps 2 of 1,539 listings with an unchanged price had any other detail change."""
    sc, dc = sweep_cover.UnitCache('nk_search', 'nooklyn search'), sweep_cover.UnitCache('nk_post', 'nooklyn listings')
    sc.expect(['studio+1BR'])                  # all search pages are one unit (like an Airbnb area)
    found = sc.get('studio+1BR')
    if found is None:
        try:
            found, page, pages = [], 1, 1
            while page <= min(pages, 15):
                d = _json(f'{NK}/api/v3/web/listings.search', {**NK_SEARCH, 'max_price': gross_cap, 'page': page}, f'{NK}/rentals')
                pages = d.get('page_count') or 1
                found += [{k: x.get(k) for k in ('id', 'price', 'bedrooms', 'short_address', 'url', 'concessions')}
                          for x in d['listings'] if x.get('rental') and x.get('residential') and (x.get('bedrooms') or 0) <= 1.5]
                page += 1
                time.sleep(1.5)
            sc.put('studio+1BR', found)
        except Exception as e:
            sc.fail('studio+1BR', e)
            print(f'nooklyn: search failed ({type(e).__name__}: {str(e)[:80]})', file=sys.stderr)
            return []

    def net_of(x):
        c = next((c for c in x.get('concessions') or [] if c.get('unit_type') == 'month' and c.get('unit_free')), None)
        gross = round((x.get('price') or 0) / 100)
        return (round(c['net_effective_rent']) if c and c.get('net_effective_rent') else gross), gross, c

    keep = [x for x in found if x.get('url') and 0 < net_of(x)[0] <= max_net]
    slugs = [x['url'].rsplit('/', 1)[-1] for x in keep]
    dc.expect(slugs)
    out, today = [], dt.date.today()
    saved, opened, reused = nk_saved(), 0, 0
    reopen, sig = nk_reopen(keep, saved), {x['url'].rsplit('/', 1)[-1]: nk_sig(x) for x in keep}

    def remember():
        # listings no longer in the search are dropped, so one that comes back is read fresh
        NK_SAVED.write_text(json.dumps({'v': NK_ROW_V, 'rows': {s: saved[s] for s in slugs if s in saved}}, default=sweep_cover._enc), encoding='utf-8')

    for slug in slugs:
        got = dc.get(slug)
        if got is not None:
            out += got
            continue
        if slug not in reopen:
            row = dict(saved[slug]['row'])
            row['start'] = max(row['start'], today) if row['start'] else None      # "available now" moves with the calendar
            out.append(dc.put(slug, [row])[0])
            reused += 1
            continue
        opened += 1
        try:
            L = _json(f'{NK}/api/v3/web/listings.fetch?slug={slug}', referer=f'{NK}/rentals')['listing']
            time.sleep(0.8)
            ph = _json(f'{NK}/api/v3/web/listings.price_history?slug={slug}', referer=f'{NK}/rentals').get('priceHistory') or []
        except Exception as e:
            dc.fail(slug, e)
            continue
        time.sleep(1.0)
        if (L.get('status') or 'Available') != 'Available' or (L.get('bedrooms') or 0) > 1.5:
            dc.put(slug, [])
            saved.pop(slug, None)
            continue
        net, gross, c = net_of(L)
        beds, sqft = L.get('bedrooms') or 0, L.get('square_feet')
        boro = zip_borough(L.get('zip_code') or '') or se_borough((L.get('neighborhood') or {}).get('name', ''))
        # address_line_one is sometimes the whole address ('261 Grand Concourse, Bronx, NY 10451'): keep the street part
        street = (L.get('address_line_one') or (L.get('short_address') or '').split(' - ')[0]).split(',')[0].rstrip('.').strip()
        unit = L.get('unit') or ''
        avail = L.get('date_available')
        a = dt.date.fromisoformat(avail) if avail else None
        dates = sorted(h['date'] for h in ph if h.get('date'))
        listed = next((h['date'] for h in sorted(ph, key=lambda h: h.get('date') or '') if h.get('old_price') == -1), dates[0] if dates else '')
        posted = listed + (f' updated {int(dates[-1][5:7])}/{int(dates[-1][8:10])}' if dates and listed and dates[-1] > listed else '')
        cost = L.get('move_in_cost') or []
        fee = ('broker fee apartment' if any('broker' in m.lower() for m in cost) else 'no-fee') if cost else 'fee not stated'
        amen = ', '.join(s.strip() for s in (L.get('amenities') or '').splitlines() if s.strip())
        size = 'studio' if beds == 0 else '1BR' if beds == 1 else '1BR + flex (1.5 bed)'
        terms = f"{c['unit_free']} months free on a {c['lease_term']}-month lease (net ${net:,})" if c else ''
        row = {'source': 'Nooklyn', 'link': NK + (L.get('url') or f'/listings/{slug}'),
               'title': f"{street} #{unit} {size}" + (f' ({sqft} ft2)' if sqft else ''),
               'price': f'${net}', 'gross': gross, 'free': c['unit_free'] if c else 0,
               'hood': f"{(L.get('neighborhood') or {}).get('name', '')}, {boro}".strip(', '), 'addr': f'{street} #{unit}'.strip(' #'),
               'attrs': f"{'0BR' if beds == 0 else '1BR'}" + (f' {sqft} ft2' if sqft else '') + f" {fee} move-in: {', '.join(cost) or 'not stated'}"
                        + (f" | available {avail}" if avail else '') + (f' | {terms}' if terms else ''),
               # desc reaches score_new (attrs doesn't), so the fee status leads it: "no-fee" / "broker fee apartment"
               'body': f"{L.get('description') or ''} {amen}", 'desc': f"{fee}; {amen}; {' '.join((L.get('description') or '').split())}"[:700],
               'posted': posted, 'latlon': (L['latitude'], L['longitude']) if L.get('latitude') else None,
               'geocode': f'{street}, {boro}' if re.match(r'\d', street) else None,
               'start': max(a, today) if a else None, 'flexible_start': True, 'flex_days': 30}
        out.append(dc.put(slug, [row])[0])
        saved[slug] = {'sig': sig[slug], 'read': today.isoformat(), 'row': row}
        if opened % 25 == 0:
            remember()
    remember()
    print(f'nooklyn: {len(found)} studio/1BR on the site, {len(keep)} at or under ${max_net:,} net, {len(out)} live rows '
          f'({opened} pages opened, {reused} from saved details)', file=sys.stderr)
    return out


def tf_cornerstone():
    """TF Cornerstone's own feed (cdn.tfc.com/tfc-com/initial-data.json): every listed unit with net-effective Price,
    GrossRent, MonthsFree over MonthsFreeTerm, and Availability. One JSON file = one coverage unit. LIC-heavy.
    12/02: cheapest studio/1BR $3,346 net, so this is a January-concession watch."""
    uc = sweep_cover.UnitCache('tfc', 'tf cornerstone')
    uc.expect(['feed'])
    got = uc.get('feed')
    if got is not None:
        return got
    try:
        d = _json('https://cdn.tfc.com/tfc-com/initial-data.json', referer='https://www.tfc.com/')
    except Exception as e:
        uc.fail('feed', e)
        return []
    props = {p['Code']: p for p in d['Properties']['Data']}
    out = []
    for u in d['Units']['Data']:
        if not u.get('IsListed') or (u.get('NumBedrooms') or 0) > 1 or not u.get('Price') or not u.get('WebUrl'):
            continue
        p = props.get(u.get('PropertyCode')) or props.get(u.get('MarketingPropertyCode')) or {}
        boro = zip_borough(p.get('Zip') or '') or se_borough(u.get('Neighborhood') or '')
        beds, free, term = u['NumBedrooms'], u.get('MonthsFree') or 0, u.get('MonthsFreeTerm')
        avail = (u.get('Availability') or '')[:10]
        feats = ', '.join(re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', f) for f in u.get('UnitFeatureCodes') or [])
        out.append({'source': 'TF Cornerstone', 'link': u['WebUrl'],
                    'title': f"{u['Address']} #{u['Apartment']} {'studio' if beds == 0 else '1BR'}" + (f" ({p['Name']})" if p.get('Name') and p['Name'] != u['Address'] else ''),
                    'price': f"${u['Price']}", 'gross': u.get('GrossRent') or u['Price'], 'free': free,
                    'hood': f"{u.get('Neighborhood') or ''}, {boro}".strip(', '), 'addr': f"{u['Address']} #{u['Apartment']}",
                    'attrs': f"{'0BR' if beds == 0 else '1BR'} no-fee (landlord direct) | available {avail or 'not stated'}"
                             + (f" | {free:g} months free on a {term}-month lease (net ${u['Price']:,})" if free else ''),
                    'body': ' '.join(filter(None, [u.get('Description'), feats])), 'desc': f"no-fee (landlord direct); {feats}; {u.get('Description') or ''}"[:700],
                    'posted': '', 'latlon': (p['Latitude'], p['Longitude']) if p.get('Latitude') else None,
                    'geocode': f"{u['Address']}, {boro or 'New York'}",
                    'start': dt.date.fromisoformat(avail) if avail else None, 'flexible_start': True, 'flex_days': 30})
    uc.put('feed', out)
    print(f"tfc: {len(out)} studio/1BR units (cheapest ${min((int(r['price'][1:]) for r in out), default=0):,} net)", file=sys.stderr)
    return out


def two_trees(pg):
    """Two Trees' own Nestio feed (twotreesny.com/api/nestio): DUMBO / Brooklyn Heights / Williamsburg / Downtown Brooklyn.
    Unit pages live at /apartments/<building>/<layout>/<unit>, and the building part isn't derivable from the address,
    so the availabilities page is read once for its unit links. 12/02: cheapest $3,506, so this is a January-concession watch."""
    uc = sweep_cover.UnitCache('twotrees', 'two trees')
    uc.expect(['feed'])
    got = uc.get('feed')
    if got is not None:
        return got
    links = {}
    try:
        pg.goto('https://www.twotreesny.com/availabilities/apartments', wait_until='domcontentloaded', timeout=45000)
        time.sleep(6)
        for h in pg.eval_on_selector_all('a[href*="/apartments/"]', 'els=>els.map(e=>e.href)'):
            m = re.search(r'/apartments/(\d+)[^/]*/[^/]+/([^/?#]+)$', h)
            if m:
                links[(m.group(1), m.group(2).upper())] = h
        d = _json('https://www.twotreesny.com/api/nestio', referer='https://www.twotreesny.com/availabilities/apartments')
    except Exception as e:
        uc.fail('feed', e)
        return []
    items = [x for v in d['data'].values() if v.get('label') == 'residential' for x in json.loads(v['data']).get('items', [])]
    out = []
    for x in items:
        if x.get('status') != 'Available' or x.get('listing_type') != 'For Rent' or (x.get('bedrooms') or 0) > 1 or not x.get('price'):
            continue
        b = x.get('building') or {}
        street, unit, beds = x.get('street_address') or b.get('street_address') or '', x.get('unit_number') or '', x.get('bedrooms') or 0
        gross = round(float(x['price']))
        inc = ' '.join(filter(None, [x.get('incentives'), x.get('incentives_marketing_description')]))
        m = FREE.search(inc)
        n = (WORDNUM.get(m.group(1).lower()) or float(m.group(1))) if m else 0
        tm = re.search(r'(\d{2})[- ]month', inc)
        term = int(tm.group(1)) if tm else (x.get('min_lease_term') or 12)
        net = round(gross * (term - n) / term) if n and not x.get('is_net_effective_price') else gross
        boro = zip_borough(b.get('postal_code') or '') or se_borough((b.get('neighborhood') or {}).get('name', ''))
        link = links.get((street.split(' ')[0], unit.upper()))
        loc = b.get('location') or {}
        out.append({'source': 'Two Trees',
                    'link': link or f"https://www.twotreesny.com/availabilities/apartments#{re.sub(r'[^a-z0-9]+', '-', (street + ' ' + unit).lower())}",
                    'title': f"{street} #{unit} {'studio' if beds == 0 else '1BR'} ({b.get('name') or 'Two Trees'})" + ('' if link else ' [no unit page; see availabilities]'),
                    'price': f'${net}', 'gross': gross, 'free': n,
                    'hood': f"{(b.get('neighborhood') or {}).get('name', '')}, {boro}".strip(', '), 'addr': f'{street} #{unit}',
                    'attrs': f"{'0BR' if beds == 0 else '1BR'}" + (f" {x['square_footage']} ft2" if x.get('square_footage') else '')
                             + f" {'no-fee' if 'no fee' in (x.get('renter_fee') or '').lower() else (x.get('renter_fee') or 'fee not stated')}"
                             + f" | available {x.get('date_available') or 'not stated'} | lease {x.get('min_lease_term') or '?'}-{x.get('max_lease_term') or '?'} mo"
                             + (f' | {inc}' if inc else ''),
                    'body': f"{x.get('description') or ''} {', '.join(x.get('amenities') or [])} {', '.join(b.get('amenities') or [])}",
                    'desc': f"{'no-fee' if 'no fee' in (x.get('renter_fee') or '').lower() else (x.get('renter_fee') or 'fee not stated')}; "
                            f"{', '.join((x.get('amenities') or []) + (b.get('amenities') or []))}; {' '.join((x.get('description') or '').split())}"[:700],
                    'posted': '', 'latlon': (loc['latitude'], loc['longitude']) if loc.get('latitude') else None,
                    'geocode': f'{street}, {boro}' if re.match(r'\d', street) else None,
                    'start': dt.date.fromisoformat(x['date_available'][:10]) if x.get('date_available') else None,
                    'flexible_start': True, 'flex_days': 30})
    uc.put('feed', out)
    print(f"twotrees: {len(out)} studio/1BR units, {sum(1 for r in out if '[no unit page' not in r['title'])} with a unit page "
          f"(cheapest ${min((int(r['price'][1:]) for r in out), default=0):,} net)", file=sys.stderr)
    return out


# ---- 2026-12-16 (the user: "anything we could be missing"): two more public JSON feeds, no bot checks.
def zumper(gross=(1500, 3800), max_pages=20):
    """Zumper's own search API, newest first, studio-1BR, all NYC. It carries landlord software feeds (Yardi, AppFolio, Nestio)
    and broker feeds. On 12/16, about 90 of 190 recent in-commute listings weren't in anything else we'd collected; the best are
    small landlords who post direct (MetroNest, East Village). Stops at the page where everything is past the age limit.
    Blueground is left out: its price is the cheapest date of a short stay (a $2,960 ad said $9,330/mo for a year)."""
    from archive_stale import MAX_AGE
    uc = sweep_cover.UnitCache('zumper')
    uc.expect(['studio+1BR newest'])
    got = uc.get('studio+1BR newest')
    if got is not None:
        return got
    url, today, found = 'https://www.zumper.com/api/svc/inventory/v1/listables/maplist/search', dt.date.today(), {}
    listed = lambda x: dt.date.fromtimestamp(x['listed_on'])
    try:
        for page in range(max_pages):
            d = _json(url, {'url': 'new-york-ny', 'limit': 50, 'offset': 50 * page, 'price': {'min': gross[0], 'max': gross[1]},
                            'bedrooms': {'min': 0, 'max': 1}, 'propertyTypes': {'exclude': [16, 17]}, 'external': True,
                            'descriptionLength': 580, 'sorts': 'newest'}, 'https://www.zumper.com/apartments-for-rent/new-york-ny')
            L = d.get('listables') or []
            for x in L:
                found.setdefault(x['url'], x)
            if not L or all((today - listed(x)).days > MAX_AGE for x in L):
                break
            time.sleep(random.uniform(1.5, 2.5))
    except Exception as e:
        uc.fail('studio+1BR newest', e)
        print(f'zumper: failed ({type(e).__name__}: {str(e)[:80]})', file=sys.stderr)
        return []
    out, bg = [], 0
    for x in found.values():
        if not x.get('min_price') or (x.get('min_bedrooms') or 0) > 1 or (today - listed(x)).days > MAX_AGE:
            continue
        if 'blueground' in f"{x.get('feed_name')} {x.get('brokerage_name')}".lower():
            bg += 1
            continue
        addr, beds = x['address'].strip(), x.get('min_bedrooms') or 0
        boro = zip_borough(x.get('zipcode') or '') or se_borough(x.get('neighborhood_name') or '')
        size, label = x.get('min_square_feet') or 0, 'studio' if beds == 0 else '1BR'
        by = x.get('brokerage_name') or x.get('agent_name') or 'lister not named'
        a = dt.date.fromisoformat(x['date_available']) if x.get('date_available') else None
        desc = ' '.join(re.sub(r'<[^>]+>', ' ', f"{x.get('title') or ''}. {x.get('short_description') or ''}").split())
        numbered = bool(re.match(r'\d', addr)) and not re.match(r'\d+(?:st|nd|rd|th)\b', addr, re.I)
        flags = [] if numbered else ['no street number given: get the exact address before anything else']
        if x.get('max_price') and x['max_price'] > x['min_price']:
            flags.append(f"lowest of several units (${x['min_price']:,}-${x['max_price']:,})")
        out.append({'source': 'Zumper', 'link': 'https://www.zumper.com' + x['url'],
                    'title': f"{addr} {label}" + (f' ({size} ft2)' if 100 < size < 5000 else ''), 'price': f"${x['min_price']}",
                    'hood': f"{x.get('neighborhood_name') or ''}, {boro}".strip(', '), 'addr': addr,
                    'attrs': f"{'0BR' if beds == 0 else '1BR'}" + (f' {size} ft2' if 100 < size < 5000 else '') + f" | listed by {by}",
                    'body': desc, 'desc': f'listed by {by}; {desc}'[:700], 'posted': listed(x).isoformat(), 'flag': '; '.join(flags),
                    'latlon': (x['lat'], x['lng']) if x.get('lat') else None, 'geocode': f"{addr.split('#')[0].strip()}, {boro}" if numbered else None,
                    'start': max(a, today) if a else None, 'flexible_start': True, 'flex_days': 45})
    uc.put('studio+1BR newest', out)
    print(f'zumper: {len(found)} read, {len(out)} studio/1BR listed in the last {MAX_AGE} days ({bg} Blueground short-stay prices left out)', file=sys.stderr)
    return out


def myspacenyc():
    """MySpaceNYC, a Brooklyn brokerage's own no-fee inventory (about 170 units, all sizes): exact unit, pin, available date, lease term
    and its own net price. On 12/16 all 17 studio/1BRs in range were new to us."""
    uc = sweep_cover.UnitCache('myspacenyc')
    uc.expect(['listings'])
    got = uc.get('listings')
    if got is not None:
        return got
    L, page, pages, today = [], 1, 1, dt.date.today()
    try:
        while page <= min(pages, 20):
            d = _json(f'https://myspacenyc.com/api/listings/db?page={page}&limit=50', referer='https://myspacenyc.com/search')
            L, pages, page = L + d['data'], d.get('pages') or 1, page + 1
            time.sleep(1.5)
    except Exception as e:
        uc.fail('listings', e)
        print(f'myspacenyc: failed ({type(e).__name__}: {str(e)[:80]})', file=sys.stderr)
        return []
    out = []
    for x in L:
        if x.get('listing_type') != 'residential' or x.get('bedrooms') is None or float(x['bedrooms']) > 1 or not x.get('price'):
            continue
        gross, beds, line = round(float(x['price'])), float(x['bedrooms']), x.get('price_line') or ''
        net = re.search(r'\$([\d,]+)\s*net', line)
        free = FREE.search(line)
        street, unit = x['address'].split(',')[0].strip(), (x.get('apartment') or '').strip()
        boro = zip_borough(x.get('zipcode') or '') or x.get('city') or ''
        label, a = 'studio' if beds == 0 else '1BR', dt.date.fromisoformat(x['available_date'][:10]) if x.get('available_date') else None
        added, edited = (x.get('added_at') or '')[:10], (x.get('last_edited') or '')[:10]
        terms = ' | '.join(filter(None, [line, x.get('rental_term') if 'No' not in (x.get('rental_term') or 'No') else '']))
        desc = ' '.join(f"{x.get('description') or ''} {x.get('property_description') or ''} {', '.join(map(str, x.get('amenities') or []))} "
                        f"{', '.join(map(str, x.get('amenities_building') or []))}".split())
        out.append({'source': 'MySpaceNYC', 'link': f"https://myspacenyc.com/building/{x['address_slug']}?unit={x['unit_id']}",
                    'title': f'{street} #{unit} {label}' + (f" ({x['sqft']} ft2)" if x.get('sqft') else ''),
                    'price': f"${net.group(1).replace(',', '') if net else gross}", 'gross': gross,
                    'free': (WORDNUM.get(free.group(1).lower()) or float(free.group(1))) if free else 0,
                    'hood': f"{x.get('neighborhood') or ''}, {boro}".strip(', '), 'addr': f'{street} #{unit}'.strip(' #'),
                    'attrs': f"{'0BR' if beds == 0 else '1BR'} {'no-fee' if x.get('no_fee') else x.get('pay_type') or 'fee not stated'}" + (f' | {terms}' if terms else ''),
                    'body': desc, 'desc': f"{'no-fee' if x.get('no_fee') else 'fee not stated'}; {terms}; {desc}"[:700],
                    'posted': added + (f' updated {int(edited[5:7])}/{int(edited[8:])}' if edited > added else ''),
                    'flag': 'application pending' if x.get('pending') else '',
                    'latlon': (float(x['latitude']), float(x['longitude'])) if x.get('latitude') else None,
                    'geocode': f'{street}, {boro}' if re.match(r'\d', street) else None,
                    'start': max(a or today, today), 'flexible_start': True, 'flex_days': 45})      # everything on the site is marked vacant
    uc.put('listings', out)
    print(f'myspacenyc: {len(L)} listings on the site, {len(out)} studio/1BR', file=sys.stderr)
    return out


def cityrealty():
    """CityRealty's rental search (the brokers' shared RLS listings), all pages: exact unit, pin and listed date, no bot check.
    It has no price filter we could find and its order is loose, so every page is read (33 pages, under a minute). Mostly a cross-check on
    StreetEasy: on 12/16, 8 of the 12 recent places in range were already collected. It gives no start date and no description."""
    from archive_stale import MAX_AGE
    uc = sweep_cover.UnitCache('cityrealty')
    uc.expect(['listings'])
    got = uc.get('listings')
    if got is not None:
        return got
    L, page, total, today = {}, 1, 1, dt.date.today()
    try:
        while (page - 1) * 52 < total and page <= 80:
            d = _json(f'https://www.cityrealty.com/rpc/search/get-rental-listings?page={page}&type=json',
                      referer='https://www.cityrealty.com/nyc/apartments-for-rent/search-results')
            total = d['tableTools']['pagination']['total']
            L.update((x['listing_id'], x) for x in d['items'])
            page += 1
            time.sleep(random.uniform(1, 1.6))
    except Exception as e:
        uc.fail('listings', e)
        print(f'cityrealty: failed on page {page} ({type(e).__name__}: {str(e)[:80]})', file=sys.stderr)
        return []
    out = []
    for x in L.values():
        size, listed = x['display_bedrooms'].lower(), dt.date.fromtimestamp(x['listed_date_timestamp'])
        if size not in ('studio', '1 bed') or not 1500 <= x['price_raw'] <= 3800 or x.get('rented') or x.get('in_contract') or (today - listed).days > MAX_AGE:
            continue
        street, unit, label = x['building_address'].strip(), (x.get('unit') or '').strip(), 'studio' if size == 'studio' else '1BR'
        tags_ = [t.replace('unit_', '').replace('bldg_', '').replace('_', ' ') for t in (x.get('listing_quick_filter') or []) + (x.get('building_quick_filter') or [])]
        tags_ = ['no-fee' if t == 'no fee' else 'doorman' if t == 'doorman' else t for t in tags_ if t not in ('popular', 'rental')]
        out.append({'source': 'CityRealty', 'link': 'https://www.cityrealty.com' + x['url_listing'], 'title': f'{street} #{unit} {label}' if unit else f'{street} {label}',
                    'price': f"${x['price_raw']}", 'hood': f"{x['hood']}, {x['borough']}", 'addr': f'{street} #{unit}' if unit else street,
                    'attrs': f"{'0BR' if label == 'studio' else '1BR'} | {', '.join(tags_)}", 'body': '', 'desc': ', '.join(tags_), 'posted': listed.isoformat(),
                    'latlon': (x['lat'], x['lng']) if x.get('lat') else None, 'geocode': f"{street}, {x['borough']}" if re.match(r'\d', street) else None})
    uc.put('listings', out)
    print(f'cityrealty: {len(L)} of {total} rentals read, {len(out)} studio/1BR listed in the last {MAX_AGE} days', file=sys.stderr)
    return out


AIRBNB_AREAS = ['Manhattan--New-York--NY', 'Brooklyn--New-York--NY', 'Long-Island-City--Queens--NY']


def _airbnb_ready(pg, most=25):
    """Scroll until the results are complete. Since 11/2026 the last cards and the page numbers only render after scrolling.
    12/16: was a fixed 13 s per page; the page is done when the page-number bar is there and the number of cards has stopped growing
    (3-8 s, longer when the machine is busy). Results that fit on one page have no bar, so those get 13 s as before."""
    t0, last, same = time.time(), 0, 0
    while time.time() - t0 < most:
        time.sleep(0.7)
        pg.mouse.wheel(0, 3000)
        n, bar = pg.evaluate('''()=>[[...document.querySelectorAll('div[data-testid="card-container"]')].filter(e=>/monthly/.test(e.innerText)).length,
                                     !!document.querySelector('nav[aria-label*="agination" i] a, nav[aria-label*="agination" i] button')]''')
        same = same + 1 if n == last and n else 0
        last = n
        if same >= 2 and (bar or time.time() - t0 > 13) and time.time() - t0 > 4:
            return


def airbnb(br, checkin, months=6, max_pages=8):
    """Airbnb monthly stays (30+ nights are legal in NYC under Local Law 18). Entire place only.
    Price = the card's MONTHLY figure (long-stay discount applied); confirm the all-in total incl. fees/taxes at checkout.
    Coordinates come from the search page's embedded data (Airbnb fuzzes pins ~150 m — fine for commute routing)."""
    import base64
    y, m = checkin.year + (checkin.month - 1 + months) // 12, (checkin.month - 1 + months) % 12 + 1
    checkout = checkin.replace(year=y, month=m)
    out, seen = [], set()
    uc = sweep_cover.UnitCache('airbnb')                    # 11/30: each search area (all its pages) is a unit (sweep_cover)
    uc.expect(list(AIRBNB_AREAS))
    for area in AIRBNB_AREAS:
        got = uc.get(area)
        if got is not None:
            for r in got:
                lid = r['link'].rstrip('/').rsplit('/', 1)[-1]
                if lid not in seen:
                    seen.add(lid); out.append(r)
            continue
        n0, area_err = len(out), None
        pg = br.new_page(user_agent=UA, locale='en-US')
        url = (f'https://www.airbnb.com/s/{area}/homes?checkin={checkin}&checkout={checkout}&adults=1'
               f'&room_types%5B%5D=Entire%20home%2Fapt&price_filter_input_type=2&price_max=3500&monthly_length={months}'
               '&search_type=filter_change')
        for page_no in range(1, max_pages + 1):
            try:
                pg.goto(url, wait_until='domcontentloaded', timeout=60000)
                _airbnb_ready(pg)
                html = pg.content()
            except Exception as e:
                print(f'airbnb: {area} page {page_no} failed ({type(e).__name__}); --fill-gaps redoes this area', file=sys.stderr)
                area_err = e
                break
            coords = {}
            for b64, la, lo in re.findall(r'"DemandStayListing","id":"([A-Za-z0-9=+/]+)","location":\{"__typename":"DemandStayListingLocation",'
                                          r'"coordinate":\{"__typename":"Coordinate","latitude":([\d.-]+),"longitude":([\d.-]+)\}', html):
                try:
                    coords[base64.b64decode(b64).decode().split(':')[-1]] = (float(la), float(lo))
                except Exception:
                    pass
            for h, txt in pg.eval_on_selector_all('div[data-testid="card-container"]',
                                                  'els=>els.map(e=>[e.querySelector("a[href*=\'/rooms/\']")?.href, e.innerText])'):
                lid = re.search(r'/rooms/(\d+)', h or '')
                if not lid or lid.group(1) in seen:
                    continue
                seen.add(lid.group(1))
                lines = [ln.strip() for ln in txt.split('\n') if ln.strip() and ln.strip() not in (',', '·')]
                # the card's type line ("Room in …" vs "Apartment in …") is stable; titles get rewritten, so they can't be trusted
                if any(re.match(r'(?:Room|Private room|Shared room|Hotel room) in\b', ln) for ln in lines[:4]):
                    continue
                monthly = re.search(r'\$([\d,]+) monthly', txt) or re.search(r'\$([\d,]+)\s*\n?\s*monthly', txt)
                if not monthly:
                    continue
                name = next((ln for ln in lines[2:] if len(ln) > 25 and '$' not in ln and 'rating' not in ln), lines[1] if len(lines) > 1 else '')
                studio = bool(re.search(r'\bstudio\b', txt, re.I)) and not re.search(r'\b1 bedroom\b', txt)
                out.append({'source': 'Airbnb', 'link': f'https://www.airbnb.com/rooms/{lid.group(1)}', 'title': name[:90],
                            'price': '$' + monthly.group(1), 'hood': area.split('--')[0].replace('-', ' '), 'addr': '',
                            'attrs': ('0BR' if studio else ('1BR' if re.search(r'\b1 bedroom\b', txt) else
                                      (re.search(r'\b([2-9]) bedrooms\b', txt).group(1) + 'BR' if re.search(r'\b([2-9]) bedrooms\b', txt) else '1BR')))
                                     + ' furnished',
                            'body': ' '.join(lines)[:400] + ' | price is monthly w/ long-stay discount; verify all-in incl. fees/taxes',
                            'posted': '', 'latlon': coords.get(lid.group(1)), 'start': checkin, 'end': checkout})
            # the "Next" arrow, else the numbered link for the next page inside the pagination nav
            nxt = (pg.eval_on_selector_all('a[aria-label="Next"]', 'els=>els.map(e=>e.href)')
                   or pg.eval_on_selector_all('nav[aria-label*="agination" i] a',
                                              f'els=>els.filter(e=>e.innerText.trim()=="{page_no + 1}").map(e=>e.href)'))
            if not nxt:
                break
            url = nxt[0]
        pg.close()
        if area_err:
            uc.fail(area, area_err)                      # this run keeps the pages it did read; --fill-gaps redoes the area
        else:
            uc.put(area, out[n0:])
    print(f'airbnb: {len(out)} entire-place monthly stays from {checkin}', file=sys.stderr)
    return out


SE_BOROUGH = {'fort-greene': 'Brooklyn', 'clinton-hill': 'Brooklyn', 'boerum-hill': 'Brooklyn', 'downtown-brooklyn': 'Brooklyn',
              'williamsburg': 'Brooklyn', 'greenpoint': 'Brooklyn', 'park-slope': 'Brooklyn', 'prospect-heights': 'Brooklyn',
              'cobble-hill': 'Brooklyn', 'carroll-gardens': 'Brooklyn', 'dumbo': 'Brooklyn', 'brooklyn-heights': 'Brooklyn',
              'crown-heights': 'Brooklyn',
              'long-island-city': 'Queens', 'astoria': 'Queens', 'jackson-heights': 'Queens', 'sunnyside': 'Queens'}


def se_borough(hood, link=''):
    """StreetEasy mixes featured listings from other hoods into a search, so take the borough from the card's hood.
    11/30: the building slug in the link names the borough when it isn't Manhattan ('414-gerard-avenue-bronx'), and an
    unknown hood used to default to Manhattan, so a Mott Haven (Bronx) listing was labeled 'Mott Haven, Manhattan'."""
    b = re.search(r'/building/[^/]*-(bronx|brooklyn|staten_island)/', link or '')
    if b:
        return b.group(1).replace('_', ' ').title()
    if re.search(r'\bbronx\b|mott haven|concourse|melrose|morrisania|port morris|highbridge|hunts point|longwood|'
                 r'fordham|kingsbridge|riverdale|tremont|belmont|soundview|throgs|pelham|wakefield|norwood', hood, re.I):
        return 'Bronx'
    slug = hood.lower().replace(' ', '-').replace("'", '')
    # 12/09: 'Stuyvesant Heights' (The Hartby, 788 Willoughby Ave: link 'the-hartby/526' names no borough) fell to Manhattan
    return SE_BOROUGH.get(slug) or ('Brooklyn' if re.search(r'brooklyn|williamsburg|bedford|stuyvesant heights|bushwick|coney|crown|'
                                                            r'flatbush|gowanus|red hook|sunset|bay ridge|greenpoint|park slope|prospect|'
                                                            r'cobble|carroll|boerum|fort greene|clinton hill|dumbo|ocean hill|'
                                                            r'weeksville|lefferts|windsor terrace|kensington|ditmas|brownsville|'
                                                            r'east new york|cypress hills', hood, re.I)
                                    else 'Queens' if re.search(r'hunters point|long island|astoria|rego|sunnyside|woodside|'
                                                               r'jackson|flushing|ridgewood|forest hills', hood, re.I) else 'Manhattan')


def zip_borough(z):
    """NYC ZIP prefixes: 100-102 Manhattan, 103 Staten Island, 104 Bronx, 112 Brooklyn, 110/111/113/114/116 Queens."""
    p = str(z)[:3]
    return {'100': 'Manhattan', '101': 'Manhattan', '102': 'Manhattan', '103': 'Staten Island', '104': 'Bronx',
            '112': 'Brooklyn'}.get(p) or ('Queens' if p in ('110', '111', '113', '114', '116') else '')


def zillow_csv():
    """Rows from zillow_via_my_chrome.ipynb (the user's Chrome; they clear every check). Every listing is kept as its own row.
    StreetEasy overlap is decided later by match_zillow.py, which only sets a listing aside when address, unit, beds and
    price are all identical (the user 2026-11-27: "make 100% sure they are the same listing before filtering out")."""
    files = sorted(HERE.glob('listings_zillow_*.csv'), key=lambda f: f.stat().st_mtime)
    if not files:
        print('zcsv: no listings_zillow_*.csv — run zillow_via_my_chrome.ipynb first', file=sys.stderr)
        return []
    out = []
    for r in csv.DictReader(open(files[-1], encoding='utf-8')):
        try:
            price = int(float(r['price']))
        except ValueError:
            continue                                     # no price on the card: nothing to rank
        try:
            beds = str(int(float(r['beds'])))
        except ValueError:
            beds = ''
        boro = zip_borough(r['zip']) or ('Brooklyn' if r['city'] == 'Brooklyn' else 'Manhattan' if r['city'] in ('New York', 'Manhattan') else 'Queens')
        street = (r['street'] or r['address'].split(',')[0]).strip()
        latlon = (float(r['lat']), float(r['lon'])) if r['lat'] and r['lon'] else None
        label = 'Studio' if beds == '0' else f'{beds}BR' if beds else 'beds not stated (scored as studio)'
        building = r['is_building'] == 'True'
        title = f"{street} — {label}" + (f" ({r['building_name'] or 'building'}: lowest listed price for this size)" if building else '')
        start = None
        av = r.get('available', '')
        ms = re.search(r'\b(1[6-9]\d{11})\b', av)               # epoch milliseconds
        if ms:
            start = dt.datetime.fromtimestamp(int(ms.group(1)) / 1000, dt.timezone.utc).date()   # UTC: local time turned Jan 1 into Dec 31
        elif re.search(r'20\d\d-\d\d-\d\d', av):
            start = dt.date.fromisoformat(re.search(r'20\d\d-\d\d-\d\d', av).group(0))
        elif re.search(r'\bnow\b', av, re.I):
            start = dt.date.today()
        out.append({'source': 'Zillow', 'link': r['link'], 'title': title, 'price': f'${price}', 'hood': boro, 'addr': street,
                    'attrs': '0BR' if beds in ('0', '') else f'{beds}BR', 'body': f"{r['status']} {r['raw']}", 'posted': '',
                    'latlon': latlon, 'geocode': f'{street}, {boro}' if re.match(r'\d', street) else None,
                    **({'start': start} if start else {'assumed_start': True})})
    print(f'zcsv: {len(out)} rows from {files[-1].name}', file=sys.stderr)
    return out


def streeteasy_csv():
    """Rows from streeteasy_via_my_chrome.ipynb (the user signs in + clears checks in their own Chrome; the notebook reads the pages)."""
    files = sorted((f for f in HERE.glob('listings_streeteasy_*.csv') if '_detail_' not in f.name), key=lambda f: f.stat().st_mtime)   # name sort breaks at New Year
    if not files:
        print('secsv: no listings_streeteasy_*.csv — run streeteasy_via_my_chrome.ipynb first', file=sys.stderr)
        return []
    # listing-page details (notebook cell 5): available date, fee, sqft — keyed by link, newest file wins
    detail = {}
    for f in sorted(HERE.glob('listings_streeteasy_detail_*.csv'), key=lambda f: f.stat().st_mtime):
        for d in csv.DictReader(open(f, encoding='utf-8')):
            detail[d['link']] = d
    out = []
    for r in csv.DictReader(open(files[-1], encoding='utf-8')):
        d = detail.get(r['link'], {})
        if d.get('available', '').startswith('gone'):
            continue                           # listing page says delisted / off market
        if d.get('available'):
            r['available'] = d['available']
        if d.get('net_effective'):
            r['net_price'] = d['net_effective']
        if d.get('fee') == 'no fee':
            r['no_fee'] = 'True'
        if d.get('sqft'):
            r['raw'] = f"{d['sqft']} ft2 " + r['raw']
        if d.get('fee') and d['fee'] != 'no fee':
            r['raw'] += f" | {d['fee']}"
        boro = se_borough(r['hood'], r['link'])
        street = re.split(r'\s+#|\s+(?:Apt|Unit)\b', r['address'])[0].strip()
        av = (r['available'] or '').strip()
        start = dt.date.today() if av.lower() in ('now', 'immediately') else (dates_from(f'available {av}')[0] if av else None)
        # 2026-12-10 (user: "yes treat them as jan start"): a unit vacant now / free in December is kept like Nooklyn's and
        # LeaseBreak's ("ask Jan"; sync_se_starts.py labels it and grades the lease C) instead of going to the Dec watchlist
        early = bool(start and start < dt.date(2027, 1, 1))
        if early:
            start = max(start, dt.date.today())
        price = r['net_price'] or r['price']
        body = r['raw'] + (' ' + r['concession'] if r['concession'] else '')
        if r['net_price']:
            body = FREE.sub('', body)          # StreetEasy already netted the concession; don't subtract it twice
        out.append({'source': 'StreetEasy', 'link': r['link'], 'title': f"{r['address']} — {FREE.sub('', r['raw'])[:60]}", 'price': f'${price}',
                    'gross': int(r['price']) if r['net_price'] and str(r['price']).isdigit() else None,
                    'hood': f"{r['hood']}, {boro}", 'addr': r['address'],
                    'attrs': ('0BR' if r['beds'] == 'studio' else r['beds']) + (' no-fee' if r['no_fee'] == 'True' else ''),
                    'body': body, 'posted': '', 'latlon': None,
                    'geocode': f'{street}, {boro}' if re.match(r'\d', street) else None, 'approx_loc': not re.match(r'\d', street),
                    # the user (2026-10-25): treat undated StreetEasy listings as in-window and judge them on the deal
                    **({'start': start} if start else {'assumed_start': True}),
                    **({'flexible_start': True, 'flex_days': 30} if early else {})})
    print(f'secsv: {len(out)} rows from {files[-1].name}', file=sys.stderr)
    return out


def leasebreak_csv():
    """Fallback: rows scraped by leasebreak_scrape_via_my_chrome.ipynb (your real Chrome) when headless LeaseBreak is blocked."""
    path = HERE / 'listings_leasebreak_priced.csv'
    if not path.exists() or 'moveout' not in open(path, encoding='utf-8').readline():   # July-format file lacks it
        print('lbcsv: no Phase-2 listings_leasebreak_priced.csv — run the notebook first', file=sys.stderr)
        return []
    out = []
    for r in csv.DictReader(open(path, encoding='utf-8')):
        d = lambda s: dt.date.fromisoformat(s) if s and s != 'None' else None
        parts = re.match(r'(\d+[\w-]*\s+(?:[^,]*?\s)?(?:Avenue [A-D]|Street|St|Avenue|Ave|Place|Pl|Road|Rd|Boulevard|Blvd|Drive|Dr|Lane|Ln|Row|Way|Broadway|Plaza|Terrace|Court|Ct)\b)\s*(.*)', r['address'])
        out.append({'source': 'LeaseBreak (Chrome)', 'link': r['link'], 'title': r['raw'][:90], 'price': f"${r['rent']}",
                    'hood': ((parts.group(2) if parts else r['address']) + ', ' + r['borough']).strip(', '),
                    'addr': parts.group(1) if parts else '', 'attrs': '0BR' if r['beds'].lower() in ('studio', '0') else f"{r['beds']}BR",
                    'body': r['raw'], 'posted': '', 'latlon': None, 'geocode': f"{parts.group(1)}, {r['borough']}" if parts else None,
                    'start': d(r['movein']), 'end': d(r['moveout']), 'flexible_start': True, 'flex_days': 76})
    print(f'lbcsv: {len(out)} rows from {path.name}', file=sys.stderr)
    return out


INSCOPE = re.compile(r'west village|greenwich|soho|tribeca|hudson sq|chelsea|lower east|east village|noho|nolita|little italy|chinatown|'
                     r'two bridges|financial|battery|flatiron|gramercy|union sq|hell.?s kitchen|clinton|midtown west|upper west|lincoln sq|'
                     r'morningside|manhattan valley|harlem|hamilton|manhattanville|fort greene|clinton hill|boerum|downtown brooklyn|'
                     r'brooklyn heights|cobble|carroll|dumbo|vinegar|gowanus|park slope|williamsburg|greenpoint|long island city|hunters point', re.I)


# ---------------------------------------------------------------- pipeline
_hood_cache = {}
_addr_cache = {}
GEOCACHE = HERE / '.gtfs' / 'geocache.json'      # git-ignored; successful lookups only, so transient failures retry


def load_geocache():
    try:
        d = json.loads(GEOCACHE.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return
    _addr_cache.update({k: tuple(v) for k, v in d.get('addr', {}).items()})
    _hood_cache.update({k: tuple(v) for k, v in d.get('hood', {}).items()})


def save_geocache():
    GEOCACHE.parent.mkdir(exist_ok=True)
    GEOCACHE.write_text(json.dumps({'addr': {k: v for k, v in _addr_cache.items() if v},
                                    'hood': {k: v for k, v in _hood_cache.items() if v}}), encoding='utf-8')


def addr_point(q):
    if not q:
        return None
    if q not in _addr_cache:
        try:
            pt, label = commute.geocode(q)
            _addr_cache[q] = pt if pt and 'low-confidence' not in label else None
        except Exception:
            _addr_cache[q] = None
    return _addr_cache[q]


# Craigslist map pins are approximate. 11/23 example: the City College 1BR's pin sat near 141st, but the building is
# 612 W 138th, which is 3 min faster and a commute grade better. When the post's map address has a house number,
# geocode it near the pin (GeoSearch focus.point) and use it if the number matches and it's within ~1 km of the pin.
CL_STREET = re.compile(r"^\s*(\d+[A-Za-z]?)\s+(?:near\s+)?((?:[NSEW]\.?\s|North |South |East |West )?[\w' .-]{1,40}?"
                       r"(?:Street|St|Avenue|Ave|Place|Pl|Road|Rd|Boulevard|Blvd|Broadway|Drive|Dr|Parkway|Pkwy|Terrace|Lane|Court|Ct)\b)", re.I)


def cl_street_point(addr, pin):
    m = CL_STREET.match(addr or '')
    if not m or not pin or re.search(r'&|/|\band\b', addr, re.I):
        return None                                  # cross streets / no number: the pin is as good as it gets
    q = f'{m.group(1)} {m.group(2)}'
    key = f'cl:{q.lower()}|{pin[0]:.3f},{pin[1]:.3f}'
    if key not in _addr_cache:
        _addr_cache[key] = None
        try:
            url = (f'https://geosearch.planninglabs.nyc/v2/search?size=1&text={urllib.parse.quote(q)}'
                   f'&focus.point.lat={pin[0]}&focus.point.lon={pin[1]}')
            f = json.load(urllib.request.urlopen(url, timeout=20))['features']
            if f and f[0]['properties'].get('label', '').startswith(m.group(1).upper() + ' '):
                lo, la = f[0]['geometry']['coordinates']
                if commute.walk_s((la, lo), pin) <= 900:     # within a ~15-min walk of the pin, else it matched a namesake
                    _addr_cache[key] = (la, lo)
        except Exception:
            pass
    return _addr_cache[key]


# 12/16: names the geocoder puts in the wrong place ("Central Harlem" landed in Central Park, "Lower East Side / Chinatown" in
# the East Village) or can't find (a misspelling). The points are the middle of each neighborhood.
HOOD_FIX = [(re.compile(r'central harlem', re.I), (40.8095, -73.9465)),
            (re.compile(r'lower east side ?/|/ ?(?:lower east side|les)\b', re.I), (40.7165, -73.9905)),
            (re.compile(r'prospect lef+erts? ', re.I), (40.6592, -73.9533))]


def hood_point(hood):
    for pat, pt in HOOD_FIX:
        if pat.search(hood):
            return pt
    if hood not in _hood_cache:
        try:
            _hood_cache[hood] = commute.geocode(hood + ('' if re.search(r'brooklyn|queens|new york|manhattan', hood, re.I) else ', Manhattan'))[0]
        except Exception:
            _hood_cache[hood] = None
        time.sleep(1)   # Nominatim etiquette
    return _hood_cache[hood]


DEFAULT_SOURCES = 'cl,june,lp,avalon,airbnb,nooklyn,tfc,twotrees,zumper,myspace,cityrealty'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--start', default='2027-01-01')
    ap.add_argument('--end', default='2027-03-31')   # widened from Feb 21 on 2026-10-25 (user: March starts OK)
    ap.add_argument('--max-net', type=int, default=3200)
    ap.add_argument('--min-term-days', type=int, default=150)
    ap.add_argument('--tag', default='', help='suffix for the output CSV (parallel/partial runs)')
    # LeaseBreak is read through the user's own Chrome: leasebreak_scrape_via_my_chrome.ipynb, then --sources lbcsv.
    # 12/06: + nooklyn, tfc, twotrees (public JSON feeds, no bot checks)
    ap.add_argument('--sources', default=DEFAULT_SOURCES)
    ap.add_argument('--fill-gaps', action='store_true',
                    help="re-use today's finished search/listing pages and fetch only the ones that failed or were never "
                         'reached (run with the same --sources/--tag as the run you are completing)')
    a = ap.parse_args()
    w0, w1 = dt.date.fromisoformat(a.start), dt.date.fromisoformat(a.end)
    sweep_cover.REUSE['on'] = a.fill_gaps
    if a.fill_gaps:
        print("fill-gaps: re-using today's finished pages, fetching only failed / missing ones", file=sys.stderr)

    from playwright.sync_api import sync_playwright
    sources = {'cl': lambda br, relaunch: craigslist(br, relaunch),
               'june': lambda br, _: june_homes(br.new_page(user_agent=UA)),
               'lp': lambda br, _: listings_project(br.new_page(user_agent=UA)),
               'avalon': lambda br, _: avalon(br.new_page(user_agent=UA)),
               'nooklyn': lambda br, _: nooklyn(a.max_net),
               'tfc': lambda br, _: tf_cornerstone(),
               'twotrees': lambda br, _: two_trees(br.new_page(user_agent=UA)),
               'zumper': lambda br, _: zumper(),
               'myspace': lambda br, _: myspacenyc(),
               'cityrealty': lambda br, _: cityrealty(),
               # check in the day after the current lease ends (BRIDGE_END)
               'airbnb': lambda br, _: airbnb(br, max(w0, BRIDGE_END + dt.timedelta(days=1))),
               'lbcsv': lambda br, _: leasebreak_csv(),
               'secsv': lambda br, _: streeteasy_csv(),
               'zcsv': lambda br, _: zillow_csv()}            # opt-in: --sources zcsv (zillow_via_my_chrome.ipynb output)      # opt-in: --sources secsv (StreetEasy notebook output)      # opt-in: --sources lbcsv (notebook output)
    def fetch(name):
        """One source, start to finish, in its own thread with its own Playwright and browser."""
        t0 = time.time()
        with sync_playwright() as p:
            launch = lambda: p.chromium.launch(headless=True, channel='chromium')   # full Chromium; headless_shell isn't installed
            br = launch()     # fresh browser per source: hundreds of CL detail pages once crashed the shared tab and killed the run
            try:
                return sources[name](br, launch)
            except Exception as e:
                print(f'{name}: FAILED ({type(e).__name__}: {str(e)[:100]}) — continuing without it', file=sys.stderr)
                return []
            finally:
                print(f'[{name} done in {(time.time() - t0) / 60:.1f} min]', file=sys.stderr, flush=True)
                run_log.record(f'sweep {name}', t0, detail='fetch' + (' (fill-gaps)' if a.fill_gaps else ''))
                try:
                    br.close()
                except Exception:
                    pass

    # 2026-12-15: different sites are read at the same time (up to 4). Every source is one site, read one page at a time with
    # the same pauses as before. Longest first; results are joined in the fixed source order, so dedupe keeps the same copy.
    from concurrent.futures import ThreadPoolExecutor
    wanted = [n for n in sources if n in a.sources.split(',')]
    longest_first = sorted(wanted, key=lambda n: ['cl', 'airbnb', 'june', 'nooklyn', 'lp'].index(n) if n in ('cl', 'airbnb', 'june', 'nooklyn', 'lp') else 9)
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {n: pool.submit(fetch, n) for n in longest_first}
        raw = [r for n in wanted for r in jobs[n].result()]
    print(f'[fetching done; {len(raw)} listings to filter]', file=sys.stderr, flush=True)
    t_step = [time.time()]

    def step(name):                                        # so a slow step shows up in the run's output
        print(f'[{name}: {time.time() - t_step[0]:.0f} s]', file=sys.stderr, flush=True)
        run_log.record(f"sweep{' [' + a.tag + ']' if a.tag else ''} {name}", t_step[0])
        t_step[0] = time.time()

    # 11/30 coverage check (the sweep's version of the notebooks' cell 4c): what each scraper covered, what failed or
    # was never reached, and whether today's Chrome-notebook files cover every area
    cov = []
    gaps = sweep_cover.coverage_report(cov.append) if sweep_cover._CACHES else 0
    if any(s in a.sources.split(',') for s in ('secsv', 'zcsv', 'lbcsv')):
        if not cov:
            cov.append('\nCOVERAGE:')
        nb_gaps = sweep_cover.notebook_coverage(a.sources.split(','), cov.append)
    else:
        nb_gaps = 0
    print('\n'.join(cov), file=sys.stderr)

    known = set()
    pc = HERE.parent / 'pipeline.csv'
    if pc.exists():
        known = {r['Link'] for r in csv.DictReader(open(pc, encoding='utf-8'))}
    net = commute.load()
    reposts = {}
    for r in raw:
        k = (re.sub(r'\W', '', r['title'].lower())[:40], r['price'])
        reposts[k] = reposts.get(k, 0) + 1

    # every link any past sweep surfaced, with first-seen date + price -> "NEW since last run" and price drops
    hist_file, today = HERE / 'seen_listings.csv', dt.date.today().isoformat()
    hist = {}
    if hist_file.exists():
        hist = {h['link']: h for h in csv.DictReader(open(hist_file, encoding='utf-8'))}
    elif (HERE / 'seen_links.txt').exists():          # one-time migration from the old link-only list
        hist = {ln: {'link': ln, 'first_seen': '', 'first_price': '', 'last_seen': '', 'last_price': ''}
                for ln in (HERE / 'seen_links.txt').read_text(encoding='utf-8').split()}
    seen_before = set(hist)
    load_geocache()
    rows, medians, seen, dropped = [], {'studio': [], '1br': []}, set(), {}
    for r in raw:
        text = f"{r['title']} {r['attrs']} {r['body']}"
        price = int(re.sub(r'[^\d]', '', r['price'].split('.')[0]) or 0)
        config = 'studio' if re.search(r'\b0BR\b|studio', r['attrs'] + ' ' + r['title'], re.I) else '1br'
        if r['source'] == 'Craigslist':
            why_room = cl_room(r['title'], r['attrs'], r['body'])
            if not why_room and CL_WEEKLY.search(f"{r['attrs']} {r['body']}"):
                why_room = 'price is per week or per night'
            if why_room:
                dropped['Craigslist: ' + why_room.split(' (')[0]] = dropped.get('Craigslist: ' + why_room.split(' (')[0], 0) + 1
                continue
        elif re.search(r'\b[2-9]BR\b|private [\w ]{0,20}room\b|room for rent|bedroom in (?:a )?\d|\broom w(?:/|ith) private|furnished room\b',
                       r['attrs'] + ' ' + r['title'], re.I):
            continue                                         # rooms / 2BR+ aren't the splurge product
        start, end = (r['start'], r.get('end')) if r.get('start') else dates_from(text, r.get('attr_avail'))
        if r['source'] in ASK_JAN:
            if start and start < w0:
                # "available now" is Craigslist's default; a start the ad itself gives inside the window is the real one
                own = [d for d in (parse_date(k.groups()) for k in START_KW.finditer(f"{r['title']} . {r['body']}")) if d and w0 <= d <= w1]
                if own and not end:
                    start = own[0]
                elif start >= w0 - dt.timedelta(days=45):
                    # 12/16: free now / in December is "ask Jan" here too, like Nooklyn, LeaseBreak and StreetEasy. These went to
                    # the _decwatch file, which the scorer never reads
                    start = max(start, dt.date.today())
                    r['flexible_start'], r['flex_days'] = True, 45
            if not end and (r.get('cat') == 'sub' or lease_type(r['source'], text) == 'sublet'):
                end = stay_end(r['title'], r['body'], max(start or w0, w0))
            if not end and lease_type(r['source'], text) == 'takeover' and (k := _LEASE_END.search(r['body'])):
                end = parse_date(k.groups())
                end = end if end and end > max(start or w0, w0) else None
            if not end and (k := _SOMEONE.search(r['body'])):
                end = max(start or w0, w0) + dt.timedelta(days=round(int(k.group(2) or k.group(1)) * (7 if k.group(3)[0].lower() == 'w' else 30.4)))
        # a feed that states its own months-free deal (Nooklyn / TF Cornerstone / Two Trees) already gives the net over the
        # real lease term; re-reading 'N months free' from the text would discount it twice
        free, net_rent = (r['free'], price) if 'free' in r else concession(text, price)
        gross = int(r['gross']) if r.get('gross') else (stated_gross(text, price) if free else 0) or price
        h = hist.get(r['link'])
        drop = int(h['first_price']) - net_rent if h and h.get('first_price') else 0
        hist[r['link']] = {'link': r['link'], 'first_seen': h['first_seen'] if h else today,
                           'first_price': (h.get('first_price') if h else '') or net_rent, 'last_seen': today, 'last_price': net_rent}
        pt = r['latlon'] or addr_point(r.get('geocode'))
        if r['source'] == 'Craigslist':
            pt = cl_street_point(r['addr'], r['latlon']) or pt
        approx = pt is None                                 # falling back to a neighborhood centroid
        if approx and r['hood']:
            pt = hood_point(r['hood'])
        if pt and pt[1] < -74.02:
            continue                                         # west of the Hudson = NJ
        c = commute.commute(net, f'{pt[0]},{pt[1]}') if pt else {'error': 'no location'}
        mins = c.get('median_min')
        if mins is not None and price <= 3200 and mins <= 45:
            medians[config].append(price)
        # --- filters
        why = []
        if area := hoods.ruled_out(None if approx else pt, r['hood'], r['title']):
            why.append(f'in {area} (ruled out by the user)')
        if net_rent > a.max_net:
            why.append(f'net ${net_rent} > ${a.max_net}')
        if mins is not None and mins > 45:
            why.append(f'commute {mins} min')
        if pt and mins is None:
            why.append('no subway within walking range')
        flex_ok = r.get('flexible_start') and start and start <= w1 and (
            r.get('flex_days') is None or start >= w0 - dt.timedelta(days=r['flex_days']))
        if start and not (w0 <= start <= w1) and not flex_ok:
            why.append(f'starts {start}')
        if end and (end - max(start or w0, w0)).days < a.min_term_days:
            why.append(f'short term (ends {end})')
        # early-bird lever: a listing starting a few weeks before the window, unrented by mid-Nov, is a landlord who may
        # take a Jan 1 start rather than eat a holiday vacancy — keep those on a separate negotiation watchlist
        watch_only = bool(start and w0 - dt.timedelta(days=45) <= start < w0 and why == [f'starts {start}'])
        if why and not watch_only:
            for w in why:
                k = f"{r['source']}: " + re.sub(r'[$ ]*\d[\d,-]*.*$', '', w).strip()
                dropped[k] = dropped.get(k, 0) + 1
            continue
        rkey = (re.sub(r'\W', '', r['title'].lower())[:40], r['price'])   # the repost counter's key (see `reposts` above)
        key = rkey
        if r['source'] == 'Zillow':
            # 11/27 (user): never merge listings unless certain. Zillow rows are only "the same" when they are literally the same
            # listing link, size and price; two units in one building share a map pin and often a price, and are NOT the same.
            key = ('zillow', r['link'], config, r['price'])
        # brokers repost one unit under keyword-stuffed titles ("...BUSHWICK sunset park" / "...BUSHWICK prospect hei"),
        # so an exact map pin + price + size is the same listing too. Craigslist only: on Zillow a pin is a building.
        unit = re.search(r'(?:#|\bapt\.?|\bapartment|\bunit)\s*#?([A-Z]{0,2}\d+[A-Z]?|[A-Z])\b', r['title'], re.I)
        pin = (round(r['latlon'][0], 4), round(r['latlon'][1], 4), price, config, unit.group(1).upper() if unit else '') if r['latlon'] and r['source'] == 'Craigslist' else None
        if key in seen or (pin and pin in seen):
            dropped[f"{r['source']}: repost of one already kept"] = dropped.get(f"{r['source']}: repost of one already kept", 0) + 1
            continue
        seen.update(filter(None, [key, pin]))
        # 11/30: was reposts[key]; the Zillow dedupe key isn't a reposts key, so the first Zillow run died with a KeyError
        flags = scam_flags(text, net_rent, config, reposts[rkey]) + (cl_bait(r['attrs'], r['title'], net_rent) if r['source'] == 'Craigslist' else [])
        lease = lease_type(r['source'], text)
        rows.append({
            'source': r['source'], 'lease': lease, 'title': r['title'][:90], 'config': config,
            'gross': gross, 'free_months': free,
            'net': net_rent, 'hood': r['hood'], 'addr': r['addr'], 'start': start or ('ASSUMED (SE)' if r.get('assumed_start') else 'UNDATED-verify'), 'end': end or '',
            'commute_min': mins if mins is not None else 'n/a', 'loc': 'APPROX (hood)' if approx else 'exact',
            'route': c.get('route', c.get('error', '')),
            'walk_min': c.get('walk_min', ''), 'station_walk': c.get('station_walk_min', ''), 'work_walk': c.get('work_walk_min', ''), 'one_seat': c.get('one_seat', ''),
            'commute_flag': '' if mins is None or mins <= 30 else ('35+' if mins > 35 else '30-35'),
            'scam_flags': '; '.join(flags), 'warn': '; '.join(warn_flags(text) + (['poster ticked "private room": confirm it is the whole apartment']
                                                   if r['source'] == 'Craigslist' and re.search('private room', r['attrs'], re.I) else [])
                                 + ([r['flag']] if r.get('flag') else [])
                                 + ([f'the map pin is only the center of ZIP {z}: ask for the address, it may be in an area you ruled out'] if r['source'] == 'Craigslist' and (z := hoods.zip_center(pt)) else [])
                                 + ([f'the ad text gives another address ({o}): the commute is for the map address'] if r['source'] == 'Craigslist' and (o := other_address(r['addr'], r['title'] + '. ' + r['body'])) else [])
                                 + (['live/work use only: ask if it is a legal residence'] if re.search(r'live ?/ ?work use', r['body'], re.I) else [])
                                 + (['short-term wording, no end date given: ask how long'] if not end and re.search(r'short[- ]?term', r['title'], re.I) else [])), 'posted': r['posted'], 'in_pipeline': r['link'] in known,
            'new': r['link'] not in seen_before, 'first_seen': hist[r['link']]['first_seen'] or 'before 10/28', 'price_drop': drop,
            'renewal_jump': gross - net_rent if lease in ('full lease', 'takeover') else 0,
            # watchlist rows get priced as the Jan 1 start the user would ask for, not their December date
            'timing_cost': timing_cost(w0 if watch_only else start, r.get('flexible_start')),
            'latlon': f'{pt[0]:.5f},{pt[1]:.5f}' if pt and not approx else '',
            'bldg_q': r.get('geocode') if r.get('geocode') and re.match(r'\d', r['geocode']) else (
                r['addr'] if re.match(r'\d+[A-Za-z]?\s+(?!near\b)\w', r['addr'] or '', re.I) and not re.search(r'\bnear\b|&|/', r['addr']) else ''),
            'building': '', 'igloo': '', 'desc': r.get('desc', ''), 'watch': watch_only, 'link': r['link']})

    step('filter + commutes')
    # Airbnb hosts mislabel ("Dorm Setup - Private Room with Shared Bath" filed as "Entire rental unit"), and titles on the
    # search cards get rewritten — so open each surviving Airbnb listing page once and drop shared / unavailable ones.
    # 12/16: what a page said is kept for 3 days (a "booked" answer is always checked again).
    abnb = [x for x in rows if x['source'] == 'Airbnb']
    bnb_file = HERE / 'sweep_cache' / 'airbnb_pages.json'
    try:
        bnb = {k: v for k, v in json.loads(bnb_file.read_text(encoding='utf-8')).items()
               if (dt.date.today() - dt.date.fromisoformat(v['read'])).days < 3}
    except (OSError, ValueError):
        bnb = {}
    bkey = lambda x: f"{x['link']}|{x['start']}|{x['end']}"
    to_open = [x for x in abnb if bkey(x) not in bnb]
    if to_open:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            br = p.chromium.launch(headless=True, channel='chromium')
            for x in to_open:
                pg = br.new_page(user_agent=UA, locale='en-US')
                try:
                    pg.goto(f"{x['link']}?adults=1&check_in={x['start']}&check_out={x['end']}", wait_until='domcontentloaded', timeout=60000)
                    time.sleep(7)
                    h1 = pg.inner_text('h1') if pg.query_selector('h1') else ''
                    body = ' '.join(pg.inner_text('body').split())
                except Exception:
                    pg.close()
                    continue
                pg.close()
                if re.search(r'something went wrong|page (?:not found|isn.t available)|^oops', h1, re.I):
                    continue                               # 11/23: an error page's H1 became a lead's title; keep the card data
                # search-card titles get rewritten; the listing page is the real one. Its type line reads
                # "1 guest · Studio · 1 bed · 1 bath" even when the title never says studio (Hell's Kitchen Enclave, 11/10)
                shared = re.search(r'shared (?:bath|kitchen|space)|private room|\bdorm\b|\broom in\b|hostel|bunk', h1 + ' ' + body[:1500], re.I)
                bnb[bkey(x)] = {'read': dt.date.today().isoformat(), 'title': h1[:90],
                                'studio': bool(re.search(r'\bstudio\b', h1, re.I) or '· Studio ·' in body[:3000]),
                                'drop': 'shared/room (listing page)' if shared else 'booked for these dates' if 'dates are not available' in body else '',
                                'micro': bool(re.search(r'\b1 single bed\b|\btwin bed\b', body, re.I))}
                time.sleep(2)
            br.close()
    for x in abnb:
        v = bnb.get(bkey(x))
        if v:
            x['title'] = v['title'] or x['title']
            x['config'] = 'studio' if v['studio'] else x['config']
            if v['drop']:
                x['drop'] = v['drop']
            elif v['micro']:
                x['scam_flags'] = '; '.join(filter(None, [x['scam_flags'], 'micro unit (single bed)']))
    if abnb:
        bnb_file.write_text(json.dumps({k: v for k, v in bnb.items() if not v['drop'].startswith('booked')}), encoding='utf-8')
        out_bnb = [x for x in abnb if x.get('drop')]
        rows = [x for x in rows if not x.get('drop')]
        print(f'airbnb check: {len(abnb)} listings, {len(to_open)} opened, {len(out_bnb)} dropped ('
              f"{sum(1 for x in out_bnb if x['drop'].startswith('shared'))} shared/room, "
              f"{sum(1 for x in out_bnb if x['drop'].startswith('booked'))} booked)", file=sys.stderr)

    step('airbnb listing pages')
    # below-market flag vs. this sweep's own in-scope medians (a fixed Manhattan benchmark flagged every Queens unit)
    med = {k: statistics.median(v) for k, v in medians.items() if v}
    for x in rows:
        m = med.get(x['config'])
        if m and x['net'] < 0.65 * m:
            x['scam_flags'] = '; '.join(filter(None, [x['scam_flags'], f"{x['net'] / m:.0%} of sweep median"]))
    for x in rows:
        x['deal_cost'] = (deal_cost(x['net'], effective_commute(x), x['lease'], x['gross'], x['timing_cost'])
                          + CONFIG_ADJ.get(x['config'], 0) + term_adj(x['start'], x['end'], x['lease'], w0))
    watch = sorted((x for x in rows if x['watch'] and not x['scam_flags']), key=lambda x: x['deal_cost'])
    rows = [x for x in rows if not x['watch']]
    rows.sort(key=lambda x: (bool(x['scam_flags']), str(x['start']).startswith('UNDATED'), x['deal_cost']))
    dated = [x for x in rows if not str(x['start']).startswith('UNDATED')]
    undated = [x for x in rows if x not in dated and not x['scam_flags']
               and isinstance(x['commute_min'], int) and x['commute_min'] <= 35]
    fresh = [x for x in rows if x['new'] and not x['scam_flags']]
    drops = sorted((x for x in rows + watch if x['price_drop'] >= 100 and not x['scam_flags']), key=lambda x: -x['price_drop'])

    # building background check (HPD violations / 311 / bedbugs) for everything that gets printed and has a street address
    import building_check
    # Cap at the 50 best-ranked dated rows (the user 11/11: no point checking listings whose pages never get opened).
    # 50, not 35: the StreetEasy notebook's cell 5 skips RED buildings and ~1 in 4 is RED, so it needs ~50 graded to fill 35.
    shown = {id(x): x for x in dated[:50] + undated[:10] + fresh[:12] + watch[:10] + drops[:10]}.values()
    # results are kept for a week, so the merge after cell 5 (same listings again) costs nothing
    bcache_file, today_s = HERE / '.gtfs' / 'building_cache.json', dt.date.today().isoformat()
    try:
        bcache = {k: v for k, v in json.loads(bcache_file.read_text(encoding='utf-8')).items()
                  if (dt.date.today() - dt.date.fromisoformat(v[0])).days <= 7}
    except (OSError, ValueError):
        bcache = {}
    building_check.warm(bcache, [(x['bldg_q'], x['latlon']) for x in shown if x['bldg_q']])
    for x in shown:
        if x['bldg_q']:
            key = f"{x['bldg_q']}|{x['latlon']}"
            if key in bcache:
                x['building'] = bcache[key][1]
                continue
            near = tuple(map(float, x['latlon'].split(','))) if x['latlon'] else None
            try:
                b = building_check.check(x['bldg_q'], near=near)
                x['building'] = building_check.short(b)
                bcache[key] = [today_s, x['building']]
            except Exception as e:
                x['building'] = f'check failed ({type(e).__name__})'
    bcache_file.parent.mkdir(exist_ok=True)
    bcache_file.write_text(json.dumps(bcache), encoding='utf-8')
    step('building checks')
    # 12/06 Openigloo tenant rating (user: "as a flag. Do not put it into scoring yet") -- shown, never ranked on
    import igloo
    for x in shown:
        if x['bldg_q']:
            near = tuple(map(float, x['latlon'].split(','))) if x['latlon'] else None
            try:
                x['igloo'] = igloo.flag(igloo.lookup(x['bldg_q'], near))
            except Exception as e:
                x['igloo'] = f'lookup failed ({type(e).__name__})'
    igloo.save()
    step('openigloo')

    out = HERE / f"feb_sweep_{dt.date.today():%m%d}{'_' + a.tag if a.tag else ''}.csv"
    with open(out, 'w', newline='', encoding='utf-8') as f:
        wr = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ['link'])
        wr.writeheader(); wr.writerows(rows)

    def tags(x):
        t = []
        if x['in_pipeline']:
            t.append('[in pipeline]')
        if x['price_drop'] >= 100:
            t.append(f"↓${x['price_drop']} since {x['first_seen']}")
        if x['renewal_jump'] >= 100:
            t.append(f"yr-2 +${x['renewal_jump']} (renews at gross)")
        if x['timing_cost'] < 0:
            t.append(f"mid-Feb start -${-x['timing_cost']}/mo")
        elif x['timing_cost']:
            t.append(f"+${x['timing_cost']}/mo {'Jan overlap' if x['watch'] or (isinstance(x['start'], dt.date) and x['start'] <= BRIDGE_END) else 'Feb gap'}")
        if x['building']:
            t.append(f"bldg {x['building']}")
        if x['igloo']:
            t.append(f"Openigloo {x['igloo']}")
        if x['end']:
            t.append(f"ends {x['end']}")
        if x['warn']:
            t.append('⚑ ' + x['warn'])
        if x['scam_flags']:
            t.append('⚠ ' + x['scam_flags'])
        return ('\n      ' + ' | '.join(t)) if t else ''

    print(f'\n{len(dated)} DATED keepers in window {w0}..{w1} (net <= ${a.max_net}); {len(rows) - len(dated)} undated in '
          f'{out.name} — showing the {min(len(undated), 10)} clean undated <=35 min worth verifying')
    for x in dated + undated[:10]:
        cm = ('~' if x['loc'] != 'exact' else '') + str(x['commute_min'])
        print(f"  {x['start']!s:<14} ${x['net']:<5} deal ${x['deal_cost']:<5} {x['config']:<6} {cm:>4}m  {x['source']:<16} {x['lease']:<15} "
              f"{x['title'][:50]:<50}{tags(x)}\n      {x['link']}")
    print(f"\nNEW since last run: {len(fresh)} keepers ({sum(1 for x in fresh if not str(x['start']).startswith('UNDATED'))} dated)")
    for x in fresh[:12]:
        print(f"  NEW {x['start']!s:<14} ${x['net']:<5} {x['config']:<6} {x['commute_min']!s:>3}m  {x['source']:<12} {x['title'][:55]}{tags(x)}\n      {x['link']}")
    if drops:
        print(f'\nPRICE DROPS since first seen ({len(drops)}) — stale + cutting = negotiating room')
        for x in drops[:10]:
            print(f"  ↓${x['price_drop']:<4} now ${x['net']:<5} {x['config']:<6} {x['commute_min']!s:>3}m  {x['source']:<12} {x['title'][:55]}"
                  f"  (first seen {x['first_seen']}, starts {x['start']})\n      {x['link']}")
    if watch:
        wout = out.with_name(out.stem + '_decwatch.csv')
        with open(wout, 'w', newline='', encoding='utf-8') as f:
            wr = csv.DictWriter(f, fieldnames=list(watch[0])); wr.writeheader(); wr.writerows(watch)
        print(f'\nDEC-START WATCHLIST ({len(watch)} -> {wout.name}): if still listed ~Nov 20, ask for a Jan 1 start')
        for x in watch[:10]:
            print(f"  starts {x['start']!s:<11} ${x['net']:<5} {x['config']:<6} {x['commute_min']!s:>3}m  {x['source']:<12} {x['title'][:55]}{tags(x)}\n      {x['link']}")
    with open(hist_file, 'w', newline='', encoding='utf-8') as f:
        wr = csv.DictWriter(f, fieldnames=['link', 'first_seen', 'first_price', 'last_seen', 'last_price'])
        wr.writeheader(); wr.writerows(sorted(hist.values(), key=lambda h: h['link']))
    save_geocache()
    print('\nDROPPED BY FILTER (12/16: so a filter that starts throwing out good listings shows up here):')
    for k, n in sorted(dropped.items(), key=lambda kv: (kv[0].split(':')[0], -kv[1])):
        print(f'  {n:>4}  {k}')
    for k, v in medians.items():
        if v:
            print(f'trough tracker: in-scope (<=45 min) {k} median ${statistics.median(v):,.0f} (n={len(v)}) '
                  f'[all swept listings <=$3,200 within 45 min; not the same query as the 7/30 baseline]')
    if cov:
        print('\n'.join(cov))
        if gaps:
            again = ' '.join(filter(None, ['python scripts/feb_sweep.py --fill-gaps',
                                           f'--sources {a.sources}' if a.sources != DEFAULT_SOURCES else '',
                                           f'--tag {a.tag}' if a.tag else '']))
            print(f'{gaps} scraper units failed or were never reached -> {again}   (fetches only those, then rebuilds this CSV)')
        if nb_gaps:
            print(f'{nb_gaps} notebook areas/searches not covered today -> run that notebook\'s coverage cell, then re-run this')
        if not gaps and not nb_gaps:
            print('every area / search / page covered')


if __name__ == '__main__':
    _tag = next((sys.argv[i + 1] for i, x in enumerate(sys.argv[:-1]) if x == '--tag'), '')
    with run_log.timed(f"sweep{' [' + _tag + ']' if _tag else ''} total", detail=' '.join(sys.argv[1:]) or 'default sources'):
        main()
