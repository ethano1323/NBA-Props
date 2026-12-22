"""Monthly: grade every archived ESPN price, refit the anchors, refresh the report -> data/live_model.json, reports/props_report.md
Anchored chance = the no-vig line moved toward the model, with a weight learned ONLY from earlier months."""
import json
import pandas as pd
from common import *
ALL = {1: "pts", 2: "ast", 3: "reb", 4: "tpm", 5: "stl", 6: "blk", 7: "tov", 87: "pa", 88: "pr", 89: "ra", 90: "pra", 91: "sb"}
K = ["game_id", "provider", "athlete_id", "market", "line"]

def pairs(A):
    """raw ESPN rows -> one two-way line per player and market: the latest-stamped pair, then the one closest to 50/50"""
    T = A[A.type_id.isin(ALL) & A.line.notna()].copy(); T["market"] = T.type_id.map(ALL)
    T["d"] = T.price.map({p: american_to_dec(p) for p in T.price.unique()}); T = T[T.d.notna()]; T["ts"] = pd.to_datetime(T.updated, utc=True, errors="coerce")
    e = T[(T.provider == 58) & (T.side != "")].sort_values("updated").drop_duplicates(K + ["side"], keep="last"); parts = []
    parts.append(e[e.side == "o"].set_index(K)[["d", "ts"]].join(e[e.side == "u"].set_index(K)[["d", "ts"]], rsuffix="_u", how="inner"))
    k = T[T.provider == 100].sort_values(["game_id", "ord"]); k["i"] = k.groupby(K).cumcount(); k = k[k.groupby(K).i.transform("size") == 2]      # DraftKings: over is listed first
    parts.append(k[k.i == 0].set_index(K)[["d", "ts"]].join(k[k.i == 1].set_index(K)[["d", "ts"]], rsuffix="_u"))
    B = pd.concat([x.reset_index() for x in parts]).rename(columns=dict(d="dec_over", d_u="dec_under", athlete_id="pid")); B["ts"] = B[["ts", "ts_u"]].max(axis=1)
    B["hold"] = 1 / B.dec_over + 1 / B.dec_under; B["q"] = 1 / B.dec_over / B.hold; B["bal"] = abs(B.q - .5)
    B = B.sort_values(["ts", "bal"], ascending=[False, True]).drop_duplicates(["game_id", "provider", "pid", "market"])
    return B[B.hold.between(*HOLD) & B.q.between(*QRANGE)]

def fit_anchor(q, pm, y):                            # logit p = logit q + shift + w * (logit model - logit q), shrunk toward the line
    lq = logit(q); x = np.c_[np.ones(len(q)), logit(pm) - lq]; b = np.zeros(2); R = np.diag([1 / .10 ** 2, 1 / .30 ** 2])
    for _ in range(30):
        p = sigmoid(lq + x @ b); s = np.linalg.solve((x * (p * (1 - p))[:, None]).T @ x + R, x.T @ (y - p) - R @ b); b += s
        if abs(s).max() < 1e-8: break
    b[1] = np.clip(b[1], 0, 1); return b

def grade(B, P):
    X = B.merge(P, on=["game_id", "pid", "market"]).reset_index(drop=True)
    po, pu = probs(X.mu.to_numpy(), X["var"].to_numpy(), X.line.to_numpy(), X.w.to_numpy()); X["pm"] = np.clip(po / (po + pu), .01, .99)
    X["push"] = np.where(X.line % 1 == 0, np.clip(1 - po - pu, 0, .5), 0); X["y"] = np.where(X.actual == X.line, np.nan, (X.actual > X.line) * 1.)
    X["month"] = X.game_date.dt.strftime("%Y-%m"); X["pa"] = np.nan
    for _, z in X.groupby("market"):
        for mo in sorted(z.month.unique()):
            t = z[(z.month < mo) & z.y.notna()]
            if len(t) < WARMUP: continue
            b = fit_anchor(t.q.to_numpy(), t.pm.to_numpy(), t.y.to_numpy()); i = z.index[z.month == mo]; lq = logit(X.q[i])
            X.loc[i, "pa"] = sigmoid(lq + b[0] + b[1] * (logit(X.pm[i]) - lq))
    X["ev"] = (1 - X["push"]) * ((1 - X.pa) * X.dec_under - 1); X["pl"] = np.where(X.y.isna(), 0., np.where(X.y == 0, X.dec_under - 1, -1.))
    return X

def stats(z):
    n = len(z)
    if not n: return dict(n=0, roi=None, se=None, z=None)
    t = z.groupby("game_id").pl.agg(["sum", "size"]); roi = z.pl.mean(); se = np.sqrt(((t["sum"] - roi * t["size"]) ** 2).sum()) / n        # props in one game move together
    return dict(n=n, roi=roi, se=se, z=roi / se if se > 0 else 0)
split = lambda z: dict(all=stats(z), espnbet=stats(z[z.provider == 58]), dk=stats(z[z.provider == 100]))
one_each = lambda z: z.sort_values("ev", ascending=False).drop_duplicates(["game_id", "pid"])

if __name__ == "__main__":
    files = sorted(DATA.glob("raw_*.parquet"))
    if not files: stop("no prices in data/raw_*.parquet. Run 'Collect NBA props' first.")
    P = pd.read_parquet(DATA / "projections.parquet"); X = grade(pairs(pd.concat([pd.read_parquet(f) for f in files])), P)
    month = now_utc().strftime("%Y-%m"); anchors, base, plays = {}, {}, []
    for mk, r in RULES.items():
        t = X[(X.market == mk) & X.y.notna() & (X.month < month)]; anchors[mk] = [float(v) for v in fit_anchor(t.q.to_numpy(), t.pm.to_numpy(), t.y.to_numpy())]
        z = X[(X.market == mk) & X.ev.between(r["ev"], MAX_EV) & (X.game_date < LAUNCH)]; plays.append(z)
        base[mk] = dict(split(z), small=split(z[z.ev < .05]), big=split(z[z.ev >= .05]))
    C = one_each(pd.concat(plays)); base["total"] = split(C)
    (DATA / "live_model.json").write_text(json.dumps(dict(month=month, anchors=anchors, base=base), indent=1, default=float))
    cell = lambda s: "–" if not s["n"] else f"{100 * s['roi']:+.1f}% ± {100 * s['se']:.1f} ({s['n']:,})"; o = ["# NBA props: unders backtest", "",
        f"Prices {X.game_date.min():%b %d, %Y} to {X.game_date.max():%b %d, %Y}, {X.game_id.nunique():,} games, {len(X):,} graded props. 1u at ESPN's last price. Refreshed on the 1st of each month.", "", "## The three tracked markets (bets before the tracker started)", ""]
    o += [pd.DataFrame([[LABEL.get(m, "All three, one per player"), cell(b["all"]), cell(b["espnbet"]), cell(b["dk"])] for m, b in base.items()], columns=["Under, EV 3%+", "All", "ESPN BET", "DraftKings"]).to_markdown(index=False, disable_numparse=True), "", "## Every market, unders, all dates", ""]
    o += [pd.DataFrame([[m, f"EV {int(100 * c)}%+", cell(stats(b)), cell(stats(b[b.provider == 58])), cell(stats(b[b.provider == 100]))] for m, z in X.groupby("market") for c in (.03, .05, .08) for b in [z[z.ev.between(c, MAX_EV)]] if len(b) >= 30], columns=["Market", "Rule", "All", "ESPN BET", "DraftKings"]).to_markdown(index=False, disable_numparse=True)]
    (REPORTS / "props_report.md").write_text("\n".join(o)); print("\n".join(o)); print("anchors", anchors)
