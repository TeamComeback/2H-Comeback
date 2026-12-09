"""Run: python -m unittest test_missed -v
Dec 8 2026: a halftime the watcher never saw is logged apart (missed_alerts.csv), graded, and never counted as an alert."""
import importlib, os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def game(state, period, home_lines, away_lines, gid="9"):
    side = lambda n, ls: {"name": n, "short": n, "abbr": n[:3].upper(), "score": sum(ls), "lines": ls}
    return {"id": gid, "date_et": "20261208", "state": state, "period": period, "status": "", "home": side("Atlanta", home_lines),
            "away": side("Boston", away_lines)}


class Missed(unittest.TestCase):
    def setUp(self):
        os.environ["DATA_DIR"] = tempfile.mkdtemp()
        import nba_halftime_alerts as bot
        self.bot = importlib.reload(bot)
        self.sent = []
        self.bot.notify = lambda t, m, priority=4: self.sent.append(t)

    def test_q3_game_is_not_missed(self):
        self.assertIsNone(self.bot.missed_check(game("in", 3, [23, 22, 10], [32, 30, 9])))

    def test_final_game_logged_and_graded(self):
        g = game("post", 4, [23, 22, 38, 14], [32, 30, 27, 22])
        missed = []
        self.assertTrue(self.bot.record_missed(g, self.bot.missed_check(g), missed))
        r = missed[0]
        self.assertEqual((r["trailing"], r["deficit"], r["trail_2h_margin"], r["trail_won_2h"]), ("Atlanta", 17, 3, "Y"))
        self.assertEqual(self.sent, ["Missed halftime"])
        self.assertFalse(self.bot.record_missed(g, self.bot.missed_check(g), missed))   # once only
        self.bot.save_missed(missed)
        self.assertEqual(self.bot.load_missed()[0]["game_id"], "9")

    def test_close_game_ignored(self):
        g = game("post", 4, [30, 25, 20, 20], [28, 24, 20, 20])
        self.assertFalse(self.bot.record_missed(g, self.bot.missed_check(g), []))


if __name__ == "__main__":
    unittest.main()
