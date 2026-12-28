# OddSea: NFL + European soccer pricing, injuries, live odds and a pick tracker

(The code inside is still the `betmodel` package, so commands like `.\betmodel.cmd ...` and
`python -m betmodel ...` are unchanged.)

Prices NFL games and soccer matches (Premier League, La Liga, Serie A, Champions League, Europa
League, plus 20 other European leagues that link the ratings). It adjusts for injuries and
lineups, compares fair prices with DraftKings/FanDuel, logs every recommended pick in a local
database, and grades them against final scores and the sharp closing line.

## Quick start (Windows)

1. Install Python from https://www.python.org/downloads/ and tick **"Add python.exe to PATH"**.
2. Double-click **`app.bat`**. It opens the app in your browser (the first time, it installs what
   it needs). **Nothing runs until you press Run model.** A run takes 20–60 seconds and then:
   - grades finished picks
   - prices the current NFL week and the next 3 days of soccer, with injuries applied
   - shows each recommended bet as a card: the bet, the DraftKings/FanDuel price, the stake in
     units and dollars, the edge, and the worst price still worth taking
   - logs those bets in the pick tracker
3. Tabs:
   - **Games**: a scoreboard with team logos, records, kickoff times or live scores, filterable by
     league and by label (All bets / Recommended / Lean / Least-bad / Stay away, each button with its
     count). Best bets come first: Recommended, then Lean, Least-bad and Stay away, then games with no
     prices yet, then the ones under way or finished, by kickoff within each. Tap a game to open its page: the model's projection next to the books (e.g. "Model: PHI by
     1.0 · Books: PIT by 3.5"), win-probability bars, and every book's spread, total and moneyline with the
     model's cover chance and EV. NFL pages add the most likely final margins and QBs/injuries; soccer
     pages add expected goals, likely scores, BTTS and lineups/absences.
   - **Bets to take**: the recommended bets as cards. Tap one to jump to its game page. A box above them
     gives how many there are and their total stake, and the recommended bets' record so far: how often their
     price beat the exchanges' closing price (the sign of a real edge), then win-loss and profit.
   - **Pick tracker**: record, profit, ROI and closing-line value. **Settings**: unit size, edges, leagues.
4. Close the black window when you're done; that shuts the app down.

### Look and feel

- **Light and dark mode.** It follows your device. The sun/moon button in the top bar switches it and
  remembers your choice in that browser.
- **One design for the PC app and the phone page.** Colours, fonts (Inter) and animation all live in
  `betmodel/theme.py`. To rename the app, change `APP_NAME` there.
- **Smooth touches.** Tabs fade in, a tapped game card highlights straight away, game pages slide in on
  phones, live scores bump when they change, probability bars fill in, and the beaten team is dimmed
  once a game is final. Animations are switched off if your device asks for reduced motion.
- **Testing changes safely.** `python -m betmodel app --no-publish --port 8775` runs a second copy that
  never uploads the phone page.

### Tap a bet for its breakdown

Tapping a bet opens a sheet with the numbers behind it. It's a bottom sheet on a phone and a centred box on the
PC. You can tap a game card's bet line ("Why ›"), the "Full breakdown" button on a game page, a Bets to take
card, a bet still open from an earlier run, or any player-prop line (props board, price checks, sim picks).

- **Game bets:** the model's own chance, the market's (Kalshi and Polymarket, no vig), the blended chance used,
  what the price needs to break even, and the edge. Then the "Why", each pick rule with a tick or a cross
  (recommended and lean bets), the game in a few lines, the prices, and how that kind of bet (recommended,
  lean, least-bad or stay-away, by sport) has done so far.
- **Player props:** the same tiles against the exchanges and the simulation, plus his season against the
  line. That means how often that side hit this season and in his last 5, his averages (this season, last 5,
  last season), his usage (targets and target share, carries, or pass attempts), whether he's on the
  injury report, a bar a game (green where the side hit, grey where it didn't, the line dashed), and the game
  log as a table.
- **Soccer props:** tap a player on a match's props board, or one of his prices (1+, 2+, ...), for his matches
  this season against that milestone. You get how often he reached it this season and in his last 5, his
  averages (a match, per 90 minutes, last season), his starts and minutes, ESPN's lineup once it's out (else the
  minutes the model expects), a bar a match with its date, and the match log. Every competition in the ESPN
  history counts (Premier League, La Liga, Serie A, Champions and Europa League), up to his last 20 matches.
- **Where it comes from:** each run stores every NFL board player's season from nflverse (`props.attach_history`,
  `playersim.Projector.history`), and every soccer board player's from ESPN's box scores
  (`props_soccer.player_seasons`, `soccer_stats.Model.history`). A season always stops before the game itself:
  NFL by the week, soccer by the match day (`engine._player_seasons`, which also fills games carried over from
  kickoff). The phone page carries it as one JSON block (`id="bmph"`): about 130 KB for the NFL, plus about
  600 KB on days with soccer boards (much less once compressed). The sheets are drawn in the browser
  (`theme.PAGE_JS`: `bmSheet`, `bmProp`, `bmSoc`). A sheet is context, not a new rule: nothing about which bets
  are recommended changed.

### Use it on your phone

The app runs on your PC; your phone opens it in its browser. The PC has to be on and awake, with
the app window open.

- **Same Wi-Fi:** double-click **`app_phone.bat`** instead of `app.bat`. It prints an address like
  `http://192.168.1.11:8765`; type that into your phone's browser. The first time, Windows asks
  about Python: allow it on **Private networks**.
- **From anywhere (cellular, work, travelling):** use **Tailscale**, a free private network between
  your own devices:
  1. Install Tailscale on the PC (tailscale.com/download) and sign in (Google / Microsoft / Apple).
  2. Install the Tailscale app on your phone and sign in with the **same account**.
  3. Run `app_phone.bat`. It now also prints a `http://100.x.x.x:8765` address (marked "works from
     anywhere"). Open that on your phone, with Tailscale switched on in the phone app.
  4. Optional: in your phone browser use **Add to Home Screen** so it opens like an app.

  Only devices signed in to your Tailscale account can reach it. Don't use a public tunnel (ngrok,
  Cloudflare): anyone with the link could run the model, use up your Odds API credits and change settings.
- Keep the PC from sleeping while you're out (Windows Settings → System → Power → Sleep: Never when
  plugged in).

On a phone, tap a game and its page opens full screen; "‹ All games" goes back.

### View the latest run from anywhere, PC off

Every run saves a read-only copy of the results to `snapshot/index.html`: the same scoreboard and
game pages, the recommended bets and your tracker. With a free GitHub account it is also uploaded
automatically to a web page you can open from any phone, even when the PC is off.

One-time setup (about 5 minutes):
1. Create a free account at github.com.
2. Create a new repository (the **+** at top right → New repository). Give it a name such as `bm-k7r2xq`,
   choose **Public**, and tick **Add a README file**.
3. In that repo: **Settings → Pages → Deploy from a branch → `main` / `(root)` → Save**.
4. Create an access token: github.com/settings/personal-access-tokens/new. Choose Repository access:
   **Only select repositories** → your repo, then Permissions: **Contents → Read and write** → Generate. Copy it.
5. Double-click **`keys.bat`**. Press Enter to skip the first two prompts, paste the token, then type the
   repo as `yourname/bm-k7r2xq`. The check prints your page address.
6. Run the model once. The notes show `Snapshot published: https://yourname.github.io/bm-k7r2xq/`.
   Bookmark it or add it to your phone's home screen. It refreshes about a minute after each run.

Privacy: free GitHub Pages sites are public, and so is a public repo: it's listed on your GitHub profile, and
the page's address follows from the repo's name, so an odd name doesn't hide anything. Treat the page as public:
it contains the picks, prices and your tracker, never your keys or settings. With the GitHub runs below, the
saved data file on the repo's release (the whole database, tracker included) is public too. Without them, the
page is frozen at the PC's last run.

### Run it from anywhere (GitHub runs the model for you)

Because the odds are free (no keys), the whole model can run on GitHub's computers, free for a public
repo. Once it's set up:

- **The model is scheduled to run every 2 hours** (fresh DraftKings and Kalshi prices, new picks), and **every
  15-25 minutes in the 6 hours before any kickoff**, when confirmed soccer lineups, NFL inactives, the weather
  window and late price moves come out. **Scores, grading and results update every 15 minutes** while games are
  on. The PC can be off. GitHub only starts some scheduled runs (about 1 in 5 in Nov 2026: 8-9 a day out of
  48, with gaps up to 8 hours), so there are four slots an hour and each one decides what's needed.
- **The phone page refreshes itself before games.** With the key saved on the phone, opening the page within
  6 hours of a kickoff when its prices are over an hour old starts a fresh run by itself (at most one every 20
  minutes), so what you see before betting is current. *Run options* switches this off.
- **The phone page has a Run button.** One tap starts a full run; a card shows each step and the page
  reloads with the new results in about a minute. The first time, it asks for a GitHub key, which it keeps
  on that phone only. Make one at github.com/settings/personal-access-tokens/new: Only select repositories →
  your repo, Permissions → **Actions: Read and write**, nothing else. *Run options* (in the yellow banner)
  has Update scores now and Remove the key.
- An open page notices when a newer one is published and offers to refresh (or just loads it when you come
  back to it). Live scores still come straight from ESPN while it's open.
- **The PC app follows along.** Run model, Update scores, Grade and Rebuild history start the run on GitHub
  and copy the results back; opening or refocusing the app copies anything newer (a scheduled run, or one
  started on the phone). Settings → Save also sends the settings to GitHub. Settings → *Run on GitHub*
  switches the buttons back to running on the PC.

One-time setup: the PC's key (`keys.bat`) needs **Contents, Actions, Workflows and Pages: Read and write**
on the repo (edit the key on GitHub; it stays the same key). Then run `python -m betmodel cloud setup`. It
checks that none of your keys are in anything it uploads, uploads the code, the workflow
(`.github/workflows/oddsea.yml`), `settings.json` and this PC's data, switches the page to "GitHub
Actions", and starts the first run. `python -m betmodel cloud setup --dry-run` does the checks only.

How it fits together: the database travels between runs as a file on the repo's **oddsea-data** release
(the newest 4 are kept; delete the release and the history goes with it). config.json, the logs and the
PC's own folders never leave the PC; `settings.json` holds only unit, bankroll, edges and competitions.
The repo is public, so the code and that data file are too, like the page. Other commands:
`python -m betmodel cloud status | pull | run | scores | off | on`.

A pull (`cloud pull`, or the PC's buttons when they run on GitHub) copies GitHub's newest data file over this
PC's database. Bets you logged on the PC (`picks add`) are put back afterwards, and bets you deleted on the PC
(`picks delete --id N`) stay deleted; the list of deleted bets is `data/deleted_picks.json`.

### Two buttons: free score update vs full run

Both buttons are free: odds come from DraftKings (via ESPN) and Kalshi, with no API key and no credits.

| | **Update scores (free)** | **Run model (free)** |
|---|---|---|
| Data used | ESPN only | DraftKings via ESPN + Kalshi + Polymarket US + FotMob + FPL + nflverse + football-data |
| API credits | **0** | **0** |
| Time | a few seconds | 30–60 seconds |
| Does | live/final scores, grades your picks, compares each finished game with what the model and the books expected, refreshes the phone page | re-prices every game, finds new bets, saves new predictions |

Also available without the app: double-click `update_scores.bat` (free) or `run.bat` (full).

**Scores update themselves (free, ESPN only):**
- **App on the PC:** opening the app, or coming back to its tab, runs the free score update (at most
  every 2 minutes, and every 3 minutes while a game on screen is live). It never re-runs the model or
  uses Odds API credits. These automatic updates upload the phone page at most every 15 minutes;
  pressing a button always uploads.
- **Phone page (PC can be off):** the page fetches live scores straight from ESPN when you open it,
  when you switch back to it, and every 2 minutes while a game is live. Cards show the live score, and
  when a game ends its bet is marked HIT / MISS and the prediction ✓ / ✗. The Results tab gets a
  "Finished since this page was published" section until the PC's next update folds them into the
  records.

Every game also shows the **model's prediction**, after **simulating the game 100,000 times** from the
model's own numbers (`betmodel/simulate.py`): the outcome that came up most often, with its share of the
runs (e.g. "49ers 23-20 (56%)"). In a dead heat (top two within 0.5% of the runs) the model's exact
favourite decides, so simulation noise can't flip a coin-flip call.
- **NFL** games are played drive by drive (touchdowns, field goals, safeties, overtime), then the simulated
  games are reweighted so their final margins follow the model's own margin distribution, key numbers
  included. The score shown is the most common one near each team's expected points (exact NFL scores are
  spread thin, and 20-17 tops the raw list for almost any matchup).
- **Soccer** goals are drawn from the model's score grid.
- **Simulated spread and total** for every game: the lines where each side wins about half the simulations
  (NFL in half points; soccer as a goal handicap in quarter goals). Shown on each game card next to
  DraftKings' line ("Sim CIN -4 · DK CIN -6"), in the game page headline and the every-game table, with how
  often each side covered DraftKings' spread in the simulations.

The game page's "Simulated 100,000 times" section has the counts, the spread and total, and the most common
exact scores. Results are saved, so each game is simulated once. Simulating doesn't make the model more
accurate: it already computes the exact chances. NFL win chances in the simulation follow the model's
margin distribution, which for favourites runs a point or a few below its moneyline win probability. And every bet has a **why** line:
the model's own chance, the books' chance, what the price needs, and the blended chance the edge is
measured with. The prediction and the bet can differ. A bet pays on price, so the value is often on
the team the model expects to lose, just by less than the books think (e.g. predicting Lions 26-24
while the bet is Bucs +183).

The **Results** tab (in the app and on the phone page) shows one bet per finished game and whether it hit:
- the **recommended** bet if there was one; otherwise the **lean** (best value, edge under your
  minimum); otherwise the **least-bad** bet, which is the outcome the model *itself* thinks is most
  likely to happen (its own numbers, e.g. a favourite to win, or the underdog plus points when the
  model expects a close game)
- **STAY AWAY** on a lean or least-bad game where the model and the market were far apart before
  kickoff (below). These count as not bet: they're in no record, profit or running total. Each row
  still shows the bet it would have been and whether it would have hit, and their own row shows how
  the skipped picks went, so the rule can be checked
- every record on the page is a **paper record**: 1 unit on every tracked pick, placed or not (your
  own bets are in the Pick tracker)
- a **prediction** column: the blend's call as issued before kickoff, with ✓ / ✗ once ESPN shows the
  confirmed final ("result pending" until then), and a "predictions right" record. The result's chance
  and the likeliest exact score's own (much smaller) chance are shown separately. Calls marked * were
  saved before calls were stored with forecasts (Dec 2026) and were worked out once, later, from the
  forecast's saved numbers
- **If you bet the prediction**: the bet the prediction points to in each market (the side it rates
  better than even: NFL winner on the moneyline, spread side, total side; soccer result and over/under
  2.5), at DraftKings' last price before kickoff, 1 unit each, with its profit and its CLV vs Kalshi's
  close. Each game's row lists them too ("Its bets: CLE ML (-265) ✗ · LV +6.5 (-113) ✓ · U 37.5 (-118) ✓").
  This is here because a called result isn't a bet: over past seasons these lost money (NFL spread side
  50.0% of 2,341 at -110; winner -3.6% at the closing moneyline), because the side the prediction prefers is
  usually only 50-55% likely and the price charges for that. Built from the price log, so only chances and
  prices from before kickoff are used.
- the record at the top (all sports, then NFL and soccer), and what you'd be up or down with exactly
  1 unit on every bet
- a section per sport with its own record, split by recommended / lean / least-bad / stay away, and every game
  in green (hit) or red (miss) with the 1-unit profit, a running total, and what the model and the
  books expected

Running the model during games is safe: from kickoff on, every game keeps the prediction, prices and bet it
had before kickoff (the last run before it), so the game cards show the pre-game call with its live score and
then HIT / MISS, instead of re-pricing the game with in-game prices. Soccer games stay on the Games tab for 36
hours after kickoff; NFL games stay for their week. "Bets to take" only lists bets you can still place; a
started game's recommendation stays on its game card. A game the model first saw after kickoff has no
pre-game record, so it shows no bet.

Predictions are frozen at kickoff (by the kickoff time, not just ESPN's state). A game that had already
started when the model ran never counts, so the record can't be flattered. (Until Nov 30 2026 the first run
after kickoff could overwrite a prediction with in-game prices, and finished games could be re-predicted days
later; 62 of the first 118 stored predictions were made after kickoff and are left out of every record.)

### Model history (every past game: predicted vs what happened)

The **Model history** tab (also on the phone page) covers about 5,900 games: NFL 2018 to now, and
the Premier League, La Liga, Serie A, Champions League and Europa League from 2024-25 to now. Past
seasons are replayed week by week, with the model refit using only games played before that week,
so it never sees the result it is predicting. Games since you started running it use the
predictions saved before kickoff (marked *live*).

Filter by sport, league and season to see:
- how often the model picked the winner, and its average miss, side by side with the closing line
- a **calibration chart**: whether things the model called 30% really happened about 30% of the time
- the running profit or loss from betting every time the model disagreed with the line (2+ points
  in the NFL, 5+ percentage points in soccer)
- a by-season table and a game-by-game log

**Rebuild history** (free, about 3 minutes, no API credits, logs no picks) adds newly finished games.
From a terminal: `.\betmodel.cmd history build`, then `.\betmodel.cmd history` for a text summary. Use the full run when you want new bets; use the free update as
often as you like during and after games.

**Stakes:** 1 unit = $10 by default (change it in Settings). Each bet is sized by quarter-Kelly and
rounded to the nearest half unit, from 0.5u to 3u. Player props use half that Kelly fraction, from 0.5u to
1u (below). Soccer half bets are capped at 1u while their record is new. Leans get the minimum 0.5u;
least-bad bets show no stake.

`run.bat` and `picks.bat` still work if you prefer the text version. Settings live in
**`config.json`**: unit, bankroll, minimum edge, leagues, and the two optional API keys below.

### Keys: only the GitHub one is needed

The odds, injuries, lineups and weather are all free without keys. The GitHub key only lets the model run
on GitHub (the phone page's Run button and its automatic runs). `keys.bat` asks for it first; the two keys
below are optional and off by default, so press Enter to skip them.

| Key in `config.json` | What it adds | Sign up |
|---|---|---|
| `odds_api_key` | **Not used by default.** Odds are free (DraftKings via ESPN, Kalshi as the sharp price). To switch back to The Odds API (DraftKings, FanDuel, Pinnacle with update times; ~13 credits a run), add `"odds_source": "odds_api"` to config.json. | the-odds-api.com, free plan 500 credits/month |
| `api_football_key` | A second source of injuries and confirmed lineups for La Liga, Serie A, UCL and UEL. FotMob already covers all five competitions for free, and the free plan usually doesn't include the current season, so it rarely adds anything. | dashboard.api-football.com, free plan 100 requests/day (the code caps itself at 90) |

To add keys, double-click **`keys.bat`**, paste each key, and it tests them without using any
quota. From a terminal: `.\betmodel.cmd keys set odds YOURKEY`, then `.\betmodel.cmd keys` to re-check.
Use the key from api-football.com's own dashboard, not the RapidAPI version, which uses a
different key and header.

The API-Football free plan may not cover the current season. If it doesn't, the run prints the
API's error message and carries on without it.

## Where the data comes from (all free)

| Data | Source | Refresh |
|---|---|---|
| Soccer results, shots, xG, closing odds (Betfair Exchange; Pinnacle until early 2026, when football-data stopped carrying it) | football-data.co.uk | 6 h cache |
| UCL / UEL / UECL fixtures and results | fixturedownload.com | 6 h |
| Live scores, game status, team logos/records, **NFL injury statuses** (final Friday designations) | ESPN public feeds | 3 min / 1 h |
| **Soccer injuries, suspensions, predicted + confirmed lineups** (all 5 competitions) | FotMob public feed | 2 h (15 min near kickoff) |
| EPL injuries, chance of playing, player xG/xA | Fantasy Premier League API | 2 h |
| Other leagues' injuries + confirmed lineups (only on a paid plan) | API-Football (key) | 3 h / 15 min |
| NFL schedule, scores, closing lines, starting QBs | nflverse | 3 h |
| NFL official injury reports + snap counts | nflverse | 3 h |
| **DraftKings prices** (NFL moneyline / spread / total; soccer result and main goal total) | ESPN public scoreboards (DraftKings is ESPN's odds provider) | 3 min |
| **Sharp prices** (in place of Pinnacle): game winner, spread and total markets, used only when the bid/ask gap is 4 cents or less; also the prices to bet at Kalshi (ask + fee) | Kalshi public market data (official API, no key); in spot checks within ~1–2 points of Pinnacle's no-vig prices | 3 min |
| **Polymarket US prices**: NFL winner / spread / total ladders, soccer result and 2.5-goal total (EPL, La Liga, Serie A, UCL; no Europa League yet); averaged with Kalshi's for the sharp price, and the prices to bet there (ask + fee) | Polymarket US public market data (gateway.polymarket.us, official API, no key) | 3 min |
| **DraftKings NFL player props** (over/unders and X+ milestones: passing, rushing, receiving, receptions, attempts, completions, interceptions, touchdowns) | DraftKings' public sportsbook feed (the JSON its own website reads; no account). It refuses GitHub's servers, so the PC sends these every 20 minutes | each run (GitHub: from the PC, 30 min at most) |
| **Kalshi NFL player props** (the same players' X+ ladders) | Kalshi public market data | each run |
| **DraftKings soccer player props** (anytime and 2+ goals, assists, score or assist, shots, shots on target) | DraftKings' public sportsbook feed; sent from the PC like the NFL props | each run (GitHub: from the PC, 30 min at most) |
| **Kalshi soccer player props** (goalscorers in all five competitions; assists and score-or-assist in the Premier and Champions League) | Kalshi public market data | each run |
| Soccer players' minutes, shots, shots on target, goals and assists in every match this season and last (Premier League, La Liga, Serie A, UCL, UEL), and each match's lineups about an hour before kickoff (the soccer prop model) | ESPN public match summaries | new matches each run |
| Player box scores (grading props) | ESPN public game summaries | after the game |
| DraftKings / FanDuel / Pinnacle with update times (optional, off by default) | The Odds API (key, credits) | 1 h |
| Kickoff wind forecast at open-air NFL stadiums | Open-Meteo (free, no key) | 3 h |
| Player minutes, substitutions, xG / xA for every match since 2023-24 (lineup model) | FotMob public feed | new matches each run |

Everything is cached under `data/`. The local SQLite database is `data/betmodel.db`.

## How injuries and lineups are used

- **NFL** (fitted from 2016–2026 data): each player listed Out/Doubtful/Questionable is
  weighted by his recent snap share and summed by position group. The model learned what each
  group costs, e.g. a starting offensive lineman or receiver out is about −0.6 points, and a
  missing defensive starter is worth +0.3 to +0.8 to the opponent. Before Friday's final report,
  practice participation is used instead. QBs carry their own fitted value that follows them
  across teams. Backtest effect: margin error 12.91 → 12.89, totals 13.24 → 13.21.
- **NFL weather:** wind costs about 0.23 points of total per mph above a normal 7 mph day (fitted
  on past games; a 20 mph day is about -3 points). Domes add a little. Backtest: totals error
  13.34 → 13.27. Live runs use the kickoff forecast; retractable roofs are treated as closed.
  Tested and rejected (no improvement): divisional-game adjustments, margin recalibration, and
  rest/fixture congestion for soccer.
- **Soccer lineups (player-based, fitted):** every player is rated from FotMob match data since
  2023-24 (about 5,000 matches across the 5 competitions): starts, minutes, substitutions, xG and
  xA. Before each match the model compares the starting XI (FotMob's predicted XI, or the confirmed
  one about an hour before kickoff) with the team's usual side and adjusts both teams' expected
  goals. What proved to matter is **how many regulars are missing**: each regular left out (about one
  player's worth of the team's usual minutes) costs that team about 4.5% of its expected goals and
  gives the opponent about 4.5%. Walk-forward test on 2,398 matches: log-loss 0.9667 → 0.9643, with
  gains in the Premier League, La Liga and the Champions League, none in Serie A and a slight loss
  in the Europa League. Player ratings built from xG + xA and on-pitch xG impact were also tested
  and added nothing beyond this. With the lineup model in, the best blend with the sharp market is
  5% model (was 10%). When a lineup is available it replaces the injury list below, because the XI
  already reflects who is missing. Clubs seen only in Europe aren't adjusted. New matches are added
  on each Run model (a few seconds). Confirmed lineups come out about an hour before kickoff, so a
  run then gets the most out of this.
- **Soccer injuries, when no lineup is available** (a reasoned heuristic, not fitted, because there is no free historical injury
  data): a missing player removes half of his share of the team's xG + 0.7·xA, and missing
  defenders/keepers raise the opponent's xG by up to 8%. Confirmed lineups mark regulars left
  out of the XI as absent. Multipliers are capped at ±25%.

## Pick tracking

**The Pick tracker shows only the bets that cleared your edge**: recommended bets (and any you log yourself).
Same view in the PC app and on the phone page:

- **Record, profit, ROI**, and **how many beat the closing price** (CLV: your price against the exchanges'
  last prices before kickoff, Kalshi's and Polymarket's averaged, or the books' closing line when neither had
  one). This is the number to watch. Over a
  few dozen bets, wins and losses are mostly luck, but prices that keep beating the close mean a real edge.
- **Open bets**: what's riding now, the stake, the edge, and the price to take it at (or better).
- **Settled**: every graded bet, newest first (on a phone, one card per bet).

Every pick is stored with its price, book, model probability, edge and stake, and graded automatically after
the game, pushes included.

**The model's best bet on every other game** is still tracked, separately, at a notional 0.5 unit: *leans*
(positive edge, below your minimum) and *least-bad* bets (every price is negative EV; the side the model
dislikes least). They aren't expected to profit, so they're not in the Pick tracker: the Results page shows
them for every finished game, with the price log under it. Stay-away games are logged the same way but count
as not bet there: their own row shows how the skipped picks went.

Log a bet you actually placed:
```powershell
.\betmodel.cmd picks add --sport nfl --date 2026-11-22 --home SF --away MIN --market SPREAD --selection MIN --line 3 --odds -105 --stake 25 --book draftkings
```
```powershell
.\betmodel.cmd picks add --sport soccer --date 2026-11-22 --home Liverpool --away "Man United" --market 1X2 --selection H --odds -120 --stake 20 --book fanduel
```

## When it recommends a pick

Prices at the three places you bet are considered (`odds_api.BETTABLE`): DraftKings, Kalshi and
Polymarket US. A bet is RECOMMENDED only when one of those prices passes all of these (rules in
`slate.PICK_RULES`; override any of them with a `"pick_rules"` entry in config.json):

1. **Price, not opinion.** It beats the sharp books' no-vig price by the minimum edge (NFL 3%, soccer 2%)
   on its own. The model can veto a bet (by lowering the blended chance) but can't create one: against the
   closing line its own view adds nothing (NFL 2018–26: spread leans 52.2% at -110; soccer leans -41.9u).
   The one exception is NFL weather (below): the rain and wind the closing total under-prices are added to
   the sharp total too, so weather can make a total the game's one recommended bet.
2. **No longshots.** Nothing longer than +300 in the NFL or +500 in soccer, and the win chance must beat
   the price's break-even by at least 1 point, so longer prices need bigger edges (a +200 price needs 3%,
   +400 needs 5%). A 5% "edge" on a 9% shot is within the error of removing the vig. (This is what made the
   ARI +980 pick.)
3. **Fresh prices.** Skipped when the sharp price is more than 30 minutes older than the book's price
   (The Odds API's update times), since a stale sharp line makes a fake edge. With the free odds there
   are no DraftKings update times, so instead a Kalshi price only counts when its bid/ask gap is 4 cents
   or less; a thin or stale Kalshi market means no sharp price, and so no recommendation. Only live prices
   count as the sharp price: nflverse's consensus line (a daily snapshot) and football-data's Betfair /
   average odds (as of its last update) still feed the prediction, but a bet is never checked against them.

Stakes use the smaller of the blended and sharp-only chances. Games that don't pass still show a LEAN
(with the reason it wasn't recommended) or a LEAST-BAD bet; those aren't expected to profit. Expect few
or no picks on many days; that's by design.

**STAY AWAY** (`picks.trap`) replaces LEAN or LEAST-BAD on a game where the model and the market are far
apart: 7+ points on any of home win / draw / away win in soccer, 2.5+ points on the margin in the NFL. One of
them is missing something (often an injury or a lineup change), and there's no telling which, so the game
says not to bet and gives the reason. A recommended bet is never turned into a stay away: it already passed
the price checks above. On the lean and least-bad bets to Dec 9 2026 (one per game, and only games whose
prediction was saved before kickoff), the games this marks won 44% of the time where the model said 62% (32
bets, -36% at 1 unit each, a loss in each of the four weeks); the other games won 67% where it said 60% (76
bets, +11%). Against the exchanges' closing prices both groups did about the same (-2% and -3%), so the prices
weren't worse on these games: the model's chance was the part that was wrong, and some of the money lost was
bad luck. The cut-offs were picked on those same bets (10 / 3 points and 5 / 2 split them the same way), so
the record from here on (its own row on the Results page) is the real test. Other signs were tried and showed
nothing: a bet close to a coin flip, the market moving against the bet before kickoff, a heavy favourite at a
short price.

### Kalshi and Polymarket US as places to bet

- **The sharp price** is now Kalshi's and Polymarket US's mid prices averaged, each used only when its bid/ask
  gap is 4 cents or less. On NFL and Premier League games the two usually agree within about a point.
- **An exchange's price to bet** is what a bet really costs there: the ask (or 1 − bid for the other side) plus
  the taker fee, turned into decimal odds so it compares straight with DraftKings.
  - Kalshi charges 0.07 × contracts × price × (1 − price), rounded up to the cent per order.
  - Polymarket US charges 0.11 × contracts × price × (1 − price) on the app below $10,000 of 30-day taker
    volume. The rate is 0.10, 0.09 or 0.0695 at higher volume, and 0.0695 in an account's first 7 days
    ([docs.polymarket.us/fees](https://docs.polymarket.us/fees)).
  - A different rate goes in settings.json, for example `"fees": {"polymarket": 0.0695}` in your first week.
- **Checked against the other venues, never itself.** After the fee, an exchange's price can never beat its own
  mid price. So a Kalshi price is checked against Polymarket's mid price and DraftKings' no-vig price at the
  same line, and a Polymarket price against Kalshi's and DraftKings'. At least one other exchange must price
  that line. All the rules above then apply as usual, with the model blended in at the same weight.
- **What to expect.** On the first live run (Dec 1 2026), exchange prices after fees averaged 5–8% below the
  other venues' price. The best was −0.6%, a heavy favourite's moneyline, where the fee is smallest. So
  exchange bets will be rare: they appear when one exchange lags the other. Every exchange price goes into the
  price log, graded against the exchanges' close like DraftKings', so the evidence will show whether they pay.
- **On the bet card**, an exchange bet shows the most to pay per contract, for example "buy at 48¢ or less",
  since exchanges show prices, not odds. Each card also lists the same bet's price at every venue that has that
  line, best first, for example "Prices: Kalshi +124 (buy at 43¢ or less) · Polymarket +119 · DraftKings +115".
- **Weighting the two exchanges.** On 136 settled NFL games this season, their closing moneylines were equally
  accurate (log-loss 0.5888 Kalshi, 0.5885 Polymarket, 0.5886 averaged; median gap 0.13 points). So they count
  the same.
- **DraftKings' lines at their exact number.** A DraftKings spread or total is priced from the exchanges' own
  prices at that line. A whole number like −3 or 42 takes its push chance from the half-point steps either
  side, instead of being converted from the exchanges' main line. Soccer works the same way: when DraftKings'
  main goal total is 3.5 (about a third of matches), it's priced from the exchanges' 3.5-goal prices.
- **Why no extra exchange lines.** Because the two exchanges agree so closely, one exchange's price, after its
  fee, can almost never beat the other's by your minimum edge, on any line. DraftKings is where prices drift.
- **Player props** at Polymarket are covered in the next section. Kalshi's own prop prices can't pass the
  check against Kalshi, so Kalshi isn't a place to bet props.

### Soccer halves at Kalshi

Kalshi prices who wins each half and the goals in each half: the first and second half in the Premier League,
La Liga, Serie A and the Champions League, the first half only in the Europa League. The markets open about two
days before kickoff. Polymarket US has no half markets, and DraftKings' can't be read.

- **How a half is priced.** Each team's expected goals for the match are split between the halves: 44.1% in the
  first half, the share of goals scored before half-time in over 21,000 matches (football-data, 16 leagues,
  2023–27). Each half is a grid of independent Poisson scores. Second halves have slightly more goals than that
  says, so their over/under chances get a small fitted correction; their results don't need one.
- **Checked on past matches.** On 5,860 top-five-league matches priced from their closing odds, first halves came
  out 34.0% home / 40.2% draw / 25.8% away against 34.0 / 40.0 / 26.0% that happened. The goal lines were as close.
- **The three chances, as for full-match bets.** The market's chance is the exchanges' full-match prices (Kalshi's
  and Polymarket's result and over/under 2.5, no vig) turned into expected goals and split. The model's chance is
  its own expected goals split the same way. The blend pools the two at the usual weight.
- **When it's a bet.** A Kalshi half price, fee included, is recommended only when it passes the same rules as any
  other bet: the edge clears your minimum both blended and against the market alone, no longshots, and a real gap
  over the break-even. At most one half bet a match. Leans and least-bad bets stay on the full-match markets.
- **Stakes.** Quarter-Kelly like other bets, but capped at 1u while the half record is new (props had the same
  cap when they started).
- **What to expect: few bets.** Kalshi's half prices mostly sit within a cent or two of this split (checked on the
  Dec 29 2026 Premier League matches), so after the fee real gaps are rare. Every half price still goes into the
  price log, graded against Kalshi's own closing half prices, so the evidence builds either way.
- **Buying it.** The card says which contract: "Yes on Chelsea winning the 1st half", or for an under, "No on over
  1.5 goals in the 2nd half", and the most to pay per contract.
- **Grading.** From ESPN's match summary, which gives the goals in each half (the scoreboard feed doesn't). A match
  that went to extra time grades the second half on the 90 minutes. A result is used only when the halves add up
  to the final score.
- **Where they show.** A "HALF" line on the game card and a "Halves (Kalshi)" section on the game page, with each
  half's chances against Kalshi's prices. Recommended half bets appear under Bets to take, count in the Pick
  tracker, and have their own section on the Results page, outside the one-bet-a-game records.

### Player props (NFL)

Every run also prices every NFL player prop DraftKings lists (over/unders and "X+" milestones for passing,
rushing and receiving yards, receptions, completions, attempts, interceptions, anytime and 2+ touchdowns)
against Kalshi's price for the same player and number. DraftKings' "Over 204.5 passing yards" is Kalshi's
"205+"; when Kalshi's ladder skips that number (it steps 25 yards for passing, 10 for rushing and receiving),
the chance is read between the two steps either side (tested on Kalshi's own ladders: within about 1 point).
There's no player model: as with game lines, the price is the evidence.

**Kalshi's over bias.** Kalshi's prop prices were checked on every NFL prop it settled this season (45,413
markets, its last price before kickoff with a tight quote). They're accurate overall (Brier score 0.150
against 0.211 for no skill), with one consistent flaw: **overs are too dear**. Between 40% and 80%, the
"yes" side came in about 2 points less often than its price, and from mid-October every week's 25-75%
markets came in 1 to 3 points short. That's retail money buying overs, the well-known bias in player props.
The bias drifted (+1.8 points in September, -2.0 in October, -3.1 in November), so the correction is refitted
each week from newly settled games, weighted toward recent weeks. Fitted on the weeks before each week, it
roughly halved the miss on the weeks it hadn't seen. A 50% Kalshi over is treated as about 48%.

A prop is RECOMMENDED when DraftKings pays at least your minimum edge (NFL 3%; set `"props"` in
`min_edge` to change it) more than **the lower of Kalshi's own chance and the bias-corrected one** (overs
must win after the bias is taken out; unders get no credit for it), and (`props.PROP_RULES`; override with
a `"prop_rules"` entry in config.json):

- it's an under: **overs are paused** (milestones like "60+ yards" and anytime TDs are overs too; see "Prop overs
  and longshots paused" below; `"prop_rules": {"overs": true}` turns them back on);
- it still has an edge at the worse side of Kalshi's bid/ask, and Kalshi's quote is 4 cents wide or less;
- the price is between -250 and +200 (+300 until Dec 27 2026), and the edge is 15% or less (bigger than that on
  a prop is a stale or mismatched price);
- the player isn't on ESPN's injury report (a questionable player's prices move on news; a player who
  doesn't play is void at DraftKings);
- one prop per player and at most three per game (props on one game move together), staked by Kelly at
  half the game bets' fraction (an eighth Kelly), rounded to the nearest half unit, from 0.5u to 1u while
  the props record is new (soccer props too). So a -110 prop is usually 1u and a +200 or longer one with a
  modest edge 0.5u: a longshot's result swings far more for the same edge. (Until Dec 10 2026 nearly every
  prop was 1u. On the 50 graded by then, this rule would have halved 9, all longer than +100, and all 9
  lost. 7 of the 9 had beaten the closing price, so that was mostly bad luck, but it's the kind of swing
  this rule is there to soften.)

**Prop overs and longshots paused (Dec 27 2026).** An audit on Dec 23 (tracked bets Nov 22 - Dec 22) found the
prop bets beating the exchanges' closing price 103 times in 131 (+6% on average) while going 61-70 (-$69.91).
Nearly all of the loss was overs: NFL overs went 6-19 (-13.3 units at 1 unit each), unders 55-51 (-1.7 units).
Props longer than +200 went 0-14 (NFL and soccer), and soccer's goal and assist props went 1-9. In the prop
price log (weeks 12-15, 316 would-be bets between -250 and +300), the props OddSea recommended won 42% when the
exchanges said 53.5%, while similar props it skipped came in near their price (49% against 50.5%). Taking the
biggest gaps against thin Kalshi and Polymarket prop markets seems to catch their mistakes, which are still in
the closing price, so for these props beating the close hasn't meant winning. Overs aren't recommended now, and
the longest prop price is +200. Unders stay as before. Every price is still logged and graded, so the paused ones
keep being measured. 131 bets is a small sample: a shortfall like this happens by luck about 1 time in 25.
Prop bets logged before the change that break the new rules stay in the Pick tracker and are graded as usual,
but their open rows say Paused instead of a price to take, and they're left out of "Still open from earlier
runs" (`props.paused`).

Most DraftKings props sit 5-10% below Kalshi's price (that's its margin on props), so expect only a few a
week, mostly in the days before Sunday when both have posted. Each game page lists its best prop prices
against Kalshi's, with the reason any of them isn't a bet. Props are graded from ESPN's box score once the
game is final (a player who didn't play is void) and checked against the exchanges' last prices before
kickoff (CLV: Kalshi's and Polymarket's, mixed as when priced). They count in the Pick tracker's record, with
their own "Player props" tile. Every prop price near the exchanges' is logged with its edge, so which prop
edges beat the close can be checked later. A closing price whose request fails (Kalshi rate-limits bursts) is
tried again on later runs for up to 3 days, instead of being saved as unknown. A recommended prop that a
later run can't price again (DraftKings' prop prices come from the PC) stays under Bets to take, in "Still
open from earlier runs", until its game starts.
Turn props off with `"props": false` in config.json.

**Polymarket's props.** Polymarket US lists the same "X+" ladders as Kalshi for passing, rushing, receiving and
scrimmage yards, receptions, attempts, completions, interceptions and touchdowns. Its quotes tighten on game
day: on Nov 30, 93 of 94 receiving-yard steps were a cent or two wide hours before kickoff, while a game 3 days
out was still 30+ cents wide. So games starting within 36 hours are read, and games already under way are
left out, because Polymarket keeps trading props during the game. They're used two ways:

- **Pricing DraftKings' props with both exchanges.** A DraftKings prop is priced by Kalshi and Polymarket together:
  each one's chance with its over bias taken out, weighted 50/50 (tuning below). Either one alone is enough, so
  Polymarket also prices players Kalshi doesn't list. A prop is blocked when the two disagree by more than
  5 points, because one of them is then usually out of date.
- **A place to bet props.** Each tight Polymarket step is a bet: Yes for the over, No for the under, at the ask
  or 1 − bid plus its fee. It's checked against Kalshi's ladder with all the rules above, never against
  Polymarket's own price. Polymarket answers GitHub's servers, so these can be found with your PC off.

**Tuning the mix (Dec 1 2026).** 3,670 settled props priced on both exchanges (96 games, Sept–Nov), each at its
last tight price before kickoff:
- **They agree closely.** The median gap is 0.5 points, and 99% are within 3 points.
- **50/50 predicted best.** On November games it never saw, log-loss was 0.53074 for 50/50, against 0.53080 for
  Kalshi alone and 0.53083 for Polymarket alone. A weighting fitted on September–October did worse on November.
- **A big gap is a warning.** When the two were 4+ points apart (13 props), overs came in well below the mixed
  price, hence the 5-point block.

The settings are in `tuned.json` (props.mix). Prop bets are graded against both exchanges' closing prices with
the same weights.

**Polymarket's over bias, tested.** 5,305 settled Polymarket NFL props from 96 games (Sept–Nov 2026), each at
its last tight price before kickoff:
- **Overall, about calibrated.** Across 25–75% prices, overs came in 0.4 points less often than priced, which
  is within the noise (s.e. 0.9).
- **It drifts like Kalshi's, but less.** +0.9 points in September, +0.1 in October, −1.4 in November.
- **Kalshi's correction works on it.** On November games it never saw, Kalshi's correction made Polymarket's
  prices more accurate (log-loss 0.5168 → 0.5160) and cut the miss to +0.3 points. A correction fitted on
  Polymarket's own September–October did worse (0.5172), because those months had no bias.

So Polymarket's prices get Kalshi's correction too.

Grading is the same as for DraftKings props. Polymarket settles a player who doesn't play at his last
pre-game price, which is about a refund, so it's graded void.

**DraftKings and GitHub.** DraftKings' prop feed answers your PC but turns GitHub's servers away (403). So
your PC sends DraftKings' prop prices to GitHub every 20 minutes while you're signed in (the *props sender*,
a Windows scheduled task named "OddSea props"; double-click `props-sender.bat` to see it or turn it on or
off), and the runs on GitHub use them while they're 30 minutes old or less. Those bet cards say how old
DraftKings' price was, so check it's still the same or better before betting.

### Soccer player props

Each Premier League, La Liga and Serie A match page (Champions and Europa League once DraftKings posts them) has a
player-props board with a button per team and per prop: **Goals** (anytime, 2+), **Assists**, **Goal or assist**,
**Shots** and **On target**. Every player DraftKings prices is listed with each milestone's price (1+, 2+, ...),
the model's chance if he plays, and Kalshi's chance and value where Kalshi lists the prop (goalscorers in all five
competitions; assists and score-or-assist in the Premier and Champions League; they open around match day and are
often thin, so only tight quotes count). Like the NFL props, DraftKings' prices reach GitHub's runs through the PC.

**Bets come only from Kalshi's price**, as everywhere else. A goalscorer, assist or score-or-assist prop is
recommended when DraftKings pays at least your soccer minimum edge more than Kalshi's price, still does at the worse
side of Kalshi's quote, the edge isn't implausibly big, the price is between -250 and +200 (+500 until Dec 27
2026), one per player (whatever the prop) and at most three a match. **None is recommended for now:** every one of
these is an over, they went 1-9, and prop overs are paused ("Prop overs and longshots paused", in the NFL props
section; `RULES["overs"]` in props_soccer.py). Their prices are still logged. They're tracked in the Pick tracker and graded from ESPN's lineups: goals and
assists in the 90 minutes and stoppage time (DraftKings' rule; extra time doesn't count), and a player who didn't
take part is void. Kalshi's soccer prop markets are thin (a tight quote before kickoff on about 9% of its
goalscorer markets), so these bets will be rare. Shots and shots on target have no exchange price, so they're
never bets.

**The model** (`soccer_stats.py`) is each player's shots, shots on target, goals and assists per 90 from ESPN's box
scores (the five competitions, this season and last: about 66,000 player-matches). His recent appearances count
more, and the rate is pulled toward his position's while he has few minutes. That's multiplied by his expected
minutes: a starter's usual minutes when he starts, a substitute's when he comes on, at a higher rate because games
open up late. Then it's scaled to how many shots the opponent allows, home or away. Shots and shots on target use a
negative binomial (they vary more than Poisson allows); goals and assists use Poisson. ESPN's lineups, out about an
hour before kickoff, say who starts; before that it goes by his last 10 appearances. Tested on 2,101 matches, each
predicted only from the matches before it (settings chosen on Feb-Jun 2026, then scored on Sep 1 - Dec 4 2026:
16,107 player-matches with the lineups known):

| Prop | Model said | Happened | Log-loss (his position's average alone) |
|---|---|---|---|
| Shots 1+ | 47.6% | 48.5% | 0.559 (0.596) |
| Shots 2+ | 22.2% | 23.1% | 0.426 (0.469) |
| On target 1+ | 23.3% | 23.5% | 0.471 (0.490) |
| Assists 1+ | 6.4% | 6.2% | 0.219 (0.224) |
| Goal or assist | 14.0% | 13.8% | 0.359 (one flat chance for all: 0.402) |

It stays calibrated through the range (starters' shots 1+: 53.3% said, 54.3% happened), and last season's matches
help (shots 1+ log-loss 0.559 with them, 0.576 without). Whether it beats DraftKings can't be known yet: there's no
history of DraftKings' shots prices. So every DraftKings soccer prop price (from about -650 to +1000) is logged
with the model's chance at its last price before kickoff, then graded once the match is in the history. The Pick
tracker's card "Soccer player props: the model against DraftKings" shows how it's doing, including the return
from betting $1 wherever the model saw 5%+ value. It's information only: the model never makes a bet. For goals the
board uses the FotMob simulation (tested against Kalshi: nearly as accurate) while its data is under 10 days old,
else this model. FotMob has refused requests since early December 2026, so by mid-December goals use this model.

**Expect DraftKings well above the model.** On the first 3,689 prices logged (Dec 5 2026) the model's chance
averaged about half of DraftKings' implied chance, and it was above DraftKings on only 1-10% of them. That's mostly
DraftKings: these prices are one-way (no under) with a big margin. Its goalscorer prices added up to 3.1 scorers a
team where the match model expected 1.45 goals (the player model's chances added up to 1.5). It also prices bench
and rotation players as if they start (shots 1+: 67% for them, 60% for regular starters). For regular starters the
model's chance if he starts is still 20-35% under DraftKings'. So a DraftKings price that beats the model is rare,
and the log will show whether those pay.

GitHub's runs build the ESPN history, 700 matches a run (newest first, so the first run has this season), then add
each run's newly finished matches. It adds about 7.5 MB to the database.

<details><summary>The FotMob goalscorer simulation's tests</summary>

The simulation shares out the goals the model expects each team to score by each player's expected goals per 90
(FotMob) and his usual minutes. Tested on 10,187 settled Kalshi goalscorer markets (Oct 21 - Nov 30 2026, FotMob
data from before each match): it ranks players better than a flat guess (Brier 0.080 vs 0.086) but runs low (7.4%
said, 9.5% scored), and Kalshi is more accurate (log-loss 0.246 vs 0.268 on its 551 tight quotes; mixing them only
hurt). The low bias came from minutes, so the minutes come from the lineup when there is one. Tested with each
match's actual starters: anytime scorers 8.9% said vs 9.5% scored, and against Kalshi 0.247 vs Kalshi's 0.246,
nearly as good but not better.
</details>

**Runs before kickoffs, PC on or off.** GitHub skips most of its scheduled runs, so each model run that finds a
kickoff within 6 hours lines up the next one about 20 minutes later (the "OddSea next run" workflow waits 18
minutes, then starts it; only the newest one waits, so runs never pile up). The PC is the backup: with each send,
when a game is within 6 hours and the page's prices are over 25 minutes old (the chain broke), it starts a run
itself unless one is already going. Its log is `data/props_sender.log`.

**Price checks (PC off).** Without DraftKings' prices, ESPN still shows DraftKings' over/under lines. For
yardage, attempt and completion lines (the ones DraftKings sets near even money), each line is priced with
Kalshi's ladder and turned into the price DraftKings must pay for every rule above to pass: "Baker Mayfield
under 29.5 pass attempts: bet at -112 or better". Bets to take and the game pages list the likeliest ones;
check the price in the DraftKings app and bet only that exact line at that price or better. Price checks
aren't tracked, because no price was seen.

**The player simulation.** Each player's earlier games (this season and last, recent ones counting more,
pulled toward his position's usual numbers when he has few) give his typical game, scaled to this game's
expected score and to the opposing defense: what it has allowed his position in that stat this season, against
what those same offenses got in their other games (recent games count more, it's pulled toward average by 6
games' worth, and half of it goes in; see "Matchup and last 5 games" below). That is played out in 20,000
simulated games: his team's score in each one moves his volume,
and his own game-to-game spread does the rest. The game page and bet cards show its chance and his typical
game beside Kalshi's price. Each NFL game page's **Player props** board lists every player's DraftKings lines,
sportsbook style: both prices, the simulation's pick (the side it favours, its chance, fair price and how often
the over hit in the sims), and Kalshi's chance and value for that side. BET marks a line that passes the Kalshi
price check (the only props tracked); CHECK, when no DraftKings price was seen, is the price to look for. Bets to
take adds **Sim picks**: the simulation's side where Kalshi agrees and DraftKings' price has value by Kalshi's
chance. They clear no minimum edge, so they're like leans: small stakes at most, not tracked. Tested on 43,908 Kalshi props settled this season (simulated only from games
before each one): on its own it's well behind Kalshi (log-loss 0.503 vs 0.462), and blended in it added
nothing (weeks 9-13: 0.45763 vs 0.45760). But when it gave a side 5 to 15 points less than Kalshi did, that
side came in about 2 points below Kalshi's price, in both halves of the season (-2.2 and -2.6). So the
simulation can veto a prop in that band; it never creates one. Bigger disagreements showed nothing (it
doesn't know about injuries or role changes), so they don't veto.

**Matchup and last 5 games (Dec 23 2026).** Prompted by a post listing what an AI betting assistant misses
(matchups, game logs, line movement), each idea was tested on OddSea's own data first. On the 11,101 props it
priced in weeks 13-16 with a settled result (each simulated only from games before it):
- **The opposing defense** (above) made the simulation more accurate on its own: weight 0.5 was best on weeks
  13-14, and on weeks 15-16 it cut the log-loss from 0.638 to 0.632. So it's in the simulation.
- **Nothing added to the price.** Neither the simulation with it nor without it improved on the exchanges'
  closing price (0.582 either way; the best blend weight was 0): the exchanges already price the matchup.
- **A last-10 hit rate** ("over this line in 7 of his last 10") was far worse than the price on its own (0.650
  vs 0.577) and added nothing to it either.
- So both are shown as **context**, not used to pick bets. The props board shows under each stat "Last 5: 63, 48,
  38, 58, 22 · PHI vs WRs: +12% (5th-most)": his last 5 games, newest first, and what that defense has allowed his
  position against what those offenses usually get, with its rank. Prop bet cards spell the same out in "Why".
- **The veto band is unchanged.** Its 2-point evidence comes from the simulation before the matchup was added. In
  these four weeks neither version's band showed a clear difference (about 210 would-be bets each).
- **Line movement** ("see which book moves first"): OddSea already bets DraftKings' and Polymarket's prices against
  the exchanges'. Whether DraftKings had lagged a move on the exchanges didn't change how much of an edge lasted
  to the close. On props, CLV was +6.1% when the exchanges had just moved toward the bet and DraftKings hadn't, and
  +11.9% when the gap was already there. So no rule was added for it.
- Coverage schemes, run concepts and sharp/public money splits need paid data and aren't used.

Also tested on those props and not used (Nov 30 2026): **usage inputs** for the simulation (targets, carries and
attempts with recent games counting more, catch rate and yards per target or carry pulled toward the position's,
game script, the opponent's defence against the position, all together; the defense alone, measured as above,
helped on Dec 23) made it worse (log-loss 0.512 vs 0.503) and its veto
signal vanished in weeks 9-13; and **other Kalshi patterns** besides the over bias (by stat, price range, star
vs role players, night and primetime games, home teams, favourites and underdogs, game totals): every one leaned
one way in the first half of the season and the other way in the second, so none is used.

**Price log.** Every run saves every book's pre-game price with the edge the model saw (about 300 prices
a run). **Exchange closing prices:** on the first run or free score update after kickoff, each logged price at
your books, and each of your bets (recommended, leans, least-bad), is graded against the exchanges' last prices
before kickoff: Kalshi's and Polymarket US's, averaged where both price the bet (since Dec 1 2026; Kalshi's alone
before). That's the expected profit per $1 at that sharp closing price, including the push chance on
whole-number lines (read from the half-point steps either side). On the first game graded this way the two
closes agreed within 0.3 points. This covers every competition, the Champions and Europa League included, and
shows as "CLV Kalshi" in the Pick tracker. Games neither lists fall back to the free closing lines: when games
are final, each DraftKings price is graded against the closing price
(free: nflverse for NFL the morning after, football-data.co.uk for the domestic soccer leagues about
twice a week; Champions/Europa League have no free closing odds). The Pick tracker shows average CLV by
edge size, market and time before kickoff; after a few weeks that is the evidence for changing the
minimum edge, not a weekend's results. From a terminal: `.\betmodel.cmd pricelog`.

## Results (walk-forward backtests)

| | Model | Sharp closing line |
|---|---|---|
| Soccer 1X2 log-loss, big-5 leagues 2025-27 (2,252 games) | 0.9775 | 0.9695 |
| Soccer O/U 2.5 log-loss | 0.6756 | 0.6680 |
| UCL/UEL log-loss (516 games) | 0.9135 | base rate 1.0109 |
| NFL margin RMSE 2023-26 (1,006 games) | 12.89 | 12.63 |
| NFL totals RMSE 2019-26 with wind (2,112 games) | 13.27 | 13.13 |
| NFL moneyline log-loss | 0.6241 | 0.6080 |

The models come close to the sharp close but don't beat it. No public model does.

**So the predictions blend the model with the market.** Every headline call, simulated spread and total, and
the Results page's prediction record use the same mix the prices use (NFL spreads 10% model / 90% market,
totals 15% / 85%, soccer 5% / 95%; "model alone" is shown underneath). On the history table's past games:

| | Model alone | Books (closing line) | Blend |
|---|---|---|---|
| NFL winners right (2,388 games) | 65.7% | 66.4% | 66.4% |
| NFL average miss on the margin | 10.03 | 9.81 | 9.81 |
| NFL average miss on the total | 10.53 | 10.41 | 10.41 |
| Soccer results right (2,614 matches) | 53.3% | 54.2% | 54.4% |

That's as accurate as the books, not more: beating them on accuracy would take data they don't have. The
money comes from the recommended bets, where DraftKings is out of line with Kalshi.

### Improvements tested (kept only if they helped on games the tuning never saw)

| Idea | Result | Kept? |
|---|---|---|
| NFL wind at kickoff | totals error 13.34 → 13.27 | yes |
| Soccer lineups (missing regulars) | log-loss 0.9667 → 0.9643 | yes |
| Soccer: forget old results faster (time decay 0.008 → 0.012) | better in both the tuning period (2024-25) and the holdout (2025-26+), by 0.0007 | yes |
| NFL pace, pass rate, efficiency per play | totals slightly worse (13.28 → 13.30+) | no |
| NFL divisional games, margin recalibration | slightly worse | no |
| NFL settings re-tune (choose on 2019-23, test on 2024-26) | nothing improved both periods | no change |
| Soccer settings re-tune (other settings) | nothing improved both periods | no change |
| Soccer rest days / fixture congestion | no change (0.96937 → 0.96934) | no |
| Real xG (FotMob) for Champions / Europa League games | log-loss slightly better, Brier slightly worse: noise | no |
| Player ratings from xG + xA, on-pitch xG impact | nothing beyond the missing-regulars signal | no |
| NFL rain, wind and turf vs the closing total (rain/snow from the Open-Meteo archive at each kickoff, 2014-26) | totals error better in 2018-22 (-0.045) and 2023-26 (-0.081); when the adjustment is 2+ points the under/over was right 57% of 105 games | yes, on the total |
| NFL snow, cold, night games | no signal against the close | no |
| NFL travel distance, time zones crossed, West-coast teams in early games, Denver altitude, short weeks, byes, divisional games | the closing spread already prices them (every one slightly worse on unseen seasons) | no |

**Weather.** In open-air games, heavy rain (1+ mm/h at kickoff) finished 4.6 points under the closing total on
average (86 games since 2014), wind 15+ mph 1.5 under, and turf games 1 point over. The total now gets
-2.35 points per mm/h of rain, -1.5 per 10 mph of wind above 7, and +1.3 on turf (`situations.py`, coefficients
in `tuned.json`). Live runs use the Open-Meteo forecast for the game hours, so this was re-tested on what the
forecast said (Open-Meteo's archived forecasts, one season left out at a time). "Short-lead" means the forecast
from a few hours before kickoff; "day-ahead" means one made about a day earlier (Previous Runs archive, 2024 on).

| Forecast test (under hit rate vs the closing total) | 2022-23 | 2024-26 |
|---|---|---|
| Totals error, close alone → with the adjustment | 13.179 → 13.127 | 12.952 → 12.846 |
| Rain + wind moved the total 1-2 points (short-lead) | 14 of 21 (67%) | 14 of 33 (42%) |
| Rain + wind moved it 2+ points (short-lead) | 12 of 17 (71%) | 12 of 19 (63%) |
| ... 2+ points, day-ahead forecast | | 10 of 21 (48%) |
| Turf, dry and calm (over) | 48.7% of 228 | 54.0% of 335 |

What that says: the adjustment still makes the predicted total better, so it stays in the prediction. But the
market has caught up on wind and light rain (in 2024-26 the wind coefficient on its own is about zero), and
only big moves (heavy rain, or rain plus strong wind) still beat the close. Day-ahead forecasts don't. So:

- The full adjustment (rain, wind, turf) moves the prediction and the over/under chances, so weather can veto a
  bet (an over in a storm). Its rain and wind parts count only from a forecast made within 6 hours of kickoff
  (`weather_hours`), the lead time where forecasts held up. Further out, the game page shows what they would
  add without counting them. Before Dec 1 2026 they counted at any lead time, and a 6-day-old Chicago rain
  forecast took 8 points off a total.
- It can make a total the game's one recommended bet, staked like any other, when the rain + wind part moves
  the total 2+ points (`weather_min_pts`) within 6 hours of kickoff (`weather_hours`). Then that part is
  added to the sharp total in the price check (pick rule `weather_edges`, on).
- Turf only shades the prediction: it's been too up-and-down to create bets.

The card says when weather counted toward a bet, or when it will start counting. These are small samples (36
games of 2+ points since 2022), so watch the weather bets' CLV vs Kalshi in the Pick tracker. To switch it off:
`"pick_rules": {"weather_edges": false}` in settings.json; to cap their stake: `"weather_max_units": 1`.

**How often prices clear the bar.** Of 1,028 DraftKings NFL prices logged with a Kalshi price, 3 beat Kalshi's
no-vig price by 2% or more; of 1,219 soccer prices, none did (Nov 2026). Recommended bets are rare by nature,
and NFL weather is the main place the model sees something the market misses. Edges are most likely when
DraftKings is slow to follow news (lineups, inactives, weather), which is why runs are packed into the 6 hours
before kickoffs and the phone page refreshes itself then.

**Team names.** A live name from ESPN or Kalshi is matched to the results data by an alias, the exact name, a
whole-word match only one team fits ("Eindhoven" → PSV Eindhoven), or a close spelling (0.8+ similarity and
clearly ahead of the next). Anything looser is "unknown" and the game is skipped, because a wrong guess is
worse: until Nov 30 2026 looser guesses priced Parma games with Ajaccio's ratings, matched Kalshi's "Plzen" to
Luzern and DraftKings' "LASK Linz" to BW Linz, and each wrong match also cut the real game off from its Kalshi
price. With the fix, 17 of the next 18 Champions League games and 13 of 18 Europa League games have both
prices (the rest are Kalshi markets still too thin a week out).

One more honest check: choosing the NFL model/market blend weights on 2019-23 and testing on 2024-26
showed the model adds essentially nothing to the *closing* line (spread error 12.403 closing line
only vs 12.410 with 10% model). The weights were left as they are: the difference is tiny, and bets
are placed before the close, when the model may matter more. Free NFL data has only closing lines, so
that can't be measured.

## Other commands

```powershell
.\betmodel.cmd soccer predict Arsenal Chelsea
```
```powershell
.\betmodel.cmd soccer predict "Man City" Napoli --comp UCL --odds -250 +400 +600 --sharp 1.42 5.2 7.4
```
```powershell
.\betmodel.cmd nfl predict SF MIN --spread -3 --total 46.5 --ml -150 +130
```
```powershell
.\betmodel.cmd nfl injuries --team SF
```
`soccer fixtures`, `soccer ratings`, `nfl week`, `nfl ratings`, `soccer backtest`, `nfl backtest`
and `picks report|settle|export|delete --id N` are also available. Add `--log` to `soccer fixtures`
/ `nfl week` to save their picks.

## Known limits

- ESPN and FotMob are unofficial public feeds: free and live, but they can change without notice. If one
  breaks, the run continues without it and says so in the notes (`ESPN feed: ...` when a competition's
  scoreboard, some of its days, or DraftKings' prices on it couldn't be read).
- Soccer bets settle on the 90 minutes (plus stoppage time), as the books and exchanges settle them: a knockout
  game that goes to extra time or penalties is graded on the two halves' score, not ESPN's final score. Soccer
  player props count only goals and assists up to 90' (plus stoppage time). Kalshi's player markets count extra
  time, so in a knockout tie that goes to extra time its price and DraftKings' aren't quite the same bet.
- A bet is graded from ESPN only once ESPN marks the game completed, and never sooner than 95 minutes (soccer) or
  140 minutes (NFL) after its kickoff. ESPN lists postponed, cancelled and abandoned games as over too: the pages
  show ESPN's word for it ("Postponed"), and their bets stay open (void after 10 days if the game never comes).
  (Dec 9 2026: ESPN showed Vallecano v Ath Bilbao, a rescheduled match, as over at 0-0 four hours before kickoff,
  and its three bets were graded on that; they were regraded on the real 0-5.)
- Soccer props are graded from ESPN's stats. DraftKings grades from its own data provider, which can rarely
  disagree (a deflected shot, a disputed assist).
- **Since early December 2026 FotMob refuses all automated requests (HTTP 401)**, from GitHub and from the PC
  alike, and OddSea doesn't try to get around that. Until it's back (or another source replaces it), soccer
  lineups and absences aren't known outside the Premier League (FPL still covers its injuries); each soccer game
  page says so, and the exchanges' prices, which do reflect lineup news, carry the soccer bets.
- Outside the Premier League, FotMob gives no positions or minutes for injured players, so their
  importance is estimated from market value relative to the team's average starter.
- Soccer injury effects are a heuristic. NFL injury effects are fitted, but small.
- UCL/UEL prices can't be checked against odds historically, so they are the least verified.
- NFL week 18 (rested starters) and early-season weeks are the noisiest.

Bet responsibly. These are probability estimates, not guarantees. Check that sports betting is
legal where you are. Help: 1-800-GAMBLER.
