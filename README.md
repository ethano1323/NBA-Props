# NBA Props: paper tracker

Three unders on trial: **blocks, points + rebounds and threes**. Paper only. The site shows which ones to keep and which to toss.

## Setup (about 10 minutes, in your existing NBA-Props repo)

1. **Upload.** Unzip, then **Add file → Upload files** → drag in `index.html`, `README.md`, `requirements.txt` and the `scripts`, `tests`, `data` and `reports` folders → **Commit**. Your collected prices stay.
2. **Add the workflow.** **Add file → Create new file** → name it `.github/workflows/live.yml` → paste the contents of `live.yml` → **Commit**.
3. **Turn on the site.** **Settings → Pages** → *Deploy from a branch* → `main` / `(root)` → Save. Address: `https://<your-username>.github.io/NBA-Props/`.
4. **Discord (optional).** New channel → ⚙ → **Integrations → Webhooks → New Webhook → Copy URL**. In the repo: **Settings → Secrets and variables → Actions → New repository secret** → `DISCORD_WEBHOOK_URL` → paste.
5. **First run.** **Actions → NBA props live → Run workflow**, leaving the monthly box off. After that it runs by itself.

Leave `collect.yml` alone; you don't need to run it again.

## Your night

1. Check **Plays** or Discord about an hour before tip-off.
2. If a play has a ⚠, confirm that player is active. If a questionable teammate sits, wait for the next update.
3. **Save bet** with the line and price you'd have taken. Grading is automatic the next morning.

## Rules (frozen Dec 21, 2026)

| | |
|---|---|
| Play | Under, EV ≥ 3% at DraftKings' price (from ESPN), 1u |
| Counting | Each market keeps its own record. The combined record counts one bet per player, his biggest edge |
| Faded | The edge disappeared before tip-off. Not counted |
| Graded at | The last DraftKings price seen before tip-off. Player sits = void |
| Injury report down | Plays are held. Without injury news the model invents edges |
| Judged after | Blocks 100 plays, points + rebounds 50, threes 50 |
| DROP | Tracker lost money |
| PASSED | Tracker made money **and** DraftKings backtest + tracker z ≥ 2.0 |
| UNPROVEN | Tracker made money, z still short |

## Backtest (EV 3%+)

| Under | ESPN BET | DraftKings | All | All, realistic injury news* |
|---|---|---|---|---|
| Blocks | +8.9% (1,188) | +9.2% (139) | +8.9% | +7.6% |
| Points + rebounds | +10.2% (220) | +4.9% (77) | +8.9% | +9.8% |
| Threes | +4.5% (565) | +13.9% (83) | +5.7% | +3.1% |
| All three, one per player | +8.6% (1,849) | +8.3% (258) | +8.5% | +7.0% |

*Only absences of 18+ minute players, or players already out for more than 5 team games, are known before tip-off.

**Expect less.** At DraftKings from November on, all three together returned +1.1% ± 8 (157 bets). Volume is front-loaded: 133 of this fall's 199 plays came in October. Since Nov 1: blocks 0.8 a day, points + rebounds 0.3, threes 0.2.

## How it works

`live.yml` runs every 30 minutes from about 8:30 AM to 11 PM CT. On the 1st of each month it also adds new prices, refits the anchors and refreshes `reports/props_report.md`. The rules don't change.

## Troubleshooting

| Problem | Fix |
|---|---|
| *data/site.json not found* | Do step 5, and check Pages is on |
| **Missing file** | Upload that file into the folder named in the message |
| **STOPPED: ESPN didn't answer** | The next run tries again |
| ⚠ *injury report didn't load* on every run | Send Claude the message |
| Fails at **Save** (403) | **Settings → Actions → General → Workflow permissions → Read and write** |

Tests: `python tests/replay.py` replays real nights through the live job and compares them with the backtest (run `fetch_box.py` and `project.py` first).

Data: box scores via [sportsdataverse-data](https://github.com/sportsdataverse/sportsdataverse-data), ESPN prop prices and injuries. For entertainment and research, not financial advice.
