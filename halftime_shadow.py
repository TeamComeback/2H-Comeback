#!/usr/bin/env python3
"""
Halftime Script Shadow
----------------------
Watches how NBA key players' second halves compare to their first halves, by their team's halftime
margin, and keeps learning from every new game. Free: ESPN box scores only, zero Odds API credits.

What it does
  1. SAVE     At every halftime (any margin) it snapshots each player's first-half box score; after the
              game it saves their second half (final minus 1st half, overtime included).
  2. LEARN    The benchmark below came from 2,460 games (2024-26). Every graded live game updates it:
              history and live data are blended by how precise each is, with an allowance for league
              drift, so the numbers in your alerts move as the season's data comes in.
  3. DISCOVER A fixed list of "new ways to cut the data" (home/away, starters vs rotation, foul trouble,
              high- vs low-scoring first half, hot threes) is re-tested on live data after every night.
              A cut only becomes a CANDIDATE if it survives a false-discovery correction across all cuts
              tried, REPLICATED only if it holds in both halves of the live sample, and "worth a look" only
              once it is CONFIRMED on games played after the night it was first flagged (the engine re-checks
              nightly; re-reading the same data again and again would eventually flag a fluke, fresh games
              cannot be fooled the same way). Candidates are reported, never silently used in alerts: you
              approve what goes in.
  4. TELL     The halftime alert gets a "Script" line, and one low-priority digest goes out when the
              night's slate is done (what was saved, how the benchmark moved, any candidates).

Standard library only. Runs inside nba_halftime_alerts.py (one call per poll) or on its own:
    python halftime_shadow.py --report      # live vs benchmark + learning + candidates
    python halftime_shadow.py --digest      # preview tonight's digest (does not send)
"""

import csv
import json
import math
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
BENCH_JSON = os.path.join(DATA_DIR, "shadow_benchmark.json")
STATE_JSON = os.path.join(DATA_DIR, "shadow_state.json")
MAX_SNAPSHOT_TRIES = 6        # box score must add up to the scoreboard before we trust it
MIN_1H_FOR_REPORT = 12        # "key player" filter used in the benchmark
RETRY_SECONDS = 20
DRIFT_TAU = 0.015             # how far a league-wide ratio may drift year to year (1.5 points)
FDR_Q = 0.10                  # candidate cuts: expected share of false discoveries
REPLICATION_P = 0.10          # a candidate must reach this p in BOTH chronological halves of the live sample
FORWARD_P = 0.10              # then it must also hold (same direction, this p) on games played AFTER it was first flagged
FORWARD_MIN_LINES = 50        # fresh key-player lines needed on each side of the cut...
FORWARD_MIN_GAMES = 15        # ...across this many fresh games
CAND_REPS = 400
MIN_GROUP_LINES = 100         # each side of a cut needs this many key-player lines...
MIN_GROUP_GAMES = 25          # ...across this many games before it is tested at all

# Every number we keep per player per half (ESPN box score). Stored now so future cuts need no re-collection.
RAW = ["min", "pts", "fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "reb", "oreb", "dreb", "ast", "tov",
       "stl", "blk", "pf", "pm"]
FIELDS = (["date_et", "game_id", "snapshot_et", "team", "opp", "is_home", "half_margin", "bucket",
           "player_id", "player", "starter", "pos"] + [s + "1" for s in RAW] + [s + "2" for s in RAW] + ["graded"])

BUCKETS = ["Trail 10+", "Trail 4-9", "Close (+/-3)", "Lead 4-9", "Lead 10+"]
POOLED_METRICS = ("pra", "pts", "ra", "fg3m", "min")
COMP = {"min": ("min",), "pts": ("pts",), "reb": ("reb",), "ast": ("ast",), "fg3m": ("fg3m",),
        "ra": ("reb", "ast"), "pra": ("pts", "reb", "ast")}

# Benchmark: Sum(2nd half) / Sum(1st half) for players with 12+ first-half minutes, by the player's
# team margin at halftime. 2024-25 + 2025-26 regular seasons, 2,460 games. [ratio, 95% lo, 95% hi]
# (95% interval from a bootstrap that resamples whole games). Built from NBA play-by-play.
# NOTE: this is a forecasting ratio ("given his 1st half, what does his 2nd half look like"). It includes
# ordinary regression after a big first half, so it is not a pure "stars coast" effect.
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


def _pair(s):
    """'3-7' -> (3, 7)"""
    try:
        a, b = str(s).split("-")
        return int(a), int(b)
    except (TypeError, ValueError):
        return 0, 0


def parse_box(summary):
    """ESPN summary JSON -> {team_abbr: {player_id: {...RAW stats...}}} for players who played."""
    out = {}
    k3 = "threePointFieldGoalsMade-threePointFieldGoalsAttempted"
    kfg = "fieldGoalsMade-fieldGoalsAttempted"
    kft = "freeThrowsMade-freeThrowsAttempted"
    for t in (summary.get("boxscore") or {}).get("players", []):
        abbr = (t.get("team") or {}).get("abbreviation", "")
        stats = t.get("statistics") or []
        if not stats:
            continue
        keys = stats[0].get("keys", [])
        ix = {k: i for i, k in enumerate(keys)}
        if any(k not in ix for k in ("minutes", "points", "rebounds", "assists", k3)):
            continue
        team = out.setdefault(abbr, {})
        for a in stats[0].get("athletes", []):
            st = a.get("stats") or []
            if len(st) < len(keys):
                continue  # did not play
            mins = _num(st[ix["minutes"]])
            if not mins:
                continue

            def g(k):
                return st[ix[k]] if k in ix else None

            fgm, fga = _pair(g(kfg))
            tm, ta = _pair(g(k3))
            ftm, fta = _pair(g(kft))
            ath = a.get("athlete") or {}
            team[str(ath.get("id"))] = {
                "player": ath.get("displayName", ""), "min": mins, "pts": _num(g("points")) or 0,
                "fgm": fgm, "fga": fga, "fg3m": tm, "fg3a": ta, "ftm": ftm, "fta": fta,
                "reb": _num(g("rebounds")) or 0, "oreb": _num(g("offensiveRebounds")) or 0,
                "dreb": _num(g("defensiveRebounds")) or 0, "ast": _num(g("assists")) or 0,
                "tov": _num(g("turnovers")) or 0, "stl": _num(g("steals")) or 0, "blk": _num(g("blocks")) or 0,
                "pf": _num(g("fouls")) or 0, "pm": _num(g("plusMinus")) or 0,
                "starter": "1" if a.get("starter") else "0",
                "pos": ((ath.get("position") or {}).get("abbreviation") or ""),
            }
    return out


def box_is_complete(box, abbr_scores):
    """The box score must add up to the scoreboard (ESPN can lag). abbr_scores: {abbr: score}."""
    for abbr, score in abbr_scores.items():
        if abbr not in box or sum(p["pts"] for p in box[abbr].values()) != score:
            return False
    return True


# ----------------------------------------------------------------- csv + small json state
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


def _load_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return {}


def _save_json(path, obj):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1)
    os.replace(tmp, path)


# ----------------------------------------------------------------- save: snapshot + grade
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
            row = {"date_et": g["date_et"], "game_id": gid, "snapshot_et": now, "team": abbr, "opp": opp,
                   "is_home": is_home, "half_margin": margin, "bucket": bucket(margin),
                   "player_id": pid, "player": p["player"], "starter": p["starter"], "pos": p["pos"],
                   "graded": "0"}
            for s in RAW:
                row[s + "1"] = p[s]
            rows.append(row)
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
        r["graded"] = "1"
        if p is None:
            continue  # played in the 1st half but has no final line: leave the 2nd half blank
        for s in RAW:
            r[s + "2"] = p[s] - int(r.get(s + "1") or 0)
        n += 1
    save_rows(_rows())
    log(f"{gid}: graded {n} players")
    update_benchmark()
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


# ----------------------------------------------------------------- stats helpers
def _metric(r, half, metric):
    return sum(int(r.get(f"{c}{half}") or 0) for c in COMP[metric])


def key_rows(rows):
    """Graded key-player lines (the same filter the benchmark used)."""
    return [r for r in rows if r.get("graded") == "1" and r.get("min2") not in ("", None)
            and int(r.get("min1") or 0) >= MIN_1H_FOR_REPORT]


def _ratio_ci(rows, metric, reps=300):
    """Sum(2H)/Sum(1H) with a 95% range from resampling whole games. -> (ratio, lo, hi) or None."""
    per = {}
    for r in rows:
        v = per.setdefault(r["game_id"], [0, 0])
        v[0] += _metric(r, 1, metric)
        v[1] += _metric(r, 2, metric)
    games = list(per.values())
    s1 = sum(v[0] for v in games)
    if s1 <= 0:
        return None
    ratio = sum(v[1] for v in games) / s1
    if len(games) < 8:
        return ratio, None, None
    rnd = random.Random(7)
    bs = []
    for _ in range(reps):
        a = b = 0
        for v in rnd.choices(games, k=len(games)):
            a += v[0]
            b += v[1]
        if a:
            bs.append(b / a)
    bs.sort()
    return ratio, bs[int(0.025 * len(bs))], bs[int(0.975 * len(bs)) - 1]


# ----------------------------------------------------------------- LEARN: pooled benchmark
_pooled = {"data": None}


def pool(rows, reps=300):
    """Blend history and live data per bucket/metric, weighting each by its precision (1/variance).
    History's variance gets DRIFT_TAU added so an old benchmark cannot drown out a new season.
    -> {"0": {"n_live", "games_live", "pra": {ratio, lo, hi, hist, live, w_live}, ...}, ...}"""
    out = {}
    for b in range(5):
        sub = [r for r in rows if int(r["bucket"]) == b]
        ng = len({r["game_id"] for r in sub})
        d = {"n_live": len(sub), "games_live": ng}
        for m in POOLED_METRICS:
            hr, hlo, hhi = HIST[b][m]
            vh = ((hhi - hlo) / (2 * 1.96)) ** 2 + DRIFT_TAU ** 2
            res = _ratio_ci(sub, m, reps) if ng >= 8 else None
            if res and res[1] is not None and res[2] > res[1]:
                vl = ((res[2] - res[1]) / (2 * 1.96)) ** 2
                wh, wl = 1 / vh, 1 / vl
                p = (hr * wh + res[0] * wl) / (wh + wl)
                se = (1 / (wh + wl)) ** 0.5
                live, w_live = res[0], wl / (wh + wl)
            else:
                p, se, live, w_live = hr, vh ** 0.5, None, 0.0
            d[m] = {"ratio": round(p, 4), "lo": round(p - 1.96 * se, 4), "hi": round(p + 1.96 * se, 4),
                    "hist": hr, "live": None if live is None else round(live, 4), "w_live": round(w_live, 3)}
        out[str(b)] = d
    return out


def update_benchmark():
    """Re-pool with everything graded so far; used by alerts from now on. Never raises."""
    try:
        _pooled["data"] = pool(key_rows(_rows()))
        _save_json(BENCH_JSON, {"updated": datetime.now(ET).strftime("%Y-%m-%d %H:%M:%S"), "pooled": _pooled["data"]})
    except Exception as e:
        log(f"benchmark update failed (ignored): {e}")


def _bench(b, metric="pra"):
    """(ratio, lo, hi, live_lines) for a bucket: the pooled value when we have one, else the history."""
    if _pooled["data"] is None:
        _pooled["data"] = _load_json(BENCH_JSON).get("pooled") or {}
    d = _pooled["data"].get(str(b))
    if d and metric in d:
        x = d[metric]
        return x["ratio"], x["lo"], x["hi"], d.get("n_live", 0)
    r, lo, hi = HIST[b][metric]
    return r, lo, hi, 0


def lean_text(margin):
    """One line: how a team's key players' 2nd half usually compares to their 1st at this margin."""
    b = bucket(margin)
    r, lo, hi, n = _bench(b)
    who = f"{'up' if margin > 0 else 'down'} {abs(margin)}" if margin else "tied"
    return (f"Script ({BUCKETS[b]}, {who}): key players' 2H PRA typically = {r * 100:.0f}% of their 1H "
            f"(95%: {lo * 100:.0f}-{hi * 100:.0f}%)")


def alert_lines(trail_short, lead_short, deficit):
    """The 'Script' line added to the halftime alert (trailing team is down `deficit`)."""
    bt, bl = bucket(-deficit), bucket(deficit)
    rt, _, _, nt = _bench(bt)
    rl, _, _, nl = _bench(bl)
    live = f"; live n={nt + nl}" if nt + nl else ""
    return (f"Script: {lead_short} key players' 2H PRA typically {rl * 100:.0f}% of their 1H, "
            f"{trail_short} {rt * 100:.0f}% (all key players{live})")


# ----------------------------------------------------------------- DISCOVER: guarded candidate cuts
def _ctx(all_rows):
    ab = {}
    for r in all_rows:
        ab.setdefault(int(r["bucket"]), set()).add((r["game_id"], r["team"], abs(int(r["half_margin"]))))
    med = {}
    for b, v in ab.items():
        vals = sorted(x[2] for x in v)
        med[b] = vals[len(vals) // 2]
    return {"median_abs_margin": med}


def candidate_cuts(ctx):
    """Pre-registered list. Each: (id, metric, label A, label B, row -> 'A' | 'B').
    Only cuts known before tipoff, or independent of how the player played, belong here (a cut that selects on
    first-half results, like "hot shooters", always finds regression to the mean). Add new cuts here in code
    review, not on the fly: every cut added raises the bar for all of them."""
    med = ctx["median_abs_margin"]
    return [
        ("home_vs_away", "pra", "home", "away", lambda r: "A" if str(r["is_home"]) == "1" else "B"),
        ("starter_vs_bench", "pra", "starters", "bench", lambda r: "A" if r.get("starter") == "1" else "B"),
        ("guards_vs_bigs", "ra", "guards", "forwards/centers", lambda r: "A" if r.get("pos") == "G" else
         ("B" if r.get("pos") in ("F", "C") else None)),
        ("foul_trouble_1H", "pra", "3+ 1H fouls", "<3 1H fouls", lambda r: "A" if int(r.get("pf1") or 0) >= 3 else "B"),
        ("margin_size", "pra", "bigger margin", "smaller margin",
         lambda r: "A" if abs(int(r["half_margin"])) >= med.get(int(r["bucket"]), 0) else "B"),
    ]


def _boot_diff(rows, grp, metric, reps=400, seed=11):
    """Difference in 2H/1H ratio between group A and B, p-value from resampling whole games."""
    per, nA, nB = {}, 0, 0
    for r in rows:
        g = grp(r)
        if g is None:
            continue
        v = per.setdefault(r["game_id"], [0, 0, 0, 0])
        s1, s2 = _metric(r, 1, metric), _metric(r, 2, metric)
        if g == "A":
            v[0] += s1
            v[1] += s2
            nA += 1
        else:
            v[2] += s1
            v[3] += s2
            nB += 1
    games = [v for v in per.values() if v[0] or v[2]]
    tot = [sum(x[i] for x in games) for i in range(4)]
    if tot[0] <= 0 or tot[2] <= 0:
        return None
    d = tot[1] / tot[0] - tot[3] / tot[2]
    rnd, ds = random.Random(seed), []
    for _ in range(reps):
        a1 = a2 = b1 = b2 = 0
        for v in rnd.choices(games, k=len(games)):
            a1 += v[0]
            a2 += v[1]
            b1 += v[2]
            b2 += v[3]
        if a1 > 0 and b1 > 0:
            ds.append(a2 / a1 - b2 / b1)
    if len(ds) < 0.9 * reps:
        return None
    mean = sum(ds) / len(ds)
    sd = (sum((x - mean) ** 2 for x in ds) / (len(ds) - 1)) ** 0.5
    if sd <= 0:
        return None
    # p-value from the bootstrap spread (normal approximation). A raw "share of resamples" p-value cannot go
    # below ~2/reps, which would make the false-discovery correction impossible to pass across many cuts.
    p = math.erfc(abs(d) / sd / math.sqrt(2))
    return {"diff": d, "p": p, "nA": nA, "nB": nB, "games": len(games), "rA": tot[1] / tot[0], "rB": tot[3] / tot[2]}


def _bh(pvals, q):
    """Benjamini-Hochberg: indices of the tests that survive a false-discovery rate of q."""
    m = len(pvals)
    order = sorted(range(m), key=lambda i: pvals[i])
    kmax = 0
    for rank, i in enumerate(order, 1):
        if pvals[i] <= q * rank / m:
            kmax = rank
    return {order[j] for j in range(kmax)}


def find_candidates(kr, all_rows, q=FDR_Q, reps=None):
    """Test every (cut x margin bucket). A test counts only if both sides are big enough; survivors of the
    false-discovery correction are CANDIDATES; ones that also point the same way (p<0.25) in both chronological
    halves of the live sample (p<REPLICATION_P each) are REPLICATED. Returns a list of dicts, best p first."""
    reps = reps or CAND_REPS
    ctx = _ctx(all_rows)
    tests = []
    for cid, metric, la, lb, fn in candidate_cuts(ctx):
        for b in range(5):
            sub = [r for r in kr if int(r["bucket"]) == b]
            res = _boot_diff(sub, fn, metric, reps)
            if not res or min(res["nA"], res["nB"]) < MIN_GROUP_LINES or res["games"] < MIN_GROUP_GAMES:
                continue
            tests.append(dict(res, id=f"{cid}|{b}", cut=cid, bucket=b, metric=metric, la=la, lb=lb, fn=fn, sub=sub))
    if not tests:
        return []
    keep = _bh([t["p"] for t in tests], q)
    order = sorted({r["game_id"]: (r["date_et"], r["snapshot_et"]) for r in kr}.items(), key=lambda kv: kv[1])
    half1 = {g for g, _ in order[:len(order) // 2]}
    out = []
    for i, t in enumerate(tests):
        t["candidate"] = i in keep
        t["replicated"] = False
        if t["candidate"]:
            ok = True
            for part in (True, False):
                sub = [r for r in t["sub"] if (r["game_id"] in half1) == part]
                res = _boot_diff(sub, t["fn"], t["metric"], 250)
                if (not res or min(res["nA"], res["nB"]) < 30 or res["p"] >= REPLICATION_P
                        or (res["diff"] > 0) != (t["diff"] > 0)):
                    ok = False
            t["replicated"] = ok
        out.append(t)
    for t in out:
        t.pop("fn"), t.pop("sub")
    return sorted(out, key=lambda t: t["p"])


def forward_check(kr, t, first_seen, sign, ctx, reps=300):
    """Test a flagged cut on games played strictly AFTER the night it was first flagged (fresh data)."""
    fn = {c[0]: c[4] for c in candidate_cuts(ctx)}[t["cut"]]
    sub = [r for r in kr if int(r["bucket"]) == t["bucket"] and r["date_et"] > first_seen]
    res = _boot_diff(sub, fn, t["metric"], reps)
    if not res:
        return None
    res["confirmed"] = (min(res["nA"], res["nB"]) >= FORWARD_MIN_LINES and res["games"] >= FORWARD_MIN_GAMES
                        and res["p"] < FORWARD_P and (res["diff"] > 0) == (sign > 0))
    return res


def describe(t):
    out = (f"{BUCKETS[t['bucket']]}: {t['la']} {t['rA'] * 100:.0f}% vs {t['lb']} {t['rB'] * 100:.0f}% of 1H "
           f"({t['metric'].upper()}), gap {t['diff'] * 100:+.0f} pts, p={t['p']:.3f}")
    f = t.get("forward")
    if f:
        out += f"; on games since flagged: gap {f['diff'] * 100:+.0f} pts, p={f['p']:.2f}, n={min(f['nA'], f['nB'])}"
    return out


# ----------------------------------------------------------------- TELL: nightly digest
def build_digest(date_et, rows_all, cands, prev_bench):
    today = [r for r in rows_all if r["date_et"] == date_et]
    games = len({r["game_id"] for r in today})
    kt = key_rows(today)
    lines = []
    for b in (4, 3, 2, 1, 0):
        sub = [r for r in kt if int(r["bucket"]) == b]
        s1 = sum(_metric(r, 1, "pra") for r in sub)
        if len(sub) >= 6 and s1 > 0:
            s2 = sum(_metric(r, 2, "pra") for r in sub)
            lines.append(f"{BUCKETS[b]}: PRA {100 * s2 / s1:.0f}% of 1H tonight (n={len(sub)}) vs "
                         f"{_bench(b)[0] * 100:.0f}% benchmark")
    moved = []
    for b in range(5):
        now = _bench(b)[0]
        was = (prev_bench or {}).get(str(b))
        if was is not None and abs(now - was) >= 0.002:
            moved.append(f"{BUCKETS[b]} {was * 100:.1f}>{now * 100:.1f}%")
    total = len(key_rows(rows_all))
    lines.append(f"Learning: {total} key-player lines in total. " +
                 (("Benchmark moved: " + ", ".join(moved)) if moved else "Benchmark steady."))
    rep = [t for t in cands if t.get("confirmed")]
    cand = [t for t in cands if t["candidate"] and not t.get("confirmed")]
    if rep:
        lines.append("Worth a look (confirmed on new games): " + "; ".join(describe(t) for t in rep[:2]))
    if cand:
        lines.append(f"{len(cand)} more cut(s) flagged, waiting on new games to confirm.")
    if not rep and not cand:
        lines.append("No new patterns beyond the benchmark yet.")
    return f"Script log: {games} games, {len(kt)} key-player lines tonight", "\n".join(lines)


def slate_done(games):
    """ET date of the most recent slate that has finished, else None. Finished = it has completed games and no
    live or upcoming game on that same date. Tomorrow's games (already listed after midnight) don't block it."""
    done = [g["date_et"] for g in games if g.get("completed")]
    if not done:
        return None
    d = max(done)
    if any(g["date_et"] == d and g.get("state") in ("pre", "in") for g in games):
        return None
    return d


def maybe_digest(notify_fn, games):
    """Once per slate, when nothing is live or upcoming and every saved game is graded. Never raises."""
    try:
        done = [g for g in games if g.get("completed")]
        if not done:
            return False
        date_et = max(g["date_et"] for g in done)
        st = _load_json(STATE_JSON)
        if st.get("last_digest") == date_et:
            return False
        rows = _rows()
        today = [r for r in rows if r["date_et"] == date_et]
        if not today or any(r.get("graded") != "1" for r in today):
            return False
        update_benchmark()
        cands = find_candidates(key_rows(rows), rows)
        prev, cur, kr, ctx = st.get("candidates", {}), {}, key_rows(rows), _ctx(rows)
        for t in cands:
            t["confirmed"] = False
            if not t["candidate"]:
                continue                       # a cut that stops qualifying is dropped and starts over if it returns
            old = prev.get(t["id"], {})
            first = old.get("first_seen", date_et)
            sign = old.get("sign", 1 if t["diff"] > 0 else -1)
            entry = {"first_seen": first, "sign": sign, "replicated": t["replicated"], "p": round(t["p"], 4)}
            if first < date_et:
                f = forward_check(kr, t, first, sign, ctx)
                if f:
                    t["forward"] = f
                    t["confirmed"] = bool(f["confirmed"])
                    entry["forward"] = {"diff": round(f["diff"], 4), "p": round(f["p"], 4),
                                        "n": min(f["nA"], f["nB"]), "games": f["games"]}
            entry["confirmed"] = t["confirmed"]
            cur[t["id"]] = entry
        title, body = build_digest(date_et, rows, cands, st.get("bench_prev"))
        notify_fn(title, body, priority=2)
        st.update(last_digest=date_et, bench_prev={str(b): _bench(b)[0] for b in range(5)}, candidates=cur)
        _save_json(STATE_JSON, st)
        return True
    except Exception as e:
        log(f"digest error (ignored): {e}")
        return False


# ----------------------------------------------------------------- report
def report():
    allrows = load_rows()
    rows = key_rows(allrows)
    print(f"\nHalftime Script Shadow: {len({r['game_id'] for r in allrows})} games snapshotted, "
          f"{len({r['game_id'] for r in rows})} graded, {len(rows)} key-player lines "
          f"({MIN_1H_FOR_REPORT}+ 1st-half minutes)")
    if not rows:
        print("Nothing graded yet.\n")
        return
    print("\n2nd half as a share of the 1st half, by the player's team margin at halftime.")
    print("Live ratio [95% range] vs history benchmark (2024-26). 'ok' = live inside the history range.\n")
    for metric, label in (("pra", "PRA"), ("pts", "PTS"), ("ra", "R+A"), ("fg3m", "3PM"), ("min", "MIN")):
        print(f"{label}:")
        for b in range(5):
            sub = [r for r in rows if int(r["bucket"]) == b]
            hr, hlo, hhi = HIST[b][metric]
            res = _ratio_ci(sub, metric) if sub else None
            if res is None:
                print(f"  {BUCKETS[b]:<13} n=0")
                continue
            ratio, lo, hi = res
            ng = len({r["game_id"] for r in sub})
            rng_txt = f"[{lo * 100:.0f}-{hi * 100:.0f}%]" if lo is not None else "[too few games]"
            tag = "" if lo is None else ("ok" if hlo <= ratio <= hhi else ("HIGHER" if ratio > hhi else "LOWER"))
            print(f"  {BUCKETS[b]:<13} n={len(sub):>4} ({ng:>3} games)  live {ratio * 100:5.1f}% {rng_txt:<12} "
                  f"bench {hr * 100:5.1f}% [{hlo * 100:.0f}-{hhi * 100:.0f}%]  {tag}")
        print()
    pooled = pool(rows)
    print("Learning: what alerts now use (history blended with live, PRA):")
    for b in range(5):
        x = pooled[str(b)]["pra"]
        print(f"  {BUCKETS[b]:<13} history {x['hist'] * 100:5.1f}%  live "
              f"{('%5.1f%%' % (x['live'] * 100)) if x['live'] is not None else '  n/a '}  "
              f"-> pooled {x['ratio'] * 100:5.1f}% [{x['lo'] * 100:.0f}-{x['hi'] * 100:.0f}%]  "
              f"(live weight {x['w_live'] * 100:.0f}%)")
    cands = find_candidates(rows, allrows)
    print(f"\nNew cuts tested (false-discovery rate {int(FDR_Q * 100)}%; a side needs {MIN_GROUP_LINES}+ lines "
          f"in {MIN_GROUP_GAMES}+ games): {len(cands)} tests ran")
    shown = [t for t in cands if t["candidate"]]
    seen = _load_json(STATE_JSON).get("candidates", {})
    for t in shown:
        e = seen.get(t["id"], {})
        status = ("CONFIRMED on new games" if e.get("confirmed") else
                  (f"flagged {e['first_seen']}, waiting on new games" if e.get("first_seen") else "newly flagged"))
        print(f"  {'REPLICATED' if t['replicated'] else 'candidate '}  {describe(t)}  [{status}]")
    if not shown:
        print("  none survive yet (normal early on).")
    print("\nRead it: Lead 10+ well below Close and Trail 10+ is the pattern. Candidates are leads to check, "
          "never used in alerts until you approve them.\n")


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--report" in args:
        report()
    elif "--digest" in args:
        _rows_all = load_rows()
        _dates = sorted({r["date_et"] for r in _rows_all})
        if not _dates:
            print("Nothing saved yet.")
        else:
            _t, _b = build_digest(_dates[-1], _rows_all, find_candidates(key_rows(_rows_all), _rows_all),
                                  _load_json(STATE_JSON).get("bench_prev"))
            print(_t + "\n" + _b)
    elif "--lean" in args:
        for m in (-15, -6, 0, 6, 15):
            print(lean_text(m))
    else:
        print(__doc__)
