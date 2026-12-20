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
        "/card <id or name> - card details\n"
        "/collection - collection progress\n"
        "/release <id|rarity> - sell for credits\n"
        "/retain <id> - lock / unlock a card\n"
        "/squad - your playing XIs\n"
        "/bestxi <format> - auto best XI\n"
        "/setxi <format> <11 card ids>\n"
        "/captain <format> <id>\n"
        "/vicecaptain <format> <id>\n"
        "Formats: IPL, T20I, ODI, TEST")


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


async def _do_starter(uid, fmt):
    db = await _db()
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
        await _close_db(db)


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
        lines.append(core.fmt_line(c, i, (" ⭐" if i in xi else "") + (" 🔒" if l else "")))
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
async def card_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if not context.args:
        await update.message.reply_text("Usage: /card <id or name>\nExample: /card 12  or  /card kohli")
        return
    q = " ".join(context.args).strip().lstrip("#")
    db = await _db()
    try:
        owned = await _owned(db, uid); xi = await _xi_ids(db, uid)
    finally:
        await _close_db(db)
    hit = None
    if q.isdigit(): hit = next((x for x in owned if x[0] == int(q)), None)
    else:
        m = sorted([x for x in owned if q.lower() in x[1]["n"].lower()], key=lambda x: -x[1]["o"])
        hit = m[0] if m else None
    if not hit:
        await update.message.reply_text("❌ Card not found in your collection.")
        return
    i, c, l = hit
    st = " · ".join(s for s in ("⭐ In XI" if i in xi else "", "🔒 Locked" if l else "") if s)
    await update.message.reply_text(core.card_text(c, i, st))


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
            "Usage:\n/release <card id>\n/release common | rare | epic  (all unlocked cards of that rarity)\n\n"
            "Cards in your XI or locked (🔒) are never released.\n"
            "Value: Common 1,000 · Rare 1,500 · Epic 2,000 · Legendary 5,000 · Mythic 20,000")
        return
    a = context.args[0].lstrip("#")
    db = await _db()
    try:
        owned = await _owned(db, uid); xi = await _xi_ids(db, uid)
    finally:
        await _close_db(db)
    if a.isdigit():
        hit = next((x for x in owned if x[0] == int(a)), None)
        if not hit: await update.message.reply_text("❌ Card not found."); return
        i, c, l = hit
        if i in xi: await update.message.reply_text("❌ This card is in your XI. Change your XI first."); return
        if l: await update.message.reply_text("🔒 This card is locked. Use /retain to unlock it."); return
        ids = [i]; total = core.release_value(c)
        desc = core.fmt_line(c, i)
    else:
        r = a.capitalize()
        if r not in ("Common", "Rare", "Epic"):
            await update.message.reply_text("❌ Bulk release works for common, rare or epic only.\nLegendary / Mythic: release by card id.")
            return
        sel = [x for x in owned if core.card_rarity(x[1]) == r and x[0] not in xi and not x[2]]
        if not sel: await update.message.reply_text("📭 No releasable cards of that rarity."); return
        ids = [x[0] for x in sel]; total = sum(core.release_value(x[1]) for x in sel)
        desc = f"{len(ids)} × {core.EMOJI[r]} {r} cards"
    tok = _mk(uid, "release", {"ids": ids})
    await update.message.reply_text(f"🗑 RELEASE\n{desc}\n💰 You get: {total:,} credits\n\nConfirm?", reply_markup=confirm_kb(tok))


async def _do_release(uid, ids):
    db = await _db()
    try:
        async with db.transaction():
            rows = await db.fetch(
                "DELETE FROM cm_cards WHERE user_id=$1 AND id = ANY($2::bigint[]) AND locked = FALSE "
                "AND id NOT IN (SELECT card_id FROM cm_xi WHERE user_id=$1) RETURNING card_key", uid, ids)
            total = sum(core.RELEASE[core.card_rarity(core.BY_KEY[r["card_key"]])] for r in rows if r["card_key"] in core.BY_KEY)
            if total: await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id=$2", total, uid)
            bal = await db.fetchval("SELECT balance FROM users WHERE user_id=$1", uid)
            return len(rows), total, bal
    finally:
        await _close_db(db)


async def retain_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    a = (context.args[0].lstrip("#") if context.args else "")
    if not a.isdigit():
        await update.message.reply_text("Usage: /retain <card id>\nLocks a card so it can never be released. Use again to unlock.")
        return
    db = await _db()
    try: owned = await _owned(db, uid)
    finally: await _close_db(db)
    hit = next((x for x in owned if x[0] == int(a)), None)
    if not hit: await update.message.reply_text("❌ Card not found."); return
    i, c, l = hit
    tok = _mk(uid, "retain", {"id": i, "to": not l})
    await update.message.reply_text(f"{'🔒 LOCK' if not l else '🔓 UNLOCK'}\n{core.fmt_line(c, i)}\n\nConfirm?", reply_markup=confirm_kb(tok))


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


async def _do_claim_card(uid):
    db = await _db()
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
        await _close_db(db)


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


async def squad_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    fmt = _fmt_arg(context.args)
    db = await _db()
    try:
        if fmt:
            xi, meta = await _load_xi(db, uid, fmt)
            if not xi:
                await update.message.reply_text(f"❌ No {fmt} XI yet.\nTry /bestxi {fmt}"); return
            await update.message.reply_text(_xi_text(fmt, xi, meta)); return
        lines = ["🏏 MY SQUADS", "━━━━━━━━━━━━━━━━"]
        for f in core.FORMATS:
            xi, _ = await _load_xi(db, uid, f)
            lines.append(f"{f}: " + (f"set · OVR {core.team_ovr([c for _, c in xi])}" if xi else "not set"))
        lines.append("\nDetails: /squad IPL\nAuto pick: /bestxi IPL")
    finally:
        await _close_db(db)
    await update.message.reply_text("\n".join(lines))


async def bestxi_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id; fmt = _fmt_arg(context.args)
    if not fmt: await update.message.reply_text("Usage: /bestxi IPL | T20I | ODI | TEST"); return
    db = await _db()
    try: owned = await _owned(db, uid)
    finally: await _close_db(db)
    xi = core.best_xi([(i, c) for i, c, _ in owned], fmt)
    if not xi:
        await update.message.reply_text(f"❌ Can't build a {fmt} XI yet.\nYou need 11 different {fmt} cards with at least 1 WK and 5 bowling options (BWL/AR).")
        return
    tok = _mk(uid, "setxi", {"fmt": fmt, "ids": [i for i, _ in xi]})
    await update.message.reply_text(_xi_text(fmt, xi, {"captain": sorted(xi, key=lambda x: -x[1]["o"])[0][0], "vice": sorted(xi, key=lambda x: -x[1]["o"])[1][0]}) +
                                    "\n\nSave this XI?", reply_markup=confirm_kb(tok))


async def setxi_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id; args = context.args or []
    fmt = _fmt_arg(args[:1])
    ids = [a.lstrip("#") for a in args[1:]]
    if not fmt or len(ids) != 11 or not all(a.isdigit() for a in ids):
        await update.message.reply_text("Usage: /setxi <format> <11 card ids>\nExample: /setxi IPL 1 2 3 4 5 6 7 8 9 10 11\nOrder = batting order. Easier: /bestxi IPL")
        return
    ids = [int(a) for a in ids]
    db = await _db()
    try: owned = {i: c for i, c, _ in await _owned(db, uid)}
    finally: await _close_db(db)
    if len(set(ids)) != 11: await update.message.reply_text("❌ Use 11 different cards."); return
    if any(i not in owned for i in ids): await update.message.reply_text("❌ One or more card ids are not yours."); return
    cards = [owned[i] for i in ids]
    if any(c["f"] != fmt for c in cards): await update.message.reply_text(f"❌ All cards must be {fmt} cards."); return
    if len({c["k"] for c in cards}) != 11: await update.message.reply_text("❌ Same player twice is not allowed."); return
    err = core.validate_xi(cards)
    if err: await update.message.reply_text("❌ " + err); return
    xi = list(zip(ids, cards))
    tok = _mk(uid, "setxi", {"fmt": fmt, "ids": ids})
    await update.message.reply_text(_xi_text(fmt, xi, None) + "\n\nSave this XI?", reply_markup=confirm_kb(tok))


async def _do_setxi(uid, fmt, ids):
    db = await _db()
    try:
        async with db.transaction():
            owned = {i: c for i, c, _ in await _owned(db, uid)}
            if any(i not in owned for i in ids): return False
            await db.execute("DELETE FROM cm_xi WHERE user_id=$1 AND fmt=$2", uid, fmt)
            for n, i in enumerate(ids, 1):
                await db.execute("INSERT INTO cm_xi (user_id, fmt, slot, card_id) VALUES ($1,$2,$3,$4)", uid, fmt, n, i)
            best = sorted(ids, key=lambda i: -owned[i]["o"])
            await db.execute("INSERT INTO cm_xi_meta (user_id, fmt, captain, vice) VALUES ($1,$2,$3,$4) "
                             "ON CONFLICT (user_id, fmt) DO UPDATE SET captain=$3, vice=$4", uid, fmt, best[0], best[1])
            return True
    finally:
        await _close_db(db)


def _cap_cmd(role):
    async def cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
        uid = update.effective_user.id; args = context.args or []
        fmt = _fmt_arg(args[:1]); a = (args[1].lstrip("#") if len(args) > 1 else "")
        name = "captain" if role == "captain" else "vicecaptain"
        if not fmt or not a.isdigit():
            await update.message.reply_text(f"Usage: /{name} <format> <card id>\nThe card must be in that XI."); return
        db = await _db()
        try:
            xi, meta = await _load_xi(db, uid, fmt)
        finally:
            await _close_db(db)
        hit = next((x for x in xi if x[0] == int(a)), None)
        if not hit: await update.message.reply_text(f"❌ That card is not in your {fmt} XI."); return
        other = (meta["vice"] if role == "captain" else meta["captain"]) if meta else None
        if other == hit[0]: await update.message.reply_text("❌ Captain and vice-captain must be different players."); return
        tok = _mk(uid, "cap", {"fmt": fmt, "id": hit[0], "role": role})
        await update.message.reply_text(f"{'👑 CAPTAIN' if role == 'captain' else '🎖 VICE-CAPTAIN'} ({fmt})\n{core.fmt_line(hit[1], hit[0])}\n\nConfirm?", reply_markup=confirm_kb(tok))
    return cmd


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
        lines.append("\nNext: /bestxi " + d["fmt"])
        await q.edit_message_text("\n".join(lines))
    elif k == "release":
        n, total, bal = await _do_release(uid, d["ids"])
        if not n: await q.edit_message_text("⚠️ Nothing was released (cards changed or locked)."); return
        await q.edit_message_text(f"✅ Released {n} card(s)\n💰 +{total:,} credits\n💳 Balance: {bal:,}")
    elif k == "retain":
        db = await _db()
        try: await db.execute("UPDATE cm_cards SET locked=$1 WHERE id=$2 AND user_id=$3", d["to"], d["id"], uid)
        finally: await _close_db(db)
        await q.edit_message_text(f"{'🔒 Locked' if d['to'] else '🔓 Unlocked'} card #{d['id']}")
    elif k == "mcard":
        r = await _do_claim_card(uid)
        if r == "already": await q.edit_message_text("⚠️ Today's card is already claimed.")
        elif r == "incomplete": await q.edit_message_text("⚠️ Finish all 4 missions first (/missions).")
        else: await q.edit_message_text("🎁 MISSION CARD\n━━━━━━━━━━━━━━━━\n" + core.card_text(r[1], r[0]))
    elif k == "setxi":
        ok = await _do_setxi(uid, d["fmt"], d["ids"])
        await q.edit_message_text(f"✅ {d['fmt']} XI saved.\nSee it: /squad {d['fmt']}" if ok else "⚠️ Could not save: cards changed.")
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


def register(app, get_db, close_db):
    global _get_db, _close_db
    _get_db, _close_db = get_db, close_db
    H = app.add_handler
    for name, fn in [("cmhelp", help_cmd), ("starterpack", starterpack_cmd), ("mycards", mycards_cmd),
                     ("card", card_cmd), ("collection", collection_cmd), ("release", release_cmd),
                     ("retain", retain_cmd), ("missions", missions_cmd), ("squad", squad_cmd),
                     ("bestxi", bestxi_cmd), ("setxi", setxi_cmd),
                     ("captain", _cap_cmd("captain")), ("vicecaptain", _cap_cmd("vice"))]:
        H(CommandHandler(name, fn))
    H(CallbackQueryHandler(cb, pattern=r"^cm\|"))
