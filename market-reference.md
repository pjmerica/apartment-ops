# Market reference — NYC average rents (for "Price vs. market" scoring)

Real benchmarks so the rubric's **Price vs. market** grade rests on data, not vibes. Pulled 2026-07-18. Update quarterly.

**Sources:** room rents from [SpareRoom NYC average rents](https://www.spareroom.com/content/information-for-roommates/average-rents-nyc) (updated July 2026); studio/1BR medians from [Zumper](https://www.zumper.com/rent-research/new-york-ny) neighborhood pages (July 18, 2026). Metro room avg **$1,514**; Manhattan room avg ~**$1,784**, Brooklyn ~**$1,431** (SpareRoom index).

## Average ROOM rent by neighborhood (shared apartment)

| Neighborhood | Avg room | | Neighborhood | Avg room |
|---|--:|---|---|--:|
| Downtown Brooklyn | $2,719 | | Hell's Kitchen | $2,187 |
| West Village | $2,657 | | Upper West Side | $2,017 |
| SoHo | $2,578 | | Lower East Side | $1,896 |
| Greenwich Village | $2,550 | | Gowanus | $1,921 |
| Chelsea | $2,397 | | Boerum Hill | $1,872 |
| Financial District | $2,394 | | Prospect Heights | $1,760 |
| East Village | $2,195 | | Clinton Hill | $1,627 |
| Fort Greene | $2,053 | | Harlem | $1,476 |
| | | | Morningside Hts | $1,459 |
| | | | Bed-Stuy | $1,419 |

## Median STUDIO / 1BR by neighborhood (live alone)

| Neighborhood | Studio | 1BR |
|---|--:|--:|
| West Village | ~$4,300 | $5,875 |
| East Village | $4,518 | $5,700 |
| Chelsea | $4,550 | $6,018 |
| Fort Greene | $3,579 | $4,568 |
| Clinton Hill | $3,395 | $4,000 |
| Financial District | $4,037 | $4,650 |

## Bathroom adjustment (rooms) — measured 2026-07-18

Rooms with a **private/ensuite bath** command a premium over shared-bath rooms — measured live from SpareRoom (ensuite filter vs. all rooms, same neighborhoods):
- **Manhattan: +19%** · **Brooklyn: +7%** · blended **~+13%**

So the neighborhood room average above assumes a *typical* (shared) bath. Adjust the benchmark before comparing:

| Room's bath situation | Benchmark multiplier |
|---|:--:|
| **Private / ensuite bath** | **× 1.13** (MN ×1.19, BK ×1.07) — you should expect to pay more, so a private-bath room at +13% is still "at market," not overpriced |
| Shared, comfortable ratio (≥0.5 bath/person, e.g. 2ba/3ppl) | × 1.00 (baseline) |
| Shared, tight ratio (0.33–0.49, at the floor) | **× 0.92** — a 4-people-1-bath room should be *cheaper* than average to be fair value |

Example: Bed-Stuy private-bath room $1,500 → benchmark $1,419 × 1.07 = **$1,518**, so it's ~99% of *bath-adjusted* market = **B** (not the C+ it gets against the raw $1,419). The private bath earns its keep.

## How to grade "Price vs. market" (both tracks)

Compute the listing's rent as a **% of the (bath-adjusted, for rooms) neighborhood benchmark** for its config (room → room avg × bath multiplier; studio/1BR → that median):

| Rent vs. benchmark | Grade | Meaning |
|---|:--:|---|
| ≤ 60% | **A** | exceptional — but **scam-check**: too-far-below-market + furnished + no-viewing = the confirmed bait pattern |
| 60–75% | A− | strong value |
| 75–90% | B+ | good value |
| 90–105% | B | fair / at market |
| 105–120% | C+ | slightly high |
| 120–140% | C | high for what it is |
| > 140% | D | overpriced |

**Two guardrails learned the hard way:**
1. **Compare against a *verified* alternative set, not headline prices.** A room isn't "beaten by a cheaper studio" if that studio is scam-suspect or unconfirmed.
2. **A-grade cheapness is a scam flag, not just a win** — the below-market + furnished + exact-address combo fooled us once (Chelsea 1BR). Score it, but flag hard. See [rubric.md] scam-pattern note.

## Reality check for the barbell
- **Whole studios/1BRs run $3,400–6,000 at market** in every in-scope neighborhood. So every pipeline studio/1BR under ~$3,000 is **well below market** — meaning it's either a real deal (concession, sublet, rent-stabilized, no-fee owner) or bait. There is no "normal-priced" cheap studio here; verify *why* it's cheap.
- **Rooms average $1,400–2,700.** A $983 EV room is ~45% of the $2,195 EV room avg (A-grade cheap — and worth a scam sanity-check).
- **The winter trough (Nov–Feb)** typically shaves a few % off these — folds into the seasonal bridge strategy.
