"""Step 1: NBA box scores (free, sportsdataverse-data) -> data/box/pYYYY.parquet. Finished seasons are downloaded once."""
import os, shutil, time
import requests
from common import *
URL = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/espn_nba_player_boxscores/player_box_{}.parquet"
def get(y):
    out = BOX / f"p{y}.parquet"
    if os.environ.get("BOX_LOCAL_DIR"): shutil.copy(f"{os.environ['BOX_LOCAL_DIR']}/p{y}.parquet", out); return
    if y < CUR and out.exists(): return
    code = None
    for k in range(4):
        try:
            r = requests.get(URL.format(y), timeout=90); code = r.status_code
            if r.ok and len(r.content) > 2000: out.write_bytes(r.content); return
        except requests.RequestException: pass
        time.sleep(3 * (k + 1))
    if y == CUR and code == 404: print(f"no box scores for {y} yet"); return      # before opening night
    stop(f"could not download box scores for {y}. Run the workflow again.")
if __name__ == "__main__":
    for y in SEASONS: get(y)
    print("box scores:", ", ".join(p.stem[1:] for p in sorted(BOX.glob("p*.parquet"))))
