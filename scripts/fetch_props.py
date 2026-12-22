"""Every finished game's ESPN prop prices -> data/raw_YYYY.parquet (resumes where it stopped). Same code as collect.yml."""
import io, json, re, sys, time, threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pandas as pd, requests
H = "https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba"
S = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/espn_nba_schedules/nba_schedule_{}.parquet"
D = Path(__file__).resolve().parents[1] / "data"; D.mkdir(exist_ok=True); local = threading.local()
def J(url):                                   # {} = ESPN has nothing, None = ESPN failed (try again next run)
    if not hasattr(local, "s"): local.s = requests.Session()
    for k in range(5):
        try:
            r = local.s.get(url, timeout=30)
            if r.ok: return r.json()
            if r.status_code == 404: return {}
        except (requests.RequestException, ValueError): pass
        time.sleep(1.5 * (k + 1))
    return None
def rows(gid, prov, items):
    out = []
    for i, x in enumerate(items):
        t = x.get("type") or {}; a = re.search(r"athletes/(\d+)", (x.get("athlete") or {}).get("$ref") or "")
        if not a: continue                    # team and period lines are skipped
        c, o = x.get("current") or {}, x.get("open") or {}; am = (x.get("odds") or {}).get("american") or {}
        tg, ot = c.get("target") or {}, o.get("target") or {}; v = tg.get("value")
        out.append((gid, prov, i, int(a.group(1)), int(t.get("id") or 0), t.get("name") or "", None if v is None else float(v),
            str(tg.get("displayValue") or ""), "o" if c.get("over") else "u" if c.get("under") else "", str(am.get("value") or ""),
            str(am.get("open") or ""), None if ot.get("value") is None else float(ot["value"]), x.get("lastUpdated") or ""))
    return out
def game(gid):
    out = []
    for prov in (58, 100):                    # ESPN BET / theScore, DraftKings
        n, page, items = 1, 1, []
        while page <= n:
            p = J(f"{H}/events/{gid}/competitions/{gid}/odds/{prov}/propBets?limit=1000&page={page}")
            if p is None: return gid, None
            items += p.get("items") or []; n = min(int(p.get("pageCount") or 1), 10); page += 1
        out += rows(gid, prov, items)
    return gid, out
COLS = ["game_id", "provider", "ord", "athlete_id", "type_id", "type", "line", "line_txt", "side", "price", "open_price", "open_line", "updated"]
def main():
    st = D / "done.json"; done = json.loads(st.read_text()) if st.exists() else {}
    now = datetime.now(timezone.utc); sch = []
    for y in range(2024, now.year + (now.month >= 8) + 1):
        for k in range(4):
            r = requests.get(S.format(y), timeout=90)
            if r.ok: break
            time.sleep(4)
        if not r.ok: print(f"::error::STOPPED: no schedule for {y}"); sys.exit(1)
        z = pd.read_parquet(io.BytesIO(r.content)); z = z[z.status_type_completed & z.season_type.isin([2, 3, 5])]
        sch.append(z[["game_id", "season", "date"]].drop_duplicates("game_id"))
    sch = pd.concat(sch); todo = sch[~sch.game_id.astype(str).isin(done)]
    print(f"{len(sch):,} finished games, {len(todo):,} to fetch")
    if len(todo) and not J(f"{H}/seasons"): print("::error::STOPPED: ESPN didn't answer. Run it again later."); sys.exit(1)
    failed = 0
    for y, z in todo.groupby("season"):
        f = D / f"raw_{y}.parquet"
        for k in range(0, len(z), 300):       # save after every 300 games
            new = []
            with ThreadPoolExecutor(8) as ex:
                for gid, r in ex.map(game, z.game_id.astype(int).tolist()[k:k + 300]):
                    if r is None: failed += 1; continue
                    new += r; done[str(gid)] = len(r)
            if new:
                n = pd.DataFrame(new, columns=COLS); n = pd.concat([pd.read_parquet(f), n]) if f.exists() else n
                n.drop_duplicates(["game_id", "provider", "ord"], keep="last").to_parquet(f, index=False, compression="zstd")
            st.write_text(json.dumps(done)); print(f"season {y}: {min(k + 300, len(z))}/{len(z)} games, {len(new):,} new prices", flush=True)
    if len(todo) and failed == len(todo): print("::error::STOPPED: every game failed. Send Claude this message."); sys.exit(1)
    L = ["# NBA prop prices collected", "", f"Games checked: {len(done):,} | with prices: {sum(v > 0 for v in done.values()):,} | failed this run: {failed}", ""]
    A = pd.concat([pd.read_parquet(f) for f in sorted(D.glob("raw_*.parquet"))]).merge(sch[["game_id", "date"]], on="game_id")
    A["month"] = A.date.str[:7]; A["book"] = A.provider.map({58: "ESPN BET", 100: "DraftKings"})
    L += ["## Games with prices, by month", "", "```", A.groupby(["month", "book"]).game_id.nunique().unstack(fill_value=0).to_string(), "```", ""]
    L += ["## Prices by market", "", "```", A.groupby(["type_id", "type", "book"]).size().unstack(fill_value=0).to_string(), "```"]
    (D.parent / "COLLECTED.md").write_text("\n".join(L)); print("\n".join(L))
    if failed: print(f"::warning::{failed} games failed. Run it once more to fill them in.")
if __name__ == "__main__": main()
