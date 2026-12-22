"""Replay real past nights through live.py with a fake ESPN; compare with the backtest, then play one full evening through grading. Needs data/box and data/raw_*.parquet."""
import sys, os, json, shutil, tempfile, pathlib, importlib, re, datetime as dt; sys.path.insert(0, "scripts")
import numpy as np, pandas as pd, warnings; warnings.filterwarnings("ignore")
import common, backtest as BT
real = common.DATA; RAW = pd.read_parquet(real / f"raw_{common.CUR}.parquet"); RAW = RAW[RAW.provider == 100]
BOXS = pd.read_parquet(real / "box" / f"p{common.CUR}.parquet"); BOXS["d"] = BOXS.game_date.astype(str).str[:10]
def run(day, hour, tmp, tweak=None, truth=True, q=(), feed=True):
    n = dt.date.fromisoformat(day) + dt.timedelta(1 if hour < "12:00" else 0); os.environ["PROPS_NOW"] = f"{n}T{hour}:00+00:00"
    importlib.reload(common); import fetch_props as F, project as M, live as L
    for m in (F, M, L): importlib.reload(m)
    L.DATA = tmp; L.RECENT = 99 if truth else 5; L.LOG, L.ALERTS, L.SITE = tmp / "live_plays.json", tmp / "live_alerts.json", tmp / "site.json"
    et = L.now_utc().astimezone(L.ET).date().isoformat(); G = BOXS[BOXS.d == et].drop_duplicates("game_id"); R = RAW[RAW.game_id.isin(G.game_id)].copy()
    if tweak: R = tweak(R)
    full = M.load; M.load = lambda: full()[lambda z: z.game_date < pd.Timestamp(et)]
    p = M.load(); c = p[p.season == common.CUR]; played = set(BOXS[(BOXS.d == et) & (BOXS.minutes > 0)].athlete_id.astype(int))
    last = c.drop_duplicates("pid", keep="last"); reg = c.groupby("pid").mp.apply(lambda v: v.tail(10).mean())
    outs = [i for i in c.pid.unique() if i not in played and (truth or reg[i] >= 18)]
    def J(u):
        if "injuries" in u: return None if not feed else {"injuries": [{"injuries": [{"status": "Out", "athlete": {"displayName": str(i), "links": [{"href": f"https://www.espn.com/nba/player/_/id/{i}/x"}]}} for i in outs]
                                                                        + [{"status": "Day-To-Day", "athlete": {"displayName": "q", "links": [{"href": f"https://www.espn.com/nba/player/_/id/{i}/x"}]}} for i in q]}]}
        if "/events?" in u: return {"items": [{"$ref": f"http://x/events/{i}?l"} for i in G.game_id]}
        g = int(u.split("/events/")[1].split("/")[0]); r = G[G.game_id == g].iloc[0]
        if "propBets" in u: return {"pageCount": 1, "items": [{"athlete": {"$ref": f"http://x/athletes/{z.athlete_id}?l"}, "type": {"id": str(z.type_id), "name": z.type}, "odds": {"american": {"value": z.price}}, "lastUpdated": z.updated, "current": {"target": {"value": None if z.line != z.line else z.line}}} for z in R[R.game_id == g].sort_values("ord").itertuples()]}
        h, a = (r.team_id, r.opponent_team_id) if r.home_away == "home" else (r.opponent_team_id, r.team_id)
        return {"date": pd.Timestamp(r.game_date_time).tz_convert("UTC").strftime("%Y-%m-%dT%H:%MZ") if pd.Timestamp(r.game_date_time).tzinfo else str(r.game_date_time), "seasonType": {"$ref": "http://x/types/2?"}, "competitions": [{"competitors": [{"id": str(h), "homeAway": "home"}, {"id": str(a), "homeAway": "away"}]}]}
    F.J = J; L.main(); return json.loads(L.SITE.read_text())
EVE = sys.argv[1] if len(sys.argv) > 1 else "2026-12-02"
fresh = lambda: (lambda t: (shutil.copy(real / "live_model.json", t), t)[1])(pathlib.Path(tempfile.mkdtemp()))
if __name__ == "__main__":
    P = pd.read_parquet(real / "projections.parquet"); X = BT.grade(BT.pairs(pd.concat([pd.read_parquet(f) for f in sorted(real.glob("raw_*.parquet"))])), P); X["d"] = X.game_date.astype(str).str[:10]
    X = X[X.market.isin(common.RULES) & (X.provider == 100)]; tot = same = h_same = h_tot = 0; gap = 0; pr = 0
    for day in ("2026-12-02", "2026-12-05", "2026-12-09", "2026-12-12", "2026-12-17", "2026-12-19"):
        b = {(r.game_id, r.market, r.pid): r.ev for r in X[X.d == day].itertuples()}; bp = {k for k, v in b.items() if .03 <= v <= .4}
        S = run(day, "15:00", fresh()); a = {(r["game_id"], r["market"], r["player_id"]): r["ev"] for r in S["props"]}; ap = {k for k, v in a.items() if .03 <= v <= .4}
        both = a.keys() & b.keys(); gap = max([gap] + [abs(a[k] - b[k]) for k in both]); pr += len(both); tot += len(bp); same += len(ap & bp)
        S = run(day, "15:00", fresh(), truth=False); h = {(r["game_id"], r["market"], r["player_id"]) for r in S["props"] if .03 <= r["ev"] <= .4}; h_tot += len(h | bp); h_same += len(h & bp)
        print(day, "props", len(b), len(a), "shared", len(both), "| plays backtest", len(bp), "live", len(ap), "only one side", ap ^ bp, "| regulars' injuries only", len(h))
    print(f"\nWITH TRUE LINEUPS: {pr} props compared, biggest EV gap {gap:.5f}, plays matched {same}/{tot}. WITH ONLY REGULARS' INJURIES: {h_same} of {h_tot} plays the same"); assert gap < .002
    day, tmp = EVE, fresh(); S = run(day, "15:00", tmp); pl = [x for x in S["plays"] if x["status"] == "play"]; n = len(pl); print("\nEVENING: afternoon plays", n); top = max(pl, key=lambda x: x["last"]["ev"])
    def crash(R): m = (R.athlete_id == top["player_id"]) & (R.type_id == {v: k for k, v in common.TYPES.items()}[top["market"]]); i = R[m].sort_values("ord").index; R.loc[i[0], "price"], R.loc[i[1], "price"] = "+175", "-220"; return R
    S = run(day, "15:15", tmp, feed=False); assert S["warnings"] and [z["status"] for z in S["plays"]] == ["play"] * n, "feed down must hold plays"; print("injury feed down: plays held")
    S = run(day, "15:30", tmp, crash, q=[pl[-1]["player_id"]]); x = [z for z in S["plays"] if z["key"] == top["key"]][0]; assert x["status"] == "faded"; assert [z for z in S["plays"] if z["key"] == pl[-1]["key"]][0]["flags"]
    shutil.copy(tmp / "site.json", "/tmp/site_evening.json"); S = run(day, "04:45", tmp, crash); c = [z for z in S["plays"] if z["counted"]]; assert len(c) == n - 1, (len(c), n)
    nx = (dt.date.fromisoformat(day) + dt.timedelta(1)).isoformat(); S = run(nx, "14:30", tmp); d = [z for z in S["plays"] if z["date"] == day]; assert all(z["result"] for z in d)
    for z in d:
        if z["result"] != "V": assert z["actual"] == X.loc[(X.game_id == z["game_id"]) & (X.pid == z["player_id"]) & (X.market == z["market"]), "actual"].iloc[0]
    print("graded", [(z["name"], z["market"], z["last"]["line"], z.get("actual"), z["result"], z["counted"]) for z in d]); shutil.copy(tmp / "site.json", "/tmp/site_morning.json"); print("ALL TESTS PASS")
