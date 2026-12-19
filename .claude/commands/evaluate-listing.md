---
description: Fetch, hard-filter, classify, verify commute, score, and save a specific apartment/room listing
argument-hint: <listing URL or address>
---

# /evaluate-listing

Take one listing from URL or address to a scored pipeline row.

**Input ($ARGUMENTS):** a listing URL, or an address plus key details the user pasted.

## Process

### Step 1: Fetch and extract
Fetch the URL. Pull out:
- rent, and the configuration (beds/baths, and the number of roommates if shared);
- the move-in date and lease term;
- the neighborhood or address and the nearest subway;
- the broker fee and the amenities.

If the page won't load, ask the user to paste the details. Never invent them.

### Step 2: Hard filters ([rubric.md](../../rubric.md))
Drop it immediately, with no score, if:
- the rent share (net of concessions) is over the ceiling;
- the commute is over the maximum, or needs a mode that isn't allowed;
- a shared apartment is below the bathroom floor;
- the lease start is outside the window, or it's a sublet shorter than ~5 months;
- it shows scam signals.

If it's dropped, say why and stop.

### Step 3: Classify the track
**Track V** (value: a room or bare studio) or **Track Q** (quality: a 1BR or nice studio near the top of the budget). Pick one.

### Step 4: Verify the commute
Run `python scripts/commute.py "<address or cross streets>"` and use the **median**. Don't guess. Flag it if it's borderline.

### Step 4b: Building check
If there's a street address:
1. Run `python scripts/building_check.py "<address, borough>"`. It pulls open HPD violations by class, 311 complaints in the last 12 months and bedbug filings (NYC Open Data).
   - **RED:** cap Apartment quality at C and list the specifics as questions for the tour.
   - **AMBER:** note it.
2. Run `python scripts/igloo.py "<address>"` for the tenant rating. It's a flag only; it doesn't change the score.

### Step 5: Score
1. Grade every dimension of the chosen track (A–F, with evidence).
2. Weight the grades, then apply the modifiers.
3. Show the breakdown table.
4. Apply the thresholds: ≥ 3.3 tour, 2.6–3.3 look, < 2.6 pass. An F on Commute or Bath ratio is a pass.

### Step 6: Save
1. Write `listings/<YYYY-MM-DD>-<slug>.md` from `listings/_TEMPLATE.md` with the full breakdown. Keep the table and Score-line format; `rescore.py` reads them.
2. Add a row to **Active** in [pipeline.md](../../pipeline.md): status `scored`, today's date, and Start / End.
3. **Update [pipeline.csv](../../pipeline.csv) to match immediately.**

### Step 7: Report
One tight paragraph:
- the track and score;
- the recommendation;
- the single biggest friction;
- the next action (tour, inquire or pass).

If it clears 3.3, say "tour it" and note how to reach the lister. Never reach out yourself.

## Style
- No fabricated details. Missing data is "not stated".
- Fold any broker fee into the value dimensions.
- Be honest about the mediocre middle: a just-okay mid-priced room lands in the 2s.
