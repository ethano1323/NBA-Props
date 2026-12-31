"""Live job, every 30 minutes: DraftKings prices + injuries from ESPN -> projections -> plays, grading, Discord, data/site.json

PAPER ONLY. Three frozen rules: blocks, points + rebounds and threes UNDER, anchored EV >= 3% at DraftKings' price, 1u each.
LOGGING: a play is locked into the tracker, at the alerted line and price, the moment it is confirmed and sent to Discord. It stays
there even if the edge later fades. Only exception: while a major teammate's status is unclear the play is PENDING, and it is logged
or dropped once he is ruled in or out. Still unclear at tip-off: it counts only if those teammates played, as the projection assumed.
Each market keeps its own record. The combined record counts one bet per player (the first one logged).
"""
import json, os, re, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import pandas as pd
import fetch_props as F, project as M
from common import *
CT, ET = ZoneInfo("America/Chicago"), ZoneInfo("America/New_York")
STALE_DAYS, POOLED_Z, RECENT, MAJOR = 3, 2.0, 5, 20      # MAJOR = average minutes that make a teammate matter
LOG, ALERTS, SITE = DATA / "live_plays.json", DATA / "live_alerts.json", DATA / "site.json"
INJ = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries"
AB = {1: "ATL", 2: "BOS", 3: "NO", 4: "CHI", 5: "CLE", 6: "DAL", 7: "DEN", 8: "DET", 9: "GS", 10: "HOU", 11: "IND", 12: "LAC", 13: "LAL", 14: "MIA", 15: "MIL", 16: "MIN",
      17: "BKN", 18: "NY", 19: "ORL", 20: "PHI", 21: "PHX", 22: "POR", 23: "SAC", 24: "SA", 25: "OKC", 26: "UTAH", 27: "WSH", 28: "TOR", 29: "MEM", 30: "CHA"}
rd = lambda p, d: json.loads(p.read_text()) if p.exists() else d
wr = lambda p, x: p.write_text(json.dumps(x, indent=0, default=float, ensure_ascii=False))
when = lambda p: datetime.fromisoformat(p["start"])

def fetch_games(day):
    ev = F.J(f"{F.H}/events?limit=60&dates={day.strftime('%Y%m%d')}")
    if ev is None: stop("ESPN didn't answer. The next scheduled run will try again.")
    def one(i):
        e = F.J(f"{F.H}/events/{i}") or {}; items, n, page = [], 1, 1
        while page <= n:
            p = F.J(f"{F.H}/events/{i}/competitions/{i}/odds/100/propBets?limit=1000&page={page}") or {}
            items += p.get("items") or []; n = min(int(p.get("pageCount") or 1), 10); page += 1
        side = {c.get("homeAway"): int(c.get("id") or 0) for c in ((e.get("competitions") or [{}])[0].get("competitors") or [])}
        kind = re.search(r"/types/(\d)", (e.get("seasonType") or {}).get("$ref") or "")
        return dict(id=int(i), start=e.get("date"), home=side.get("home"), away=side.get("away"), kind=int(kind.group(1)) if kind else 2, items=items)
    with ThreadPoolExecutor(6) as ex: g = list(ex.map(one, [re.search(r"events/(\d+)", x["$ref"]).group(1) for x in ev.get("items", [])]))
    return [x for x in g if x["start"] and x["home"] in AB and x["away"] in AB and x["kind"] in (2, 3, 5)]      # no preseason or All-Star

def fetch_injuries():
    """{player id: (status, note)}; None if the feed is down. Out and Doubtful count as out, the rest as questionable."""
    j = F.J(INJ)
    if not j or not isinstance(j.get("injuries"), list): return None
    out = {}
    for t in j["injuries"]:
        for x in t.get("injuries") or []:
            a = x.get("athlete") or {}; urls = " ".join([l.get("href") or "" for l in a.get("links") or []] + [(a.get("headshot") or {}).get("href") or ""])
            m = re.search(r"/id/(\d+)|/full/(\d+)\.png", urls)
            if not m: continue
            s = (x.get("status") or "").lower(); fs = ((x.get("details") or {}).get("fantasyStatus") or {}).get("abbreviation") or ""
            if s in ("active", "available", "probable"): continue
            isout = any(w in s for w in ("out", "doubtful", "suspen", "injured reserve")) or fs in ("OUT", "OFS")
            out[int(m.group(1) or m.group(2))] = ("out" if isout else "q", a.get("displayName") or "")
    return out or None                                         # an empty report means the feed broke: someone is always hurt

def two_way(items):
    """ESPN rows -> (player id, market, line, over, under, stamped). DraftKings lists the over first."""
    g = {}
    for r in F.rows(0, 100, items):
        mk = TYPES.get(r[4]); d = american_to_dec(r[9])
        if mk and r[6] is not None and d == d: g.setdefault((r[3], mk), {}).setdefault(r[6], []).append((d, r[12]))
    return [(a, m, ln, L[0][0], L[1][0], max(L[0][1], L[1][1])) for (a, m), ls in g.items() if len(ls) == 1 for ln, L in ls.items() if len(L) == 2]

def rosters(p, games, inj, props, day):
    """Tonight's expected players as blank box-score rows, so teammates who are out move the projections."""
    last = p[p.season >= CUR - 1].drop_duplicates("pid", keep="last"); cur = p[p.season == CUR]; rows = []; inj = inj or {}
    for g in games:
        has = {x[0] for x in props[g["id"]]}
        for t, o in ((g["home"], g["away"]), (g["away"], g["home"])):
            rec = set(cur[(cur.tm == t) & cur.game_id.isin(cur[cur.tm == t].game_id.drop_duplicates().tail(RECENT))].pid)
            z = last[(last.tm == t) & (last.pid.isin(rec) | last.pid.isin(has))]; z = z[~z.pid.map(lambda i: inj.get(i, ("",))[0] == "out")]
            for r in z.itertuples(): rows.append(dict(game_id=g["id"], season=CUR, season_type=g["kind"], game_date=pd.Timestamp(day), pid=r.pid, player=r.player, tm=t, opp=o, home=int(t == g["home"]), pos=r.pos, mp=0., starter=False))
    if not rows: return pd.DataFrame()
    T = pd.DataFrame(rows); T["team_score"] = T["opponent_team_score"] = np.nan
    for c in M.MK + M.AUX + ["orb"]: T[c] = 0.
    return T

def price(mk, line, do, du, mu, var, w, anchor):
    """Same math as backtest.py. None for a price the backtest would have thrown out."""
    hold = 1 / do + 1 / du; q = 1 / do / hold
    if not HOLD[0] <= hold <= HOLD[1] or not QRANGE[0] <= q <= QRANGE[1]: return None
    def model(ln):
        o, u = probs(mu, var, np.float64(ln), w); return float(np.clip(o / (o + u), .01, .99)), float(np.clip(1 - o - u, 0, .5)) if ln % 1 == 0 else 0.
    pm, push = model(line); pa = sigmoid(logit(q) + anchor[0] + anchor[1] * (logit(pm) - logit(q))); need = RULES[mk]["ev"]
    worst = lambda pu, ps: (1 + need / (1 - ps)) / pu        # worst decimal price that still clears the bar
    shift, alts = logit(pa) - logit(pm), []
    for ln in (line - 1, line + 1):
        if ln < .5: continue
        o, ps = model(ln); alts.append(dict(line=ln, bet_at=dec_to_american(worst(1 - sigmoid(logit(o) + shift), ps))))
    return dict(mu=mu, q_under=1 - q, p_under=1 - pa, ev=(1 - push) * ((1 - pa) * du - 1), bet_at=dec_to_american(worst(1 - pa, push)), alts=alts)

def summarize(v):
    pr = np.array([p["profit"] for p in v if p["result"] in ("W", "L")]); n = len(pr)
    return dict(bets=n, w=int((pr > 0).sum()), l=int((pr < 0).sum()), units=float(pr.sum()), roi=float(pr.mean()) if n else None, se=float(pr.std(ddof=1) / np.sqrt(n)) if n > 1 else None)

def status(log, model):
    """TESTING until enough plays, then PASSED / DROP / UNPROVEN. Never tells you to bet real money by itself."""
    done = [p for p in log.values() if p.get("counted") and p.get("result")]; out = {}
    for mk, r in RULES.items():
        v = [p for p in done if p["market"] == mk]; t = summarize(v); d = model["base"][mk]["dk"]; n = d["n"] + t["bets"]
        roi = (d["n"] * d["roi"] + t["units"]) / n; se = np.sqrt((d["n"] * d["se"]) ** 2 + (t["bets"] * (t["se"] or 0)) ** 2) / n; z = roi / se
        verdict = "TESTING" if t["bets"] < r["track"] else "DROP" if t["roi"] <= 0 else "PASSED" if z >= POOLED_Z else "UNPROVEN"
        out[mk] = dict(verdict=verdict, tracker=t, small=summarize([p for p in v if p["bet"]["ev"] < .05]), big=summarize([p for p in v if p["bet"]["ev"] >= .05]),
                       held=summarize([p for p in v if p.get("ok")]), faded=summarize([p for p in v if not p.get("ok")]), track_min=r["track"], pooled=dict(bets=n, roi=roi, se=se, z=z), base=model["base"][mk])
    one = [p for p in done if not p.get("dup")]; out["total"] = dict(tracker=summarize(one), held=summarize([p for p in one if p.get("ok")]), faded=summarize([p for p in one if not p.get("ok")]), base=model["base"]["total"]); return out

def enter(log, x, bet, ts):
    """Lock a play into the tracker at this line and price."""
    x.update(bet=bet, logged=ts, counted=True, dup=any(o is not x and o.get("counted") and o["game_id"] == x["game_id"] and o["player_id"] == x["player_id"] for o in log.values()))

def upgrade(log, t):
    """One time: plays from before Dec 31, 2026 keep the record they already have (last price before tip, dropped if the edge faded)."""
    for x in log.values():
        if "wait" in x: continue
        x["wait"] = []
        if when(x) > t: continue                               # not started: the new rule applies
        if x["counted"] is None: x["counted"] = x.get("status") == "play"
        if x["counted"]: x["bet"] = x["last"]

def grade_log(log, p, today):
    games = set(p.game_id); ids = {x["game_id"] for x in log.values() if not x.get("result")}; act = {}; z = p[p.game_id.isin(ids)]
    for r in z.itertuples():
        for mk in RULES: act[(mk, r.game_id, r.pid)] = getattr(r, mk)
    on = set(zip(z.game_id, z.pid))
    for x in log.values():
        if x.get("result"): continue
        if x["game_id"] in games:
            if x["counted"] is None and x.get("tip"):          # unclear at tip-off: did the teammates play, as the projection assumed?
                sat = [n for i, n in x["wait"] if (x["game_id"], i) not in on]
                if sat: x.update(counted=False, why=f"{', '.join(sat)} sat")
                else: enter(log, x, x["last"], x["last"]["ts"])
            b = x.get("bet") or x["last"]; a = act.get((x["market"], x["game_id"], x["player_id"])); ln = b["line"]
            if a is None: x.update(result="V", profit=0.0, note="didn't play")
            else: res = "W" if a < ln else "V" if a == ln else "L"; x.update(result=res, actual=float(a), profit={"W": b["dec"] - 1, "V": 0.0, "L": -1.0}[res])
        elif (today - pd.Timestamp(x["date"]).date()).days > 6: x.update(result="V", profit=0.0, note="postponed / no box score", counted=bool(x["counted"]))

def discord(text):
    url = os.environ.get("DISCORD_WEBHOOK_URL")
    if not url: print("(no webhook set)\n" + text); return
    parts, cur = [], ""
    for ln in re.split(r"\n(?! )", text):                     # Discord allows 2,000 characters a message: split between plays
        if len(cur) + len(ln) > 1900: parts.append(cur); cur = ""
        cur += ("\n" if cur else "") + ln
    for m in parts + [cur]:
        try: urllib.request.urlopen(urllib.request.Request(url, json.dumps({"content": m}).encode(), {"Content-Type": "application/json", "User-Agent": "nba-props"}), timeout=20).read(); time.sleep(1)
        except Exception as e: print("Discord failed:", e)

def say(p):
    l = p["last"]; alt = " · ".join(f"U{a['line']:g} at {a['bet_at']}" for a in l["alts"])
    return (f"{'⏳' if p.get('status') == 'pending' else '📄'} **{p['name']} U{l['line']:g} {SHORT[p['market']]}** {l['price']} DK · {p['game']} {when(p).astimezone(CT):%-I:%M %p} CT\n"
            f"   EV {l['ev']:+.1%} · proj {l['mu']:.1f} · **{l['bet_at']} or better** · other lines: {alt}" + "".join(f"\n   ⚠ {f}" for f in p.get("flags", [])))

def main():
    t = now_utc(); today = t.astimezone(ET).date(); stamp = t.astimezone(CT).isoformat(timespec="minutes"); model = rd(DATA / "live_model.json", None)
    if not model: stop("data/live_model.json is missing. Upload the data folder from the zip.")
    p = M.load(); log, al = rd(LOG, {}), rd(ALERTS, dict(sent=[], final=[], recaps=[])); upgrade(log, t); grade_log(log, p, today); p = p[p.game_date < pd.Timestamp(today)]
    if not len(p[p.season >= CUR - 1]): stop("no recent box scores. Run the workflow again.")
    latest = p.game_date.max().date(); names = p.drop_duplicates("pid", keep="last").set_index("pid"); games = fetch_games(today); warn = []
    inj = fetch_injuries() if games else {}
    held = inj is None
    if held: warn.append("ESPN's injury report didn't load, so plays are on hold. Without it the model invents edges. The next run tries again.")
    injd = inj or {}; props = {g["id"]: two_way(g["items"]) for g in games}; T = rosters(p, games, inj, props, today); rows, miss = [], set()
    if len(T) and any(props.values()) and not held:
        P, _ = M.project(M.features(pd.concat([p, T], ignore_index=True).sort_values(["game_date", "game_id", "tm", "pid"]).reset_index(drop=True)), "A", [CUR], list(RULES))
        P = P[P.game_date == pd.Timestamp(today)].set_index(["market", "game_id", "pid"]); avg = p[p.season == CUR].groupby("pid").mp.apply(lambda x: x.tail(10).mean())
        quiet, shaky = {}, {}                                            # questionable regulars: if they sit, their teammates' projections change
        for r in T.itertuples():
            if injd.get(r.pid, ("",))[0] == "q" and avg.get(r.pid, 0) >= MAJOR: shaky.setdefault((r.game_id, r.tm), []).append((r.pid, r.player))
        for g in games:                                       # a regular with no props at all while his teammates have them may be a late scratch
            have = {z[3] for z in F.rows(0, 100, g["items"])}
            for tm in (g["home"], g["away"]):
                z = T[(T.game_id == g["id"]) & (T.tm == tm)]
                if z.pid.isin(have).sum() >= 5: quiet[(g["id"], tm)] = [(i, n) for i, n in zip(z.pid, z.player) if i not in have and i not in injd and avg.get(i, 0) >= 24]
        for g in games:
            for a, mk, ln, do, du, upd in props[g["id"]]:
                k = (mk, g["id"], a); nm = names.player.get(a)
                if injd.get(a, ("",))[0] == "out": continue
                if k not in P.index: miss.add(nm or f"player {a}"); continue      # new to his team, or under 8 career games
                x = P.loc[k]; r = price(mk, ln, do, du, float(x.mu), float(x["var"]), float(x.w), model["anchors"][mk])
                if not r: continue
                fl = ["He's questionable: confirm he's active"] if injd.get(a, ("",))[0] == "q" else []; mates = [z for z in shaky.get((g["id"], x.tm), []) if z[0] != a]; mute = quiet.get((g["id"], x.tm), [])
                if mates: fl.append(f"Waiting on teammate{'s' * (len(mates) > 1)}: {', '.join(n for _, n in mates)} (questionable)")
                if mute: fl.append(f"Waiting on teammate{'s' * (len(mute) > 1)}: {', '.join(n for _, n in mute)} (no DraftKings props posted, may be sitting)")
                rows.append(dict(r, key=f"{g['id']}:{mk}:{a}", game_id=g["id"], player_id=int(a), name=nm, market=mk, line=ln, dec=du, updated=upd, start=datetime.fromisoformat(g["start"].replace("Z", "+00:00")).isoformat(),
                                 team=AB[int(x.tm)], opp=AB[int(x.opp)], game=f"{AB[g['away']]} @ {AB[g['home']]}", flags=fl, wait=[[int(i), n] for i, n in mates + mute]))
    for r in rows:
        ok = RULES[r["market"]]["ev"] <= r["ev"] <= MAX_EV; r["started"] = when(r) <= t; key = r["key"]
        if r["started"] or (not ok and key not in log): continue
        snap = dict(ts=stamp, line=r["line"], dec=r["dec"], price=dec_to_american(r["dec"]), **{k: r[k] for k in ("ev", "mu", "p_under", "q_under", "bet_at", "alts", "updated")})
        x = log.setdefault(key, dict({k: r[k] for k in ("key", "game_id", "player_id", "name", "market", "team", "opp", "game")}, date=str(today), first=snap, result=None, counted=None))
        x["last"], x["ok"], x["flags"], x["start"], x["wait"] = snap, bool(ok), r["flags"], r["start"], r["wait"]
    live = {r["key"] for r in rows}
    for x in log.values():
        if x.get("result") or x.get("tip"): continue
        if when(x) <= t:                                       # tip-off: logged plays are in; pending ones wait for the box score
            if x["counted"] is None: x.update(dict(tip=True) if x.get("ok") else dict(counted=False))
        elif x["key"] not in live and not held: x["ok"] = False     # prop pulled, or he was ruled out
    opn = sorted([x for x in log.values() if x["date"] == str(today) and when(x) > t], key=lambda x: -x["last"]["ev"]); new, pend, conf = [], [], []
    for x in opn:
        if not x["counted"] and x["ok"] and x["key"] in live and not x["wait"]:
            enter(log, x, x["last"], stamp); (conf if x["key"] in al["sent"] else new).append(x)
        x["status"] = "play" if x["counted"] else "pending" if x["ok"] else "faded"
        if x["status"] == "pending" and x["key"] not in al["sent"]: pend.append(x)
    st = status(log, model); plays = [x for x in opn if x["status"] == "play"]
    if new: discord("**New NBA props: logged** (paper, unders)\n" + "\n".join(map(say, new)))
    if conf: discord("**Teammate news is in: logged** (paper)\n" + "\n".join(map(say, conf)))
    if pend: discord("**Pending NBA props: not logged yet** (paper)\n" + "\n".join(map(say, pend)))
    al["sent"] += [x["key"] for x in new + pend]
    soon = [] if held else [x for x in opn if x["key"] in al["sent"] and x["key"] not in al["final"] and when(x) - t <= timedelta(minutes=75) and x not in new + conf + pend]
    gone = lambda x: f"⛔ {x['name']} U{(x.get('bet') or x['first'])['line']:g} {SHORT[x['market']]}: edge is gone, don't bet it now ({'stays in the tracker' if x['counted'] else 'not logged'})"
    if soon: discord("**Final prices before tip-off** (paper)\n" + "\n".join(say(x) if x["ok"] else gone(x) for x in soon)); al["final"] += [x["key"] for x in soon]
    y = str(today - timedelta(days=1)); yd = [x for x in log.values() if x["date"] == y and x["counted"]]
    if yd and y not in al["recaps"] and all(x.get("result") for x in yd):
        z = summarize([x for x in yd if not x.get("dup")]); a = st["total"]["tracker"]
        discord(f"**NBA props recap {y}** (paper): {z['w']}-{z['l']}, {z['units']:+.2f}u\n" + "\n".join(f"{dict(W='✅', L='❌', V='➖')[x['result']]} {x['name']} U{x['bet']['line']:g} {SHORT[x['market']]} {x['bet']['price']}: {x.get('note') or format(x['actual'], 'g')}" for x in yd)
                + f"\nTracker: {a['w']}-{a['l']}, {a['units']:+.2f}u"); al["recaps"].append(y)
    if (today - latest).days > STALE_DAYS and games: warn.append(f"Box scores stop at {latest}. Projections may be stale.")
    if games and not rows and not held and any(datetime.fromisoformat(g["start"].replace("Z", "+00:00")) > t for g in games): warn.append("DraftKings hasn't posted these props yet.")
    mon = {}
    for x in log.values():
        if x.get("counted") and x.get("result") and not x.get("dup"): mon.setdefault(x["date"][:7], []).append(x)
    outs = sorted(names.player[i] for i, (s, _) in injd.items() if s == "out" and i in names.index and any(names.tm[i] in (g["home"], g["away"]) for g in games) and p[p.pid == i].mp.tail(10).mean() >= 20)
    wr(LOG, log); wr(ALERTS, {k: v[-2000:] for k, v in al.items()})
    wr(SITE, dict(updated=stamp, today=str(today), box_latest=str(latest), warnings=warn, unmatched=sorted(miss), rules=RULES, label=LABEL, short=SHORT, z_min=POOLED_Z, status=st, model_month=model["month"], anchors=model["anchors"], out=outs,
        games=[dict(id=g["id"], start=g["start"], away=AB[g["away"]], home=AB[g["home"]]) for g in games], props=sorted(rows, key=lambda r: -r["ev"]), plays=sorted(log.values(), key=lambda x: (x["date"], x["start"]), reverse=True)[:800], monthly={m: summarize(v) for m, v in sorted(mon.items())}))
    left = [m for m in ((datetime.fromisoformat(g["start"].replace("Z", "+00:00")) - t).total_seconds() / 60 for g in games) if m > 0]
    aim = [m - k for m in left for k in (70, 40, 15, 3) if m - k >= 5]      # minutes until the next useful check; 0 = nothing within 12 hours
    (DATA / "next_check.txt").write_text(str(0 if not left or min(left) > 720 else int(min([60 if min(left) > 360 else 30] + aim))))
    print(f"{len(games)} games | {len(rows)} props priced | {len(plays)} plays | new {len(new)} | out {len(outs)} | unmatched {sorted(miss)[:8]} | box to {latest}")
if __name__ == "__main__": main()
