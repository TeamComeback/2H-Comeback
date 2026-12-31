"""Backup 2nd-half line from Kalshi (Dec 31 2026, owner: "please build").

Kalshi trades every live game's final margin and total in small steps, free and with no key. Where the chance crosses 50% is its line;
take out the first half and what is left is a 2nd-half spread and total. Overtime counts in both, like DraftKings' 2nd-half bets.

Checked on DraftKings' real 2nd-half lines at this season's halftime alerts (see README): usually within a point. It is an ESTIMATE of
where DraftKings should be, never a price: the alert says so, and nothing is graded on it.

Standard library only. Never raises: anything wrong returns {}."""
import json
import time
import urllib.error
import urllib.request

API = "https://api.elections.kalshi.com/trade-api/v2/markets"
CODE = {"GS": "GSW", "NY": "NYK", "SA": "SAS", "NO": "NOP", "UTAH": "UTA", "WSH": "WAS"}      # ESPN -> Kalshi
MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
CITY = {"Los Angeles Lakers": "los angeles l", "LA Clippers": "los angeles c", "Los Angeles Clippers": "los angeles c"}
MAX_GAP = 0.10                                         # bid and ask further apart than this: not a real price
MIN_STEPS = 6


def _get(url, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "nba-halftime-alerts/1.0"})
            with urllib.request.urlopen(req, timeout=10) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if e.code != 429 or i == tries - 1:
                raise
            time.sleep(1.5 * (i + 1))


def _mid(m):
    try:
        b, a = float(m.get("yes_bid_dollars") or 0), float(m.get("yes_ask_dollars") or 0)
    except (TypeError, ValueError):
        return None
    return (a + b) / 2 if a > 0 and a - b <= MAX_GAP else None


def fifty(steps):
    """The number the chance of going over crosses 50% at, from [[number, chance over], ...]. None when it never does."""
    s = sorted(steps)
    if len(s) < MIN_STEPS:
        return None
    for (x, p), (y, q) in zip(s, s[1:]):
        if p >= 0.5 >= q and p != q:
            return x + (y - x) * (p - 0.5) / (p - q)
    return None


def _is(team, title):
    """Is "Denver wins by over 5.5 points" about this team ("Denver Nuggets")?"""
    who = (title or "").split(" wins by")[0].strip().lower()
    return bool(who) and (who == CITY[team] if team in CITY else team.lower().startswith(who))


def margin_steps(markets, lead):
    """[[margin, chance the first-half leader wins by more than it], ...] from both teams' markets."""
    out = []
    for m in markets:
        p, x = _mid(m), m.get("floor_strike")
        if p is None or x is None:
            continue
        out.append([float(x), p] if _is(lead, m.get("yes_sub_title")) else [-float(x), 1 - p])
    return out


def half_point(x):
    return round(x * 2) / 2


def estimate(row, get=_get):
    """{"est_2h_spread_trail", "est_2h_total"} for an alert row (either can be missing), or {}."""
    try:
        d = str(row["date_et"])
        away, home = [CODE.get(t, t) for t in row["matchup"].split(" @ ")]
        code = f"{d[2:4]}{MONTHS[int(d[4:6]) - 1]}{d[6:8]}{away}{home}"
        th, lh, out = int(row["trail_half"]), int(row["lead_half"]), {}
        fetch = lambda s: get(f"{API}?event_ticker={s}-{code}&limit=200").get("markets") or []
        mar = fifty(margin_steps(fetch("KXNBASPREAD"), row["leading"]))
        if mar is not None:
            out["est_2h_spread_trail"] = half_point(mar - (lh - th))
        tot = fifty([[float(m["floor_strike"]), _mid(m)] for m in fetch("KXNBATOTAL") if m.get("floor_strike") is not None and _mid(m) is not None])
        if tot is not None and tot > th + lh:
            out["est_2h_total"] = half_point(tot - th - lh)
        return out
    except Exception as e:
        print(f"Kalshi estimate skipped: {type(e).__name__}: {str(e)[:120]}", flush=True)
        return {}
