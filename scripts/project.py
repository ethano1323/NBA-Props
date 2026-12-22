"""Pre-game NBA projection for every player-game, earlier games only -> data/projections.parquet
minutes model -> per-minute rates x opponent x pace x teammates out -> expected count + spread. Each season is fitted on EARLIER seasons."""
import numpy as np, pandas as pd
from common import *
BASE=["pts","reb","ast","tpm","stl","blk","tov"]
COMBO=dict(pa=["pts","ast"],pr=["pts","reb"],ra=["reb","ast"],pra=["pts","reb","ast"],sb=["stl","blk"]); MK=BASE+list(COMBO)
AUX=["fga","fta","tpa"]
def dec(df,by,cols,hl):
    d=.5**(1/hl); X=df[cols].to_numpy(float); out=np.zeros_like(X)
    for ix in df.groupby(by,sort=False).indices.values():
        s=np.zeros(len(cols))
        for i in ix: out[i]=s; s=s*d+X[i]
    return out
def load():
    a=[]
    for y in SEASONS:
        if not (BOX/f"p{y}.parquet").exists(): continue
        p=pd.read_parquet(BOX/f"p{y}.parquet"); p=p[(p.team_id<=30)&(p.opponent_team_id<=30)&p.athlete_id.notna()&p.season_type.isin([2,3,5])]
        a.append(p)
    p=pd.concat(a).rename(columns=dict(points="pts",rebounds="reb",assists="ast",three_point_field_goals_made="tpm",steals="stl",blocks="blk",turnovers="tov",
        field_goals_attempted="fga",free_throws_attempted="fta",three_point_field_goals_attempted="tpa",offensive_rebounds="orb",minutes="mp",athlete_id="pid",athlete_display_name="player",team_id="tm",opponent_team_id="opp"))
    p["pid"]=p.pid.astype("int64"); p["home"]=(p.home_away=="home").astype(int); p["game_date"]=pd.to_datetime(p.game_date)
    p["pos"]=p.athlete_position_abbreviation.fillna("F").str[-1].where(lambda s:s.isin(["G","F","C"]),"F")
    keep=["game_id","season","season_type","game_date","pid","player","tm","opp","home","pos","mp","starter","team_score","opponent_team_score","orb"]+BASE+AUX
    p=p[keep].drop_duplicates(["game_id","pid"]); p=p[p.mp>0].copy()
    for k,v in COMBO.items(): p[k]=p[v].sum(axis=1)
    return p.sort_values(["game_date","game_id","tm","pid"]).reset_index(drop=True)
def absences(p):
    """minutes / points / rebounds / assists of rotation players who are missing, per team-game. A = tonight, P = as of the previous game"""
    st={}; prev={}; rows=[]; lam=.5**(1/8)
    for (d,g,t,se),z in p.groupby(["game_date","game_id","tm","season"],sort=True):
        s=st.setdefault((t,se),{}); k=st.setdefault((t,se,"n"),[0]); k[0]+=1
        on=set(z.pid); a=np.zeros(4)
        for q,v in s.items():
            if q not in on and k[0]-v[5]<=25 and v[4]>=2: 
                m=v[:4]/v[4]
                if m[0]>=12: a+=m
        rows.append((g,t,*a,*prev.get((t,se),np.zeros(4)))); prev[(t,se)]=a
        for r in z[["pid","mp","pts","reb","ast"]].to_numpy(float):
            v=s.setdefault(int(r[0]),np.zeros(6)); v[:4]=v[:4]*lam+r[1:]; v[4]=v[4]*lam+1; v[5]=k[0]
        # a traded player stops counting for his old team
        for q in on:
            for (key) in [x for x in st if len(x)==2 and x[1]==se and x[0]!=t and q in st[x]]: st[key].pop(q)
    c=[a+b for a in "AP" for b in ("mp","pts","reb","ast")]
    return pd.DataFrame(rows,columns=["game_id","tm"]+c)
def features(p):
    p=p.copy(); T=p.groupby(["game_id","game_date","season","tm","opp","home"]).agg(**{c:(c,"sum") for c in MK+AUX+["orb"]},pf=("team_score","first"),pa_=("opponent_team_score","first"),tmin=("mp","sum")).reset_index().sort_values(["game_date","game_id","tm"]).reset_index(drop=True)
    T["reg"]=T.tmin/240; T["poss"]=(T.fga+.44*T.fta-T.orb+T.tov)/T.reg
    T["rest"]=T.groupby(["tm","season"]).game_date.diff().dt.days.fillna(4).clip(1,5); T["b2b"]=(T.rest==1).astype(int); T["n"]=1; T["mar"]=(T.pf-T.pa_)
    lg=T.groupby("game_date")[["poss"]+MK].agg("sum").join(T.groupby("game_date").size().rename("n")); e=lg.ewm(halflife=20).mean(); L=e[["poss"]+MK].div(e.n,axis=0).shift(1).bfill()
    T=T.join(L.add_prefix("lg_"),on="game_date"); T["key"]=T.tm*10000+T.season
    T["rp"]=T.poss/T.lg_poss; T["wm"]=T.mar
    q=dec(T,"key",["rp","wm","n"],20); T["tpace"]=(q[:,0]+6)/(q[:,2]+6); T["rate"]=q[:,1]/(q[:,2]+6)
    o=T[["game_id","tm","tpace","rate","b2b"]].rename(columns=dict(tm="opp",tpace="opace",rate="orate",b2b="ob2b")); T=T.merge(o,on=["game_id","opp"])
    T["pace"]=np.log(T.tpace*T.opace); T["exm"]=T.rate-T.orate+2.3*(2*T.home-1)*(1); 
    p=p.merge(T[["game_id","tm","rest","b2b","ob2b","pace","exm"]+["lg_"+c for c in MK]],on=["game_id","tm"])
    # opponent allowed per 48 player-minutes to each position vs. what those players normally do is approximated by league position rate
    p["n"]=1; p["key"]=p.pid
    Lg=dec(p,"key",MK+AUX+["mp","n"],45); S=dec(p,"key",MK+AUX+["mp","n"],8)
    c=MK+AUX; im,inn=len(c),len(c)+1; pr=p[p.season==2021].groupby("pos")[c+["mp"]].sum(); pr=pr[c].div(pr.mp,axis=0)
    K=dict(pts=150,reb=150,ast=150,tpm=400,stl=700,blk=400,tov=300,pa=150,pr=150,ra=150,pra=120,sb=500,fga=120,fta=250,tpa=150)
    for i,x in enumerate(c):
        b=p.pos.map(pr[x]).to_numpy(); l=(Lg[:,i]+K[x]*b)/(Lg[:,im]+K[x]); s=(S[:,i]+K[x]*l)/(S[:,im]+K[x]); p["l_"+x]=np.log(l); p["f_"+x]=np.log(s/l)
    p["exp0"]=p.mp   # allowed by position: actual / player-expected at actual minutes
    al=p[["game_id","game_date","opp","season","pos"]].copy()
    for x in MK: al["a"+x]=p[x]; al["e"+x]=np.exp(p["l_"+x]+.7*p["f_"+x])*p.mp
    al=al.groupby(["game_id","game_date","opp","season","pos"]).sum().reset_index().sort_values(["game_date","game_id"]).reset_index(drop=True)
    al["k"]=al.opp.astype(str)+al.pos+al.season.astype(str); q=dec(al,"k",["a"+x for x in MK]+["e"+x for x in MK],25); al["kk"]=al.opp.astype(str)+al.season.astype(str)
    te=al.groupby(["game_id","game_date","opp","season"])[["a"+x for x in MK]+["e"+x for x in MK]].sum().reset_index().sort_values(["game_date","game_id"]).reset_index(drop=True); te["k"]=te.opp.astype(str)+te.season.astype(str)
    q2=dec(te,"k",["a"+x for x in MK]+["e"+x for x in MK],25); n=len(MK)
    for i,x in enumerate(MK):
        m=al["e"+x][al["e"+x]>0].mean(); al["op_"+x]=np.log((q[:,i]+8*m)/(q[:,n+i]+8*m)); m=te["e"+x][te["e"+x]>0].mean(); te["ot_"+x]=np.log((q2[:,i]+6*m)/(q2[:,n+i]+6*m))
    p=p.merge(al[["game_id","opp","pos"]+["op_"+x for x in MK]],on=["game_id","opp","pos"]).merge(te[["game_id","opp"]+["ot_"+x for x in MK]],on=["game_id","opp"])
    p=p.merge(absences(p),on=["game_id","tm"]).sort_values(["game_date","game_id","tm","pid"]).reset_index(drop=True)
    p["st"]=p.starter.astype(float)
    for h in (3,10,40):
        q=dec(p,"pid",["mp","n","st"],h); p[f"m{h}"]=(q[:,0]+18*.3)/(q[:,1]+.3); p[f"s{h}"]=q[:,2]/(q[:,1]+.3)
    p["ps"]=p.pid*10000+p.season; p["gps"]=p.groupby("ps").cumcount(); p["gp"]=p.groupby("pid").cumcount()
    p["lay"]=(p.groupby("ps").game_date.diff().dt.days.fillna(4)-3).clip(0,25); p["new"]=1/(1+p.gps); p["po"]=(p.season_type==3).astype(int); p["blow"]=p.exm.abs()
    q=dec(p,"ps",["Amp","Apts","Areb","Aast","n"],10)
    for i,x in enumerate(["mp","pts","reb","ast"]):
        for v in "AP": p[f"d{v}{x}"]=p[v+x]-(q[:,i]+p[v+x]*.5)/(q[:,4]+.5)
    p["lts"]=p.l_pts-np.log(np.exp(p.l_fga)+.44*np.exp(p.l_fta)); p["usg"]=np.log(np.exp(p.l_fga+p.f_fga)+.44*np.exp(p.l_fta+p.f_fta)); p["tpr"]=p.l_tpm-p.l_tpa; p["tpv"]=p.l_tpa+p.f_tpa
    return p
def pois(X,y,ridge=3.):
    mu,sd=X.mean(0),X.std(0)+1e-9; Z=np.c_[np.ones(len(X)),(X-mu)/sd]; b=np.zeros(Z.shape[1]); b[0]=np.log(y.mean()); G=np.eye(len(b))*ridge; G[0,0]=0
    for _ in range(40):
        m=np.exp(Z@b); s=np.linalg.solve((Z*m[:,None]).T@Z+G,Z.T@(y-m)-G@b); b+=s
        if abs(s).max()<1e-8: break
    return (lambda Q:np.exp(np.c_[np.ones(len(Q)),(Q-mu)/sd]@b)), b
def project(p,v,years,markets=MK):
    d=p[(p.gp>=8)].copy(); out=[]; info={}; mfit={}
    d["lowm"]=np.maximum(0,20-d.m10)
    mf=["m3","m10","m40","s3","s10","s40",f"d{v}mp","dx","dy","b2b","rest","exm","blow","bs","lay","new","po","pom"]
    d["dx"]=d[f"d{v}mp"]*d.s3; d["dy"]=d[f"d{v}mp"]*(d.m10<20); d["bs"]=d.blow*d.m10; d["pom"]=d.po*(d.m10-20)
    for y in years:
        tr,te=(d.season<y)&(d.season>2021),d.season==y
        X=np.c_[np.ones(len(d)),d[mf].to_numpy(float)]; b=np.linalg.solve(X[tr].T@X[tr]+np.eye(X.shape[1]),X[tr].T@d.mp[tr]); em=np.clip(X@b,3,42); d["lem"]=np.log(em); d["lem2"]=np.log(em)**2; info[f"min_{y}"]=(abs(d.mp-em)[te].mean(),abs(d.mp-d.m10)[te].mean())
        d["dv"]=d[f"d{v}mp"]/48
        if not te.any(): continue
        for x in markets:
            f=["lem","lem2","l_"+x,"f_"+x,"op_"+x,"ot_"+x,"lgx","pace","home","b2b","ob2b","exm","dv","dvs","pc","pg","po"]
            d["lgx"]=np.log(d["lg_"+x]); d["pc"]=(d.pos=="C")*1.; d["pg"]=(d.pos=="G")*1.
            src={"pts":"pts","tpm":"pts","tov":"ast","ast":"ast","pa":"pts","pr":"pts","pra":"pts","reb":"reb","ra":"reb"}.get(x,"mp"); d["dvs"]=d[f"d{v}{src}"]/20
            if x in("pts","pa","pr","pra","tov"): f+=["usg","lts"]
            if x=="tpm": f+=["tpr","tpv"]
            Xa=d[f].to_numpy(float); g,b=pois(Xa[tr],d[x][tr].to_numpy(float)); mt,mu=g(Xa[tr]),g(Xa[te]); yt=d[x][tr].to_numpy(float)
            # spread: variance = a*mu + c*mu^2, fitted on earlier seasons
            W=np.c_[mt,mt**2]; w=1/(mt+.15*mt**2)**2; r=(yt-mt)**2; c=np.linalg.solve((W*w[:,None]).T@W,(W*w[:,None]).T@r)
            z=d[te][["game_id","game_date","season","season_type","tm","opp","pid","player","pos","mp"]].copy(); z["emin"]=em[te]; z["market"]=x; z["mu"]=mu; vf=lambda q:np.maximum(c[0]*q+c[1]*q**2,1.02*q); z["var"]=vf(mu); z["w"]=fit_w(mt[mt>np.quantile(mt,.4)],vf(mt[mt>np.quantile(mt,.4)]),yt[mt>np.quantile(mt,.4)]); z["actual"]=d[x][te].to_numpy(float); z["avg"]=np.exp(d["l_"+x][te])*d.m10[te]
            z["l10"]=np.exp(d["l_"+x][te]+d["f_"+x][te])*d.m10[te]; out.append(z)
            if y==2026: info[x]=dict(zip(f,b[1:].round(3)))
    return pd.concat(out).reset_index(drop=True),info
def fit_w(mu,var,y):
    g=np.linspace(0,1,21); L=np.zeros(21); 
    for k in (.85,1.,1.15):
        ln=np.floor(mu*k)+.5; o1,_=probs(mu,var,ln,1.); o0,_=probs(mu,var,ln,0.); t=y>ln
        for i,w in enumerate(g): q=np.clip(w*o1+(1-w)*o0,1e-4,1-1e-4); L[i]-=np.where(t,np.log(q),np.log(1-q)).mean()
    return g[L.argmin()]
def run(markets=MK, years=None):
    p = features(load()); P, info = project(p, "A", years or [y for y in SEASONS if y >= 2024], markets); return P, info
if __name__ == "__main__":
    P, info = run(); P.to_parquet(DATA / "projections.parquet", index=False)
    q = P[P.emin >= 18]; print(f"projections {len(P):,}"); print(q.assign(err=abs(q.actual - q.mu), ten_game_avg=abs(q.actual - q.l10)).groupby("market")[["mu", "actual", "err", "ten_game_avg"]].mean().round(3).to_string())
