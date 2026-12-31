"""Run: python -m unittest test_backup_lines -v
Dec 31 2026: when DraftKings has no 2nd-half line the alert shows another book's, then Kalshi's estimate, and says why. Never graded."""
import importlib, os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kalshi_half as K


def m(title, strike, p):
    return {"yes_sub_title": title, "floor_strike": strike, "yes_bid_dollars": f"{p - .01:.2f}", "yes_ask_dollars": f"{p + .01:.2f}"}


def book(key, sp=None, tot=None):
    mk = []
    if sp is not None:
        mk = [{"key": "spreads_h2", "outcomes": [{"name": "Indiana Pacers", "point": sp, "price": -110}, {"name": "Orlando Magic", "point": -sp, "price": -110}]},
              {"key": "totals_h2", "outcomes": [{"name": "Over", "point": tot}, {"name": "Under", "point": tot}]}]
    return {"key": key, "markets": mk}


GAME = {"id": "1", "date_et": "20261231", "period": 2, "status": "STATUS_HALFTIME", "clock": "0.0", "pregame_line": "", "pregame_total": "",
        "home": {"name": "Indiana Pacers", "short": "Pacers", "abbr": "IND"}, "away": {"name": "Orlando Magic", "short": "Magic", "abbr": "ORL"}}
ROW = {"date_et": "20261231", "matchup": "ORL @ IND", "leading": "Orlando Magic", "trail_half": 46, "lead_half": 61}


class Estimate(unittest.TestCase):
    def test_margin_and_total(self):
        def get(u):
            if "KXNBASPREAD-26DEC31ORLIND" in u:
                return {"markets": [m("Orlando wins by over %s points" % x, x, p) for x, p in ((5.5, .7), (7.5, .62), (9.5, .54), (11.5, .46), (15.5, .31))]
                        + [m("Indiana wins by over %s points" % x, x, p) for x, p in ((1.5, .14), (5.5, .08))]}
            self.assertIn("KXNBATOTAL-26DEC31ORLIND", u)
            return {"markets": [m("Over", x, p) for x, p in ((206.5, .7), (208.5, .62), (210.5, .56), (212.5, .5), (214.5, .43), (216.5, .36))]}
        self.assertEqual(K.estimate(ROW, get), {"est_2h_spread_trail": -4.5, "est_2h_total": 105.5})     # Magic by 10.5 at the end, up 15 now

    def test_clippers_and_wide_quotes(self):
        self.assertTrue(K._is("LA Clippers", "Los Angeles C wins by over 5.5 points"))
        self.assertFalse(K._is("Los Angeles Lakers", "Los Angeles C wins by over 5.5 points"))
        self.assertIsNone(K._mid({"yes_bid_dollars": "0.30", "yes_ask_dollars": "0.60"}))

    def test_never_raises(self):
        def boom(u): raise OSError("down")
        self.assertEqual(K.estimate(ROW, boom), {})
        self.assertEqual(K.estimate(ROW, lambda u: {"markets": []}), {})
        self.assertEqual(K.estimate({}, boom), {})


class Bot(unittest.TestCase):
    def setUp(self):
        os.environ.update(DATA_DIR=tempfile.mkdtemp(), ODDS_API_KEY="k")
        import nba_halftime_alerts as bot
        self.bot = bot = importlib.reload(bot)
        self.sent = []
        bot.notify = lambda t, msg, priority=4: self.sent.append((t, msg))
        bot.credits_ok = lambda cost=2: (True, 300, 4)
        bot.find_odds_event = lambda g: "ev"
        bot.halftime_shadow = None
        bot.kalshi_half = type("K", (), {"estimate": staticmethod(lambda row: {"est_2h_spread_trail": -4.5, "est_2h_total": 105.5})})

    def feed(self, *books):
        self.urls = []
        def http(url, params=None, **k):
            self.urls.append(params); return {"bookmakers": list(books)}, {}
        self.bot.http_json = http

    def test_draftkings_up_message_unchanged(self):
        self.feed(book("fanduel", -5, 106), book("draftkings", -5.5, 105.5))
        row, _, msg, _ = self.bot.make_alert(GAME, (46, 61), False)
        self.assertEqual((row["odds_status"], row["dk_2h_spread_trail"], row["dk_2h_total"], row.get("alt_book")), ("ok", -5.5, 105.5, None))
        self.assertIn("DK 2H: Pacers -5.5 (-110) | 2H total 105.5", msg)
        self.assertNotIn("Kalshi", msg); self.assertNotIn("FanDuel", msg)
        self.assertEqual(self.urls[0]["markets"], "spreads_h2,totals_h2")
        self.assertLessEqual(len(self.urls[0]["bookmakers"].split(",")), 10)      # ten books or fewer: same 2 credits

    def test_backup_book_and_estimate(self):
        self.feed(book("betmgm", -5, 106), book("draftkings"))
        row, _, msg, _ = self.bot.make_alert(GAME, (46, 61), False)
        self.assertEqual((row["odds_status"], row["alt_book"], row["alt_2h_spread_trail"]), ("2H line not posted yet", "BetMGM", -5))
        self.assertNotIn("dk_2h_spread_trail", row)
        self.assertIn("BetMGM 2H: Pacers -5 (-110) | 2H total 106", msg)
        self.assertIn("Kalshi estimate 2H: Pacers -4.5 | total 105.5 (not a price", msg)

    def test_feed_down_still_gives_an_estimate(self):
        def http(*a, **k): raise OSError("timed out")
        self.bot.http_json = http
        row, _, msg, _ = self.bot.make_alert(GAME, (46, 61), False)
        self.assertIn("DK: odds error: timed out", msg); self.assertIn("Kalshi estimate", msg)

    def test_give_up_says_why_once(self):
        row = {"matchup": "ORL @ IND", "odds_status": "2H line not posted yet"}
        self.bot.give_up(row, {"short": "Pacers"}, "asked 5 times")
        t, msg = self.sent[0]
        self.assertEqual(t, "No DK 2H line: ORL @ IND")
        self.assertTrue(msg.startswith("DraftKings never put a 2nd-half line up (asked 5 times).")); self.assertIn("Kalshi estimate", msg)

    def test_backup_is_never_graded(self):
        r = {"game_id": "1", "matchup": "ORL @ IND", "trailing": "Indiana Pacers", "trail_is_home": "1", "trail_half": 46, "lead_half": 61,
             "alt_2h_spread_trail": -5, "est_2h_spread_trail": -4.5}
        g = dict(GAME, completed=True, home=dict(GAME["home"], score=110), away=dict(GAME["away"], score=135))
        self.bot.grade_rows([r], {"1": g})
        self.assertIsNone(r.get("cover_2h_spread")); self.assertEqual(r["graded"], "1")

    def test_old_log_keeps_its_rows(self):
        import csv
        src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "alerts.csv")
        old = list(csv.DictReader(open(src)))
        self.bot.save_rows(old); new = self.bot.load_rows()
        self.assertEqual([{k: r[k] for k in old[0]} for r in new], old)


class Loop(Bot):
    """The whole watcher loop with DraftKings blank all halftime."""
    def test_one_reason_message(self):
        bot = self.bot
        self.feed(book("draftkings"))
        bot.ODDS_RETRY_SECONDS = 0
        half = dict(GAME, state="in", completed=False, start=None, home=dict(GAME["home"], score=46, lines=[20, 26]), away=dict(GAME["away"], score=61, lines=[30, 31]))
        n = {"i": 0}
        def games():
            n["i"] += 1
            if n["i"] > 9:
                raise KeyboardInterrupt
            return [half]
        real = bot.time.sleep; self.addCleanup(setattr, bot.time, "sleep", real)
        bot.fetch_current_games, bot.time.sleep = games, lambda s: None
        with self.assertRaises(KeyboardInterrupt):
            bot.run()
        self.assertEqual([t for t, _ in self.sent], ["Pacers down 15 at half vs Magic", "No DK 2H line: ORL @ IND"])
        r = bot.load_rows()[0]
        self.assertEqual((r["odds_status"], r["est_2h_spread_trail"]), ("2H line not posted yet", "-4.5"))


if __name__ == "__main__":
    unittest.main()
