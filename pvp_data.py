#!/usr/bin/env python3
"""Build pvp_players.json from cricsheet ball-by-ball data.
Usage: python pvp_data.py [--dir ~/pvp_data] [--out pvp_players.json]"""
import os, sys, json, zipfile, csv, datetime, argparse, urllib.request
from collections import defaultdict, Counter

BASE = "https://cricsheet.org/downloads/"
ZIPS = {"IPL": "ipl_json.zip", "T20I": "t20s_json.zip", "ODI": "odis_json.zip", "TEST": "tests_json.zip"}
FULL = {"India","Australia","England","South Africa","New Zealand","Pakistan","Sri Lanka",
        "Bangladesh","West Indies","Afghanistan","Ireland","Zimbabwe"}
CFG = {  # act=active days, minm=min recent matches, hl=half-life yrs, bb/wb=min bat/bowl balls, n=pool size, k=kind, pp/dd=overs limits
    "IPL":  dict(act=800, minm=5, hl=1.5, bb=60,  wb=90,  n=160, k="T", pp=6,  dd=16),
    "T20I": dict(act=730, minm=5, hl=1.5, bb=60,  wb=90,  n=120, k="T", pp=6,  dd=16),
    "ODI":  dict(act=900, minm=5, hl=2.0, bb=120, wb=180, n=120, k="O", pp=10, dd=40),
    "TEST": dict(act=900, minm=4, hl=2.5, bb=250, wb=400, n=110, k="X", pp=0,  dd=999),
}
BAD_KINDS = {"run out","retired hurt","retired out","obstructing the field"}
Z = lambda: dict(bf=0, br=0, dis=0, bl=0, rc=0, wk=0, st=0, pos=0, pn=0, b1=0, b2=0, b3=0, team="")

def fetch(url, path):
    if os.path.exists(path): return True
    try: print("downloading", url); urllib.request.urlretrieve(url, path); return True
    except Exception as e: print("  failed:", e); return False

def pct_rank(vals):
    items = sorted(vals.items(), key=lambda kv: kv[1]); n = len(items)
    return {pid: (i / (n - 1) if n > 1 else 0.5) for i, (pid, _) in enumerate(items)}

def load(zpath):
    with zipfile.ZipFile(zpath) as z:
        for nm in z.namelist():
            if not nm.endswith(".json"): continue
            try: d = json.loads(z.read(nm))
            except Exception: continue
            if d.get("info", {}).get("gender") == "male": yield d

def process(zpath, fmt):
    c = CFG[fmt]; out = []; country = defaultdict(Counter)
    for d in load(zpath):
        info = d["info"]; reg = info.get("registry", {}).get("people", {}) or info.get("people", {})
        try: date = datetime.date.fromisoformat(info["dates"][0])
        except Exception: continue
        P = defaultdict(Z)
        for team, names in info.get("players", {}).items():
            for nm in names:
                pid = reg.get(nm)
                if pid: P[pid]["team"] = team; country[pid][team] += 1
        for inn in d.get("innings", []):
            seen = []
            for ovi, ov in enumerate(inn.get("overs", [])):
                ph = 1 if ovi < c["pp"] else (3 if ovi >= c["dd"] else 2)
                for dl in ov.get("deliveries", []):
                    ex = dl.get("extras", {}); r = dl["runs"]
                    b = reg.get(dl["batter"]); w = reg.get(dl["bowler"]); ns = reg.get(dl.get("non_striker"))
                    for x in (b, ns):
                        if x and x not in seen: seen.append(x); P[x]["pos"] += len(seen); P[x]["pn"] += 1
                    if b:
                        if "wides" not in ex: P[b]["bf"] += 1
                        P[b]["br"] += r["batter"]
                    if w:
                        if "wides" not in ex and "noballs" not in ex:
                            P[w]["bl"] += 1; P[w]["b%d" % ph] += 1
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
    K = ("bf", "br", "dis", "bl", "rc", "wk")
    S = defaultdict(lambda: dict(bf=0., br=0., dis=0., bl=0., rc=0., wk=0., recent=0, st=0, ps=0., pw=0.,
                                 b1=0., b2=0., b3=0., mm=0, rr=0, rd=0, rb=0, wr=0, ww=0, wb=0, team=""))
    for date, P in sorted(matches, key=lambda m: m[0]):
        age = (now - date).days
        if age > 365 * 4: continue
        w = 0.5 ** (age / 365.0 / c["hl"])
        for pid, s in P.items():
            t = S[pid]; t["mm"] += 1
            if age <= c["act"]: t["recent"] += 1
            for k in K: t[k] += s[k] * w
            for k in ("b1", "b2", "b3"): t[k] += s[k] * w
            if s["pn"]: t["ps"] += (s["pos"] / s["pn"]) * w; t["pw"] += w
            t["st"] += s["st"]; t["rr"] += s["br"]; t["rd"] += s["dis"]; t["rb"] += s["bf"]
            t["wr"] += s["rc"]; t["ww"] += s["wk"]; t["wb"] += s["bl"]
            if s["team"]: t["team"] = s["team"]
    S = {p: s for p, s in S.items() if s["recent"] >= c["minm"]}
    if not S: return {}, now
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
        pos = round(s["ps"] / s["pw"], 1) if s["pw"] else 0
        if role == "BOWL" and (not pos or pos < 7): pos = max(pos, 8.0) if not isbat else pos
        # batting slot label
        if s["rb"] < 30 or not pos: bs = "Tail"
        elif pos <= 2.4: bs = "Opener"
        elif pos <= 4.3: bs = "Top order"
        elif pos <= 6.3: bs = "Middle order"
        else: bs = "Finisher" if (c["k"] != "X" and bat >= 55 and pos <= 8.5) else "Lower order"
        # bowling phase labels
        tot = s["b1"] + s["b2"] + s["b3"]; pps = s["b1"] / tot if tot else 0; dds = s["b3"] / tot if tot else 0
        ws = []
        if isbowl or role in ("BOWL", "AR") and s["wb"] >= 60:
            if c["k"] == "X": ws = ["Strike bowler"] if bowl >= 75 else ["Support bowler"]
            else:
                if pps >= (0.36 if c["k"] == "T" else 0.28): ws.append("Powerplay")
                if dds >= (0.30 if c["k"] == "T" else 0.28): ws.append("Death")
                if not ws: ws = ["Middle overs"]
        st = dict(m=s["mm"], r=int(s["rr"]), a=round(s["rr"] / s["rd"], 1) if s["rd"] else 0,
                  sr=round(100 * s["rr"] / s["rb"], 1) if s["rb"] else 0, w=int(s["ww"]),
                  e=round(6 * s["wr"] / s["wb"], 2) if s["wb"] else 0, ba=round(s["wr"] / s["ww"], 1) if s["ww"] else 0)
        res[p] = dict(bat=bat, bowl=bowl, role=role, ov=ov, bp=pos, bs=bs, ws=ws, pp=round(pps, 2), dd=round(dds, 2), st=st, team=s["team"])
    return res, now

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--dir", default=os.path.expanduser("~/pvp_data"))
    ap.add_argument("--out", default="pvp_players.json"); a = ap.parse_args()
    os.makedirs(a.dir, exist_ok=True)
    for fn in ZIPS.values():
        if not fetch(BASE + fn, os.path.join(a.dir, fn)): print("need", fn, "- aborting"); sys.exit(1)
    names = {}; pc = os.path.join(a.dir, "people.csv")
    if fetch("https://cricsheet.org/register/people.csv", pc):
        for row in csv.DictReader(open(pc, encoding="utf-8")): names[row["identifier"]] = row.get("name") or row.get("unique_name")
    allc = defaultdict(Counter); raw = {}
    for fmt, fn in ZIPS.items():
        m, ctry = process(os.path.join(a.dir, fn), fmt); raw[fmt] = m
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
                             os=int(fmt == "IPL" and cn != "India"), t=(r["team"] if fmt == "IPL" else ""),
                             bp=r["bp"], bs=r["bs"], ws=r["ws"], pp=r["pp"], dd=r["dd"], st=r["st"], ov=r["ov"]))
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
        print(fmt, N, "players", dict(Counter(x["r"] for x in keep)), "| openers", sum(x["bs"] == "Opener" for x in keep),
              "| pp", sum("Powerplay" in x["ws"] for x in keep), "| death", sum("Death" in x["ws"] for x in keep), "| latest", now)
    json.dump(out, open(a.out, "w"), ensure_ascii=False, separators=(",", ":"))
    print("saved", a.out)

if __name__ == "__main__": main()
