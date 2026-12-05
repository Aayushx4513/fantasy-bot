import random
from datetime import datetime, timedelta, timezone
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import CommandHandler, CallbackQueryHandler, ContextTypes

CYCLE_H = 168
GRACE_H = 24
PENALTY = 0.05
PENALTY_CAP = 0.5
EVICT_AT = 3
EVICT_LOCK_H = 48
MAX_ACCRUE = 6

HOMES = {
    "room":      dict(name="Rented Room",  emoji="🛏️", rent=800,   util=(300, 500),    desc="Small and cheap"),
    "flat":      dict(name="1BHK Flat",    emoji="🏠", rent=2200,  util=(600, 900),    desc="Comfortable living"),
    "apartment": dict(name="Apartment",    emoji="🏢", rent=5500,  util=(1200, 1800),  desc="City life"),
    "villa":     dict(name="Villa",        emoji="🏡", rent=14000, util=(3000, 4500),  desc="Luxury living"),
}

def _now():
    return datetime.now(timezone.utc)

def fmt_td(td):
    s = max(0, int(td.total_seconds()))
    d, r = divmod(s, 86400)
    h, r = divmod(r, 3600)
    m = r // 60
    return f"{d}d {h}h" if d else (f"{h}h {m}m" if h else f"{m}m")

def penalty(amount, issued, now):
    late = now - issued - timedelta(hours=GRACE_H)
    if late.total_seconds() <= 0:
        return 0
    days = int(late.total_seconds() // 86400) + 1
    return int(amount * min(PENALTY * days, PENALTY_CAP))

def new_bills(home, next_bill, now):
    out = []
    h = HOMES[home]
    while next_bill and now >= next_bill and len(out) < MAX_ACCRUE:
        out.append((next_bill, h["rent"] + random.randint(*h["util"])))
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
            await db.execute("""CREATE TABLE IF NOT EXISTS home_state (
                user_id BIGINT PRIMARY KEY, home TEXT, next_bill TIMESTAMPTZ, evict_until TIMESTAMPTZ)""")
            await db.execute("""CREATE TABLE IF NOT EXISTS home_bills (
                id SERIAL PRIMARY KEY, user_id BIGINT, amount INT, issued TIMESTAMPTZ, paid BOOLEAN DEFAULT FALSE)""")
            self.ready = True
        finally:
            await self.close_db(db)

    async def get(self, uid):
        await self.ensure()
        db = await self.get_db()
        try:
            r = await db.fetchrow("SELECT * FROM home_state WHERE user_id = $1", uid)
            return dict(r) if r else {"user_id": uid, "home": None, "next_bill": None, "evict_until": None}
        finally:
            await self.close_db(db)

    async def set(self, uid, **f):
        await self.ensure()
        db = await self.get_db()
        try:
            await db.execute("INSERT INTO home_state (user_id) VALUES ($1) ON CONFLICT (user_id) DO NOTHING", uid)
            cols = list(f)
            if cols:
                sets = ", ".join(f"{c} = ${i + 1}" for i, c in enumerate(cols))
                await db.execute(f"UPDATE home_state SET {sets} WHERE user_id = ${len(cols) + 1}", *[f[c] for c in cols], uid)
        finally:
            await self.close_db(db)

    async def unpaid(self, uid):
        db = await self.get_db()
        try:
            rows = await db.fetch("SELECT id, amount, issued FROM home_bills WHERE user_id = $1 AND NOT paid ORDER BY issued", uid)
            return [dict(r) for r in rows]
        finally:
            await self.close_db(db)

    async def add_bills(self, uid, bills):
        db = await self.get_db()
        try:
            for issued, amt in bills:
                await db.execute("INSERT INTO home_bills (user_id, amount, issued) VALUES ($1, $2, $3)", uid, amt, issued)
        finally:
            await self.close_db(db)

    async def clear_bills(self, uid):
        db = await self.get_db()
        try:
            await db.execute("DELETE FROM home_bills WHERE user_id = $1 AND NOT paid", uid)
        finally:
            await self.close_db(db)

    async def pay_all(self, uid, now):
        db = await self.get_db()
        try:
            async with db.transaction():
                rows = await db.fetch("SELECT id, amount, issued FROM home_bills WHERE user_id = $1 AND NOT paid FOR UPDATE", uid)
                base = sum(r["amount"] for r in rows)
                pen = sum(penalty(r["amount"], r["issued"], now) for r in rows)
                if not rows:
                    return None, 0, 0
                r = await db.fetchrow("UPDATE users SET balance = balance - $1 WHERE user_id = $2 AND balance >= $1 RETURNING balance",
                                      base + pen, uid)
                if r is None:
                    return False, base, pen
                await db.execute("UPDATE home_bills SET paid = TRUE WHERE user_id = $1 AND NOT paid", uid)
                return True, base, pen
        finally:
            await self.close_db(db)

    async def spend(self, uid, amt):
        db = await self.get_db()
        try:
            r = await db.fetchrow("UPDATE users SET balance = balance - $1 WHERE user_id = $2 AND balance >= $1 RETURNING balance", amt, uid)
            return r is not None
        finally:
            await self.close_db(db)

S = None
IS_REG = None

def kb(action, uid, arg=""):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Confirm", callback_data=f"hm:{action}:{uid}:{arg}", api_kwargs={"style": "success"}),
        InlineKeyboardButton("❌ Cancel", callback_data=f"hm:cancel:{uid}:", api_kwargs={"style": "danger"})]])

async def refresh(uid, now=None):
    now = now or _now()
    st = await S.get(uid)
    notice = None
    if st.get("home") and st.get("next_bill"):
        bills, nxt = new_bills(st["home"], st["next_bill"], now)
        if bills:
            await S.add_bills(uid, bills)
            await S.set(uid, next_bill=nxt)
            st["next_bill"] = nxt
    un = await S.unpaid(uid) if st.get("home") else []
    if st.get("home") and len(un) >= EVICT_AT:
        await S.clear_bills(uid)
        await S.set(uid, home=None, next_bill=None, evict_until=now + timedelta(hours=EVICT_LOCK_H))
        st.update(home=None, next_bill=None, evict_until=now + timedelta(hours=EVICT_LOCK_H))
        un = []
        notice = (f"🚨 EVICTED!\nYou missed {EVICT_AT} bills and lost your home.\n"
                  f"You cannot rent a new place for {EVICT_LOCK_H} hours.")
    return st, un, notice

async def _start(update):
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
        p = penalty(b["amount"], b["issued"], now)
        due = b["issued"] + timedelta(hours=GRACE_H)
        tag = f"⚠️ late, penalty +{p:,}" if p else f"due in {fmt_td(due - now)}"
        lines.append(f"{i}. {b['amount']:,} — {tag}")
        total += b["amount"] + p
    return lines, total

async def home_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid, st, un = await _start(update)
    if uid is None:
        return
    now = _now()
    if not st.get("home"):
        extra = ""
        if st.get("evict_until") and now < st["evict_until"]:
            extra = f"\n🚫 Eviction lock: {fmt_td(st['evict_until'] - now)} left"
        await update.message.reply_text("🏚️ You are homeless.\nUse /rent to find a place." + extra)
        return
    h = HOMES[st["home"]]
    lines = [f"{h['emoji']} YOUR HOME", "━━━━━━━━━━━━━━━━━━━━", f"{h['name']}",
             f"Rent: {h['rent']:,}/week + utilities {h['util'][0]:,}-{h['util'][1]:,}",
             f"Next bill in: {fmt_td(st['next_bill'] - now)}"]
    if un:
        bl, total = bills_text(un, now)
        lines += ["", f"📬 Unpaid bills: {len(un)}/{EVICT_AT} (eviction at {EVICT_AT})"] + bl + [f"Total: {total:,}", "Pay with /paybills"]
    else:
        lines.append("✅ No unpaid bills")
    await update.message.reply_text("\n".join(lines))

async def rent_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid, st, un = await _start(update)
    if uid is None:
        return
    now = _now()
    args = context.args or []
    if args:
        key = args[0].lower()
        if key not in HOMES:
            await update.message.reply_text("❌ Unknown home. See /rent")
            return
        h = HOMES[key]
        if st.get("evict_until") and now < st["evict_until"]:
            await update.message.reply_text(f"🚫 You are evicted. Try again in {fmt_td(st['evict_until'] - now)}.")
            return
        if st.get("home") == key:
            await update.message.reply_text("🏠 You already live here.")
            return
        if un:
            await update.message.reply_text("❌ Pay your unpaid bills first (/paybills).")
            return
        await update.message.reply_text(
            f"{h['emoji']} Rent {h['name']}?\nFirst week rent (paid now): {h['rent']:,} credits\n"
            f"After that: {h['rent']:,}/week + utilities",
            reply_markup=kb("rent", uid, key))
        return
    lines = ["🏘️ HOMES FOR RENT", "━━━━━━━━━━━━━━━━━━━━"]
    for k, h in HOMES.items():
        mark = " ✅ (yours)" if st.get("home") == k else ""
        lines.append(f"{h['emoji']} {h['name']}{mark}\n   {h['rent']:,}/week + utilities ~{h['util'][0]:,}-{h['util'][1]:,}\n   {h['desc']}  →  /rent {k}")
    lines.append(f"\n📬 A bill comes every 7 days. Pay within {GRACE_H}h or pay {int(PENALTY * 100)}%/day extra.\n"
                 f"🚨 {EVICT_AT} unpaid bills = eviction.")
    await update.message.reply_text("\n".join(lines))

async def bills_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid, st, un = await _start(update)
    if uid is None:
        return
    if not st.get("home"):
        await update.message.reply_text("🏚️ You have no home, so no bills. Use /rent.")
        return
    if not un:
        await update.message.reply_text("✅ No unpaid bills.\nNext bill in " + fmt_td(st["next_bill"] - _now()))
        return
    bl, total = bills_text(un, _now())
    await update.message.reply_text("📬 UNPAID BILLS\n━━━━━━━━━━━━━━━━━━━━\n" + "\n".join(bl) + f"\nTotal: {total:,}\nPay with /paybills")

async def paybills_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid, st, un = await _start(update)
    if uid is None:
        return
    if not un:
        await update.message.reply_text("✅ You have no bills to pay.")
        return
    bl, total = bills_text(un, _now())
    await update.message.reply_text("💳 Pay all bills?\n" + "\n".join(bl) + f"\nTotal: {total:,} credits", reply_markup=kb("pay", uid))

async def moveout_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid, st, un = await _start(update)
    if uid is None:
        return
    if not st.get("home"):
        await update.message.reply_text("🏚️ You have no home.")
        return
    if un:
        await update.message.reply_text("❌ Pay your unpaid bills first (/paybills).")
        return
    await update.message.reply_text("🚪 Move out? Rent already paid is not refunded.", reply_markup=kb("out", uid))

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
        if notice:
            await _edit(q, notice)
            return
        if action == "rent":
            h = HOMES.get(arg)
            if not h or un or st.get("home") == arg or (st.get("evict_until") and now < st["evict_until"]):
                await _edit(q, "❌ You cannot rent this home right now.")
                return
            if not await S.spend(uid, h["rent"]):
                await _edit(q, f"❌ You need {h['rent']:,} credits for the first week.")
                return
            await S.set(uid, home=arg, next_bill=now + timedelta(hours=CYCLE_H))
            await _edit(q, f"{h['emoji']} You moved into {h['name']}!\nFirst week paid: {h['rent']:,}\nNext bill in 7 days. Check /home")
        elif action == "pay":
            ok, base, pen = await S.pay_all(uid, now)
            if ok is None:
                await _edit(q, "✅ You have no bills to pay.")
            elif not ok:
                await _edit(q, f"❌ Not enough credits. You need {base + pen:,}.")
            else:
                await _edit(q, f"✅ BILLS PAID\nBills: {base:,}\nLate penalty: {pen:,}\n💳 Total: {base + pen:,} credits")
        elif action == "out":
            if not st.get("home") or un:
                await _edit(q, "❌ You cannot move out right now.")
                return
            await S.set(uid, home=None, next_bill=None)
            await _edit(q, "🚪 You moved out. See /rent for a new place.")
    except Exception:
        import traceback
        print("homes callback error:\n" + traceback.format_exc())
        await _edit(q, "❌ Something went wrong. Please try again.")

def register_homes(app, get_db, close_db, is_registered):
    global S, IS_REG
    S = Store(get_db, close_db)
    IS_REG = is_registered
    for name, fn in (("home", home_cmd), ("rent", rent_cmd), ("bills", bills_cmd),
                     ("paybills", paybills_cmd), ("moveout", moveout_cmd)):
        app.add_handler(CommandHandler(name, fn))
    app.add_handler(CallbackQueryHandler(hm_callback, pattern="^hm:"))
