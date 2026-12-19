# Rubric: how to score a listing

An **example rubric**: it's the one `scripts/score_new.py` and `scripts/rescore.py` implement. Change the numbers to fit the person in [profile.md](profile.md), and mirror every change in the scripts and in the changelog at the bottom.

## Two tracks (the "barbell")

Every listing is classified into exactly one track **before** scoring: never both, never an average.

- **Track V (Value), the cheap tier:** "Is this genuinely cheap for what it is, and livable enough?"
- **Track Q (Quality), the splurge tier:** "Is this a 1BR or studio worth paying up for?"

A listing's track is set by what it *is*, not only its price:
- a room in a shared apartment, or a bare-bones studio → **Track V**;
- a real 1BR or a nice studio near the top of the budget → **Track Q**;
- a cheap 1BR that's a genuine bargain can be scored on Track V. Use judgment.

If the person has a single target, use one track.

**Grades:** A = 4.0, B = 3.0, C = 2.0, D = 1.0, F = 0 (with ± steps). Points = weight × grade ÷ 4. Score = total points × 4 ÷ 100, a 0.00–4.00 GPA-style number.

## Hard filters (before scoring)

Drop with no score if any is true:
- Rent share above the ceiling. Use **net-effective** rent when there's a concession: gross × (12 − free months) ÷ 12.
- Commute above the maximum, or it needs a mode that isn't allowed.
- A shared apartment below the bathroom floor (here: 1 bath per 3 people).
- Lease start outside the window, or a sublet shorter than ~5 months. A unit free now or before the window is kept as "ask for a start in the window" (Lease terms graded C), not dropped.
- In a neighborhood you never want (optional): `RULED_OUT` in `scripts/hoods.py`, empty by default. The map point decides first, then the listing's own label, then the title.
- Scam signals (below).

### Scam pattern

**Signals:**
- far below market;
- urgency ("act fast", "best deal");
- an unverified "rent-stabilized" claim;
- "message me" or an out-of-town owner;
- payment by wire or app before a viewing.

**How to handle them:**
- An exact address and furnished photos **don't** prove a listing is real; scammers copy real buildings.
- Such listings can still be scored, but they carry a loud flag, and the person verifies before any deposit.
- Other posts from the same poster or batch inherit the suspicion.

## Track V: Value

| Dimension | Weight | What an A looks like |
|---|--:|---|
| **Commute** | 23 | ≤ 15 min door-to-door (or walkable). Reward short commutes, not just "under the cap". |
| **Price vs. market** | 45 | Well below comparable rents, graded against [market-reference.md](market-reference.md). Whole studios/1BRs use the price scale below. |
| **Livability floor** | 12 | Clean, a real bedroom with a window, working kitchen and bath, no red flags. |
| **Bath ratio / privacy** | 10 | Own bath = A. The minimum ratio scores C at best. |
| **Roommate / building situation** | 10 | Stable roommates or solo, a safe building, reasonable terms, low or no fee. |

## Track Q: Quality

| Dimension | Weight | What an A looks like |
|---|--:|---|
| **Commute** | 23 | ≤ 15 min door-to-door (or walkable). |
| **Apartment quality** | 12 | Real 1BR (or an excellent studio), good condition, light, layout, modern kitchen/bath. |
| **Value at this price** | 50 | Graded on the in-budget price scale below. Is it fair for the money? |
| **Neighborhood** | 5 | Somewhere the person actually wants to live. |
| **Amenities** | 5 | In-unit laundry, dishwasher, elevator, outdoor space, doorman. |
| **Lease terms / fees** | 5 | No or low fee, a start inside the window; a concession is a bonus. Lease end is handled by the modifier below. |

### Price scale (whole units, both tracks)

Grade the **net-effective monthly rent**, plus any fixed monthly fees. 1BRs get about $200 of slack because a 1BR at the same rent is better value. Rooms in shares use the market-% method instead.

| Grade | Studio | 1BR |
|:--:|---|---|
| A | ≤ $2,400 | ≤ $2,600 |
| A− | ≤ $2,600 | ≤ $2,800 |
| B+ | ≤ $2,800 | ≤ $3,000 |
| B | ≤ $2,950 | ≤ $3,150 |
| C+ | ≤ $3,100 | ≤ $3,200 |
| C | ≤ $3,200 | — |

Take one notch off for:
- an unverified or generic post;
- a likely broker fee;
- "base rent excludes fees" with the fees unknown.

## Modifiers (after the weighted sum)

| Modifier | Rule |
|---|---|
| **Recency** | ≤ 3 days old +0.10; 4–14 days 0; 15–30 days −0.10; > 30 days −0.20 (and re-verify it's live). Repeated reposts get no bonus and a churn flag. |
| **Configuration** | Real 1BR (a separate bedroom with a door) +0.30; junior 1BR / alcove +0.10; studio 0. |
| **Lease term** | ≥ 10 months **ending Nov–Mar** (the next hunt lands in the winter rent trough) +0.15; ≥ 10 months ending Apr–Oct +0.05; < 10 months ending Jun–Oct −0.10; else 0. An own lease with the term not stated is assumed to be 12 months. |
| **Start date** | Mid-window target dates +0.25; other preferred dates +0.15; else 0. Set these to the person's ideal move-in in `rescore.py` (`start_mod`). |

## Decision thresholds

- **≥ 3.3** → **tour it.**
- **2.6 – 3.3** → **worth a look.** Fine to inquire.
- **< 2.6** → **pass.**
- An **F** on Commute or Bath ratio → pass, whatever the total.

## Notes on scoring

- **Commute grade.**
  - Use the **median** from `scripts/commute.py`: ≤ 15 min A, 16–22 A−/B+, 23–30 B, 31–35 C, 36–45 D, > 45 F.
  - Use the faster of the subway median and walking.
  - **Weighted minutes** = subway median + (home→station walk − 4) − 0.5 × (station→office walk). The home-side walk counts double past 4 minutes; the office-side walk counts half.
  - **A one-seat ride from a station ≤ 5 min away moves up one full grade.**
- **Don't reward the mediocre middle.** A just-okay mid-priced room should land in the 2s.
- **Broker fees are real money:** about 1–1.5 months' rent. Fold them into the value dimensions.
- **Building records** (`scripts/building_check.py`): a RED building is dropped, and AMBER is a flag. Tenant ratings (`scripts/igloo.py`) are a flag only.
- **Soft scam wording.** One ordinary-sounding flag ("won't last", "while I'm traveling", "text me at") is kept with a note; two of them, or any other flag, drop the lead.
- **Scripted bait ads.** A Craigslist post under $3,000 that ticks every box (private room, furnished, cats, dogs, W/D or garage) is a hard flag.
- **Sublets** are graded one notch below an own lease, and their end date is read from the wording, so a short one drops.

## Changelog

Add an entry for every change: the date, the person's words in quotes, and what moved.

- <YYYY-MM-DD>: <change> (<the user's words>).
