"""Watcher watchdog (Nov 30 2026). Runs every 10 minutes from its own workflow.

GitHub's schedule drops runs, and on Nov 30 the 11:40am and 4:40pm ET starts never fired, so games reached
halftime with nobody watching and no alert went out. This checks, independently of the watcher: if an NBA game is
live (or tips within 15 minutes) and no watcher run is in progress or waiting, it starts one and tells your phone.
If it can't start one, it says so (about every 30 minutes) so a down watcher is never silent."""
import json
import os
import urllib.request
from datetime import datetime, timedelta, timezone

import nba_halftime_alerts as bot

WORKFLOW = "nba-alerts.yml"
ACTIVE = ("in_progress", "queued", "waiting", "pending", "requested")
LEAD_MINUTES = 15            # a game tipping this soon already needs its watcher


def live_games(games, now):
    """Games that need a watcher now: in progress, or about to tip."""
    return [g for g in games if g["state"] == "in" or (g["state"] == "pre" and timedelta(0) <= g["start"] - now <= timedelta(minutes=LEAD_MINUTES))]


def decide(games, watcher_active, now):
    """'ok' (nothing to do) or 'restart' (games need watching and no watcher is running or waiting)."""
    return "restart" if live_games(games, now) and not watcher_active else "ok"


def _api(path, token, data=None):
    req = urllib.request.Request(f"https://api.github.com/{path}", headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "User-Agent": "nba-watchdog/1.0"},
        data=json.dumps(data).encode() if data is not None else None, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=20) as r:
        raw = r.read().decode()
        return json.loads(raw) if raw else {}


def watcher_active(repo, token):
    runs = _api(f"repos/{repo}/actions/workflows/{WORKFLOW}/runs?per_page=15", token).get("workflow_runs", [])
    return any(r.get("status") in ACTIVE for r in runs)


def restart(repo, token):
    _api(f"repos/{repo}/actions/workflows/{WORKFLOW}/dispatches", token, {"ref": "main", "inputs": {"mode": "watch"}})


def main(now=None, games=None, active=None, starter=None, notifier=None):
    now = now or datetime.now(timezone.utc)
    repo, token = os.getenv("GITHUB_REPOSITORY", ""), os.getenv("GITHUB_TOKEN", "")
    games = bot.fetch_current_games() if games is None else games
    active = watcher_active(repo, token) if active is None else active
    notifier = notifier or bot.notify
    starter = starter or (lambda: restart(repo, token))
    live = live_games(games, now)
    if decide(games, active, now) == "ok":
        bot.log(f"watchdog ok: {len(live)} game(s) live, watcher {'running' if active else 'not needed'}")
        return "ok"
    names = ", ".join(f"{g['away']['abbr']} @ {g['home']['abbr']}" for g in live[:4])
    try:
        starter()
        notifier("Halftime watcher was down", f"{len(live)} game(s) live ({names}) and no watcher was running. Restarted it just now; "
                 "a halftime that already passed is still logged, but its alert can't be sent.", 4)
        return "restarted"
    except Exception as e:
        bot.log(f"watchdog could not restart the watcher: {e}")
        if now.minute % 30 < 10:                      # a failure message about every 30 minutes, not every 10
            notifier("Halftime watcher is DOWN", f"{len(live)} game(s) live ({names}), no watcher is running and the restart failed ({e}). "
                     "Open the repo's Actions tab, NBA halftime alerts, Run workflow.", 5)
        return "failed"


if __name__ == "__main__":
    main()
