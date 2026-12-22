"""CL Cricket Manager - mini app API (served at /cm). Uses the mini app's own DB pool."""
import os
from flask import request, Response
import cm_core as core
import cm_cmds as M

_ready = False


async def _ensure(c):
    global _ready
    if not _ready:
        for q in M.DDL:
            await c.execute(q)
        await M.migrate(c)
        _ready = True
    M._flush_notices()


def _cj(i, c, locked=False, inxi=False):
    return {"id": i, "k": c["k"], "n": c["n"], "f": c["f"], "r": c["r"], "o": c["o"],
            "rar": core.card_rarity(c), "c": c.get("c", ""), "t": c.get("t", ""), "st": c["st"],
            "locked": bool(locked), "inxi": bool(inxi), "rel": core.release_value(c)}


async def a_state(c, uid, name):
    await _ensure(c)
    bal = await c.fetchval("SELECT balance FROM users WHERE user_id=$1", uid)
    if bal is None:
        return {"error": "Send /start to the bot first."}
    await c.execute("INSERT INTO cm_teams (user_id, name) VALUES ($1,$2) ON CONFLICT DO NOTHING", uid,
                    M.clean_team_name(str(name or "").strip()[:14] + " XI") or "My XI")
    starter = not await M._missing_formats(c, uid)
    s = await M._mission_state(c, uid)
    n = await c.fetchval("SELECT COUNT(*) FROM cm_cards WHERE user_id=$1", uid)
    g = core.daily_game(M.today())
    return {"name": name, "balance": bal, "starter": starter, "cards": n,
            "missions": s, "game": g, "game_label": M._game_label(g), "reset": M.reset_in(),
            "min_cards": core.MIN_CARDS, "formats": core.FORMATS}


async def a_cards(c, uid):
    await _ensure(c)
    owned = await M._owned(c, uid)
    xi = await M._xi_ids(c, uid)
    rows = [_cj(i, card, lk, i in xi) for i, card, lk in owned]
    rows.sort(key=lambda r: (-r["o"], r["n"], r["id"]))
    return {"cards": rows}


async def a_collection(c, uid):
    await _ensure(c)
    owned = await M._owned(c, uid)
    keys = {card.get("bk", card["k"]) for _, card, _ in owned}
    fm = [{"f": f, "have": sum(1 for x in core.CATALOG if x["f"] == f and x["k"] in keys),
           "total": sum(1 for x in core.CATALOG if x["f"] == f)} for f in core.FORMATS]
    rr = [{"rar": r, "have": sum(1 for x in core.CATALOG if core.card_rarity(x) == r and x["k"] in keys),
           "total": sum(1 for x in core.CATALOG if core.card_rarity(x) == r)} for r in core.RARITIES[::-1]]
    return {"formats": fm, "rarities": rr, "owned": len(owned)}


async def a_squad(c, uid, fmt):
    await _ensure(c)
    xi, meta = await M._load_xi(c, uid, fmt)
    return {"fmt": fmt, "team_name": (await c.fetchval("SELECT name FROM cm_teams WHERE user_id=$1", uid)) or "",
            "ids": [i for i, _ in xi],
            "captain": meta["captain"] if meta else None, "vice": meta["vice"] if meta else None,
            "ovr": core.team_ovr([x for _, x in xi])}


async def a_save_squad(c, uid, fmt, ids, cap, vice):
    await _ensure(c)
    if fmt not in core.FORMATS: return {"error": "Bad format."}
    try: ids = [int(x) for x in ids]
    except Exception: return {"error": "Bad cards."}
    if len(set(ids)) != 11: return {"error": "Pick 11 different cards."}
    owned = {i: card for i, card, _ in await M._owned(c, uid)}
    if any(i not in owned for i in ids): return {"error": "One or more cards are not yours."}
    cards = [owned[i] for i in ids]
    if any(x["f"] != fmt for x in cards): return {"error": f"All cards must be {fmt} cards."}
    if len({core.pid_of(x) for x in cards}) != 11: return {"error": "Same player twice is not allowed."}
    err = core.validate_xi(cards)
    if err: return {"error": err}
    if cap not in ids: return {"error": "Choose a captain."}
    if vice not in ids or vice == cap: return {"error": "Choose a different vice-captain."}
    ok = await M._do_setxi(uid, fmt, ids, db=c, captain=cap, vice=vice)
    return {"ok": True} if ok else {"error": "Could not save. Try again."}


async def a_teamname(c, uid, name):
    await _ensure(c)
    n = M.clean_team_name(name)
    if not n: return {"error": "Team name must be 2 to 20 characters."}
    await c.execute("INSERT INTO cm_teams (user_id, name) VALUES ($1,$2) ON CONFLICT (user_id) DO UPDATE SET name=$2", uid, n)
    return {"ok": True, "name": n}


async def a_starter(c, uid, fmt=None):
    await _ensure(c)
    if await c.fetchval("SELECT 1 FROM users WHERE user_id=$1", uid) is None:
        return {"error": "Send /start to the bot first."}
    out = await M._do_starter(uid, db=c)
    if out is None: return {"error": "You already opened your Starter Pack."}
    return {"teams": [{"fmt": f, "cards": [_cj(i, card) for i, card in sorted(items, key=lambda x: -x[1]["o"])]} for f, items in out]}


async def a_claimcard(c, uid):
    await _ensure(c)
    r = await M._do_claim_card(uid, db=c)
    if r == "already": return {"error": "Today's card is already claimed."}
    if r == "incomplete": return {"error": "Finish all 4 missions first."}
    return {"card": _cj(r[0], r[1])}


async def a_release(c, uid, ids):
    await _ensure(c)
    try: ids = [int(x) for x in ids][:200]
    except Exception: return {"error": "Bad cards."}
    n, total, bal = await M._do_release(uid, ids, db=c)
    if not n:
        return {"error": f"Nothing released. You must keep at least {core.MIN_CARDS} cards and {core.MIN_WK} WK. XI cards stay."}
    return {"released": n, "credits": total, "balance": bal}


def register(flask_app, guard, m):
    def page():
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "cm_ui.html"), encoding="utf-8") as f:
            r = Response(f.read(), mimetype="text/html")
        r.headers["Cache-Control"] = "no-store"
        return r
    flask_app.add_url_rule("/cm", "cm_page", page)

    def route(path, fn, methods=("GET",), post=False):
        def view(u):
            if post and m._too_fast(u["id"], "cm_" + path, 0.6):
                return m._json({"error": "Too fast. Wait a second."}, 429)
            uid = u["id"]
            args = request.get_json(silent=True) or {} if request.method == "POST" else request.args
            res = m._run(m._tx(uid, lambda c: fn(c, uid, u, args)))
            return m._json(res, 400 if isinstance(res, dict) and res.get("error") else 200)
        view.__name__ = "cm_" + path
        flask_app.route("/api/cm/" + path, methods=list(methods))(guard(view))

    route("state", lambda c, uid, u, a: a_state(c, uid, u.get("first_name", "Player")))
    route("cards", lambda c, uid, u, a: a_cards(c, uid))
    route("collection", lambda c, uid, u, a: a_collection(c, uid))
    route("squad", lambda c, uid, u, a: a_squad(c, uid, str(a.get("fmt", "")).upper()))
    route("squad_save", lambda c, uid, u, a: a_save_squad(c, uid, str(a.get("fmt", "")).upper(), a.get("ids") or [], a.get("captain"), a.get("vice")), ("POST",), True)
    route("teamname", lambda c, uid, u, a: a_teamname(c, uid, a.get("name", "")), ("POST",), True)
    route("starter", lambda c, uid, u, a: a_starter(c, uid, str(a.get("fmt", "")).upper()), ("POST",), True)
    route("claimcard", lambda c, uid, u, a: a_claimcard(c, uid), ("POST",), True)
    route("release", lambda c, uid, u, a: a_release(c, uid, a.get("ids") or []), ("POST",), True)
