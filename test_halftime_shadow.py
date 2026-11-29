"""Run: python -m unittest tests.test_halftime_shadow -v   (from the repo root)"""
import copy, importlib, json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "espn_summary_final_sample.json")


def half_version(summary):
    """Fake a halftime box score: every player's line is roughly half of the final."""
    d = copy.deepcopy(summary)
    for t in d["boxscore"]["players"]:
        keys = t["statistics"][0]["keys"]; ix = {k: i for i, k in enumerate(keys)}
        for a in t["statistics"][0]["athletes"]:
            st = a["stats"]
            if len(st) < len(keys) or st[ix["minutes"]] in ("--", "0", ""):
                continue
            st[ix["minutes"]] = str(int(st[ix["minutes"]]) // 2)
            st[ix["points"]] = str(int(st[ix["points"]]) // 2)
            st[ix["rebounds"]] = str(int(st[ix["rebounds"]]) // 2)
            st[ix["assists"]] = str(int(st[ix["assists"]]) // 2)
            k3 = "threePointFieldGoalsMade-threePointFieldGoalsAttempted"
            m, a_ = st[ix[k3]].split("-"); st[ix[k3]] = f"{int(m) // 2}-{a_}"
    d["header"]["competitions"][0]["status"]["type"]["completed"] = False
    return d


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.environ["DATA_DIR"] = self.tmp
        import halftime_shadow as hs
        self.hs = importlib.reload(hs)
        with open(FIX) as fh:
            self.final = json.load(fh)
        self.half = half_version(self.final)
        self.fin_box = self.hs.parse_box(self.final)
        self.half_box = self.hs.parse_box(self.half)
        self.abbrs = list(self.fin_box)
        self.h, self.a = self.abbrs[0], self.abbrs[1]
        self.hs_score = {x: sum(p["pts"] for p in self.half_box[x].values()) for x in self.abbrs}
        self.game = {"id": "401910050", "state": "in", "status": "STATUS_HALFTIME", "period": 2, "completed": False,
                     "date_et": "20261129",
                     "home": {"abbr": self.h, "score": self.hs_score[self.h], "name": self.h},
                     "away": {"abbr": self.a, "score": self.hs_score[self.a], "name": self.a}}
        self.calls = {"n": 0}

    def serve(self, which):
        def f(gid):
            self.calls["n"] += 1
            return which["v"]
        self.hs.fetch_summary = f

    def test_parse_real_box_matches_final_score(self):
        # HOU 131, PHI 93 in the fixture
        pts = {t: sum(p["pts"] for p in self.fin_box[t].values()) for t in self.fin_box}
        self.assertEqual(sorted(pts.values()), [93, 131])

    def test_snapshot_then_grade_arithmetic(self):
        w = {"v": self.half}; self.serve(w)
        self.hs.tick([self.game])
        rows = self.hs.load_rows()
        self.assertEqual(len(rows), len(self.half_box[self.h]) + len(self.half_box[self.a]))
        self.assertTrue(all(r["graded"] == "0" for r in rows))
        margin_h = self.game["home"]["score"] - self.game["away"]["score"]
        rh = [r for r in rows if r["team"] == self.h][0]
        self.assertEqual(int(rh["half_margin"]), margin_h)
        self.assertEqual(int(rh["bucket"]), self.hs.bucket(margin_h))
        # no duplicate snapshot on the next poll
        self.hs.tick([self.game]); self.assertEqual(len(self.hs.load_rows()), len(rows))
        # finish the game
        w["v"] = self.final
        done = dict(self.game, state="post", status="STATUS_FINAL", period=4, completed=True)
        self.hs.tick([done])
        rows = self.hs.load_rows()
        self.assertTrue(all(r["graded"] == "1" for r in rows))
        for t in (self.h, self.a):
            tot2 = sum(int(r["pts2"]) for r in rows if r["team"] == t)
            tot1 = sum(int(r["pts1"]) for r in rows if r["team"] == t)
            self.assertEqual(tot1 + tot2, sum(p["pts"] for p in self.fin_box[t].values()))
        # idempotent grading
        n = self.calls["n"]; self.hs.tick([done]); self.assertEqual(self.calls["n"], n)

    def test_box_that_does_not_match_scoreboard_is_retried_then_skipped(self):
        w = {"v": self.half}; self.serve(w)
        bad = dict(self.game, home=dict(self.game["home"], score=self.game["home"]["score"] + 2))
        for _ in range(self.hs.MAX_SNAPSHOT_TRIES):
            self.hs._state["next_try"].clear()
            self.hs.tick([bad])
        self.assertEqual(self.hs.load_rows(), [])
        self.assertIn("401910050", self.hs._state["snapped"])   # gave up, no endless retries

    def test_second_half_already_started_is_not_snapshotted(self):
        w = {"v": self.half}; self.serve(w)
        self.hs.tick([dict(self.game, status="STATUS_IN_PROGRESS", period=3)])
        self.assertEqual(self.hs.load_rows(), [])

    def test_backlog_grading_after_restart(self):
        w = {"v": self.half}; self.serve(w)
        self.hs.tick([self.game])
        # a new workflow run: fresh process state, game already finished
        self.hs = importlib.reload(self.hs); w2 = {"v": self.final}; self.serve(w2)
        self.hs.tick([])
        self.assertTrue(all(r["graded"] == "1" for r in self.hs.load_rows()))

    def test_ungraded_if_game_not_complete(self):
        w = {"v": self.half}; self.serve(w)
        self.hs.tick([self.game])
        self.hs = importlib.reload(self.hs); self.serve({"v": self.half})  # still in progress
        self.hs.tick([])
        self.assertTrue(all(r["graded"] == "0" for r in self.hs.load_rows()))

    def test_report_runs_and_flags(self):
        import random
        rnd = random.Random(1)
        rows = []
        for g in range(40):
            b = g % 5
            for k in range(8):
                m1 = 20
                r = {"date_et": "20261129", "game_id": str(g), "snapshot_et": "", "team": "A", "opp": "B", "is_home": 1,
                     "half_margin": 0, "bucket": b, "player_id": str(k), "player": "p", "min1": m1, "pts1": 12,
                     "reb1": 4, "ast1": 3, "fg3m1": 2, "min2": 18, "pts2": 9, "reb2": 3, "ast2": 2, "fg3m2": 1,
                     "graded": "1"}
                rows.append(r)
        self.hs.save_rows(rows)
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.hs.report()
        out = buf.getvalue()
        self.assertIn("PRA:", out); self.assertIn("Lead 10+", out); self.assertIn("LOWER", out)  # synthetic 74% ratio sits below the Close and Lead 10+ benchmark ranges


# ---------------------------------------------------------------------------------------------
# Learning engine tests (synthetic data with a known truth)
# ---------------------------------------------------------------------------------------------
import random


def synth(seed, n_games=240, plant=None, base=0.9):
    """Rows shaped like shadow_players.csv. Players have a latent skill, so 2H vs 1H shows ordinary regression;
    `plant(is_home, bucket, starter, pos) -> multiplier` adds a real effect on the 2nd-half ratio."""
    rnd = random.Random(seed)
    rows = []
    for g in range(n_games):
        hm = rnd.choice([-19, -15, -12, -8, -6, -2, 0, 2, 5, 8, 11, 14, 18])
        for team, is_home, margin in (("H", 1, hm), ("A", 0, -hm)):
            import halftime_shadow as hs
            b = hs.bucket(margin)
            for k in range(9):
                starter = "1" if k < 5 else "0"
                pos = rnd.choice(["G", "G", "F", "C"])
                mult = plant(is_home, b, starter, pos) if plant else 1.0
                min1 = rnd.randint(12, 32)
                row = {"date_et": f"2026{11 + (g // 8) // 28:02d}{(g // 8) % 28 + 1:02d}", "game_id": str(g), "snapshot_et": f"{g:05d}",
                       "team": team, "opp": "X", "is_home": is_home, "half_margin": margin, "bucket": b,
                       "player_id": f"{g}-{team}-{k}", "player": "p", "starter": starter, "pos": pos,
                       "min1": min1, "pf1": rnd.choice([0, 1, 1, 2, 3, 4]), "graded": "1"}
                skill = {s: rnd.uniform(2, 9) * min1 / 20 for s in ("pts", "reb", "ast")}
                for s, sk in skill.items():
                    row[s + "1"] = max(0, round(sk + rnd.gauss(0, 2)))
                    row[s + "2"] = max(0, round(sk * base * mult + rnd.gauss(0, 2)))
                row["fg3m1"], row["fg3m2"] = rnd.randint(0, 3), rnd.randint(0, 3)
                row["min2"] = round(min1 * base)
                rows.append(row)
    return rows


class Learning(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.environ["DATA_DIR"] = self.tmp
        import halftime_shadow as hs
        self.hs = importlib.reload(hs)

    def test_pooled_benchmark_moves_toward_live_and_weight_grows(self):
        hist = self.hs.HIST[4]["pra"][0]                       # ~0.76
        few = [r for r in synth(1, 40, base=0.55) if int(r["bucket"]) == 4]
        many = [r for r in synth(1, 240, base=0.55) if int(r["bucket"]) == 4]
        p_few = self.hs.pool(few)["4"]["pra"]
        p_many = self.hs.pool(many)["4"]["pra"]
        self.assertLess(p_many["ratio"], hist)                 # pulled toward the (much lower) live data
        self.assertGreater(p_many["ratio"], p_many["live"])    # but not all the way: history still counts
        self.assertGreater(p_many["w_live"], p_few["w_live"])  # more data, more weight
        self.assertLess(p_many["ratio"], p_few["ratio"] + 1e-9)
        # no live data at all -> exactly the history
        self.assertEqual(self.hs.pool([])["4"]["pra"]["ratio"], hist)

    def test_live_data_matching_history_leaves_benchmark_alone(self):
        hs = self.hs
        # build rows whose 2H/1H PRA equals the history ratio for bucket 2
        target = hs.HIST[2]["pra"][0]
        rows = [r for r in synth(3, 200, base=target) if int(r["bucket"]) == 2]
        pooled = hs.pool(rows)["2"]["pra"]["ratio"]
        self.assertAlmostEqual(pooled, target, delta=0.03)

    def test_benchmark_persists_and_alert_line_uses_it(self):
        hs = self.hs
        hs.save_rows(synth(5, 240, base=0.5))
        hs._state["rows"] = None
        hs.update_benchmark()
        self.assertTrue(os.path.exists(hs.BENCH_JSON))
        self.hs = importlib.reload(hs)                          # fresh process: must read the saved benchmark
        r, lo, hi, n = self.hs._bench(4)
        self.assertLess(r, self.hs.HIST[4]["pra"][0])
        self.assertGreater(n, 100)
        line = self.hs.alert_lines("76ers", "Rockets", 18)
        self.assertIn("Rockets", line); self.assertIn("76ers", line); self.assertIn("live n=", line)
        self.assertIn("typically", line); self.assertNotIn("coast", line.lower())

    def test_alert_line_before_any_live_data_uses_history(self):
        line = self.hs.alert_lines("76ers", "Rockets", 18)
        self.assertIn("Rockets key players' 2H PRA typically 76%", line)
        self.assertIn("76ers 97%", line)
        self.assertNotIn("live n=", line)

    def test_planted_effect_is_found_and_replicated(self):
        hs = self.hs
        plant = lambda home, b, st, pos: (0.80 / 0.9 if (b == 4 and home) else 1.0)
        rows = synth(7, 280, plant=plant)
        cands = hs.find_candidates(hs.key_rows(rows), rows)
        hit = [t for t in cands if t["id"] == "home_vs_away|4"]
        self.assertTrue(hit, [t["id"] for t in cands])
        self.assertTrue(hit[0]["candidate"] and hit[0]["replicated"])
        self.assertLess(hit[0]["diff"], 0)                      # home ratio lower than away, as planted
        others = [t for t in cands if t["candidate"] and t["id"] != "home_vs_away|4"]
        self.assertLessEqual(len(others), 1)                    # nothing else lights up

    def test_null_data_rarely_produces_false_discoveries(self):
        """Candidate stage only: the false-discovery correction allows roughly 10% of noise datasets to flag something
        (measured ~13% on 100 runs). The real guard is forward confirmation, tested in class Forward."""
        hs = self.hs
        hs.CAND_REPS = 200
        runs_with_any = 0
        N = 40
        for seed in range(N):
            rows = synth(100 + seed, 240)                        # regression to the mean present, no real cut effects
            c = [t for t in hs.find_candidates(hs.key_rows(rows), rows) if t["candidate"]]
            runs_with_any += bool(c)
        self.assertLessEqual(runs_with_any, 11, f"{runs_with_any}/{N} noise datasets flagged a candidate")

    def test_small_groups_are_never_tested(self):
        hs = self.hs
        rows = synth(9, 12)                                      # far too little data
        self.assertEqual(hs.find_candidates(hs.key_rows(rows), rows), [])

    def test_cuts_do_not_select_on_first_half_results(self):
        """Guard for the registry: a cut must give the same group to a row whatever its first-half stats are."""
        hs = self.hs
        ctx = {"median_abs_margin": {b: 10 for b in range(5)}}
        base = {"is_home": 1, "starter": "1", "pos": "G", "pf1": 1, "half_margin": 12, "bucket": 4, "min1": 20}
        for cid, metric, la, lb, fn in hs.candidate_cuts(ctx):
            if cid == "foul_trouble_1H":
                continue                                          # fouls are a cause of 2H minutes, not a result
            a = fn(dict(base, pts1=0, reb1=0, ast1=0, fg3m1=0))
            b = fn(dict(base, pts1=40, reb1=20, ast1=15, fg3m1=8))
            self.assertEqual(a, b, cid)

    def test_digest_once_per_day_and_waits_for_grading(self):
        hs = self.hs
        rows = synth(11, 60)
        for r in rows:
            r["date_et"] = "20261129"
        hs.save_rows(rows)
        hs._state["rows"] = None
        sent = []
        notify = lambda title, msg, priority=4: sent.append((title, msg, priority))
        games = [{"completed": True, "date_et": "20261129"}]
        rows_mem = hs._rows()
        rows_mem[0]["graded"] = "0"                               # one game still ungraded -> no digest yet
        self.assertFalse(hs.maybe_digest(notify, games)); self.assertEqual(sent, [])
        rows_mem[0]["graded"] = "1"
        self.assertTrue(hs.maybe_digest(notify, games))
        self.assertEqual(len(sent), 1)
        title, msg, prio = sent[0]
        self.assertIn("Script log:", title); self.assertIn("Learning:", msg); self.assertEqual(prio, 2)
        self.assertFalse(hs.maybe_digest(notify, games)); self.assertEqual(len(sent), 1)   # once per day
        self.assertEqual(json.load(open(hs.STATE_JSON))["last_digest"], "20261129")
        # next day sends again, and reports how the benchmark moved
        for r in rows_mem[:30]:
            r["date_et"] = "20261130"
        self.assertTrue(hs.maybe_digest(notify, [{"completed": True, "date_et": "20261130"}]))
        self.assertEqual(len(sent), 2)

    def test_digest_silent_when_no_games_were_saved(self):
        sent = []
        self.assertFalse(self.hs.maybe_digest(lambda *a, **k: sent.append(1), [{"completed": True, "date_et": "20261129"}]))
        self.assertEqual(sent, [])

    def test_snapshot_saves_all_raw_columns_and_starter_pos(self):
        hs = self.hs
        with open(FIX) as fh:
            final = json.load(fh)
        half = half_version(final)
        box = hs.parse_box(half)
        ab = list(box)
        sc = {x: sum(p["pts"] for p in box[x].values()) for x in ab}
        game = {"id": "1", "state": "in", "status": "STATUS_HALFTIME", "period": 2, "completed": False, "date_et": "20261129",
                "home": {"abbr": ab[0], "score": sc[ab[0]], "name": ab[0]}, "away": {"abbr": ab[1], "score": sc[ab[1]], "name": ab[1]}}
        hs.fetch_summary = lambda gid: half
        hs.tick([game])
        rows = hs.load_rows()
        self.assertTrue(rows)
        r = rows[0]
        for s in hs.RAW:
            self.assertIn(s + "1", r)
        self.assertIn(r["starter"], ("0", "1")); self.assertIn(r["pos"], ("G", "F", "C"))
        self.assertTrue(any(x["starter"] == "1" for x in rows))
        self.assertTrue(any(int(x["fga1"]) > 0 for x in rows))



def run_nights(hs, all_rows, first_idx, night_idxs):
    """Replay the nightly digest as the season grows: on each night only games up to that date exist."""
    dates = sorted({r["date_et"] for r in all_rows})
    sent = []
    notify = lambda title, msg, priority=4: sent.append(msg)
    for idx in [first_idx] + list(night_idxs):
        d = dates[idx]
        hs._state["rows"] = [dict(r) for r in all_rows if r["date_et"] <= d]
        hs.maybe_digest(notify, [{"completed": True, "date_et": d}])
    return sent


class Forward(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.environ["DATA_DIR"] = self.tmp
        import halftime_shadow as hs
        self.hs = importlib.reload(hs)
        self.hs.CAND_REPS = 200

    def test_real_effect_is_flagged_then_confirmed_on_new_games(self):
        hs = self.hs
        plant = lambda home, b, st, pos: (0.78 / 0.9 if (b == 4 and home) else 1.0)
        rows = synth(21, 320, plant=plant)
        sent = run_nights(hs, rows, 20, [24, 28, 32, 36, 39])
        self.assertNotIn("Worth a look", sent[0])                    # first flagged: nothing to confirm with yet
        self.assertIn("flagged, waiting on new games", sent[0])
        self.assertIn("Worth a look (confirmed on new games)", sent[-1])
        self.assertIn("on games since flagged", sent[-1])
        st = json.load(open(hs.STATE_JSON))["candidates"]["home_vs_away|4"]
        self.assertTrue(st["confirmed"]); self.assertLess(st["forward"]["diff"], 0)

    def test_noise_never_reaches_worth_a_look(self):
        hs = self.hs
        worth = flagged = 0
        for seed in range(6):
            sent = run_nights(hs, synth(60 + seed, 320), 20, [24, 28, 32, 36, 39])
            worth += sum("Worth a look" in m for m in sent)
            flagged += sum("flagged, waiting" in m for m in sent)
        self.assertEqual(worth, 0, f"{worth} false 'worth a look' in 36 replayed nights")

    def test_cut_that_stops_qualifying_is_dropped(self):
        hs = self.hs
        plant = lambda home, b, st, pos: (0.78 / 0.9 if (b == 4 and home) else 1.0)
        rows = synth(21, 320, plant=plant)
        run_nights(hs, rows, 20, [24])
        self.assertIn("home_vs_away|4", json.load(open(hs.STATE_JSON))["candidates"])
        flat = synth(22, 320)                                          # effect disappears
        run_nights(hs, flat, 30, [34, 38])
        self.assertNotIn("home_vs_away|4", json.load(open(hs.STATE_JSON))["candidates"])


if __name__ == "__main__":
    unittest.main()
