#!/usr/bin/env python3
"""Undervisited Radar — rank the next Roblox breakout.

Reads one JSON snapshot of Roblox game records from stdin and writes a
ranked shortlist of game ids to stdout (one id per line, best first).

Rules (from the bounty brief):
  * Only games below 25,000 total visits may appear in the output.
  * The snapshot carries each game's name, creator, total visits,
    favorites, average session length, days since release and the last
    two weeks of daily visits.
  * Scored on hidden snapshots against the games that actually passed
    100,000 visits within the following month. Partial credit per
    correct pick and for putting the strongest picks first.
  * The hidden set contains a quiet week, a viral week and a week where
    nothing broke out, so the program must NOT rank everything high:
    it outputs only games that pass a confidence gate, and can output
    few or none on a dead week.

Scoring idea
------------
A breakout is *sustained* growth, not a single spike. For every
eligible game we combine six signals, all from the snapshot alone:

  1. velocity    — robust daily visits (median of the last 14 days).
                   A game needs real daily traffic to reach 100k.
  2. momentum    — week-over-week growth (last 7 days vs the 7 before).
  3. trend       — Theil-Sen slope of log(1 + daily visits): a steady
                   climb beats a flat line that happens to be high.
  4. quality     — favorites / visits ratio plus average session
                   length. Players who favorite and stay are the ones
                   who bring friends back.
  5. staying     — share of days at >= half the median daily visits.
                   Breakouts are broad, not one lucky day.
  6. reach       — 30-day projection (visits + 30 * median daily)
                   against the 100k bar. A game crawling at 40/day
                   cannot reach 100k in a month, however "good" it
                   looks otherwise.

Then three penalties:
  * spike penalty  — one huge day (max / median) is discounted hard;
                     a single spike is the classic false positive.
  * growth gate    — a breakout is on the way UP. A flat or declining
                     game is discounted hard however much traffic it
                     has; this is what keeps a dead week nearly empty.
  * age factor     — games only a few days old have noisy data; games
                     many months old that never broke out probably
                     never will.
  * history factor — short daily-visit histories are discounted.

Finally a confidence gate: a game is only listed when its score
clears both an absolute floor and a fraction of the best score in
this snapshot. On a quiet week that means a short (or empty) list,
which is exactly what the scoring rewards; on a viral week the
list fills up to the 10-pick cap.

Input format (defensive: the brief does not pin down field names,
so many aliases are accepted, case-insensitively):
  * Top level: a JSON array of game records, or an object holding
    the array under "games" / "snapshot" / "data" / "records".
  * Each record is an object; recognized fields (aliases in code):
      id / game_id / place_id / universe_id
      total visits / visits / visit_count
      favorites / favourites / favorite_count
      average session length / session_length (minutes)
      days since release / age_days / age
      daily visits, last 14 days / history (list of numbers, or an
      object mapping date -> visits)
  * Unknown / missing fields are tolerated (treated as 0 / empty).

Output: up to 10 game ids, one per line, best first. Nothing is
printed when no game passes the gate (exit code 0).

Stdlib only. No network, no files, no randomness.
"""

import json
import math
import statistics
import sys

# ----------------------------------------------------------------------
# Constants
# ----------------------------------------------------------------------

MAX_VISITS = 25000        # eligibility ceiling (strictly below)
TARGET_VISITS = 100000    # the breakout bar the graders use
HORIZON_DAYS = 30         # projection horizon, in days
MAX_PICKS = 10            # shortlist cap
ABSOLUTE_FLOOR = 0.30     # minimum score to be listed at all
RELATIVE_FLOOR = 0.50     # minimum score as a fraction of the best

# ----------------------------------------------------------------------
# Field-name aliases (lowercased, punctuation stripped)
# ----------------------------------------------------------------------

ID_FIELDS = (
    "id", "gameid", "game_id", "placeid", "place_id",
    "universeid", "universe_id", "assetid", "asset_id",
)
VISITS_FIELDS = (
    "visits", "totalvisits", "total_visits", "visitcount",
    "visit_count", "placevisits", "place_visits",
)
FAVORITES_FIELDS = (
    "favorites", "favourites", "favoritecount", "favorite_count",
    "favouritecount", "favourite_count", "favorited", "favourited",
)
SESSION_FIELDS = (
    "averagesessionlength", "average_session_length",
    "avgsessionlength", "avg_session_length",
    "sessionlength", "session_length",
    "averagesession", "average_session",
    "avgsessionminutes", "avg_session_minutes",
)
AGE_FIELDS = (
    "dayssincerelease", "days_since_release",
    "agedays", "age_days", "age", "daysold", "days_old",
)
DAILY_FIELDS = (
    "dailyvisits", "daily_visits",
    "visitslast14days", "visits_last_14_days",
    "last14days", "last_14_days",
    "daily", "history", "visitshistory", "visits_history",
    "dailyhistory", "daily_history", "dailycounts", "daily_counts",
    "lasttwoweeks", "last_two_weeks",
)

CONTAINER_KEYS = ("games", "snapshot", "data", "records", "items", "results")


# ----------------------------------------------------------------------
# Small helpers
# ----------------------------------------------------------------------

def _norm_key(key):
    """Lowercase a dict key and strip _/- /space so aliases match."""
    return str(key).lower().replace("_", "").replace("-", "").replace(" ", "")


def get_field(record, aliases, default=None):
    """Return the first present alias (case/punctuation-insensitive)."""
    if not isinstance(record, dict):
        return default
    by_norm = {}
    for key, value in record.items():
        by_norm.setdefault(_norm_key(key), value)
    for alias in aliases:
        if _norm_key(alias) in by_norm:
            return by_norm[_norm_key(alias)]
    return default


def as_number(value, default=0.0):
    try:
        if value is None or isinstance(value, bool):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def as_id(value):
    """Render an id the way it came in (ints without '.0')."""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def as_daily_list(value):
    """Coerce the daily-visits field to a list of floats, oldest first."""
    if value is None:
        return []
    if isinstance(value, dict):
        # {date: visits} -> sort by key, take values
        try:
            items = sorted(value.items(), key=lambda kv: str(kv[0]))
        except TypeError:
            items = list(value.items())
        out = []
        for _, v in items:
            out.append(as_number(v, 0.0))
        return out
    if isinstance(value, (list, tuple)):
        return [as_number(v, 0.0) for v in value]
    return []


def clip(x, lo, hi):
    return lo if x < lo else hi if x > hi else x


def theil_sen_slope(values):
    """Robust slope of log1p(daily visits) against day index.

    The median of all pairwise slopes: a single spike day can only
    move a minority of the pairs, so spikes barely tilt the trend.
    """
    if len(values) < 2:
        return 0.0
    ys = [math.log1p(max(v, 0.0)) for v in values]
    slopes = []
    for i in range(len(ys)):
        for j in range(i + 1, len(ys)):
            slopes.append((ys[j] - ys[i]) / (j - i))
    return statistics.median(slopes) if slopes else 0.0


# ----------------------------------------------------------------------
# Scoring
# ----------------------------------------------------------------------

def score_game(record):
    """Return (score, debug dict) for one eligible game record."""
    visits = as_number(get_field(record, VISITS_FIELDS), 0.0)
    favorites = as_number(get_field(record, FAVORITES_FIELDS), 0.0)
    session = as_number(get_field(record, SESSION_FIELDS), 0.0)
    age = as_number(get_field(record, AGE_FIELDS), 0.0)
    daily = as_daily_list(get_field(record, DAILY_FIELDS))
    daily = daily[-14:]  # only the last two weeks count

    n = len(daily)
    median_daily = statistics.median(daily) if daily else 0.0
    last3 = statistics.mean(daily[-3:]) if daily else 0.0
    last7 = statistics.mean(daily[-7:]) if daily else 0.0
    prev7 = statistics.mean(daily[-14:-7]) if n >= 14 else (
        statistics.mean(daily[:-7]) if n > 7 else last7
    )

    # Week-over-week growth, damped so a near-zero base cannot explode.
    woy = (last7 - prev7) / (prev7 + 25.0)
    slope = theil_sen_slope(daily)

    spike = (max(daily) / (median_daily + 1.0)) if daily else 1.0
    if median_daily > 0:
        consistency = sum(1 for d in daily if d >= 0.5 * median_daily) / n
    else:
        consistency = 0.0

    fav_rate = favorites / visits if visits > 0 else 0.0
    projected = visits + HORIZON_DAYS * median_daily

    # --- six signals, each ~0..1 --------------------------------------
    velocity = clip(math.log1p(median_daily) / math.log1p(1500.0), 0.0, 1.0)
    momentum = clip(woy, 0.0, 2.0) / 2.0
    trend = clip(slope * 6.0, 0.0, 1.0)
    fav_part = clip(fav_rate / 0.06, 0.0, 1.0)          # 6% fav rate = great
    sess_part = clip(session / 10.0, 0.0, 1.0)          # 10+ min = great
    quality = 0.6 * fav_part + 0.4 * sess_part
    staying = consistency
    reach = clip((projected - MAX_VISITS) / (TARGET_VISITS - MAX_VISITS), 0.0, 1.0)

    raw = (
        0.30 * velocity
        + 0.15 * momentum
        + 0.15 * trend
        + 0.15 * quality
        + 0.10 * staying
        + 0.15 * reach
    )

    # --- penalties ------------------------------------------------------
    # A single spike day is the classic false positive.
    spike_factor = 1.0 / (1.0 + 0.30 * max(0.0, spike - 2.5))
    # A breakout is, by definition, on the way UP. A flat or declining
    # game is not a breakout candidate no matter how much traffic it
    # has today: at 50/day it cannot reach 100k in a month, and at
    # 1,000/day flat it still falls short. Require some positive
    # growth signal (week-over-week or log trend) or discount hard.
    # This is also what keeps a dead week nearly empty.
    growth_ok = (woy > 0.05) or (slope > 0.02)
    growth_factor = 1.0 if growth_ok else 0.45
    # Very new games are noisy; very old games that never broke out
    # probably never will.
    if age <= 0:
        age_factor = 0.85            # age unknown: mild discount
    elif age < 4:
        age_factor = 0.55 + 0.45 * (age / 4.0)
    elif age <= 120:
        age_factor = 1.0
    else:
        age_factor = max(0.55, 1.0 - (age - 120.0) / 400.0)
    # Short histories are noisy.
    history_factor = 1.0 if n >= 10 else (0.6 + 0.4 * n / 10.0)

    score = raw * spike_factor * age_factor * history_factor * growth_factor

    debug = {
        "visits": visits,
        "median_daily": median_daily,
        "last3": last3,
        "woy": woy,
        "slope": slope,
        "spike": spike,
        "fav_rate": fav_rate,
        "session": session,
        "projected": projected,
        "components": {
            "velocity": velocity, "momentum": momentum, "trend": trend,
            "quality": quality, "staying": staying, "reach": reach,
        },
    }
    return score, debug


# ----------------------------------------------------------------------
# Input handling
# ----------------------------------------------------------------------

def load_records(text):
    """Parse stdin into a list of game records, tolerating wrappers."""
    text = text.strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        # Fallback: JSON-lines, one record per line.
        records = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return [r for r in records if isinstance(r, dict)]
    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)]
    if isinstance(data, dict):
        for key in CONTAINER_KEYS:
            if isinstance(data.get(key), list):
                return [r for r in data[key] if isinstance(r, dict)]
        # A dict mapping id -> record.
        values = [v for v in data.values() if isinstance(v, dict)]
        if values:
            return values
    return []


# ----------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------

def rank(snapshot_text):
    records = load_records(snapshot_text)
    scored = []
    for record in records:
        game_id = get_field(record, ID_FIELDS)
        if game_id is None:
            continue
        visits = as_number(get_field(record, VISITS_FIELDS), 0.0)
        if visits >= MAX_VISITS:
            continue  # not eligible: already at/above 25k visits
        score, debug = score_game(record)
        scored.append((score, debug["projected"], visits, game_id))

    if not scored:
        return []

    best = max(s for s, _, _, _ in scored)
    floor = max(ABSOLUTE_FLOOR, RELATIVE_FLOOR * best)
    picks = [row for row in scored if row[0] >= floor]
    # Best score first; ties broken by 30-day projection, then visits.
    picks.sort(key=lambda row: (-row[0], -row[1], -row[2]))
    return [as_id(row[3]) for row in picks[:MAX_PICKS]]


def main():
    try:
        text = sys.stdin.read()
    except Exception:
        text = ""
    for game_id in rank(text):
        sys.stdout.write(game_id + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
