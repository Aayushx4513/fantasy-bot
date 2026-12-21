"""Builds cm_catalog.json (one card per player per format) from player ratings.
Run: python3 cm_build_catalog.py pvp_players.json"""
import json, sys
FMTS = ["IPL", "T20I", "ODI", "TEST"]
BANDS = [("Mythic", 99, 96, .02), ("Legendary", 95, 90, .06),
         ("Epic", 89, 80, .17), ("Rare", 79, 70, .30), ("Common", 69, 50, None)]

def raw(p):
    r = p["r"]
    if r == "BOWL": return p["bowl"], p["bat"]
    if r == "AR": return (p["bat"] + p["bowl"]) / 2, p["bat"] + p["bowl"]
    return p["bat"], p["bowl"] * 0.1

def build(src):
    cards = []
    cuts = [.02, .08, .25, .55, 1.01]
    for f in FMTS:
        for role in ("BAT", "BOWL", "AR", "WK"):
            ps = sorted([p for p in src[f] if p["r"] == role],
                        key=lambda p: (raw(p)[0], raw(p)[1], p["st"].get("r", 0) + 20 * p["st"].get("w", 0)), reverse=True)
            n = len(ps)
            band_of = [next(b for b, c in enumerate(cuts) if (i + .5) / n < c) for i in range(n)]
            for i, p in enumerate(ps):
                b = band_of[i]
                members = [j for j in range(n) if band_of[j] == b]
                pos = members.index(i)
                _, hi, lo, _ = BANDS[b]
                ovr = round(hi - (hi - lo) * pos / max(1, len(members) - 1)) if len(members) > 1 else round((hi + lo) / 2 + (hi - lo) / 4)
                st = p["st"]
                cards.append({"k": f"{p['id']}-{f}", "n": p["n"], "f": f,
                              "r": "BWL" if role == "BOWL" else role, "o": ovr,
                              "c": p.get("c", ""), "t": p.get("t", ""),
                              "st": {"m": st.get("m", 0), "r": st.get("r", 0), "a": st.get("a", 0),
                                     "sr": st.get("sr", 0), "w": st.get("w", 0), "e": st.get("e", 0)}})
    import os
    ov_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cm_overrides.json")
    ov = json.load(open(ov_path, encoding="utf-8")) if os.path.exists(ov_path) else {}
    by_name = {}
    for c in cards: by_name.setdefault(c["n"], c)
    for c in cards:
        o = ov.get(c["n"])
        if not o: continue
        if c["f"] in o: c["o"] = int(o[c["f"]])
        if c["f"] in o.get("roles", {}): c["r"] = o["roles"][c["f"]]
        if "cap" in o: c["cb"] = float(o["cap"])
    for name, o in ov.items():
        if name.startswith("_"): continue
        base = by_name.get(name)
        for ex in o.get("extra", []):
            if not base: print("WARNING: no base card for", name); break
            key = base["k"].split("-")[0] + "-" + ex["f"]
            if any(c["k"] == key for c in cards): continue
            card = {"k": key, "n": name, "f": ex["f"], "r": ex["r"], "o": int(ex["o"]), "c": base.get("c", ""),
                    "t": base.get("t", "") if ex["f"] == "IPL" else "", "st": {"m": 0, "r": 0, "a": 0, "sr": 0, "w": 0, "e": 0}}
            if "cap" in o: card["cb"] = float(o["cap"])
            cards.append(card)
    # Fill every missing format with an estimate (flag "est"), so every player has all 4 format cards.
    PEN = {"IPL": 6, "T20I": 6, "ODI": 7, "TEST": 12}
    byp = {}
    for c in cards: byp.setdefault(c["k"].split("-")[0], []).append(c)
    for pid, cs in byp.items():
        have = {c["f"] for c in cs}
        base = cs[0]
        mean = sum(c["o"] for c in cs) / len(cs)
        for f in FMTS:
            if f in have: continue
            o = max(50, min(92, round(mean - PEN[f])))
            cards.append({"k": f"{pid}-{f}", "n": base["n"], "f": f, "r": base["r"], "o": o, "c": base.get("c", ""),
                          "t": next((c.get("t", "") for c in cs if c["f"] == "IPL"), "") if f == "IPL" else "",
                          "st": {"m": 0, "r": 0, "a": 0, "sr": 0, "w": 0, "e": 0}, "est": 1,
                          **({"cb": base["cb"]} if "cb" in base else {})})
    cards.sort(key=lambda c: (FMTS.index(c["f"]), -c["o"]))
    return cards

if __name__ == "__main__":
    src = json.load(open(sys.argv[1]))
    cards = build(src)
    json.dump(cards, open("cm_catalog.json", "w"), separators=(",", ":"), ensure_ascii=False)
    import collections
    print(len(cards), collections.Counter(c["o"] // 10 for c in cards))
