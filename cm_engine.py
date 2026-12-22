"""CL Cricket Manager - ball by ball match engine (pure Python, no Telegram, no DB)."""
import math, random

OVERS = {"IPL": 20, "T20I": 20, "ODI": 50}
MAX_BOWL = {20: 4, 50: 10}
MATCH_FORMATS = ["IPL", "T20I", "ODI"]
# base weights for 0,1,2,3,4,6 runs and wicket base per ball
BASE = {20: ([0.355, 0.375, 0.075, 0.005, 0.115, 0.075], 0.040),
        50: ([0.420, 0.390, 0.070, 0.004, 0.085, 0.030], 0.025)}


def _phase(over, overs):
    f = over / overs
    if overs == 20:
        return (1.05, 0.95) if over < 6 else (1.45, 1.40) if over >= 16 else (0.90, 0.90)
    return (0.80, 0.85) if over < 10 else (1.55, 1.50) if over >= 40 else (0.80, 0.80)


def make_player(card, is_cap=False, is_vice=False):
    r = card["r"]
    from cm_scale import power
    o = power(card["o"])
    bat = o if r in ("BAT", "WK") else o * 0.9 if r == "AR" else max(15, o * 0.4)
    bowl = 0 if r in ("BAT", "WK") else o * 0.92 if r == "AR" else o
    bonus = card.get("cb", 3) if is_cap else 1.5 if is_vice else 0
    return {"name": card["n"], "role": r, "bat": bat + bonus, "bowl": (bowl + bonus) if bowl else 0, "k": card["k"]}


def make_team(name, cards, cap_idx=0, vice_idx=1):
    return {"name": name, "players": [make_player(c, i == cap_idx, i == vice_idx) for i, c in enumerate(cards)]}


def _ball(bat, bowl, aggr, wk_mul, base, rng, settle=1.0):
    w, wkb = base
    d = (bat - bowl) / 55.0
    a = aggr * settle
    pw = min(0.16, max(0.008, wkb * wk_mul * math.exp(-1.15 * d) * (a ** 0.9)))
    f = math.exp(0.85 * d) * a
    ws = [w[0] / (f ** 0.55), w[1], w[2], w[3], w[4] * (f ** 1.1), w[5] * (f ** 1.6)]
    tot = sum(ws)
    x = rng.random()
    if x < pw: return "W"
    x = (x - pw) / (1 - pw) * tot
    for runs, wt in zip((0, 1, 2, 3, 4, 6), ws):
        x -= wt
        if x <= 0: return runs
    return 1


def innings(team, opp, overs, target, rng, max_wk=10):
    base = BASE[overs]
    bt = team["players"]; bw = opp["players"]
    bowlers = [i for i, p in enumerate(bw) if p["bowl"] > 0]
    quota = {i: 0 for i in bowlers}; maxb = MAX_BOWL[overs] * 6
    bst = [{"runs": 0, "balls": 0, "fours": 0, "sixes": 0, "out": False, "by": ""} for _ in bt]
    wst = {i: {"balls": 0, "runs": 0, "wk": 0} for i in bowlers}
    striker, non, nxt = 0, 1, 2
    runs = wkts = balls = 0; last = None
    par = 8.0 if overs == 20 else 5.4
    for ov in range(overs):
        if wkts >= max_wk: break
        cands = [i for i in bowlers if quota[i] < maxb and i != last]
        if not cands: cands = [i for i in bowlers if quota[i] < maxb] or bowlers
        aggr_p, wk_p = _phase(ov, overs)
        pick = sorted(cands, key=lambda i: -(bw[i]["bowl"] + rng.uniform(-9, 9) + (7 if ov >= overs - 4 else 0) - quota[i] * 0.4))[0]
        last = pick
        for b in range(6):
            if wkts >= max_wk or (target is not None and runs >= target): break
            aggr = aggr_p
            if target is not None:
                left = overs * 6 - balls
                rrr = (target - runs) / max(1, left) * 6
                aggr *= 0.93 * min(1.3, max(0.9, (rrr / par) ** 0.4))
            settle = 0.8 if bst[striker]["balls"] < 8 else 1.0
            o = _ball(bt[striker]["bat"], bw[pick]["bowl"], aggr, wk_p, base, rng, settle)
            balls += 1; quota[pick] += 1; bst[striker]["balls"] += 1; wst[pick]["balls"] += 1
            if o == "W":
                wkts += 1; wst[pick]["wk"] += 1
                bst[striker]["out"] = True; bst[striker]["by"] = bw[pick]["name"]
                if wkts < max_wk and nxt < len(bt): striker = nxt; nxt += 1
                else: break
                continue
            runs += o; bst[striker]["runs"] += o; wst[pick]["runs"] += o
            if o == 4: bst[striker]["fours"] += 1
            if o == 6: bst[striker]["sixes"] += 1
            if o % 2 == 1: striker, non = non, striker
        if target is not None and runs >= target: break
        striker, non = non, striker
    all_out = wkts >= max_wk
    return {"runs": runs, "wkts": wkts, "balls": balls, "all_out": all_out,
            "bat": [{"name": bt[i]["name"], **bst[i]} for i in range(len(bt)) if bst[i]["balls"] > 0 or bst[i]["out"]],
            "bowl": [{"name": bw[i]["name"], **wst[i]} for i in bowlers if wst[i]["balls"] > 0]}


def super_over(a, b, rng):
    def side(t):
        bats = sorted(t["players"], key=lambda p: -p["bat"])[:3]
        bowl = sorted([p for p in t["players"] if p["bowl"] > 0], key=lambda p: -p["bowl"])[0]
        return bats, bowl
    def play(bats, bowler):
        runs = w = 0; i = 0
        for _ in range(6):
            o = _ball(bats[min(i, 2)]["bat"], bowler["bowl"], 1.6, 1.5, BASE[20], rng)
            if o == "W":
                w += 1; i += 1
                if w >= 2: break
            else: runs += o
        return runs
    for _ in range(3):
        ab, abw = side(a); bb, bbw = side(b)
        ra, rb = play(ab, bbw), play(bb, abw)
        if ra != rb: return 0 if ra > rb else 1, ra, rb
    return rng.randint(0, 1), 0, 0


def play(a, b, fmt, rng=random, knockout=False, toss=None, toss_bat=None):
    """a, b: teams from make_team. Returns result dict. Winner: 0, 1 or None (tie).
    toss = index of toss winner, toss_bat = True if the toss winner bats (both optional)."""
    overs = OVERS[fmt]
    if toss is None: toss = rng.randint(0, 1)
    bat_first_pref = toss_bat if toss_bat is not None else rng.random() < (0.45 if overs == 20 else 0.55)
    first = toss if bat_first_pref else 1 - toss
    teams = [a, b]
    i1 = innings(teams[first], teams[1 - first], overs, None, rng)
    i2 = innings(teams[1 - first], teams[first], overs, i1["runs"] + 1, rng)
    res = {"fmt": fmt, "overs": overs, "toss": toss, "toss_bat": bool(bat_first_pref), "first": first,
           "names": [a["name"], b["name"]], "innings": [i1, i2], "super": None}
    if i2["runs"] > i1["runs"]:
        win = 1 - first; res["margin"] = (lambda n: f"{n} wicket" + ("" if n == 1 else "s"))(10 - i2["wkts"]); res["by"] = "wkts"
        res["left"] = overs * 6 - i2["balls"]
    elif i2["runs"] < i1["runs"]:
        win = first; res["margin"] = (lambda n: f"{n} run" + ("" if n == 1 else "s"))(i1["runs"] - i2["runs"]); res["by"] = "runs"
    else:
        win = None; res["margin"] = "tie"; res["by"] = "tie"
        if knockout:
            w, ra, rb = super_over(teams[first], teams[1 - first], rng)
            win = first if w == 0 else 1 - first
            res["super"] = [ra, rb] if win == first else [rb, ra]
            res["margin"] = "Super Over"; res["by"] = "super"
    res["winner"] = win
    return res


def summary_best(res):
    """Best batter and bowler of the match."""
    bats = [(x["runs"], -x["balls"], x["name"], x["balls"]) for inn in res["innings"] for x in inn["bat"]]
    bowls = [(x["wk"], -x["runs"], x["name"], x["runs"]) for inn in res["innings"] for x in inn["bowl"]]
    bb = max(bats) if bats else None; bo = max(bowls) if bowls else None
    return ((bb[2], bb[0], bb[3]) if bb else None, (bo[2], bo[0], bo[3]) if bo else None)


def overs_str(balls): return f"{balls // 6}.{balls % 6}" if balls % 6 else f"{balls // 6}"
