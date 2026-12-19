# SpareRoom — how to search it + NYC area codes

**The gotcha (learned 2026-07-18):** SpareRoom's `?search=...` URL param is **ignored** — passing a location in the URL returns nationwide junk (Conroe TX, Orange CA…). You MUST type the location into the search box (`#search_by_location_field`) and submit the form. That mints a `search_id` in the resulting URL, which you can then paginate with `&offset=10/20/…`.

**The format that works:** borough-level, `"Manhattan, NY"` or `"Brooklyn, NY"` — NOT bare `"Fort Greene, Brooklyn"`. Then filter the results by neighborhood/ZIP in code, exclude NJ (`\bNJ\b|new jersey|jersey city|hoboken|…`), and widen radius via the form's radius control if needed.

## Manhattan ZIP codes (from live results)

| ZIP | Neighborhood |
|---|---|
| 10014 | West Village / Hudson Square |
| 10011 | Chelsea |
| 10003 / 10009 | East Village |
| 10010 | Flatiron |
| 10001 | Garment District / Midtown W |
| 10019 | Hell's Kitchen |
| 10023 / 10024 / 10025 | Upper West Side / Lincoln Sq |
| 10027 / 10031 | Morningside / Hamilton Heights |
| 10038 | Financial District |
| 10032 / 10033 | Washington Heights |
| 10035 / 10039 | East Harlem |
| 10021 / 10028 / 10044 / 10065 / 10075 | UES / Roosevelt Is |

Brooklyn corridor ZIPs seen: **11205** (Fort Greene / Clinton Hill).

## Reliable scrape recipe
1. Go to `https://www.spareroom.com/roommate/`, dismiss the cookie banner.
2. Type `"Manhattan, NY"` (or `"Brooklyn, NY"`) into `#search_by_location_field`, press Enter.
3. Grab `search_id` from the URL; paginate `&offset=10`, `&offset=20`.
4. Cards are `li.listing-result`; ZIP is in the card text as `Neighborhood (10011)`.
5. Filter: keep the ZIPs within your commute, drop NJ. Prices are per month unless "pw"/"weekly".

Works headless: SpareRoom is not bot-walled, it just needs the form submitted.
