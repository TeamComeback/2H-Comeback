# NBA Halftime Comeback Alerts

Pushes an alert to your phone the moment an NBA game hits halftime with a team down **10+**,
with DraftKings' current lines for the trailing team:

```
Knicks down 14 at half vs Celtics
Knicks 48 - Celtics 62 at half
DK 2H: Knicks +6.5 (-110) | 2H total 112.5
DK live: Knicks +10.5 (-112) | total 221.5
Pregame: BOS -3.5 (O/U 224.5)
```

Tapping the alert opens the DraftKings NBA page. If DK hasn't posted the 2H line yet at the
buzzer, you get the alert anyway, then a second push as soon as the line appears.

Every alert is saved to `data/alerts.csv` and graded automatically after the game
(2H spread result, live-spread result, whether the trailing team won).

## Setup (about 10 minutes, all doable from your iPhone)

1. **Phone alerts:** install the free **ntfy** app, tap +, and subscribe to a topic name only
   you would guess (e.g. `chance-nba-ht-7k2q`). Anyone who knows the name can read it.
2. **Odds key:** sign up free at the-odds-api.com with an email you don't already use there, and copy
   the API key. Use a key of its own, not Perseverance's: only alerts use credits (2 each: the
   DraftKings 2nd-half spread and total), never the score checks.
3. **GitHub:** create a new **public** repo (public = free unlimited Actions minutes; your
   keys stay hidden as secrets) and upload these files, keeping the `.github/workflows` folder.
4. In the repo: **Settings → Secrets and variables → Actions → New repository secret**:
   - `ODDS_API_KEY` = this bot's own key (since Nov 17 it is the old free key Perseverance used to share;
     Perseverance now has its own paid key in its own repo). `ODDS_API_KEY_2H`, if added, takes priority.
   - `NTFY_TOPIC` = your topic name
5. **Actions tab → NBA halftime alerts → Run workflow** to start it now. After that it starts
   itself every 20 minutes from 11am to 3am ET (extra starts just wait for the running one and take over the moment it ends, so there
   is no gap), and it shuts down when games end. A second workflow, **Watcher watchdog**, checks every 10 minutes: if a game is live
   and no watcher is running it starts one and sends you a push ("Halftime watcher was down"), or a louder "DOWN" push if it can't.

## Checking the theory

The **Actions** run log prints the running record at the end of each night. It's broken out
by deficit size (10-14, 15-19, 20+) and home/away, with cover %, units and ROI at DK's actual
prices. Break-even at -110 is 52.4%. Give it a few hundred alerts before trusting a number.

## Settings (edit in the workflow file)

| Setting | Default | What it does |
|---|---|---|
| `MIN_DEFICIT` | 10 | Trailing by this much or more at the half |
| `POLL_SECONDS` | 20 | How often live scores are checked |

## Notes

- Scores come from ESPN's public scoreboard; DraftKings odds from The Odds API.
- "Caught late" alerts happen only if the bot started after a halftime ended; those lines
  have moved, so the report's numbers lean on the on-time alerts.
- DraftKings 2nd-half bets include overtime; grading uses the final score, so it matches.
- Optional Telegram: add `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` secrets.
- Run locally instead: `NTFY_TOPIC=... ODDS_API_KEY=... python3 nba_halftime_alerts.py --forever`
  (`--test` sends a sample push, `--report` prints the record.)

## Credits (Nov 17, 2026)
Until Nov 17 this bot used Perseverance's Odds API key and spent about half of that key's November credits
(4 per halftime lookup, more when it retried for a 2nd-half line), which Perseverance's budget could not see.
Now each lookup buys only the 2nd-half spread and total (2 credits; the full-game live line is no longer
recorded, so `cover_live_spread` stays blank for new rows), it reads `ODDS_API_KEY_2H` first, and on the shared
key it stopped at 60 credits.

Later on Nov 17 Perseverance moved to its own paid key, and the owner gave this bot the old free key's
remaining balance. The bot now treats `ODDS_API_KEY` as its own (floor 4 credits; set `SHARED_KEY=1` if another
app ever shares it again). Perseverance also refuses to spend from any key with a free-size plan, so it can't
touch this balance even if its secret is still the old key.

## Backup lines (Dec 31, 2026)
When DraftKings has no 2nd-half line at the buzzer, the alert now shows, in this order:
1. **FanDuel, BetMGM or Caesars**, by name. They come in the same purchase (up to ten books cost the same 2 credits).
2. **A Kalshi estimate** (`kalshi_half.py`): Kalshi's live margin and total, free, minus the first half. Not a price. On 91 real halftimes
   (Nov 15 to Dec 31) it was within a point of DraftKings' 2nd-half spread 81% of the time and its total 73%; within 2 points, 96% and 89%.

The bot keeps asking for DraftKings' line. If it never comes you get one message with the reason. The estimate is saved on every alert
(`est_2h_*`), a backup book's line in `alt_*`. The record is still graded at DraftKings' line only.

## Halftime Script Shadow (Nov 29, 2026)
`halftime_shadow.py` runs inside the watcher (one call per poll) and costs **no Odds API credits**: it uses ESPN's free box score.
At *every* halftime (any margin) it saves each player's first-half line; after the final it saves their second half
(overtime included) to `data/shadow_players.csv`. Your alerts and `alerts.csv` are unchanged.

Why: across 2,460 games (2024-26), key players (12+ first-half minutes) produced a very different second half by
their team's halftime margin. Second-half PRA as a share of first-half PRA: **76%** when leading by 10+, **88%** leading 4-9,
**94%** close, **98%** trailing 4-9, **97%** trailing 10+. The team that is ahead rests/coasts; the team behind keeps its
starters playing and scoring. `python nba_halftime_alerts.py --shadow-report` compares this season's live ratios to that
benchmark (it also prints at the end of each night's Actions run). Give each bucket a few hundred key-player lines first.

Notes: The Odds API has no second-half player-prop market, so this tests the pattern itself, not a bet price.
Minutes in ESPN's box score are whole minutes, so second-half minutes are +/- 1. A game's snapshot is skipped if its box
score doesn't add up to the scoreboard after 6 tries. Tests: `python -m unittest tests.test_halftime_shadow -v`.
`halftime_shadow.lean_text(margin)` returns a one-line benchmark summary for an alert; it is not wired into the push yet.
