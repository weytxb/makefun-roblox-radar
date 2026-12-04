# Undervisited Radar — Roblox Breakout Forecaster

Entry for the make.fun bounty **"Undervisited Radar: Rank the Next Roblox
Breakout"** ($500, 15 places paid, free to enter).

## What it does

`main.py` (Python 3, stdlib only, no network) reads one JSON snapshot of
Roblox game records from **stdin** and writes a ranked shortlist of game
ids to **stdout** — one id per line, best first, at most 10.

Only games **below 25,000 total visits** can appear. The graded outcome
is which games pass **100,000 visits within the following month**, with
partial credit per correct pick and for putting the strongest picks
first. The hidden set includes a quiet week, a viral week and a week
where nothing broke out — so the program outputs only games that pass
a confidence gate, and can output few or none on a dead week.

## Run

```bash
python3 main.py < snapshot.json
```

## Input format

A JSON array of game records, or an object holding the array under
`games` / `snapshot` / `data` / `records`. Field names are matched
flexibly (snake_case or camelCase, many aliases), so any reasonable
spelling works:

| Field | Aliases include |
|---|---|
| game id | `id`, `game_id`, `place_id`, `universe_id` |
| total visits | `visits`, `total_visits`, `visit_count` |
| favorites | `favorites`, `favourites`, `favorite_count` |
| avg session length (min) | `avg_session_length`, `average_session_length`, `session_length` |
| days since release | `days_since_release`, `age_days`, `age` |
| daily visits, last 14 days | `daily_visits`, `visits_last_14_days`, `history`, `daily` |

Missing fields are tolerated (treated as 0 / empty). Empty or
unparseable input prints nothing and exits 0.

## Scoring

A breakout is **sustained** growth, not a single spike. Each eligible
game gets six signals, all computed from the snapshot alone:

| Signal | What it measures |
|---|---|
| **velocity** (30%) | Robust daily visits — median of the last 14 days, log-scaled. A game needs real daily traffic to reach 100k. |
| **momentum** (15%) | Week-over-week growth: last 7 days vs the 7 before. |
| **trend** (15%) | Theil–Sen slope of log(1 + daily visits). A steady climb beats a flat line that happens to be high; the median-of-pairs slope is immune to single-day spikes. |
| **quality** (15%) | Favorites/visits ratio (6% is excellent) + average session length (10+ min is excellent). Players who favorite and stay bring friends back. |
| **staying** (10%) | Share of days at ≥ half the median daily visits — breakouts are broad, not one lucky day. |
| **reach** (15%) | 30-day projection (visits + 30 × median daily) against the 100k bar. A game crawling at 40/day cannot reach 100k in a month, however "good" it looks. |

Then four penalties:

- **Spike penalty** — one huge day (max / median daily visits) is
  discounted hard. A single spike is the classic false positive.
- **Growth gate** — a breakout is on the way *up*. A flat or
  declining game is discounted hard however much traffic it has.
  This is what keeps a dead week nearly empty.
- **Age factor** — games only a few days old have noisy data; games
  many months old that never broke out probably never will.
- **History factor** — short daily-visit histories are discounted.

**Confidence gate:** a game is listed only if its score clears both
an absolute floor (0.30) and half the best score in this snapshot.
On a viral week the list fills to the 10-pick cap; on a quiet week
it comes back short or empty — which is what the scoring rewards,
since ranking everything high loses points on a no-breakout week.

## Test files

- `test_snapshot.json` — 40 synthetic games: a genuine breakout, a
  viral candidate, a brand-new hot game, a one-spike wonder, a
  clickbait game with no retention, a declining ex-hot game, games
  just under / exactly at / over the 25k cap, and one record with
  missing optional fields.
- `test_quiet.json` — 25 flat/declining games: a week where nothing
  breaks out. Expected output: empty.

```bash
python3 main.py < test_snapshot.json   # 10 picks, breakout first
python3 main.py < test_quiet.json      # (no output)
```

## Verified behaviour (2026-12-04)

- Mixed week top 3: the genuine breakout, the viral candidate, the
  new hot game — in that order.
- One-spike wonder, dead/flat games, clickbait (high traffic, ~0
  favorites, 1.5-min sessions), declining games: all excluded.
- Games at exactly 25,000 visits and above: excluded (rule is
  *below* 25,000).
- Quiet week: empty output. Empty input: exit 0, no output.
- `{"games": [...]}` wrapper and camelCase field names both work.

## License

MIT — see `LICENSE`.
