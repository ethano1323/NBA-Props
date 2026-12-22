"""Shared settings and helpers."""
import datetime as dt, os, sys
from pathlib import Path
import numpy as np
from scipy.stats import nbinom, norm
ROOT = Path(__file__).resolve().parents[1]
DATA, BOX, REPORTS = ROOT / "data", ROOT / "data" / "box", ROOT / "reports"
for p in (DATA, BOX, REPORTS): p.mkdir(parents=True, exist_ok=True)

def now_utc():
    f = os.environ.get("PROPS_NOW")                 # testing: pretend it is this time (ISO, UTC)
    return dt.datetime.fromisoformat(f) if f else dt.datetime.now(dt.timezone.utc)
CUR = now_utc().year + (now_utc().month >= 8)       # 2027 = 2026-27
SEASONS = list(range(2021, CUR + 1))
LAUNCH = "2026-12-22"                               # first day of the tracker; backtest bets before it form the starting record
# Unders only, frozen Dec 21, 2026. ev = lowest edge that counts as a play, track = plays before the market is judged
RULES = {"blk": dict(ev=.03, track=100), "pr": dict(ev=.03, track=50), "tpm": dict(ev=.03, track=50)}
LABEL = {"blk": "Blocks", "pr": "Points + rebounds", "tpm": "Threes"}
SHORT = {"blk": "blocks", "pr": "pts + reb", "tpm": "threes"}
TYPES = {6: "blk", 88: "pr", 4: "tpm"}              # ESPN prop type ids
MAX_EV = .40                                        # anything bigger is treated as a bad price
HOLD, QRANGE, WARMUP = (1.0, 1.2), (.08, .92), 700

def stop(msg):
    print(f"::error::STOPPED: {msg}"); sys.exit(1)

def american_to_dec(s):
    s = str(s if s is not None else "").strip().lower()
    if s in ("even", "ev"): return 2.0
    try: v = float(s)
    except ValueError: return np.nan
    return np.nan if abs(v) < 100 else 1 + v / 100 if v > 0 else 1 + 100 / -v

def dec_to_american(d):
    return f"+{round((d - 1) * 100)}" if d >= 2 else f"-{round(100 / (d - 1))}"

logit = lambda p: np.log(p / (1 - p))
sigmoid = lambda x: 1 / (1 + np.exp(-x))

def probs(mu, var, line, w=1.0):
    """P(over), P(under). w = weight on a skewed count curve vs. a bell curve, learned on earlier seasons."""
    fl = np.floor(line); whole = (line % 1 == 0)
    a = np.maximum((var - mu) / mu ** 2, 1e-4); r, pp = 1 / a, 1 / (1 + a * mu); sd = np.sqrt(var)
    return (w * nbinom.sf(fl, r, pp) + (1 - w) * norm.sf((fl + .5 - mu) / sd),
            w * nbinom.cdf(fl - whole, r, pp) + (1 - w) * norm.cdf((fl - whole + .5 - mu) / sd))
