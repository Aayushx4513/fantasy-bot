"""CL Cricket Manager - Telegram commands + database (cm_* tables only)."""
import asyncio, secrets, time
from datetime import datetime, timedelta, timezone
import cm_core as core
from telegram import InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, Update
from telegram.ext import CommandHandler, CallbackQueryHandler, ContextTypes

IST = timezone(timedelta(hours=5, minutes=30))
_get_db = _close_db = None
_ready = False
_lock = asyncio.Lock()
_pending = {}          # token -> {uid, kind, data, exp}
PAGE = 15

DDL = [
    """CREATE TABLE IF NOT EXISTS cm_cards (id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL,
       card_key TEXT NOT NULL, locked BOOLEAN NOT NULL DEFAULT FALSE, source TEXT,
       created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    "CREATE INDEX IF NOT EXISTS cm_cards_user ON cm_cards (user_id)",
    """CREATE TABLE IF NOT EXISTS cm_users (user_id BIGINT PRIMARY KEY, starter_at TIMESTAMPTZ,
       starter_format TEXT)""",
    """CREATE TABLE IF NOT EXISTS cm_xi (user_id BIGINT NOT NULL, fmt TEXT NOT NULL, slot INT NOT NULL,
       card_id BIGINT NOT NULL, PRIMARY KEY (user_id, fmt, slot))""",
    """CREATE TABLE IF NOT EXISTS cm_xi_meta (user_id BIGINT NOT NULL, fmt TEXT NOT NULL,
       captain BIGINT, vice BIGINT, PRIMARY KEY (user_id, fmt))""",
    "CREATE TABLE IF NOT EXISTS cm_teams (user_id BIGINT PRIMARY KEY, name TEXT NOT NULL)",
    """CREATE TABLE IF NOT EXISTS cm_missions (user_id BIGINT NOT NULL, day DATE NOT NULL,
       match_done BOOLEAN NOT NULL DEFAULT FALSE, game_done BOOLEAN NOT NULL DEFAULT FALSE,
       card_claimed BOOLEAN NOT NULL DEFAULT FALSE, PRIMARY KEY (user_id, day))""",
]


async def _db():
    global _ready
    db = await _get_db()
    if not _ready:
        async with _lock:
            if not _ready:
                for q in DDL: await db.execute(q)
                _ready = True
    return db


def today(): return datetime.now(IST).date()


async def team_name(db, uid, fallback="Player"):
    n = await db.fetchval("SELECT name FROM cm_teams WHERE user_id=$1", uid)
    return n or f"{fallback} XI"


def clean_team_name(s):
    import re
    s = re.sub(r"[\x00-\x1f<>&\"]", "", str(s or "")).strip()
    s = re.sub(r"\s+", " ", s)
    return s if 2 <= len(s) <= 20 else None


def reset_in():
    n = datetime.now(IST)
    s = int((datetime(n.year, n.month, n.day, tzinfo=IST) + timedelta(days=1) - n).total_seconds())
    return f"{s // 3600}h {s % 3600 // 60}m"


def _mk(uid, kind, data=None):
    now = time.time()
    for t in [t for t, v in _pending.items() if v["exp"] < now]: _pending.pop(t, None)
    t = secrets.token_hex(4)
    _pending[t] = {"uid": uid, "kind": kind, "data": data or {}, "exp": now + 60}
    return t


def confirm_kb(token):
    return Markup([[Btn("✅ Confirm", callback_data=f"cm|ok|{token}"),
                    Btn("❌ Cancel", callback_data=f"cm|no|{token}")]])


async def _need_user(update, db):
    uid = update.effective_user.id
    if await db.fetchval("SELECT 1 FROM users WHERE user_id=$1", uid): return True
    await update.message.reply_text("❌ Send /start first!")
    return False


async def _owned(db, uid):
    rows = await db.fetch("SELECT id, card_key, locked FROM cm_cards WHERE user_id=$1", uid)
    return [(r["id"], core.BY_KEY[r["card_key"]], r["locked"]) for r in rows if r["card_key"] in core.BY_KEY]


async def _xi_ids(db, uid):
    rows = await db.fetch("SELECT card_id FROM cm_xi WHERE user_id=$1", uid)
    return {r["card_id"] for r in rows}


def _parse_filters(args):
    rar = fmt = None; page = 1
    for a in args:
        al = a.lower()
        if al.isdigit(): page = max(1, int(al))
        elif al.capitalize() in core.RARITIES: rar = al.capitalize()
        elif a.upper() in core.FORMATS: fmt = a.upper()
    return rar, fmt, page


# ================= /cmhelp =================
async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🏏 CL CRICKET MANAGER\n━━━━━━━━━━━━━━━━\n"
        "/starterpack - free 11 cards (one time)\n"
        "/missions - daily missions + free card\n"
        "/mycards - your cards\n"
        "/checkcard <id or name> - search a card\n"
        "/collection - collection progress\n"
        "/release <id|rarity> - sell for credits\n"
        "/squad - open the app: XI, batting order, captain\n"
        "/cm - open Cricket Manager app\n"
        "/challenge IPL - reply to a player to play 1v1\n"
        "/tournament IPL 8 - group tournament (admins)\n"
        "/cmtop - top managers\n"
        "/app - full CL app")


# ================= /starterpack =================
async def starterpack_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    db = await _db()
    try:
        if not await _need_user(update, db): return
        done = await db.fetchval("SELECT starter_at FROM cm_users WHERE user_id=$1", uid)
    finally:
        await _close_db(db)
    if done:
        await update.message.reply_text("⚠️ You already opened your Starter Pack.\nUse /mycards to see your cards.")
        return
    kb = [[Btn(f, callback_data=f"cm|sp|{f}|{uid}") for f in core.FORMATS]]
    await update.message.reply_text(
        "🎁 STARTER PACK (one time)\n11 cards: 4 BAT · 1 WK · 3 AR · 3 BWL\n\nChoose your format:",
        reply_markup=Markup(kb))


async def _do_starter(uid, fmt, db=None):
    own = db is None
    if own: db = await _db()
    try:
        async with db.transaction():
            got = await db.fetchval(
                "INSERT INTO cm_users (user_id, starter_at, starter_format) VALUES ($1, NOW(), $2) "
                "ON CONFLICT (user_id) DO UPDATE SET starter_at=NOW(), starter_format=$2 "
                "WHERE cm_users.starter_at IS NULL RETURNING user_id", uid, fmt)
            if not got: return None
            cards = core.starter_pack(fmt)
            out = []
            for c in cards:
                cid = await db.fetchval("INSERT INTO cm_cards (user_id, card_key, source) VALUES ($1,$2,'starter') RETURNING id", uid, c["k"])
                out.append((cid, c))
            return out
    finally:
        if own: await _close_db(db)


# ================= /mycards =================
async def _cards_page(uid, rar, fmt, page):
    db = await _db()
    try:
        owned = await _owned(db, uid)
        xi = await _xi_ids(db, uid)
    finally:
        await _close_db(db)
    items = [(i, c, l) for i, c, l in owned
             if (not rar or core.card_rarity(c) == rar) and (not fmt or c["f"] == fmt)]
    items.sort(key=lambda x: (-x[1]["o"], x[1]["n"], x[0]))
    total = len(items); pages = max(1, (total + PAGE - 1) // PAGE); page = min(page, pages)
    chunk = items[(page - 1) * PAGE: page * PAGE]
    if not total:
        return "📭 No cards found.\nGet cards from /starterpack and /missions.", None
    title = "🃏 MY CARDS" + (f" · {rar}" if rar else "") + (f" · {fmt}" if fmt else "")
    lines = [f"{title}  ({total})", "━━━━━━━━━━━━━━━━"]
    for i, c, l in chunk:
        lines.append(core.fmt_line(c, i, (" ⭐" if i in xi else "")))
    lines.append(f"\nPage {page}/{pages}")
    nav = []
    f = f"{rar or '-'}|{fmt or '-'}"
    if page > 1: nav.append(Btn("◀ Prev", callback_data=f"cm|pg|{uid}|{page-1}|{f}"))
    if page < pages: nav.append(Btn("Next ▶", callback_data=f"cm|pg|{uid}|{page+1}|{f}"))
    return "\n".join(lines), (Markup([nav]) if nav else None)


async def mycards_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    rar, fmt, page = _parse_filters(context.args or [])
    text, kb = await _cards_page(update.effective_user.id, rar, fmt, page)
    await update.message.reply_text(text, reply_markup=kb)


# ================= /card =================
async def checkcard_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Search any card by id (your own) or by player name."""
    uid = update.effective_user.id
    if not context.args:
        await update.message.reply_text("🔎 Usage:\n/checkcard <id>  (your card)\n/checkcard <player name>\nExample: /checkcard 12  or  /checkcard kohli")
        return
    q = " ".join(context.args).strip().lstrip("#")
    db = await _db()
    try:
        owned = await _owned(db, uid); xi = await _xi_ids(db, uid)
    finally:
        await _close_db(db)
    if q.isdigit():
        hit = next((x for x in owned if x[0] == int(q)), None)
        if not hit: await update.message.reply_text("❌ You don't have a card with that id."); return
        await update.message.reply_text(core.card_text(hit[1], hit[0], "⭐ In your XI" if hit[0] in xi else "")); return
    ql = q.lower()
    hits = [c for c in core.CATALOG if ql in c["n"].lower()]
    if not hits: await update.message.reply_text("❌ No player found with that name."); return
    players = {}
    for c in hits: players.setdefault(c["k"].split("-")[0], []).append(c)
    if len(players) > 1:
        lines = ["🔎 Several players match. Be more specific:"]
        for cs in sorted(players.values(), key=lambda v: -max(x["o"] for x in v))[:8]:
            lines.append(f"• {cs[0]['n']}  (best OVR {max(x['o'] for x in cs)})")
        await update.message.reply_text("\n".join(lines)); return
    cs = sorted(next(iter(players.values())), key=lambda c: core.FORMATS.index(c["f"]))
    have = {}
    for i, c, l in owned: have.setdefault(c["k"], []).append(i)
    lines = [f"🔎 {cs[0]['n']}", " · ".join(x for x in (cs[0].get("c"), cs[0].get("t")) if x), "━━━━━━━━━━━━━━━━"]
    for c in cs:
        mine = have.get(c["k"])
        lines.append(f"{core.EMOJI[core.card_rarity(c)]} {c['f']} · {c['r']} · OVR {c['o']} ({core.card_rarity(c)})" + (" est." if c.get("est") else "") + (f"  ✅ yours #{mine[0]}" + (f" ×{len(mine)}" if len(mine) > 1 else "") if mine else ""))
    await update.message.reply_text("\n".join(l for l in lines if l))


# ================= /collection =================
async def collection_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    db = await _db()
    try: owned = await _owned(db, uid)
    finally: await _close_db(db)
    keys = {c["k"] for _, c, _ in owned}
    lines = ["📚 COLLECTION", "━━━━━━━━━━━━━━━━"]
    for f in core.FORMATS:
        tot = [c for c in core.CATALOG if c["f"] == f]
        have = [c for c in tot if c["k"] in keys]
        lines.append(f"{f}: {len(have)}/{len(tot)}")
    lines.append("")
    for r in core.RARITIES[::-1]:
        tot = [c for c in core.CATALOG if core.card_rarity(c) == r]
        have = [c for c in tot if c["k"] in keys]
        lines.append(f"{core.EMOJI[r]} {r}: {len(have)}/{len(tot)}")
    lines.append(f"\nTotal cards owned: {len(owned)}")
    await update.message.reply_text("\n".join(lines))


# ================= /release /retain =================
async def release_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if not context.args:
        await update.message.reply_text(
            "Usage:\n/release <card id or name>\n/release common | rare | epic  (all unlocked cards of that rarity)\n\n"
            "Cards in your XI are never released. You always keep 11 cards and 1 WK.\n"
            "Value: Common 1,000 · Rare 1,500 · Epic 2,000 · Legendary 5,000 · Mythic 20,000")
        return
    a = " ".join(context.args).strip().lstrip("#")
    db = await _db()
    try:
        owned = await _owned(db, uid); xi = await _xi_ids(db, uid)
    finally:
        await _close_db(db)
    if not a.isdigit() and a.capitalize() not in core.RARITIES:
        m = sorted([x for x in owned if a.lower() in x[1]["n"].lower()], key=lambda x: (x[0] in xi, -x[1]["o"]))
        if not m: await update.message.reply_text("❌ No card with that name in your collection."); return
        if len(m) > 1:
            await update.message.reply_text("Several cards match. Use the id:\n" + "\n".join(core.fmt_line(x[1], x[0], " ⭐" if x[0] in xi else "") for x in m[:10])); return
        a = str(m[0][0])
    if a.isdigit():
        hit = next((x for x in owned if x[0] == int(a)), None)
        if not hit: await update.message.reply_text("❌ Card not found."); return
        i, c, l = hit
        if len(owned) <= core.MIN_CARDS:
            await update.message.reply_text(f"❌ You have only {len(owned)} cards. You must always keep at least {core.MIN_CARDS} cards and {core.MIN_WK} WK.\nGet more cards from /missions first."); return
        if i in xi: await update.message.reply_text("❌ This card is in your XI. Remove it from your XI in /squad first."); return
        ok, why = core.plan_release([(x[0], x[1]) for x in owned], [i])
        if not ok: await update.message.reply_text("❌ " + why); return
        ids = [i]; total = core.release_value(c)
        desc = core.fmt_line(c, i)
    else:
        r = a.capitalize()
        if r not in ("Common", "Rare", "Epic"):
            await update.message.reply_text("❌ Bulk release works for common, rare or epic only.\nLegendary / Mythic: release by card id.")
            return
        sel = [x for x in owned if core.card_rarity(x[1]) == r and x[0] not in xi]
        if not sel: await update.message.reply_text("📭 No releasable cards of that rarity."); return
        ids, why = core.plan_release([(x[0], x[1]) for x in owned], [x[0] for x in sel])
        if not ids: await update.message.reply_text("❌ " + why); return
        bycid = {x[0]: x[1] for x in sel}
        total = sum(core.release_value(bycid[i]) for i in ids)
        desc = f"{len(ids)} × {core.EMOJI[r]} {r} cards" + (f"\n(kept the rest: minimum {core.MIN_CARDS} cards / {core.MIN_WK} WK)" if len(ids) < len(sel) else "")
    tok = _mk(uid, "release", {"ids": ids})
    await update.message.reply_text(f"🗑 RELEASE\n{desc}\n💰 You get: {total:,} credits\n\nConfirm?", reply_markup=confirm_kb(tok))


async def _do_release(uid, ids, db=None):
    own = db is None
    if own: db = await _db()
    try:
        async with db.transaction():
            mine = await db.fetch("SELECT id, card_key FROM cm_cards WHERE user_id=$1 FOR UPDATE", uid)
            allm = [(r["id"], core.BY_KEY[r["card_key"]]) for r in mine if r["card_key"] in core.BY_KEY]
            ids, _why = core.plan_release(allm, list(ids))
            if not ids: return 0, 0, await db.fetchval("SELECT balance FROM users WHERE user_id=$1", uid)
            rows = await db.fetch(
                "DELETE FROM cm_cards WHERE user_id=$1 AND id = ANY($2::bigint[]) AND locked = FALSE "
                "AND id NOT IN (SELECT card_id FROM cm_xi WHERE user_id=$1) RETURNING card_key", uid, ids)
            total = sum(core.RELEASE[core.card_rarity(core.BY_KEY[r["card_key"]])] for r in rows if r["card_key"] in core.BY_KEY)
            if total: await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id=$2", total, uid)
            bal = await db.fetchval("SELECT balance FROM users WHERE user_id=$1", uid)
            return len(rows), total, bal
    finally:
        if own: await _close_db(db)


# ================= /missions =================
def _game_label(g): return {"mines": "Mines (/mines)", "tower": "Tower (/tower)", "ttt": "Tic Tac Toe (/ttt)", "rps": "Rock Paper Scissors (/rps)"}[g]


async def _mission_state(db, uid):
    d = today()
    await db.execute("INSERT INTO cm_missions (user_id, day) VALUES ($1,$2) ON CONFLICT DO NOTHING", uid, d)
    m = await db.fetchrow("SELECT match_done, game_done, card_claimed FROM cm_missions WHERE user_id=$1 AND day=$2", uid, d)
    spin = False
    last = await db.fetchval("SELECT last_claim FROM spin WHERE user_id=$1", uid)
    if last:
        try: spin = datetime.fromisoformat(str(last)).date() == d
        except ValueError: spin = False
    claim = (await db.fetchval("SELECT last_claim FROM claim WHERE user_id=$1", uid)) == d
    return {"spin": spin, "claim": bool(claim), "match": m["match_done"], "game": m["game_done"], "got": m["card_claimed"]}


async def missions_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    db = await _db()
    try:
        if not await _need_user(update, db): return
        s = await _mission_state(db, uid)
    finally:
        await _close_db(db)
    g = core.daily_game(today())
    tick = lambda b: "✅" if b else "⬜"
    n = sum([s["spin"], s["claim"], s["match"], s["game"]])
    lines = [f"📋 DAILY MISSIONS · resets in {reset_in()}", "━━━━━━━━━━━━━━━━",
             f"{tick(s['spin'])} Spin (/spin)",
             f"{tick(s['claim'])} Claim daily reward (/claim)",
             f"{tick(s['match'])} Finish a 1v1 cricket match (/CLcricket)",
             f"{tick(s['game'])} Play {_game_label(g)}",
             f"\nProgress: {n}/4"]
    kb = None
    if s["got"]: lines.append("🎁 Today's card claimed ✅")
    elif n == 4:
        lines.append("🎁 All done! Claim your card.")
        kb = Markup([[Btn("🎁 Claim Card", callback_data=f"cm|mc|{uid}")]])
    else: lines.append("Complete all 4 to win 1 card.")
    await update.message.reply_text("\n".join(lines), reply_markup=kb)


async def _do_claim_card(uid, db=None):
    own = db is None
    if own: db = await _db()
    try:
        async with db.transaction():
            s = await _mission_state(db, uid)
            if s["got"]: return "already"
            if not (s["spin"] and s["claim"] and s["match"] and s["game"]): return "incomplete"
            ok = await db.fetchval("UPDATE cm_missions SET card_claimed=TRUE WHERE user_id=$1 AND day=$2 AND card_claimed=FALSE RETURNING 1", uid, today())
            if not ok: return "already"
            c = core.daily_card()
            cid = await db.fetchval("INSERT INTO cm_cards (user_id, card_key, source) VALUES ($1,$2,'mission') RETURNING id", uid, c["k"])
            return cid, c
    finally:
        if own: await _close_db(db)


async def mark(uid, kind, game=None):
    """Called from tg.py when a game ends. kind: 'match' or 'game'. Never raises."""
    try:
        if _get_db is None or not uid: return
        if kind == "game" and game != core.daily_game(today()): return
        db = await _db()
        try:
            col = "match_done" if kind == "match" else "game_done"
            await db.execute(f"INSERT INTO cm_missions (user_id, day, {col}) VALUES ($1,$2,TRUE) "
                             f"ON CONFLICT (user_id, day) DO UPDATE SET {col}=TRUE", int(uid), today())
        finally:
            await _close_db(db)
    except Exception as e:
        print(f"cm mark error: {e}")


# ================= XI =================
def _fmt_arg(args):
    for a in args or []:
        if a.upper() in core.FORMATS: return a.upper()
    return None


async def _load_xi(db, uid, fmt):
    rows = await db.fetch("SELECT x.slot, x.card_id, c.card_key FROM cm_xi x JOIN cm_cards c ON c.id=x.card_id "
                          "WHERE x.user_id=$1 AND x.fmt=$2 ORDER BY x.slot", uid, fmt)
    meta = await db.fetchrow("SELECT captain, vice FROM cm_xi_meta WHERE user_id=$1 AND fmt=$2", uid, fmt)
    return [(r["card_id"], core.BY_KEY[r["card_key"]]) for r in rows], meta


def _xi_text(fmt, xi, meta):
    cap = meta["captain"] if meta else None; vc = meta["vice"] if meta else None
    lines = [f"🏏 {fmt} XI · Team OVR {core.team_ovr([c for _, c in xi])}", "━━━━━━━━━━━━━━━━"]
    for n, (i, c) in enumerate(xi, 1):
        lines.append(f"{n}. " + core.fmt_line(c, i, " (C)" if i == cap else " (VC)" if i == vc else ""))
    return "\n".join(lines)


def _base_url():
    import os
    return (os.environ.get("RENDER_EXTERNAL_URL") or "https://fantasy-bot-2-z3ch.onrender.com").rstrip("/")


async def squad_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Squad / XI / captain setup lives only in the mini app."""
    import os
    from telegram import WebAppInfo
    if update.effective_chat.type == "private":
        kb = Markup([[Btn("🏏 Open Squad", web_app=WebAppInfo(url=_base_url() + "/cm?tab=squad"))]])
    else:
        me = await context.bot.get_me()
        link = (os.environ.get("MINIAPP_LINK") or f"https://t.me/{me.username}").rstrip("/")
        sep = "&" if "?" in link else "?"
        kb = Markup([[Btn("🏏 Open Squad", url=f"{link}{sep}startapp=cmsquad")]])
    await update.message.reply_text("🏏 Build your playing XI, batting order, captain and vice-captain in the app.", reply_markup=kb)


async def _do_setxi(uid, fmt, ids, db=None, captain=None, vice=None):
    own = db is None
    if own: db = await _db()
    try:
        async with db.transaction():
            owned = {i: c for i, c, _ in await _owned(db, uid)}
            if any(i not in owned for i in ids): return False
            await db.execute("DELETE FROM cm_xi WHERE user_id=$1 AND fmt=$2", uid, fmt)
            for n, i in enumerate(ids, 1):
                await db.execute("INSERT INTO cm_xi (user_id, fmt, slot, card_id) VALUES ($1,$2,$3,$4)", uid, fmt, n, i)
            best = sorted(ids, key=lambda i: -owned[i]["o"])
            cap = captain if captain in ids else best[0]
            vc = vice if (vice in ids and vice != cap) else next(i for i in best if i != cap)
            await db.execute("INSERT INTO cm_xi_meta (user_id, fmt, captain, vice) VALUES ($1,$2,$3,$4) "
                             "ON CONFLICT (user_id, fmt) DO UPDATE SET captain=$3, vice=$4", uid, fmt, cap, vc)
            return True
    finally:
        if own: await _close_db(db)


# ================= callbacks =================
async def cb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; p = q.data.split("|"); uid = q.from_user.id
    NOTYOU = "❌ This button is not for you!"
    try:
        if p[1] in ("ok", "no"):
            v = _pending.get(p[2])
            if not v or v["exp"] < time.time():
                _pending.pop(p[2], None)
                await q.answer("⌛ Expired. Run the command again.", show_alert=True)
                try: await q.edit_message_reply_markup(None)
                except Exception: pass
                return
            if v["uid"] != uid: await q.answer(NOTYOU, show_alert=True); return
            _pending.pop(p[2], None)
            if p[1] == "no":
                await q.answer(); await q.edit_message_text("❌ Cancelled."); return
            await q.answer()
            await _run(q, uid, v)
        elif p[1] == "sp":
            if int(p[3]) != uid: await q.answer(NOTYOU, show_alert=True); return
            fmt = p[2]
            tok = _mk(uid, "starter", {"fmt": fmt})
            await q.answer()
            await q.edit_message_text(f"🎁 STARTER PACK · {fmt}\n11 cards: 4 BAT · 1 WK · 3 AR · 3 BWL\nOne time only.\n\nOpen it?", reply_markup=confirm_kb(tok))
        elif p[1] == "pg":
            if int(p[2]) != uid: await q.answer(NOTYOU, show_alert=True); return
            rar = None if p[4] == "-" else p[4]; fmt = None if p[5] == "-" else p[5]
            text, kb = await _cards_page(uid, rar, fmt, int(p[3]))
            await q.answer(); await q.edit_message_text(text, reply_markup=kb)
        elif p[1] in ("mr", "mx"):
            if int(p[2]) != uid: await q.answer(NOTYOU, show_alert=True); return
            cid = int(p[3])
            db = await _db()
            try: owned = await _owned(db, uid); xi = await _xi_ids(db, uid)
            finally: await _close_db(db)
            hit = next((x for x in owned if x[0] == cid), None)
            if not hit:
                await q.answer(); await q.edit_message_text("ℹ️ This card is no longer in your collection."); return
            if p[1] == "mr":
                await q.answer(); await q.edit_message_text("✅ Retained!\n" + core.fmt_line(hit[1], cid) + "\nIt is in your team cards."); return
            ok, why = core.plan_release([(x[0], x[1]) for x in owned], [cid])
            if not ok or cid in xi or hit[2]:
                await q.answer("❌ " + (why or "This card is locked or in your XI."), show_alert=True); return
            tok = _mk(uid, "release", {"ids": [cid]})
            await q.answer()
            await q.edit_message_text(f"🗑 RELEASE\n{core.fmt_line(hit[1], cid)}\n💰 You get: {core.release_value(hit[1]):,} credits\n\nConfirm?", reply_markup=confirm_kb(tok))
        elif p[1] == "mc":
            if int(p[2]) != uid: await q.answer(NOTYOU, show_alert=True); return
            tok = _mk(uid, "mcard")
            await q.answer()
            await q.edit_message_text("🎁 Claim today's mission card?", reply_markup=confirm_kb(tok))
    except Exception as e:
        print(f"cm callback error: {e}")
        try: await q.answer("⚠️ Something went wrong. Try again.", show_alert=True)
        except Exception: pass


async def _run(q, uid, v):
    k, d = v["kind"], v["data"]
    if k == "starter":
        out = await _do_starter(uid, d["fmt"])
        if out is None: await q.edit_message_text("⚠️ You already opened your Starter Pack."); return
        out.sort(key=lambda x: -x[1]["o"])
        lines = [f"🎁 STARTER PACK · {d['fmt']}", "━━━━━━━━━━━━━━━━"] + [core.fmt_line(c, i) for i, c in out]
        lines.append("\nBuild your XI: /squad")
        await q.edit_message_text("\n".join(lines))
    elif k == "release":
        n, total, bal = await _do_release(uid, d["ids"])
        if not n: await q.edit_message_text("⚠️ Nothing released. You must keep at least 11 cards and 1 WK, and XI cards stay."); return
        await q.edit_message_text(f"✅ Released {n} card(s)\n💰 +{total:,} credits\n💳 Balance: {bal:,}")
    elif k == "mcard":
        r = await _do_claim_card(uid)
        if r == "already": await q.edit_message_text("⚠️ Today's card is already claimed.")
        elif r == "incomplete": await q.edit_message_text("⚠️ Finish all 4 missions first (/missions).")
        else:
            kb = Markup([[Btn("✅ Retain", callback_data=f"cm|mr|{uid}|{r[0]}"),
                          Btn(f"🗑 Release +{core.release_value(r[1]):,}", callback_data=f"cm|mx|{uid}|{r[0]}")]])
            await q.edit_message_text("🎁 MISSION CARD\n━━━━━━━━━━━━━━━━\n" + core.card_text(r[1], r[0]) + "\n\nRetain = keep in your team cards\nRelease = sell for credits", reply_markup=kb)
    elif k == "setxi":
        ok = await _do_setxi(uid, d["fmt"], d["ids"])
        await q.edit_message_text("✅ XI saved." if ok else "⚠️ Could not save: cards changed.")
    elif k == "cap":
        col = "captain" if d["role"] == "captain" else "vice"
        db = await _db()
        try:
            n = await db.fetchval("SELECT 1 FROM cm_xi WHERE user_id=$1 AND fmt=$2 AND card_id=$3", uid, d["fmt"], d["id"])
            if not n: await q.edit_message_text("⚠️ That card is no longer in the XI."); return
            await db.execute(f"INSERT INTO cm_xi_meta (user_id, fmt, {col}) VALUES ($1,$2,$3) "
                             f"ON CONFLICT (user_id, fmt) DO UPDATE SET {col}=$3", uid, d["fmt"], d["id"])
        finally:
            await _close_db(db)
        await q.edit_message_text(f"✅ {'Captain' if col == 'captain' else 'Vice-captain'} set for {d['fmt']}.")


async def cm_app_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Opens the Cricket Manager mini app (missions, cards, squad)."""
    import os
    from telegram import WebAppInfo
    if update.effective_chat.type == "private":
        kb = Markup([[Btn("🏏 Open Cricket Manager", web_app=WebAppInfo(url=_base_url() + "/cm"))]])
    else:
        me = await context.bot.get_me()
        link = (os.environ.get("MINIAPP_LINK") or f"https://t.me/{me.username}").rstrip("/")
        sep = "&" if "?" in link else "?"
        kb = Markup([[Btn("🏏 Open Cricket Manager", url=f"{link}{sep}startapp=cm")]])
    await update.message.reply_text("🏏 CL Cricket Manager: missions, cards and your squad.", reply_markup=kb)


def register(app, get_db, close_db):
    global _get_db, _close_db
    _get_db, _close_db = get_db, close_db
    H = app.add_handler
    for name, fn in [("cmhelp", help_cmd), ("starterpack", starterpack_cmd), ("mycards", mycards_cmd),
                     ("checkcard", checkcard_cmd), ("card", checkcard_cmd), ("collection", collection_cmd), ("release", release_cmd),
                     ("missions", missions_cmd), ("squad", squad_cmd), ("cm", cm_app_cmd)]:
        H(CommandHandler(name, fn))
    H(CallbackQueryHandler(cb, pattern=r"^cm\|(ok|no|sp|pg|mc|mr|mx)\|"))
    try:
        import cm_tour; cm_tour.register(app)
    except Exception as e:
        print(f"cm tour init error: {e}")
