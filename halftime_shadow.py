#!/usr/bin/env python3
"""
Halftime Script Shadow
----------------------
Tests the "halftime score changes how key players finish the game" finding live, with zero
Odds API credits and no change to your alerts.

At every NBA halftime (any margin, not just 10+) it snapshots each player's first-half box
score from ESPN's free summary endpoint. After the game it grades the same players again and
stores their second-half output (final minus first half, overtime included).

`--report` then compares the live second-half / first-half ratio by halftime margin against
the 2024-25 + 2025-26 benchmark (2,460 games). This needs no baselines or player history:
if the live ratios match the benchmark, the pattern is real this season too.

Standard library only. Runs inside nba_halftime_alerts.py (one call per poll) or on its own:
    python halftime_shadow.py --report
"""

import csv
import json
import os
import random
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
ESPN_SUMMARY = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary"
DATA_DIR = os.getenv("DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
SHADOW_CSV = os.path.join(DATA_DIR, "shadow_players.csv")
MAX_SNAPSHOT_TRIES = 6        # box score must add up to the scoreboard before we trust it
MIN_1H_FOR_REPORT = 12        # "key player" filter used in the benchmark
RETRY_SECONDS = 20

FIELDS = ["date_et", "game_id", "snapshot_et", "team", "opp", "is_home", "half_margin", "bucket",
          "player_id", "player", "min1", "pts1", "reb1", "ast1", "fg3m1",
          "min2", "pts2", "reb2", "ast2", "fg3m2", "graded"]

BUCKETS = ["Trail 10+", "Trail 4-9", "Close (+/-3)", "Lead 4-9", "Lead 10+"]

# Benchmark: Sum(2nd half) / Sum(1st half) for players with 12+ first-half minutes, by the player's
# team margin at halftime. 2024-25 + 2025-26 regular seasons, 2,460 games. [ratio, 95% lo, 95% hi]
# (95% interval from a bootstrap that resamples whole games). Built from NBA play-by-play.
HIST = {
    0: {"n": 5655, "min": [0.863, 0.853, 0.8736], "pts": [0.9861, 0.9632, 1.0073], "reb": [0.9143, 0.8919, 0.9391],
        "ast": [0.9592, 0.9325, 0.9886], "fg3m": [1.0163, 0.979, 1.0625], "ra": [0.9317, 0.9142, 0.9521],
        "pra": [0.9655, 0.9466, 0.9826]},
    1: {"n": 4571, "min": [0.9606, 0.951, 0.9701], "pts": [0.986, 0.9648, 1.0064], "reb": [0.958, 0.9344, 0.9832],
        "ast": [0.9587, 0.9337, 0.9838], "fg3m": [0.9481, 0.9059, 0.9911], "ra": [0.9583, 0.9399, 0.9776],
        "pra": [0.9758, 0.958, 0.992]},
    2: {"n": 5993, "min": [0.979, 0.9682, 0.9888], "pts": [0.967, 0.9516, 0.9829], "reb": [0.9114, 0.8923, 0.9312],
        "ast": [0.9023, 0.8805, 0.9256], "fg3m": [0.9204, 0.8913, 0.9587], "ra": [0.9078, 0.8943, 0.9209],
        "pra": [0.9448, 0.9318, 0.9572]},
    3: {"n": 4594, "min": [0.9718, 0.9622, 0.9818], "pts": [0.8924, 0.8789, 0.9067], "reb": [0.8868, 0.8665, 0.9046],
        "ast": [0.8305, 0.8094, 0.8521], "fg3m": [0.7933, 0.759, 0.8254], "ra": [0.8638, 0.8495, 0.8783],
        "pra": [0.8818, 0.8712, 0.8929]},
    4: {"n": 5772, "min": [0.8849, 0.8736, 0.8961], "pts": [0.7668, 0.7547, 0.7799], "reb": [0.7755, 0.7595, 0.7939],
        "ast": [0.7287, 0.7124, 0.7452], "fg3m": [0.6897, 0.6648, 0.7122], "ra": [0.7561, 0.7449, 0.7701],
        "pra": [0.7628, 0.7525, 0.7752]},
}


def log(msg):
    print(f"[{datetime.now(ET):%Y-%m-%d %H:%M:%S} ET] shadow: {msg}", flush=True)


def bucket(margin):
    """Team margin at halftime -> 0..4 (same cut points as the research)."""
    if margin <= -10:
        return 0
    if margin <= -4:
        return 1
    if margin <= 3:
        return 2
    if margin <= 9:
        return 3
    return 4


def lean_text(margin):
    """One line for an alert: how this team's key players' 2nd half usually compares to their 1st."""
    b = bucket(margin)
    pra, lo, hi = HIST[b]["pra"]
    who = f"{'up' if margin > 0 else 'down'} {abs(margin)}" if margin else "tied"
    return (f"Script ({BUCKETS[b]}, {who}): key players' 2H PRA ran {pra * 100:.0f}% of their 1H "
            f"(95%: {lo * 100:.0f}-{hi * 100:.0f}%), 2024-26")


# ----------------------------------------------------------------- ESPN box score
def fetch_summary(event_id):
    url = f"{ESPN_SUMMARY}?{urllib.parse.urlencode({'event': event_id})}"
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "nba-halftime-shadow/1.0"})
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.loads(r.read().decode())
        except Exception as e:
            last = e
            time.sleep(2 * (attempt + 1))
    raise last


def _num(s):
    try:
        return int(float(s))
    except (TypeError, ValueError):
        return None


def _made(s):
    """'2-5' -> 2"""
    try:
        return int(str(s).split("-")[0])
    except (TypeError, ValueError):
        return None


def parse_box(summary):
    """ESPN summary JSON -> {team_abbr: {player_id: {...}}} for players who played."""
    out = {}
    for t in (summary.get("boxscore") or {}).get("players", []):
        abbr = (t.get("team") or {}).get("abbreviation", "")
        stats = t.get("statistics") or []
        if not stats:
            continue
        keys = stats[0].get("keys", [])
        ix = {k: i for i, k in enumerate(keys)}
        need = ["minutes", "points", "rebounds", "assists", "threePointFieldGoalsMade-threePointFieldGoalsAttempted"]
        if any(k not in ix for k in need):
            continue
        team = out.setdefault(abbr, {})
        for a in stats[0].get("athletes", []):
            st = a.get("stats") or []
            if len(st) < len(keys):
                continue  # did not play
            mins = _num(st[ix["minutes"]])
            if not mins:
                continue
            ath = a.get("athlete") or {}
            team[str(ath.get("id"))] = {
                "player": ath.get("displayName", ""),
                "min": mins,
                "pts": _num(st[ix["points"]]) or 0,
                "reb": _num(st[ix["rebounds"]]) or 0,
                "ast": _num(st[ix["assists"]]) or 0,
                "fg3m": _made(st[ix["threePointFieldGoalsMade-threePointFieldGoalsAttempted"]]) or 0,
            }
    return out


def box_is_complete(box, abbr_scores):
    """The box score must add up to the scoreboard (ESPN can lag). abbr_scores: {abbr: score}."""
    for abbr, score in abbr_scores.items():
        if abbr not in box or sum(p["pts"] for p in box[abbr].values()) != score:
            return False
    return True


# ----------------------------------------------------------------- csv
def load_rows():
    if not os.path.exists(SHADOW_CSV):
        return []
    with open(SHADOW_CSV, newline="") as f:
        return list(csv.DictReader(f))


def save_rows(rows):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = SHADOW_CSV + ".tmp"
    with open(tmp, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in FIELDS})
    os.replace(tmp, SHADOW_CSV)


# ----------------------------------------------------------------- core
_state = {"rows": None, "snapped": set(), "tries": {}, "backlog_done": False, "next_try": {}}


def _rows():
    if _state["rows"] is None:
        _state["rows"] = load_rows()
        _state["snapped"] = {r["game_id"] for r in _state["rows"]}
    return _state["rows"]


def at_halftime(g):
    """Only a true halftime counts: the 1H box score cannot be rebuilt once the 2nd half starts."""
    return g["state"] == "in" and (g["status"] == "STATUS_HALFTIME" or
                                   (g["period"] == 2 and g["status"] == "STATUS_END_PERIOD"))


def snapshot(g):
    """Record every player's first-half line. Returns True when saved (or permanently given up)."""
    gid = g["id"]
    h, a = g["home"], g["away"]
    scores = {h["abbr"]: h["score"], a["abbr"]: a["score"]}
    try:
        box = parse_box(fetch_summary(gid))
    except Exception as e:
        log(f"{gid}: box score fetch failed: {e}")
        box = {}
    if not box_is_complete(box, scores):
        _state["tries"][gid] = _state["tries"].get(gid, 0) + 1
        if _state["tries"][gid] >= MAX_SNAPSHOT_TRIES:
            log(f"{gid}: box score never matched the scoreboard {scores}; skipping this game")
            _state["snapped"].add(gid)
            return True
        _state["next_try"][gid] = time.time() + RETRY_SECONDS
        return False
    now = datetime.now(ET).strftime("%Y-%m-%d %H:%M:%S")
    rows = _rows()
    for abbr, opp, is_home, margin in ((h["abbr"], a["abbr"], 1, h["score"] - a["score"]),
                                       (a["abbr"], h["abbr"], 0, a["score"] - h["score"])):
        for pid, p in box[abbr].items():
            rows.append({"date_et": g["date_et"], "game_id": gid, "snapshot_et": now, "team": abbr, "opp": opp,
                         "is_home": is_home, "half_margin": margin, "bucket": bucket(margin),
                         "player_id": pid, "player": p["player"], "min1": p["min"], "pts1": p["pts"],
                         "reb1": p["reb"], "ast1": p["ast"], "fg3m1": p["fg3m"], "graded": "0"})
    _state["snapped"].add(gid)
    save_rows(rows)
    log(f"{h['abbr']} {h['score']} - {a['abbr']} {a['score']} at half: saved {len(box[h['abbr']]) + len(box[a['abbr']])} "
        f"players ({BUCKETS[bucket(h['score'] - a['score'])]} for {h['abbr']})")
    return True


def grade_game(gid, summary=None):
    """Fill in second-half lines for a finished game. Returns True if graded."""
    rows = [r for r in _rows() if r["game_id"] == gid and r.get("graded") != "1"]
    if not rows:
        return False
    try:
        summary = summary or fetch_summary(gid)
        comp = (summary.get("header") or {}).get("competitions", [{}])[0]
        if not (comp.get("status") or {}).get("type", {}).get("completed"):
            return False
        box = parse_box(summary)
    except Exception as e:
        log(f"{gid}: grade fetch failed: {e}")
        return False
    n = 0
    for r in rows:
        p = box.get(r["team"], {}).get(r["player_id"])
        if p is None:
            # played in the 1st half but no final line: leave blank, still mark graded
            r["graded"] = "1"
            continue
        r.update(min2=p["min"] - int(r["min1"]), pts2=p["pts"] - int(r["pts1"]), reb2=p["reb"] - int(r["reb1"]),
                 ast2=p["ast"] - int(r["ast1"]), fg3m2=p["fg3m"] - int(r["fg3m1"]), graded="1")
        n += 1
    save_rows(_rows())
    log(f"{gid}: graded {n} players")
    return True


def tick(games):
    """Call once per poll with the bot's parsed games. Never raises."""
    try:
        rows = _rows()
        if not _state["backlog_done"]:
            _state["backlog_done"] = True
            for gid in sorted({r["game_id"] for r in rows if r.get("graded") != "1"}):
                grade_game(gid)
        for g in games:
            gid = g["id"]
            if gid not in _state["snapped"] and at_halftime(g) and time.time() >= _state["next_try"].get(gid, 0):
                snapshot(g)
            elif g.get("completed") and gid in _state["snapped"]:
                if any(r["game_id"] == gid and r.get("graded") != "1" for r in rows):
                    grade_game(gid)
    except Exception as e:
        log(f"tick error (ignored): {e}")


# ----------------------------------------------------------------- report
STAT_COLS = {"min": ("min1", "min2"), "pts": ("pts1", "pts2"), "reb": ("reb1", "reb2"),
             "ast": ("ast1", "ast2"), "fg3m": ("fg3m1", "fg3m2")}


def _agg(rows):
    """rows -> {metric: (sum1, sum2)}"""
    s = {k: [0, 0] for k in ("min", "pts", "reb", "ast", "fg3m", "ra", "pra")}
    for r in rows:
        v1 = {k: int(r[a]) for k, (a, _) in STAT_COLS.items()}
        v2 = {k: int(r[b]) for k, (_, b) in STAT_COLS.items()}
        v1["ra"], v2["ra"] = v1["reb"] + v1["ast"], v2["reb"] + v2["ast"]
        v1["pra"], v2["pra"] = v1["pts"] + v1["ra"], v2["pts"] + v2["ra"]
        for k in s:
            s[k][0] += v1[k]
            s[k][1] += v2[k]
    return s


def _ratio_ci(rows, metric, reps=300):
    by_game = {}
    for r in rows:
        by_game.setdefault(r["game_id"], []).append(r)
    games = list(by_game)
    a = _agg(rows)[metric]
    if a[0] == 0:
        return None
    ratio = a[1] / a[0]
    if len(games) < 8:
        return ratio, None, None
    rnd = random.Random(7)
    per = {g: _agg(by_game[g])[metric] for g in games}
    bs = []
    for _ in range(reps):
        s1 = s2 = 0
        for g in rnd.choices(games, k=len(games)):
            s1 += per[g][0]
            s2 += per[g][1]
        if s1:
            bs.append(s2 / s1)
    bs.sort()
    return ratio, bs[int(0.025 * len(bs))], bs[int(0.975 * len(bs)) - 1]


def report():
    rows = [r for r in load_rows() if r.get("graded") == "1" and r.get("min2") not in ("", None)
            and int(r["min1"]) >= MIN_1H_FOR_REPORT]
    allrows = load_rows()
    print(f"\nHalftime Script Shadow: {len({r['game_id'] for r in allrows})} games snapshotted, "
          f"{len({r['game_id'] for r in rows})} graded, {len(rows)} key-player lines "
          f"({MIN_1H_FOR_REPORT}+ 1st-half minutes)")
    if not rows:
        print("Nothing graded yet.\n")
        return
    print("\n2nd half as a share of the 1st half, by the player's team margin at halftime.")
    print("Live ratio [95% range] vs benchmark (2024-26 history). 'ok' = live inside the benchmark range.\n")
    for metric, label in (("pra", "PRA"), ("pts", "PTS"), ("ra", "R+A"), ("fg3m", "3PM"), ("min", "MIN")):
        print(f"{label}:")
        for b in range(5):
            sub = [r for r in rows if int(r["bucket"]) == b]
            hr, hlo, hhi = HIST[b][metric]
            if not sub:
                print(f"  {BUCKETS[b]:<13} n=0")
                continue
            res = _ratio_ci(sub, metric)
            ng = len({r["game_id"] for r in sub})
            if res is None:
                continue
            ratio, lo, hi = res
            rng_txt = f"[{lo * 100:.0f}-{hi * 100:.0f}%]" if lo is not None else "[too few games]"
            tag = ""
            if lo is not None:
                tag = "ok" if hlo <= ratio <= hhi else ("HIGHER" if ratio > hhi else "LOWER")
            print(f"  {BUCKETS[b]:<13} n={len(sub):>4} ({ng:>3} games)  live {ratio * 100:5.1f}% {rng_txt:<12} "
                  f"bench {hr * 100:5.1f}% [{hlo * 100:.0f}-{hhi * 100:.0f}%]  {tag}")
        print()
    print("Read it: Lead 10+ well below Close and Trail 10+ (benchmark PRA 76% vs 94% vs 97%) is the pattern.\n"
          "Give each bucket a few hundred key-player lines before trusting a difference.\n")


if __name__ == "__main__":
    if "--report" in sys.argv[1:]:
        report()
    elif "--lean" in sys.argv[1:]:
        for m in (-15, -6, 0, 6, 15):
            print(lean_text(m))
    else:
        print(__doc__)
