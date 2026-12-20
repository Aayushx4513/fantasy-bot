"""CL Cricket Manager - pure logic (no Telegram, no DB). Easy to test."""
import json, os, random

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "cm_catalog.json"), encoding="utf-8") as _f:
    CATALOG = json.load(_f)
BY_KEY = {c["k"]: c for c in CATALOG}
FORMATS = ["IPL", "T20I", "ODI", "TEST"]
RARITIES = ["Common", "Rare", "Epic", "Legendary", "Mythic"]
EMOJI = {"Common": "⚪", "Rare": "🔵", "Epic": "🟣", "Legendary": "🟡", "Mythic": "🔴"}
RELEASE = {"Common": 1000, "Rare": 1500, "Epic": 2000, "Legendary": 5000, "Mythic": 20000}
STARTER_ODDS = {"Common": 57, "Rare": 33, "Epic": 10}
DAILY_ODDS = {"Common": 60, "Rare": 28, "Epic": 9, "Legendary": 2.7, "Mythic": 0.3}
STARTER_ROLES = ["BAT"] * 4 + ["WK"] + ["AR"] * 3 + ["BWL"] * 3
ROLE_ORDER = {"BAT": 0, "WK": 1, "AR": 2, "BWL": 3}
DAILY_GAMES = ["mines", "tower", "ttt", "rps"]  # rotates by day


def rarity(ovr):
    if ovr >= 96: return "Mythic"
    if ovr >= 90: return "Legendary"
    if ovr >= 80: return "Epic"
    if ovr >= 70: return "Rare"
    return "Common"


def card_rarity(card): return rarity(card["o"])
def release_value(card): return RELEASE[card_rarity(card)]


def daily_game(date):
    return DAILY_GAMES[date.toordinal() % len(DAILY_GAMES)]


def _pick_rarity(odds, rng):
    names = list(odds); w = [odds[n] for n in names]
    return rng.choices(names, weights=w)[0]


def draw_card(odds, pool, rng=random):
    """Pick rarity by odds, then a random card of it. Falls back lower, then higher."""
    if not pool: return None
    want = _pick_rarity(odds, rng)
    allowed = sorted(odds, key=RARITIES.index)
    i = allowed.index(want)
    order = [want] + allowed[:i][::-1] + allowed[i + 1:]
    for r in order:
        cands = [c for c in pool if card_rarity(c) == r]
        if cands: return rng.choice(cands)
    return rng.choice(pool)


def starter_pack(fmt, rng=random):
    used, out = set(), []
    for role in STARTER_ROLES:
        pool = [c for c in CATALOG if c["f"] == fmt and c["r"] == role and c["k"] not in used]
        if not pool:
            pool = [c for c in CATALOG if c["f"] == fmt and c["k"] not in used]
        c = draw_card(STARTER_ODDS, pool, rng)
        used.add(c["k"]); out.append(c)
    return out


def daily_card(rng=random):
    return draw_card(DAILY_ODDS, CATALOG, rng)


# ---------- XI ----------
def validate_xi(cards):
    """cards: list of catalogue dicts in batting order. Returns error text or None."""
    if len(cards) != 11: return "XI needs exactly 11 cards."
    if len({c["f"] for c in cards}) != 1: return "All 11 cards must be of the same format."
    if not any(c["r"] == "WK" for c in cards): return "XI needs at least 1 WK."
    if sum(1 for c in cards if c["r"] in ("BWL", "AR")) < 5: return "XI needs at least 5 bowling options (BWL or AR)."
    return None


def batting_sort(items):
    """items: [(card_id, card)] -> sorted into a sensible batting order."""
    return sorted(items, key=lambda x: (ROLE_ORDER[x[1]["r"]] if x[1]["r"] != "WK" else 1, -x[1]["o"]))


def best_xi(items, fmt):
    """items: [(card_id, card)] owned. Returns list of (id, card) in batting order or None."""
    pool = sorted([x for x in items if x[1]["f"] == fmt], key=lambda x: -x[1]["o"])
    seen, uniq = set(), []
    for x in pool:  # one copy per player
        if x[1]["k"] not in seen: seen.add(x[1]["k"]); uniq.append(x)
    if len(uniq) < 11: return None
    chosen = []
    def take(role, n):
        for x in uniq:
            if n == 0: break
            if x[1]["r"] == role and x not in chosen: chosen.append(x); n -= 1
    take("WK", 1); take("BAT", 3); take("BWL", 4)
    for x in uniq:
        if len(chosen) >= 11: break
        if x not in chosen: chosen.append(x)
    chosen = chosen[:11]
    if validate_xi([c for _, c in chosen]): return None
    return batting_sort(chosen)


def team_ovr(cards): return round(sum(c["o"] for c in cards) / len(cards)) if cards else 0


# ---------- text ----------
def fmt_line(card, cid=None, tags=""):
    head = f"#{cid} " if cid is not None else ""
    return f"{head}{EMOJI[card_rarity(card)]} {card['n']} · {card['f']} · {card['r']} · {card['o']}{tags}"


def card_text(card, cid=None, status=""):
    rar = card_rarity(card); st = card["st"]
    lines = [f"{EMOJI[rar]} {rar.upper()} · {card['f']}",
             f"{card['n']}" + (f"  (#{cid})" if cid is not None else ""),
             f"OVR {card['o']} · {card['r']}"]
    meta = " · ".join(x for x in (card.get("c"), card.get("t")) if x)
    if meta: lines.append(meta)
    if st.get("m"):
        s = f"Matches {st['m']}"
        if card["r"] != "BWL" and st.get("r"): s += f" · Runs {st['r']} · Avg {st['a']} · SR {st['sr']}"
        if card["r"] in ("BWL", "AR") and st.get("w"): s += f" · Wkts {st['w']} · Econ {st['e']}"
        lines.append(s)
    lines.append(f"Release value: {release_value(card):,} credits")
    if status: lines.append(status)
    return "\n".join(lines)
