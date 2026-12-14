import random

# per-format ball model: out, dot, 1, 2, 4, 6 base weights; overs per innings; bowler quota
FM = {
 "T20": dict(ov=20, out=.040, w=[.33,.31,.07,.135,.09], quota=4, bd=.0),
 "ODI": dict(ov=50, out=.025, w=[.38,.34,.085,.115,.042], quota=10, bd=.0),
 "TEST": dict(ov=120, out=.0145, w=[.62,.22,.05,.075,.010], quota=999, bd=.0),
}
def fkey(fmt): return "T20" if fmt in ("IPL","T20I") else fmt if fmt in ("ODI",) else "TEST"

def _bowl_pool(team):
    b = sorted(team, key=lambda p: -p["bowl"])
    return [p for p in b if p["bowl"] >= 45][:7] or b[:5]

def innings(bat, bowl, rnd, fmt, target=None, max_overs=None, wk_limit=10):
    """Return dict(runs, wkts, balls, bat_card, bowl_card, all_out, chased)."""
    F = FM[fkey(fmt)]; overs = max_overs or F["ov"]
    order = sorted(bat, key=lambda p: -p["bat"])
    pool = _bowl_pool(bowl); quota = {p["id"]: 0 for p in pool}
    bc = {p["id"]: [0, 0, "not out"] for p in order}       # runs, balls, how
    wc = {p["id"]: [0, 0, 0] for p in bowl}                 # runs, wkts, balls
    runs = wk = balls = 0; st, non, nxt = 0, 1, 2; prev = None
    for ov in range(overs):
        c = [p for p in pool if quota[p["id"]] < F["quota"] and p is not prev] or [p for p in pool if quota[p["id"]] < F["quota"]]
        if not c: c = [p for p in sorted(bowl, key=lambda p: -p["bowl"]) if p is not prev][:6]
        key = fkey(fmt)
        early = ov < (6 if key == "T20" else 10 if key == "ODI" else 0)
        late = ov >= (16 if key == "T20" else 40 if key == "ODI" else 9999)
        if (early or late) and rnd.random() < .8: c.sort(key=lambda p: -p["bowl"]); b = c[0]
        else: b = rnd.choices(c, [max(1, p["bowl"] - 30) for p in c])[0]
        quota[b["id"]] = quota.get(b["id"], 0) + 1; prev = b
        for _ in range(6):
            bt = order[st]; d = (bt["bat"] - b["bowl"]) / 100.0
            ph = 1 + (.2 if early else 0) + (.3 if late else 0)
            po = min(.13, max(.008, (F["out"] - F["out"] * 1.15 * d) * (1.2 if late else 1)))
            balls += 1; wc[b["id"]][2] += 1; bc[bt["id"]][1] += 1
            if rnd.random() < po:
                wk += 1; wc[b["id"]][1] += 1; bc[bt["id"]][2] = "b " + b["n"].split()[-1]
                if wk >= wk_limit or nxt >= len(order): return _fin(runs, wk, balls, bc, wc, order, True, False)
                st = nxt; nxt += 1; continue
            w = F["w"]; wts = [max(.004, w[0] - .12 * d), w[1], w[2], .004, max(.004, w[3] + .22 * d * (w[3] / .115 if w[3] < .1 else 1)), max(.001, w[4] + .15 * d * (w[4] / .075 if w[4] < .07 else 1))]
            wts[4] *= ph; wts[5] *= ph
            r = rnd.choices([0, 1, 2, 3, 4, 6], wts)[0]
            runs += r; bc[bt["id"]][0] += r; wc[b["id"]][0] += r
            if r % 2: st, non = non, st
            if target is not None and runs >= target: return _fin(runs, wk, balls, bc, wc, order, False, True)
        st, non = non, st
    return _fin(runs, wk, balls, bc, wc, order, False, False)

def _fin(runs, wk, balls, bc, wc, order, allout, chased):
    return dict(runs=runs, wkts=wk, balls=balls, bat=bc, bowl=wc, all_out=allout, chased=chased)

def overs_s(balls): return f"{balls // 6}.{balls % 6}"

def play(t1, t2, fmt, seed=None):
    """t1,t2: lists of 11 player dicts. Returns dict(innings=[...], winner=0/1/None, text=str)."""
    rnd = random.Random(seed); key = fkey(fmt); T = [t1, t2]
    if key != "TEST":
        first = rnd.randint(0, 1)
        a = innings(T[first], T[1 - first], rnd, fmt)
        b = innings(T[1 - first], T[first], rnd, fmt, target=a["runs"] + 1)
        if b["chased"]: win = 1 - first; how = f"{10 - b['wkts']} wickets"
        elif b["runs"] == a["runs"]: win = None; how = "tie"
        else: win = first; how = f"{a['runs'] - b['runs']} runs"
        return dict(fmt=fmt, order=[first, 1 - first], inns=[a, b], winner=win, how=how, test=False)
    first = rnd.randint(0, 1); other = 1 - first; seq = [first, other, first, other]
    inns = []; left = 450; sc = [0, 0]; win = None; how = "draw"
    for i, t in enumerate(seq):
        if left <= 0: break
        tgt = None
        if i == 3:
            tgt = sc[first] - sc[other] + 1
        r = innings(T[t], T[1 - t], rnd, fmt, target=tgt, max_overs=min(FM["TEST"]["ov"], left))
        inns.append(r); sc[t] += r["runs"]; left -= (r["balls"] + 5) // 6
        if i == 2 and sc[first] < sc[other]:
            win = other; how = f"an innings and {sc[other] - sc[first]} runs"; break
        if i == 3:
            if r["chased"]: win = other; how = f"{10 - r['wkts']} wickets"
            elif r["all_out"]: win = first; how = f"{sc[first] - sc[other]} runs"
    return dict(fmt=fmt, order=seq[:len(inns)], inns=inns, winner=win, how=how, test=True, scores=sc)
