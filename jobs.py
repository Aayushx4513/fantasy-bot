import asyncio, random, html
from datetime import datetime, timedelta, timezone
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import CommandHandler, CallbackQueryHandler, ContextTypes

IST = timezone(timedelta(hours=5, minutes=30))
TAX_FREE = 2000
TAX_RATE = 0.05
AUTO_END_H = 12
QUIT_LOCK_H = 12
WEEK_H = 168
MONTH_H = 720
WEEK_DAYS = 5
MONTH_DAYS = 20

def _now():
    return datetime.now(timezone.utc)

JOBS = {
    "cleaner": dict(name="Cleaner", emoji="🧹", hours=4, rest=8, sal=(1000, 1300), weekly=2300, monthly=9200,
                    ot_h=2, ot_pay=300, risk=None, req=None),
    "rider": dict(name="Delivery Rider", emoji="🛵", hours=5, rest=7, sal=(1500, 2000), weekly=3500, monthly=14000,
                  ot_h=3, ot_pay=750, risk=("accident", 0.10, 200), req=("career", 2)),
    "clerk": dict(name="Shop Clerk", emoji="🛒", hours=6, rest=6, sal=(1700, 2300), weekly=4000, monthly=16000,
                  ot_h=3, ot_pay=900, risk=None, req=("skill", "education")),
    "engineer": dict(name="Engineer", emoji="🛠️", hours=8, rest=8, sal=(3500, 4500), weekly=8000, monthly=32000,
                     ot_h=4, ot_pay=2000, risk=None, req=("skill", "engineering")),
    "doctor": dict(name="Doctor", emoji="🩺", hours=10, rest=14, sal=(7000, 9000), weekly=16000, monthly=64000,
                   ot_h=4, ot_pay=3600, risk=("burnout", 0.05, 0), req=("skill", "medical")),
}
SKILLS = {
    "education": ("Basic Education", 5000),
    "engineering": ("Engineering Degree", 40000),
    "medical": ("Medical Degree", 100000),
}

def fmt_td(td):
    s = max(0, int(td.total_seconds()))
    d, r = divmod(s, 86400)
    h, r = divmod(r, 3600)
    m = r // 60
    if d:
        return f"{d}d {h}h"
    if h:
        return f"{h}h {m}m"
    return f"{m}m"

def mult(level):
    return 1 + 0.2 * (level - 1)

def net_after_tax(total):
    tax = int(max(0, total - TAX_FREE) * TAX_RATE)
    return total - tax, tax

def skills_of(st):
    return set(x for x in (st.get("skills") or "").split(",") if x)

def req_text(job):
    r = job["req"]
    if not r:
        return "None"
    if r[0] == "career":
        return f"Reach Level {r[1]} in any job"
    return f"Skill: {SKILLS[r[1]][0]}"

def meets_req(st, job):
    r = job["req"]
    if not r:
        return True
    if r[0] == "career":
        return (st.get("career") or 1) >= r[1]
    return r[1] in skills_of(st)

def phase(st, now):
    s = st.get("status") or "idle"
    if s == "working":
        return "on_duty" if now < st["duty_end"] else "decision"
    if s == "overtime":
        return "ot_on" if now < st["ot_end"] else "ot_done"
    return "idle"

def stale(st, now):
    s = st.get("status") or "idle"
    lim = timedelta(hours=AUTO_END_H)
    if s == "working" and now >= st["duty_end"] + lim:
        return True
    if s == "overtime" and now >= st["ot_end"] + lim:
        return True
    return False

class Store:
    def __init__(self, get_db, close_db):
        self.get_db, self.close_db, self.ready = get_db, close_db, False

    async def ensure(self):
        if self.ready:
            return
        db = await self.get_db()
        try:
            await db.execute("""
                CREATE TABLE IF NOT EXISTS job_state (
                    user_id BIGINT PRIMARY KEY, job TEXT, level INT DEFAULT 1, xp INT DEFAULT 0,
                    career INT DEFAULT 1, skills TEXT DEFAULT '', status TEXT DEFAULT 'idle',
                    duty_end TIMESTAMPTZ, ot_end TIMESTAMPTZ, ot_used BOOLEAN DEFAULT FALSE,
                    day_salary INT DEFAULT 0, ot_pay INT DEFAULT 0, rest_until TIMESTAMPTZ,
                    quit_until TIMESTAMPTZ, last_weekly TIMESTAMPTZ, last_monthly TIMESTAMPTZ,
                    days_week INT DEFAULT 0, days_month INT DEFAULT 0, last_day TEXT, chat_id BIGINT
                )""")
            self.ready = True
        finally:
            await self.close_db(db)

    async def get(self, uid):
        await self.ensure()
        db = await self.get_db()
        try:
            row = await db.fetchrow("SELECT * FROM job_state WHERE user_id = $1", uid)
            return dict(row) if row else {"user_id": uid, "level": 1, "xp": 0, "career": 1, "skills": "",
                                          "status": "idle", "ot_used": False, "days_week": 0, "days_month": 0}
        finally:
            await self.close_db(db)

    async def set(self, uid, **f):
        await self.ensure()
        db = await self.get_db()
        try:
            await db.execute("INSERT INTO job_state (user_id) VALUES ($1) ON CONFLICT (user_id) DO NOTHING", uid)
            if f:
                cols = list(f)
                sets = ", ".join(f"{c} = ${i + 1}" for i, c in enumerate(cols))
                await db.execute(f"UPDATE job_state SET {sets} WHERE user_id = ${len(cols) + 1}",
                                 *[f[c] for c in cols], uid)
        finally:
            await self.close_db(db)

    async def add(self, uid, amt):
        db = await self.get_db()
        try:
            await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", amt, uid)
        finally:
            await self.close_db(db)

    async def spend(self, uid, amt):
        db = await self.get_db()
        try:
            r = await db.fetchrow(
                "UPDATE users SET balance = balance - $1 WHERE user_id = $2 AND balance >= $1 RETURNING balance", amt, uid)
            return r is not None
        finally:
            await self.close_db(db)

S = None
IS_REG = None
_tasks = set()

def kb(action, uid, arg=""):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Confirm", callback_data=f"jb:{action}:{uid}:{arg}", api_kwargs={"style": "success"}),
        InlineKeyboardButton("❌ Cancel", callback_data=f"jb:cancel:{uid}:", api_kwargs={"style": "danger"})]])

def decision_kb(uid):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("⏱️ Overtime", callback_data=f"jb:otgo:{uid}:"),
        InlineKeyboardButton("🏁 End Day", callback_data=f"jb:endgo:{uid}:", api_kwargs={"style": "success"})]])

async def settle(uid, st, now, auto=False):
    job = JOBS[st["job"]]
    total = int(st.get("day_salary") or 0)
    used_ot = st.get("status") == "overtime"
    if used_ot:
        total += int(st.get("ot_pay") or 0)
    fine, burnout = 0, False
    if used_ot and job["risk"]:
        kind, p, amt = job["risk"]
        if random.random() < p:
            if kind == "accident":
                fine = min(amt, total)
            else:
                burnout = True
    net, tax = net_after_tax(total)
    net -= fine
    await S.add(uid, net)
    lvl, xp, career = st.get("level") or 1, (st.get("xp") or 0) + 20 + (10 if used_ot else 0), st.get("career") or 1
    leveled = False
    while lvl < 5 and xp >= lvl * 100:
        xp -= lvl * 100
        lvl += 1
        leveled = True
    career = max(career, lvl)
    today = now.astimezone(IST).strftime("%Y-%m-%d")
    dw, dm = st.get("days_week") or 0, st.get("days_month") or 0
    if st.get("last_day") != today:
        dw += 1
        dm += 1
    rest = now + timedelta(hours=job["rest"] + (24 if burnout else 0))
    await S.set(uid, status="idle", duty_end=None, ot_end=None, ot_used=False, day_salary=0, ot_pay=0,
                rest_until=rest, level=lvl, xp=xp, career=career, days_week=dw, days_month=dm, last_day=today)
    lines = [f"🏁 DAY FINISHED{' (auto)' if auto else ''}", "━━━━━━━━━━━━━━━━━━━━",
             f"{job['emoji']} {job['name']} (Level {lvl})", f"Salary: {total:,}"]
    if tax:
        lines.append(f"Tax: -{tax:,}")
    if fine:
        lines.append(f"🚑 Accident fine: -{fine:,}")
    lines.append(f"💰 Total received: {net:,} credits")
    lines.append(f"⭐ XP: {xp}/{lvl * 100 if lvl < 5 else 'MAX'}")
    if leveled:
        lines.append(f"🎉 LEVEL UP! You are now Level {lvl} (+{int((mult(lvl) - 1) * 100)}% salary)")
    if burnout:
        lines.append("🔥 Burnout! You must rest 24 extra hours.")
    lines.append(f"😴 Rest: next shift in {fmt_td(rest - now)}")
    return "\n".join(lines)

async def autosettle(uid, st):
    now = _now()
    if st.get("job") and stale(st, now):
        text = await settle(uid, st, now, auto=True)
        return text, await S.get(uid)
    return None, st

def _task(coro):
    t = asyncio.create_task(coro)
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)

async def _notify(bot, chat_id, uid, when, kind):
    try:
        await asyncio.sleep(max(0, (when - _now()).total_seconds()) + 1)
        st = await S.get(uid)
        if kind == "duty" and st.get("status") == "working" and st["duty_end"] == when:
            await bot.send_message(chat_id,
                f'👷 <a href="tg://user?id={uid}">Worker</a>, your work hours are complete!\nChoose what to do next:',
                parse_mode="HTML", reply_markup=decision_kb(uid) if not st.get("ot_used") else None)
        elif kind == "ot" and st.get("status") == "overtime" and st["ot_end"] == when:
            await bot.send_message(chat_id,
                f'⏱️ <a href="tg://user?id={uid}">Worker</a>, overtime is complete! Time to finish the day.',
                parse_mode="HTML", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(
                    "🏁 End Day", callback_data=f"jb:endgo:{uid}:", api_kwargs={"style": "success"})]]))
    except Exception as e:
        print(f"jobs notify error: {e}")

async def _reg(update):
    uid = update.effective_user.id
    if not await IS_REG(uid):
        await update.message.reply_text("❌ Send /start first!")
        return None
    return uid

async def _load(update):
    uid = await _reg(update)
    if uid is None:
        return None, None
    st = await S.get(uid)
    text, st = await autosettle(uid, st)
    if text:
        await update.message.reply_text("⚠️ You forgot to end your day, so it was finished automatically.\n\n" + text)
    return uid, st

def _bar(done, total, n=12):
    f = 0 if total <= 0 else int(n * min(1, max(0, done / total)))
    return "█" * f + "░" * (n - f)

def _at(dt):
    return dt.astimezone(IST).strftime("%I:%M %p").lstrip("0")

def status_msg(uid, st, now):
    job = JOBS[st["job"]]
    ph = phase(st, now)
    head = f"{job['emoji']} {job['name']} (Level {st.get('level') or 1})"
    if ph == "on_duty":
        total = timedelta(hours=job["hours"])
        left = st["duty_end"] - now
        return (f"🟢 ON DUTY: {head}\n━━━━━━━━━━━━━━━━━━━━\n⏳ {_bar((total - left).total_seconds(), total.total_seconds())} {fmt_td(left)} left\n"
                f"💰 Salary today: {st['day_salary']:,}\n🕒 Work ends at: {_at(st['duty_end'])}"), None
    if ph == "decision":
        txt = (f"✅ WORK HOURS COMPLETE: {head}\n━━━━━━━━━━━━━━━━━━━━\n💰 Salary today: {st['day_salary']:,}\n")
        if st.get("ot_used"):
            return txt + "Use /endday to finish the day.", decision_kb(uid)
        pay = int(job["ot_pay"] * mult(st.get('level') or 1))
        return txt + f"⏱️ Overtime: {job['ot_h']}h for +{pay:,}\nChoose: /overtime or /endday", decision_kb(uid)
    if ph == "ot_on":
        total = timedelta(hours=job["ot_h"])
        left = st["ot_end"] - now
        return (f"⏱️ OVERTIME: {head}\n━━━━━━━━━━━━━━━━━━━━\n⏳ {_bar((total - left).total_seconds(), total.total_seconds())} {fmt_td(left)} left\n"
                f"💰 Salary today: {st['day_salary']:,} + {st['ot_pay']:,} overtime"), None
    return (f"✅ OVERTIME COMPLETE: {head}\nUse /endday to finish the day."), InlineKeyboardMarkup([[InlineKeyboardButton(
        "🏁 End Day", callback_data=f"jb:endgo:{uid}:", api_kwargs={"style": "success"})]])

def _jobkey(a):
    a = (a or "").lower().strip()
    al = {"delivery": "rider", "deliveryrider": "rider", "shopclerk": "clerk", "shop": "clerk", "doc": "doctor", "eng": "engineer"}
    return al.get(a, a) if al.get(a, a) in JOBS else None

async def jobs_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    lines = ["💼 JOBS", "━━━━━━━━━━━━━━━━━━━━"]
    for key, j in JOBS.items():
        lines += [f"{j['emoji']} {j['name']}  →  /apply {key}",
                  f"   ⏰ Work {j['hours']}h | 😴 Rest {j['rest']}h",
                  f"   💰 {j['sal'][0]:,}-{j['sal'][1]:,}/day | Weekly {j['weekly']:,} | Monthly {j['monthly']:,}",
                  f"   ⏱️ Overtime: {j['ot_h']}h for +{j['ot_pay']:,}",
                  f"   📋 Requires: {req_text(j)}", ""]
    lines.append("Skills: /study  |  Your job: /myjob")
    await update.message.reply_text("\n".join(lines))

async def apply_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid, st = await _load(update)
    if uid is None:
        return
    key = _jobkey(context.args[0]) if context.args else None
    if not key:
        await update.message.reply_text("Usage: /apply <job>\nSee /jobs for the list.")
        return
    job, now = JOBS[key], _now()
    if (st.get("status") or "idle") != "idle":
        await update.message.reply_text("❌ Finish your current day first (/endday).")
        return
    if st.get("quit_until") and now < st["quit_until"]:
        await update.message.reply_text(f"❌ You recently quit. Try again in {fmt_td(st['quit_until'] - now)}.")
        return
    if st.get("job") == key:
        await update.message.reply_text("❌ You already have this job.")
        return
    if not meets_req(st, job):
        await update.message.reply_text(f"❌ Requirement not met: {req_text(job)}")
        return
    warn = "\n⚠️ Your level and XP will reset to Level 1." if st.get("job") else ""
    await update.message.reply_text(
        f"{job['emoji']} Apply for {job['name']}?\n⏰ Work {job['hours']}h | 💰 {job['sal'][0]:,}-{job['sal'][1]:,}/day{warn}",
        reply_markup=kb("apply", uid, key))

async def myjob_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid, st = await _load(update)
    if uid is None:
        return
    if not st.get("job"):
        await update.message.reply_text("💼 You have no job. See /jobs")
        return
    j, lvl = JOBS[st["job"]], st.get("level") or 1
    sk = ", ".join(SKILLS[x][0] for x in skills_of(st) if x in SKILLS) or "None"
    await update.message.reply_text(
        f"💼 YOUR JOB\n━━━━━━━━━━━━━━━━━━━━\n{j['emoji']} {j['name']} (Level {lvl}/5)\n"
        f"⭐ XP: {st.get('xp') or 0}/{lvl * 100 if lvl < 5 else 'MAX'}\n"
        f"💰 Salary: {int(j['sal'][0] * mult(lvl)):,}-{int(j['sal'][1] * mult(lvl)):,}/day\n"
        f"📅 Days worked: week {st.get('days_week') or 0}/{WEEK_DAYS}, month {st.get('days_month') or 0}/{MONTH_DAYS}\n"
        f"🎓 Skills: {sk}")

async def quit_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid, st = await _load(update)
    if uid is None:
        return
    if not st.get("job"):
        await update.message.reply_text("❌ You have no job.")
        return
    if (st.get("status") or "idle") != "idle":
        await update.message.reply_text("❌ You cannot quit while on duty. Finish with /endday first.")
        return
    await update.message.reply_text(f"Quit your job as {JOBS[st['job']]['name']}?\nYou cannot take a new job for {QUIT_LOCK_H}h.",
                                    reply_markup=kb("quit", uid))

async def work_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid, st = await _load(update)
    if uid is None:
        return
    if not st.get("job"):
        await update.message.reply_text("💼 You have no job. See /jobs and use /apply <job>")
        return
    now = _now()
    if (st.get("status") or "idle") != "idle":
        text, markup = status_msg(uid, st, now)
        await update.message.reply_text(text, reply_markup=markup)
        return
    if st.get("rest_until") and now < st["rest_until"]:
        await update.message.reply_text(f"😴 You are resting. Next shift in {fmt_td(st['rest_until'] - now)}.")
        return
    j, lvl = JOBS[st["job"]], st.get("level") or 1
    await update.message.reply_text(
        f"{j['emoji']} Start your shift as {j['name']}?\n⏰ Work hours: {j['hours']}h\n"
        f"💰 Salary: {int(j['sal'][0] * mult(lvl)):,}-{int(j['sal'][1] * mult(lvl)):,}",
        reply_markup=kb("work", uid))

async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid, st = await _load(update)
    if uid is None:
        return
    if not st.get("job"):
        await update.message.reply_text("💼 You have no job. See /jobs")
        return
    now = _now()
    if (st.get("status") or "idle") == "idle":
        if st.get("rest_until") and now < st["rest_until"]:
            await update.message.reply_text(f"😴 RESTING\nNext shift in {fmt_td(st['rest_until'] - now)}.")
        else:
            await update.message.reply_text("🟡 OFF DUTY\nUse /work to start your shift.")
        return
    text, markup = status_msg(uid, st, now)
    await update.message.reply_text(text, reply_markup=markup)

async def overtime_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid, st = await _load(update)
    if uid is None:
        return
    now = _now()
    if not st.get("job") or (st.get("status") or "idle") == "idle":
        await update.message.reply_text("❌ You are not on duty. Use /work.")
        return
    ph = phase(st, now)
    if ph == "on_duty":
        await update.message.reply_text(f"⏳ Your work hours are not complete yet. {fmt_td(st['duty_end'] - now)} left.")
        return
    if ph != "decision" or st.get("ot_used"):
        await update.message.reply_text("❌ Overtime is not available. Use /endday.")
        return
    j = JOBS[st["job"]]
    pay = int(j["ot_pay"] * mult(st.get("level") or 1))
    risk = ""
    if j["risk"]:
        risk = f"\n⚠️ Risk: {int(j['risk'][1] * 100)}% chance of {j['risk'][0]}"
    await update.message.reply_text(f"⏱️ Start overtime?\n{j['ot_h']}h for +{pay:,}{risk}", reply_markup=kb("ot", uid))

async def endday_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid, st = await _load(update)
    if uid is None:
        return
    now = _now()
    if not st.get("job") or (st.get("status") or "idle") == "idle":
        await update.message.reply_text("❌ You are not on duty. Use /work.")
        return
    ph = phase(st, now)
    if ph == "on_duty":
        await update.message.reply_text(f"⏳ Your work hours are not complete yet. {fmt_td(st['duty_end'] - now)} left.")
        return
    if ph == "ot_on":
        await update.message.reply_text(f"⏱️ Overtime is still running. {fmt_td(st['ot_end'] - now)} left.")
        return
    total = int(st["day_salary"]) + (int(st["ot_pay"]) if st.get("status") == "overtime" else 0)
    await update.message.reply_text(f"🏁 Finish the day and collect salary?\n💰 Salary: {total:,} (tax applies)", reply_markup=kb("end", uid))

def _next_claim(st, now, key, hours):
    last = st.get(key)
    return None if not last else last + timedelta(hours=hours)

async def salary_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid, st = await _load(update)
    if uid is None:
        return
    if not st.get("job"):
        await update.message.reply_text("💼 You have no job. See /jobs")
        return
    now, j, lvl = _now(), JOBS[st["job"]], st.get("level") or 1
    def line(label, key, hours, days, need, amt):
        nxt = _next_claim(st, now, key, hours)
        timing = "ready" if not nxt or now >= nxt else f"in {fmt_td(nxt - now)}"
        return f"{label}: {amt:,}\n   📅 Days {days}/{need} | ⏳ {timing}"
    await update.message.reply_text(
        f"💰 SALARY — {j['emoji']} {j['name']} (Level {lvl})\n━━━━━━━━━━━━━━━━━━━━\n"
        f"Daily (/endday): {int(j['sal'][0] * mult(lvl)):,}-{int(j['sal'][1] * mult(lvl)):,}\n"
        + line("Weekly (/weeklysalary)", "last_weekly", WEEK_H, st.get("days_week") or 0, WEEK_DAYS, int(j["weekly"] * mult(lvl))) + "\n"
        + line("Monthly (/monthlysalary)", "last_monthly", MONTH_H, st.get("days_month") or 0, MONTH_DAYS, int(j["monthly"] * mult(lvl))))

async def _periodic(update, kind):
    uid, st = await _load(update)
    if uid is None:
        return
    if not st.get("job"):
        await update.message.reply_text("💼 You have no job. See /jobs")
        return
    wk = kind == "wk"
    key, hours, need, dkey = ("last_weekly", WEEK_H, WEEK_DAYS, "days_week") if wk else ("last_monthly", MONTH_H, MONTH_DAYS, "days_month")
    now, j, lvl = _now(), JOBS[st["job"]], st.get("level") or 1
    nxt = _next_claim(st, now, key, hours)
    label = "WEEKLY" if wk else "MONTHLY"
    if nxt and now < nxt:
        await update.message.reply_text(f"⏳ {label} SALARY not ready. Come back in {fmt_td(nxt - now)}.")
        return
    days = st.get(dkey) or 0
    if days < need:
        await update.message.reply_text(f"❌ {label} SALARY LOCKED\nDays worked: {days}/{need}\nWork {need - days} more day(s) to claim.")
        return
    amt = int((j["weekly"] if wk else j["monthly"]) * mult(lvl))
    net, tax = net_after_tax(amt)
    await update.message.reply_text(f"💰 Claim {label.lower()} salary?\nSalary: {amt:,}\nTax: -{tax:,}\nYou receive: {net:,}",
                                    reply_markup=kb(kind, uid))

async def weeklysalary_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _periodic(update, "wk")

async def monthlysalary_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _periodic(update, "mo")

async def study_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid, st = await _load(update)
    if uid is None:
        return
    own = skills_of(st)
    arg = (context.args[0].lower() if context.args else "")
    if arg in SKILLS:
        if arg in own:
            await update.message.reply_text("✅ You already have this skill.")
            return
        n, c = SKILLS[arg]
        await update.message.reply_text(f"🎓 Buy {n} for {c:,} credits?", reply_markup=kb("study", uid, arg))
        return
    lines = ["🎓 SKILLS", "━━━━━━━━━━━━━━━━━━━━"]
    for k, (n, c) in SKILLS.items():
        lines.append(f"{'✅' if k in own else '🔒'} {n} — {c:,}  →  /study {k}")
    await update.message.reply_text("\n".join(lines))

async def _edit(q, text, markup=None):
    try:
        await q.edit_message_text(text, reply_markup=markup)
    except Exception as e:
        if "not modified" not in str(e).lower():
            print(f"jobs edit error: {e}")

async def jb_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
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
        st = await S.get(uid)
        notice, st = await autosettle(uid, st)
        now = _now()
        job = JOBS.get(st.get("job") or "")
        if action == "apply":
            key = arg if arg in JOBS else None
            if not key or (st.get("status") or "idle") != "idle" or not meets_req(st, JOBS[key]) \
                    or (st.get("quit_until") and now < st["quit_until"]):
                await _edit(q, "❌ You can no longer apply for this job.")
                return
            await S.set(uid, job=key, level=1, xp=0, status="idle", rest_until=None, last_weekly=now, last_monthly=now,
                        days_week=0, days_month=0, last_day=None)
            await _edit(q, f"✅ You are now a {JOBS[key]['name']}!\nUse /work to start your shift.")
        elif action == "quit":
            if not job or (st.get("status") or "idle") != "idle":
                await _edit(q, "❌ You cannot quit right now.")
                return
            await S.set(uid, job=None, level=1, xp=0, quit_until=now + timedelta(hours=QUIT_LOCK_H))
            await _edit(q, "✅ You quit your job. See /jobs for a new one.")
        elif action == "work":
            if not job or (st.get("status") or "idle") != "idle" or (st.get("rest_until") and now < st["rest_until"]):
                await _edit(q, "❌ You cannot start a shift right now.")
                return
            lvl = st.get("level") or 1
            sal = int(random.randint(*job["sal"]) * mult(lvl))
            end = now + timedelta(hours=job["hours"])
            chat = q.message.chat_id if q.message else None
            await S.set(uid, status="working", duty_end=end, ot_end=None, ot_used=False, day_salary=sal, ot_pay=0, chat_id=chat)
            st = await S.get(uid)
            text, _m = status_msg(uid, st, now)
            await _edit(q, text)
            if chat:
                _task(_notify(context.bot, chat, uid, end, "duty"))
        elif action in ("ot", "otgo"):
            if not job or phase(st, now) != "decision" or st.get("ot_used"):
                await _edit(q, "❌ Overtime is not available.")
                return
            pay = int(job["ot_pay"] * mult(st.get("level") or 1))
            end = now + timedelta(hours=job["ot_h"])
            await S.set(uid, status="overtime", ot_end=end, ot_used=True, ot_pay=pay)
            st = await S.get(uid)
            text, _m = status_msg(uid, st, now)
            await _edit(q, text)
            chat = st.get("chat_id") or (q.message.chat_id if q.message else None)
            if chat:
                _task(_notify(context.bot, chat, uid, end, "ot"))
        elif action in ("end", "endgo"):
            if not job or phase(st, now) not in ("decision", "ot_done"):
                await _edit(q, "❌ You cannot finish the day right now.")
                return
            await _edit(q, await settle(uid, st, now))
        elif action in ("wk", "mo"):
            wk = action == "wk"
            key, hours, need, dkey = ("last_weekly", WEEK_H, WEEK_DAYS, "days_week") if wk else ("last_monthly", MONTH_H, MONTH_DAYS, "days_month")
            nxt = _next_claim(st, now, key, hours)
            if not job or (nxt and now < nxt) or (st.get(dkey) or 0) < need:
                await _edit(q, "❌ This salary is not available right now.")
                return
            amt = int((job["weekly"] if wk else job["monthly"]) * mult(st.get("level") or 1))
            net, tax = net_after_tax(amt)
            await S.add(uid, net)
            await S.set(uid, **{key: now, dkey: 0})
            await _edit(q, f"💰 {'WEEKLY' if wk else 'MONTHLY'} SALARY RECEIVED\nSalary: {amt:,}\nTax: -{tax:,}\nTotal: {net:,} credits")
        elif action == "study":
            if arg not in SKILLS or arg in skills_of(st):
                await _edit(q, "❌ You cannot buy this skill.")
                return
            n, c = SKILLS[arg]
            if not await S.spend(uid, c):
                await _edit(q, f"❌ You need {c:,} credits for {n}.")
                return
            await S.set(uid, skills=",".join(sorted(skills_of(st) | {arg})))
            await _edit(q, f"🎓 You learned {n}! New jobs may be unlocked (/jobs).")
    except Exception as e:
        import traceback
        print("jobs callback error:\n" + traceback.format_exc())
        await _edit(q, "❌ Something went wrong. Please try again.")

def register_jobs(app, get_db, close_db, is_registered):
    global S, IS_REG
    S = Store(get_db, close_db)
    IS_REG = is_registered
    for name, fn in (("jobs", jobs_cmd), ("apply", apply_cmd), ("myjob", myjob_cmd), ("quit", quit_cmd),
                     ("work", work_cmd), ("status", status_cmd), ("overtime", overtime_cmd), ("endday", endday_cmd),
                     ("salary", salary_cmd), ("weeklysalary", weeklysalary_cmd), ("monthlysalary", monthlysalary_cmd),
                     ("study", study_cmd)):
        app.add_handler(CommandHandler(name, fn))
    app.add_handler(CallbackQueryHandler(jb_callback, pattern="^jb:"))
