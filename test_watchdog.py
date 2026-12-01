"""Run: python -m unittest test_watchdog -v   (from the repo root)
Watchdog (Nov 30 2026): restart the watcher and tell the phone when games are live and nobody is watching."""
import os, sys, tempfile, unittest
from datetime import datetime, timedelta, timezone
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
import watchdog

NOW = datetime(2026, 12, 1, 2, 30, tzinfo=timezone.utc)


def game(state, start_in_min=-60):
    side = lambda n: {"name": n, "short": n, "abbr": n[:3].upper(), "score": 0, "lines": []}
    return {"id": "1", "start": NOW + timedelta(minutes=start_in_min), "state": state, "home": side("Boston"), "away": side("Dallas")}


class Watchdog(unittest.TestCase):
    def run_main(self, games, active, fail=False, now=NOW):
        calls = {"start": 0, "msgs": []}
        def starter():
            calls["start"] += 1
            if fail:
                raise RuntimeError("403")
        out = watchdog.main(now=now, games=games, active=active, starter=starter, notifier=lambda t, m, p=4: calls["msgs"].append((t, p)))
        return out, calls

    def test_live_game_without_watcher_restarts_and_notifies(self):
        out, c = self.run_main([game("in")], active=False)
        self.assertEqual((out, c["start"]), ("restarted", 1)); self.assertEqual(c["msgs"][0][0], "Halftime watcher was down")

    def test_live_game_with_watcher_does_nothing(self):
        out, c = self.run_main([game("in")], active=True)
        self.assertEqual((out, c["start"], c["msgs"]), ("ok", 0, []))

    def test_no_live_games_does_nothing(self):
        for games in ([], [game("post")], [game("pre", 180)]):
            out, c = self.run_main(games, active=False)
            self.assertEqual((out, c["start"]), ("ok", 0))

    def test_tip_in_ten_minutes_counts(self):
        out, c = self.run_main([game("pre", 10)], active=False)
        self.assertEqual(out, "restarted")

    def test_failed_restart_says_so_but_not_every_ten_minutes(self):
        out, c = self.run_main([game("in")], active=False, fail=True, now=NOW.replace(minute=5))
        self.assertEqual((out, c["msgs"][0]), ("failed", ("Halftime watcher is DOWN", 5)))
        out, c = self.run_main([game("in")], active=False, fail=True, now=NOW.replace(minute=15))
        self.assertEqual(c["msgs"], [])


if __name__ == "__main__":
    unittest.main()
