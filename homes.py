import asyncio, random
from datetime import datetime, timedelta, timezone
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import CommandHandler, CallbackQueryHandler, ContextTypes, ApplicationHandlerStop

CYCLE_H = 168
GRACE_H = 24
MOVE_IN = 2500
BILL = (2500, 3500)
LOOP_SEC = 300
GATED = ("spin", "claim", "claim_interest")

def _now():
    return datetime.now(timezone.utc)

def fmt_td(td):
    s = max(0, int(td.total_seconds()))
    d, r = divmod(s, 86400)
    h, r = divmod(r, 3600)
    m = r // 60
    return f"{d}d {h}h" if d else (f"{h}h {m}m" if h else f"{m}m")

def new_bills(next_bill, now):
    out = []
    while next_bill and now >= next_bill and len(out) < 8:
        out.append((next_bill, random.randint(*BILL)))
        next_bill += timedelta(hours=CYCLE_H)
    return out, next_bill

class Store:
    def __init__(self, get_db, close_db):
        self.get_db, self.close_db, self.ready = get_db, close_db, False

    async def ensure(self):
        if self.ready:
            return
        db = await self.get_db()
        try:
            await db.execute("""CREATE TABLE IF NOT EXISTS house_state (
                user_id BIGINT PRIMARY KEY, home BOOLEAN DEFAULT FALSE, next_bill TIMESTAMPTZ)""")
            await db.execute("""CREATE TABLE IF NOT EXISTS house_bills (
                id SERIAL PRIMARY KEY, user_id BIGINT, amount INT, issued TIMESTAMPTZ, paid BOOLEAN DEFAULT FALSE)""")
            self.ready = True
        finally:
            await self.close_db(db)

    async def get(self, uid):
        await self.ensure()
        db = await self.get_db()
        try:
            r = await db.fetchrow("SELECT * FROM house_state WHERE user_id = $1", uid)
            return dict(r) if r else {"user_id": uid, "home": False, "next_bill": None}
        finally:
            await self.close_db(db)

    async def set(self, uid, **f):
        await self.ensure()
        db = await self.get_db()
        try:
            await db.execute("INSERT INTO house_state (user_id) VALUES ($1) ON CONFLICT (user_id) DO NOTHING", uid)
            cols = list(f)
            if cols:
                sets = ", ".join(f"{c} = ${i + 1}" for i, c in enumerate(cols))
                await db.execute(f"UPDATE house_state SET {sets} WHERE user_id = ${len(cols) + 1}", *[f[c] for c in cols], uid)
        finally:
            await self.close_db(db)

    async def unpaid(self, uid):
        db = await self.get_db()
        try:
            rows = await db.fetch("SELECT id, amount, issued FROM house_bills WHERE user_id = $1 AND NOT paid ORDER BY issued", uid)
            return [dict(r) for r in rows]
        finally:
            await self.close_db(db)

    async def add_bills(self, uid, bills):
        db = await self.get_db()
        try:
            for issued, amt in bills:
                await db.execute("INSERT INTO house_bills (user_id, amount, issued) VALUES ($1, $2, $3)", uid, amt, issued)
        finally:
            await self.close_db(db)

    async def pay(self, uid, now, overdue_only=False):
        db = await self.get_db()
        try:
            async with db.transaction():
                q = "SELECT id, amount FROM house_bills WHERE user_id = $1 AND NOT paid"
                args = [uid]
                if overdue_only:
                    q += " AND issued <= $2"
                    args.append(now - timedelta(hours=GRACE_H))
                rows = await db.fetch(q + " FOR UPDATE", *args)
                if not rows:
                    return "none", 0, None
                total = sum(r["amount"] for r in rows)
                if overdue_only:
                    r = await db.fetchrow("UPDATE users SET balance = balance - $1 WHERE user_id = $2 RETURNING balance", total, uid)
                else:
                    r = await db.fetchrow("UPDATE users SET balance = balance - $1 WHERE user_id = $2 AND balance >= $1 RETURNING balance", total, uid)
                    if r is None:
                        return "poor", total, None
                await db.execute("UPDATE house_bills SET paid = TRUE WHERE id = ANY($1::int[])", [x["id"] for x in rows])
                return "ok", total, (r["balance"] if r else None)
        finally:
            await self.close_db(db)

    async def spend(self, uid, amt):
        db = await self.get_db()
        try:
            r = await db.fetchrow("UPDATE users SET balance = balance - $1 WHERE user_id = $2 AND balance >= $1 RETURNING balance", amt, uid)
            return r is not None
        finally:
            await self.close_db(db)

    async def due_users(self, now):
        await self.ensure()
        db = await self.get_db()
        try:
            rows = await db.fetch("""SELECT user_id FROM house_state WHERE home AND next_bill <= $1
                                     UNION SELECT user_id FROM house_bills WHERE NOT paid AND issued <= $2""",
                                  now, now - timedelta(hours=GRACE_H))
            return [r["user_id"] for r in rows]
        finally:
            await self.close_db(db)

S = None
IS_REG = None
_loop_task = None

def kb(action, uid, arg=""):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Confirm", callback_data=f"hm:{action}:{uid}:{arg}", api_kwargs={"style": "success"}),
        InlineKeyboardButton("❌ Cancel", callback_data=f"hm:cancel:{uid}:", api_kwargs={"style": "danger"})]])

async def refresh(uid, now=None):
    now = now or _now()
    st = await S.get(uid)
    notice = None
    if st.get("home") and st.get("next_bill"):
        bills, nxt = new_bills(st["next_bill"], now)
        if bills:
            await S.add_bills(uid, bills)
            await S.set(uid, next_bill=nxt)
            st["next_bill"] = nxt
    status, total, bal = await S.pay(uid, now, overdue_only=True)
    if status == "ok":
        notice = (f"⚠️ BILL AUTO-DEDUCTED\nYou did not pay in time, so {total:,} credits were taken automatically.\n"
                  f"💰 Balance: {bal:,}" if bal is not None else f"⚠️ {total:,} credits were auto-deducted for bills.")
    un = await S.unpaid(uid) if st.get("home") else []
    return st, un, notice

async def _loop(bot):
    while True:
        try:
            for uid in await S.due_users(_now()):
                st, un, notice = await refresh(uid)
                if notice:
                    try:
                        await bot.send_message(uid, notice)
                    except Exception:
                        pass
        except Exception as e:
            print(f"homes loop error: {e}")
        await asyncio.sleep(LOOP_SEC)

def ensure_loop(bot):
    global _loop_task
    if _loop_task is None or _loop_task.done():
        _loop_task = asyncio.create_task(_loop(bot))

async def _start(update, context):
    ensure_loop(context.bot)
    uid = update.effective_user.id
    if not await IS_REG(uid):
        await update.message.reply_text("❌ Send /start first!")
        return None, None, None
    st, un, notice = await refresh(uid)
    if notice:
        await update.message.reply_text(notice)
    return uid, st, un

def bills_text(un, now):
    lines, total = [], 0
    for i, b in enumerate(un, 1):
        due = b["issued"] + timedelta(hours=GRACE_H)
        lines.append(f"{i}. {b['amount']:,} — auto-deduct in {fmt_td(due - now)}")
        total += b["amount"]
    return lines, total

async def gate(update: Update, context: ContextTypes.DEFAULT_TYPE):
    ensure_loop(context.bot)
    uid = update.effective_user.id
    try:
        if not await IS_REG(uid):
            return
        st, un, notice = await refresh(uid)
        if notice:
            await update.message.reply_text(notice)
        if not st.get("home"):
            cmd = (update.message.text or "").split()[0].split("@")[0]
            await update.message.reply_text(f"🏚️ You need a home to use {cmd}!\nRent one with /rent")
            raise ApplicationHandlerStop
    except ApplicationHandlerStop:
        raise
    except Exception as e:
        print(f"homes gate error: {e}")

async def home_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid, st, un = await _start(update, context)
    if uid is None:
        return
    now = _now()
    if not st.get("home"):
        await update.message.reply_text(
            "🏚️ You are homeless.\n\nWithout a home you CANNOT use:\n• /spin\n• /claim\n• /claim_interest\n\n"
            f"🏠 Rent a house: {MOVE_IN:,} credits now, then a bill every 7 days.\nUse /rent")
        return
    lines = ["🏠 YOUR HOME", "━━━━━━━━━━━━━━━━━━━━", f"Weekly bill: {BILL[0]:,}-{BILL[1]:,}",
             f"Next bill in: {fmt_td(st['next_bill'] - now)}"]
    if un:
        bl, total = bills_text(un, now)
        lines += ["", "📬 Unpaid bills:"] + bl + [f"Total: {total:,}", "Pay with /paybill"]
    else:
        lines.append("✅ No unpaid bills")
    await update.message.reply_text("\n".join(lines))

async def rent_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid, st, un = await _start(update, context)
    if uid is None:
        return
    if st.get("home"):
        await update.message.reply_text("🏠 You already have a home. See /home")
        return
    await update.message.reply_text(
        f"🏠 Rent a house?\nMove-in (first week): {MOVE_IN:,} credits\n"
        f"Then a bill of {BILL[0]:,}-{BILL[1]:,} every 7 days.\n\n"
        f"⚠️ If you don't pay a bill within {GRACE_H}h, it is auto-deducted and your balance can go NEGATIVE.\n\n"
        "You get: /spin, /claim, /claim_interest",
        reply_markup=kb("rent", uid))

async def paybill_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid, st, un = await _start(update, context)
    if uid is None:
        return
    if not st.get("home"):
        await update.message.reply_text("🏚️ You have no home, so no bills. Use /rent.")
        return
    if not un:
        await update.message.reply_text("✅ No unpaid bills.\nNext bill in " + fmt_td(st["next_bill"] - _now()))
        return
    bl, total = bills_text(un, _now())
    await update.message.reply_text(
        "💳 PAY BILLS\n━━━━━━━━━━━━━━━━━━━━\n" + "\n".join(bl) + f"\nTotal: {total:,} credits\n\n"
        f"⚠️ Warning: if you don't pay, it will be auto-deducted after the timer and your balance can go negative (like -{total:,}).",
        reply_markup=kb("pay", uid))

async def moveout_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid, st, un = await _start(update, context)
    if uid is None:
        return
    if not st.get("home"):
        await update.message.reply_text("🏚️ You have no home.")
        return
    if un:
        await update.message.reply_text("❌ Pay your unpaid bills first (/paybill).")
        return
    await update.message.reply_text("🚪 Move out? You will lose /spin, /claim and /claim_interest. Rent paid is not refunded.",
                                    reply_markup=kb("out", uid))

async def _edit(q, text):
    try:
        await q.edit_message_text(text)
    except Exception as e:
        if "not modified" not in str(e).lower():
            print(f"homes edit error: {e}")

async def hm_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    try:
        _, action, uid_s, arg = q.data.split(":", 3)
        uid = int(uid_s)
    except Exception:
        await q.answer()
        return
    if q.from_user.id != uid:
        await q.answer("❌ This is not your button!", show_alert=True)
        return
    try:
        await q.answer()
    except Exception:
        pass
    if action == "cancel":
        await _edit(q, "❌ Cancelled.")
        return
    try:
        now = _now()
        st, un, notice = await refresh(uid, now)
        if action == "rent":
            if st.get("home"):
                await _edit(q, "🏠 You already have a home.")
                return
            if not await S.spend(uid, MOVE_IN):
                await _edit(q, f"❌ You need {MOVE_IN:,} credits to move in.")
                return
            await S.set(uid, home=True, next_bill=now + timedelta(hours=CYCLE_H))
            await _edit(q, f"🏠 You moved in!\nFirst week paid: {MOVE_IN:,}\nNext bill in 7 days.\n/spin, /claim and /claim_interest are unlocked.")
        elif action == "pay":
            status, total, bal = await S.pay(uid, now)
            if status == "none":
                await _edit(q, "✅ You have no bills to pay.")
            elif status == "poor":
                await _edit(q, f"❌ Not enough credits. You need {total:,}.")
            else:
                await _edit(q, f"✅ BILLS PAID\n💳 Total: {total:,} credits")
        elif action == "out":
            if not st.get("home") or un:
                await _edit(q, "❌ You cannot move out right now.")
                return
            await S.set(uid, home=False, next_bill=None)
            await _edit(q, "🚪 You moved out. Use /rent for a new place.")
    except Exception:
        import traceback
        print("homes callback error:\n" + traceback.format_exc())
        await _edit(q, "❌ Something went wrong. Please try again.")

def register_homes(app, get_db, close_db, is_registered):
    global S, IS_REG
    S = Store(get_db, close_db)
    IS_REG = is_registered
    app.add_handler(CommandHandler(list(GATED), gate), group=-2)
    for name, fn in (("home", home_cmd), ("rent", rent_cmd), ("paybill", paybill_cmd),
                     ("paybills", paybill_cmd), ("moveout", moveout_cmd)):
        app.add_handler(CommandHandler(name, fn))
    app.add_handler(CallbackQueryHandler(hm_callback, pattern="^hm:"))
