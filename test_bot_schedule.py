"""Run: python -m unittest tests.test_bot_schedule -v   (from the repo root)
Checks the Nov 29 2026 fix: the watcher must stay alive between a late-morning start and afternoon tips."""
import importlib, os, sys, tempfile, unittest
from datetime import datetime, timedelta, timezone
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class Stop(Exception):
    pass


def pre_game(hours_away):
    start = datetime.now(timezone.utc) + timedelta(hours=hours_away)
    side = lambda n: {"name": n, "short": n, "abbr": n[:3].upper(), "score": 0, "lines": []}
    return {"id": "1", "start": start, "date_et": "20261129", "state": "pre", "status": "STATUS_SCHEDULED",
            "completed": False, "period": 0, "clock": "", "home": side("Home"), "away": side("Away"),
            "pregame_line": "", "pregame_total": ""}


class Schedule(unittest.TestCase):
    def setUp(self):
        os.environ["DATA_DIR"] = tempfile.mkdtemp()
        import halftime_shadow
        import nba_halftime_alerts as bot
        importlib.reload(halftime_shadow)
        self.bot = importlib.reload(bot)
        self.bot.grade_backlog = lambda rows: False
        self.sleeps = []

        def fake_sleep(s):
            self.sleeps.append(s)
            raise Stop()
        self.bot.time.sleep = fake_sleep

    def test_stays_alive_when_next_tip_is_hours_away(self):
        self.bot.IDLE_EXIT_MINUTES = 480
        self.bot.fetch_current_games = lambda: [pre_game(4)]          # 11:40am start, 3:30pm tip
        with self.assertRaises(Stop):
            self.bot.run()
        self.assertEqual(self.sleeps, [600])                          # waits in short naps (not 30 min, not exit)

    def test_old_setting_would_have_quit(self):
        self.bot.IDLE_EXIT_MINUTES = 120                              # the setting that caused the missed alerts
        self.bot.fetch_current_games = lambda: [pre_game(4)]
        self.bot.run()                                                # returns instead of sleeping
        self.assertEqual(self.sleeps, [])

    def test_exits_when_next_tip_is_far_off_or_none(self):
        self.bot.IDLE_EXIT_MINUTES = 480
        self.bot.fetch_current_games = lambda: [pre_game(20)]         # tomorrow's slate only
        self.bot.run(); self.assertEqual(self.sleeps, [])
        self.bot.fetch_current_games = lambda: []
        self.bot.run(); self.assertEqual(self.sleeps, [])

    def test_short_wait_just_before_tip(self):
        self.bot.IDLE_EXIT_MINUTES = 480
        self.bot.fetch_current_games = lambda: [pre_game(0.1)]        # tips in 6 minutes
        with self.assertRaises(Stop):
            self.bot.run()
        self.assertLessEqual(self.sleeps[0], 300)


class SlateDone(unittest.TestCase):
    def setUp(self):
        os.environ["DATA_DIR"] = tempfile.mkdtemp()
        import halftime_shadow
        self.hs = importlib.reload(halftime_shadow)

    def g(self, date, state, completed=False):
        return {"date_et": date, "state": state, "completed": completed}

    def test_finished_slate(self):
        self.assertEqual(self.hs.slate_done([self.g("20261129", "post", True), self.g("20261129", "post", True)]), "20261129")

    def test_not_done_while_live_or_upcoming_same_day(self):
        self.assertIsNone(self.hs.slate_done([self.g("20261129", "post", True), self.g("20261129", "in")]))
        self.assertIsNone(self.hs.slate_done([self.g("20261129", "post", True), self.g("20261129", "pre")]))

    def test_after_midnight_tomorrows_games_do_not_block_last_nights_digest(self):
        games = [self.g("20261129", "post", True), self.g("20261129", "post", True), self.g("20261130", "pre")]
        self.assertEqual(self.hs.slate_done(games), "20261129")

    def test_nothing_completed_yet(self):
        self.assertIsNone(self.hs.slate_done([self.g("20261129", "pre")]))
        self.assertIsNone(self.hs.slate_done([]))


if __name__ == "__main__":
    unittest.main()
