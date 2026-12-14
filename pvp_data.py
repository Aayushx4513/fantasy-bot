#!/usr/bin/env python3
"""Build pvp_players.json from cricsheet ball-by-ball data.
Usage: python pvp_data.py [--dir ~/pvp_data] [--out pvp_players.json]
Downloads the 4 zips (and people.csv) into --dir if missing."""
import os, sys, io, json, zipfile, csv, datetime, argparse, urllib.request
from collections import defaultdict, Counter

BASE = "https://cricsheet.org/downloads/"
ZIPS = {"IPL": "ipl_json.zip", "T20I": "t20s_json.zip", "ODI": "odis_json.zip", "TEST": "tests_json.zip"}
FULL = {"India","Australia","England","South Africa","New Zealand","Pakistan","Sri Lanka",
        "Bangladesh","West Indies","Afghanistan","Ireland","Zimbabwe"}
CFG = {  # active_days, min_matches, half_life_yrs, min_bat_balls, min_bowl_balls, pool_size, kind
    "IPL":  dict(act=800, minm=5, hl=1.5, bb=60,  wb=90,  n=160, k="T"),
    "T20I": dict(act=730, minm=5, hl=1.5, bb=60,  wb=90,  n=120, k="T"),
    "ODI":  dict(act=900, minm=5, hl=2.0, bb=120, wb=180, n=120, k="O"),
    "TEST": dict(act=900, minm=4, hl=2.5, bb=250, wb=400, n=110, k="X"),
}
BAD_KINDS = {"run out","retired hurt","retired out","obstructing the field"}

def fetch(url, path):
    if os.path.exists(path): return True
    try:
        print("downloading", url); urllib.request.urlretrieve(url, path); return True
    except Exception as e:
        print("  failed:", e); return False

def pct_rank(vals):          # vals: {pid: x} higher=better -> {pid: 0..1}
    items = sorted(vals.items(), key=lambda kv: kv[1]); n = len(items)
    return {pid: (i / (n - 1) if n > 1 else 0.5) for i, (pid, _) in enumerate(items)}

def load(zpath, gender="male"):
    with zipfile.ZipFile(zpath) as z:
        for nm in z.namelist():
            if not nm.endswith(".json"): continue
            try: d = json.loads(z.read(nm))
            except Exception: continue
            if d.get("info", {}).get("gender") != gender: continue
            yield d

def process(zpath, fmt, now0=None):
    """-> matches list of (date, per-player dict) so we can weight after finding 'now'."""
    out = []; country = defaultdict(Counter)
    for d in load(zpath):
        info = d["info"]; reg = info.get("people", info.get("registry", {}).get("people", {}))
        if not reg: reg = d["info"].get("registry", {}).get("people", {})
        try: date = datetime.date.fromisoformat(info["dates"][0])
        except Exception: continue
        P = defaultdict(lambda: dict(bf=0, br=0, dis=0, bl=0, rc=0, wk=0, st=0))
        for team, names in info.get("players", {}).items():
            for nm in names:
                pid = reg.get(nm)
                if pid:
                    P[pid]; country[pid][team] += 1
        for inn in d.get("innings", []):
            for ov in inn.get("overs", []):
                for dl in ov.get("deliveries", []):
                    ex = dl.get("extras", {}); r = dl["runs"]
                    b = reg.get(dl["batter"]); w = reg.get(dl["bowler"])
                    if b:
                        if "wides" not in ex: P[b]["bf"] += 1
                        P[b]["br"] += r["batter"]
                    if w:
                        if "wides" not in ex and "noballs" not in ex: P[w]["bl"] += 1
                        P[w]["rc"] += r["batter"] + ex.get("wides", 0) + ex.get("noballs", 0)
                    for wk in dl.get("wickets", []):
                        po = reg.get(wk["player_out"])
                        if po: P[po]["dis"] += 1
                        if w and wk["kind"] not in BAD_KINDS: P[w]["wk"] += 1
                        if wk["kind"] == "stumped":
                            for f in wk.get("fielders", []):
                                k = reg.get(f.get("name"))
                                if k: P[k]["st"] += 1
        out.append((date, dict(P)))
    return out, country

def build(fmt, matches):
    c = CFG[fmt]; now = max(m[0] for m in matches)
    S = defaultdict(lambda: dict(bf=0., br=0., dis=0., bl=0., rc=0., wk=0., m=0, recent=0, st=0))
    for date, P in matches:
        age = (now - date).days
        if age > 365 * 4: continue
        w = 0.5 ** (age / 365.0 / c["hl"])
        for pid, s in P.items():
            t = S[pid]; t["m"] += 1
            if age <= c["act"]: t["recent"] += 1
            for k in ("bf", "br", "dis", "bl", "rc", "wk"): t[k] += s[k] * w
            t["st"] += s["st"]
    S = {p: s for p, s in S.items() if s["recent"] >= c["minm"]}
    if not S: return [], now
    tb = sum(s["br"] for s in S.values()); td = sum(s["dis"] for s in S.values()); tf = sum(s["bf"] for s in S.values())
    pavg = tb / max(td, 1); psr = 100 * tb / max(tf, 1)
    tw = sum(s["wk"] for s in S.values()); tr = sum(s["rc"] for s in S.values()); tl = sum(s["bl"] for s in S.values())
    pbavg = tr / max(tw, 1); pecon = 6 * tr / max(tl, 1)
    batraw, bowlraw = {}, {}
    for p, s in S.items():
        if s["bf"] >= c["bb"] * 0.5:
            avg = (s["br"] + 5 * pavg) / (s["dis"] + 5); sr = (s["br"] + 60 * psr / 100) * 100 / (s["bf"] + 60)
            batraw[p] = avg * sr / 100 if c["k"] != "X" else avg
        if s["bl"] >= c["wb"] * 0.5:
            avg = (s["rc"] + 5 * pbavg) / (s["wk"] + 5); econ = 6 * (s["rc"] + 30 * pecon / 6) / (s["bl"] + 30)
            bowlraw[p] = -(econ * 0.5 + avg / 4.0) if c["k"] == "T" else (-(econ * 0.5 + avg / 5.0) if c["k"] == "O" else -(avg * 0.8 + econ * 4))
    bp, wp = pct_rank(batraw), pct_rank(bowlraw)
    res = {}
    for p, s in S.items():
        bat = round(35 + 63 * bp[p]) if p in bp and s["bf"] >= c["bb"] else (round(25 + 20 * bp[p]) if p in bp else 12)
        bowl = round(35 + 63 * wp[p]) if p in wp and s["bl"] >= c["wb"] else (round(25 + 20 * wp[p]) if p in wp else 8)
        isbowl = p in wp and s["bl"] >= c["wb"] and bowl >= 50
        isbat = p in bp and s["bf"] >= c["bb"] and bat >= 50
        if s["st"] >= 2: role = "WK"
        elif isbowl and isbat and bat >= 58 and bowl >= 55: role = "AR"
        elif isbowl and (bowl >= bat or not isbat): role = "BOWL"
        else: role = "BAT"
        if role == "BOWL" and bat < 15: bat = 15
        ov = bat if role in ("BAT", "WK") else bowl if role == "BOWL" else (bat + bowl) / 2 + 8
        res[p] = dict(bat=bat, bowl=bowl, role=role, ov=ov)
    return res, now

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--dir", default=os.path.expanduser("~/pvp_data"))
    ap.add_argument("--out", default="pvp_players.json"); a = ap.parse_args()
    os.makedirs(a.dir, exist_ok=True)
    for fn in list(ZIPS.values()):
        if not fetch(BASE + fn, os.path.join(a.dir, fn)): print("need", fn, "- aborting"); sys.exit(1)
    names = {}
    pc = os.path.join(a.dir, "people.csv")
    if fetch("https://cricsheet.org/register/people.csv", pc):
        for row in csv.DictReader(open(pc, encoding="utf-8")):
            names[row["identifier"]] = row.get("name") or row.get("unique_name")
    allc = defaultdict(Counter); data = {}; shortnames = {}
    raw = {}
    for fmt, fn in ZIPS.items():
        m, ctry = process(os.path.join(a.dir, fn), fmt)
        raw[fmt] = m
        if fmt != "IPL":
            for p, cn in ctry.items():
                for t, n in cn.items():
                    if t in FULL: allc[p][t] += n
    out = {"generated": str(datetime.date.today())}
    for fmt in ZIPS:
        res, now = build(fmt, raw[fmt]); rows = []
        for p, r in res.items():
            cn = allc[p].most_common(1)[0][0] if allc.get(p) else "India"
            if fmt != "IPL" and not allc.get(p): continue
            rows.append(dict(id=p, n=names.get(p, p), r=r["role"], bat=r["bat"], bowl=r["bowl"], c=cn,
                             os=int(fmt == "IPL" and cn != "India"), ov=r["ov"]))
        rows.sort(key=lambda x: -x["ov"]); n = CFG[fmt]["n"]; keep = []
        for r_, q_ in (("BAT", .36), ("BOWL", .32), ("AR", .14), ("WK", .10)):
            keep += [x for x in rows if x["r"] == r_][:int(n * q_)]
        have = {x["id"] for x in keep}
        keep += [x for x in rows if x["id"] not in have][:max(0, n - len(keep))]
        keep.sort(key=lambda x: -x["ov"]); N = len(keep)
        for i, x in enumerate(keep):
            q = 1 - i / max(N, 1)
            x["p"] = 18 if q >= .97 else 15 if q >= .92 else 12 if q >= .82 else 8 if q >= .65 else 5 if q >= .45 else 3 if q >= .25 else 2
            x.pop("ov")
        out[fmt] = keep
        cnt = Counter(x["r"] for x in keep)
        print(fmt, N, "players", dict(cnt), "| latest match", now)
    json.dump(out, open(a.out, "w"), ensure_ascii=False, separators=(",", ":"))
    print("saved", a.out)

if __name__ == "__main__": main()
