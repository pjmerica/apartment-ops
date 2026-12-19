# Profile: who is hunting and what they want

The source of truth for preferences and hard constraints. Fill it in with the user before the first sweep ([SETUP.md](SETUP.md) §4.1 has the interview). **Date every entry:** preferences drift, and the dates explain old scores.

## Basics

- **Anchor (work / school):** <address>. Set the same location as `WORK` in `scripts/commute.py`.
- **Current housing:** <ends on date / flexible>. A gap or overlap with the new lease costs real money; `feb_sweep.py`'s `BRIDGE_END` / `BRIDGE_RENT` price it.
- **Income:** only needed if affordable-housing lotteries are in scope. **Keep it out of any public copy.**

## Budget

- **Ceiling:** $<x>/mo, measured on <gross / net-effective> rent.
- **Broker fee:** <acceptable / avoid / deal-breaker>.
- **Tiers:** <single target, or a barbell: a cheap tier at ≤ $<x> and a splurge tier at $<x>–$<y>>.

## Commute

- **Maximum:** <N> min door-to-door. **Target:** <N> min.
- **Allowed modes:** <subway / walk / bike / bus>. **Not allowed:** <car, NJ/PATH, …>.
- **Walks:** <e.g. "the walk from home to the station matters more than the walk at the office end">.

## Configuration

- **Acceptable:** <room in a share / studio / 1BR / larger>.
- **Shared places:** at least <1 bath per N people>; roommates <OK / not OK>.
- **Lease:** start between <date> and <date>; minimum term <months>; own lease vs sublet: <preference>.

## Places

- **Want:** <neighborhoods or corridors>.
- **Avoid:** <neighborhoods>.

## Must-haves and nice-to-haves

- **Must:** <…>
- **Nice:** <laundry, dishwasher, light, elevator, outdoor space, pets, furnished, …>

## How to show leads

<e.g. every lead with its direct link, source, "Neighborhood, Borough", commute, walk to the station, start date, age and flags; hide anything older than N days>

## Changelog

- <YYYY-MM-DD>: <what changed, in the user's words>.
