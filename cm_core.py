"""CL Cricket Manager - pure logic (no Telegram, no DB). Easy to test."""
import json, os, random

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "cm_catalog.json"), encoding="utf-8") as _f:
    CATALOG = json.load(_f)
class _Keys(dict):
    """Catalogue lookup. Auction cards with a custom OVR use the key 'baseKey@OVR' (e.g. '12-IPL@87')."""
    def _dyn(self, k):
        if isinstance(k, str) and "@" in k:
            b, _, o = k.partition("@")
            base = dict.get(self, b)
            if base is not None and o.isdigit() and 1 <= int(o) <= 100:
                c = dict(base); c["k"] = k; c["bk"] = b; c["o"] = int(o); c["custom"] = 1
                return c
        return None
    def __missing__(self, k):
        c = self._dyn(k)
        if c is None: raise KeyError(k)
        return c
    def __contains__(self, k): return dict.__contains__(self, k) or self._dyn(k) is not None
    def get(self, k, d=None):
        try: return self[k]
        except KeyError: return d


BY_KEY = _Keys((c["k"], c) for c in CATALOG)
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
    if ovr >= 90: return "Mythic"
    if ovr >= 80: return "Legendary"
    if ovr >= 60: return "Epic"
    if ovr >= 40: return "Rare"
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


def pid_of(card): return card["k"].split("-")[0]


def starter_pack(fmt, rng=random, avoid=()):
    """11 cards for one format. `avoid` = player ids to avoid if possible (so formats get different players)."""
    used, out = set(), []
    for role in STARTER_ROLES:
        base = [c for c in CATALOG if c["f"] == fmt and c["k"] not in used]
        pool = [c for c in base if c["r"] == role and pid_of(c) not in avoid] \
            or [c for c in base if c["r"] == role] \
            or [c for c in base if pid_of(c) not in avoid] or base
        c = draw_card(STARTER_ODDS, pool, rng)
        used.add(c["k"]); out.append(c)
    return out


def starter_all(fmts=None, rng=random):
    """{fmt: [cards]} for the given formats (default all), preferring distinct players across formats."""
    res, seen = {}, set()
    for f in (fmts or FORMATS):
        res[f] = starter_pack(f, rng, seen)
        seen |= {pid_of(c) for c in res[f]}
    return res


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


MIN_CARDS = 11
MIN_WK = 1


def plan_release(all_items, cand_ids):
    """all_items: [(card_id, card)] a user owns. Returns (allowed_ids, reason_if_none).
    Never lets the user go below 11 cards or below 1 WK. Lowest OVR is released first."""
    remaining = {i: c for i, c in all_items}
    allowed, reason = [], ""
    for i in sorted([x for x in cand_ids if x in remaining], key=lambda x: (remaining[x]["o"], x)):
        if len(remaining) <= MIN_CARDS:
            reason = f"You must keep at least {MIN_CARDS} cards."; continue
        c = remaining[i]
        if c["r"] == "WK" and sum(1 for x in remaining.values() if x["r"] == "WK") <= MIN_WK:
            reason = "You must keep at least 1 WK."; continue
        del remaining[i]; allowed.append(i)
    return allowed, ("" if allowed else (reason or "Nothing to release."))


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
    if card.get("est"): lines.append("ℹ️ Estimated rating (no match data for this format)")
    if card.get("cb", 3) > 3: lines.append(f"Captaincy: +{card['cb']:g} as captain")
    lines.append(f"Release value: {release_value(card):,} credits")
    if status: lines.append(status)
    return "\n".join(lines)
