"""CL Cricket Manager - PvP challenges and group tournaments."""
import asyncio, html, json, random, secrets, sys, time
import cm_core as core
import cm_cmds as M
import cm_engine as E
from telegram import InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, Update
from telegram.ext import CommandHandler, CallbackQueryHandler, ContextTypes

INTERVAL = 8           # seconds between tournament matches
MIN_PLAYERS, MAX_PLAYERS = 4, 12
_app = None
_chal = {}             # token -> challenge

M.DDL.extend([
    """CREATE TABLE IF NOT EXISTS cm_stats (user_id BIGINT PRIMARY KEY, name TEXT, played INT NOT NULL DEFAULT 0,
       wins INT NOT NULL DEFAULT 0, losses INT NOT NULL DEFAULT 0, ties INT NOT NULL DEFAULT 0,
       tours_won INT NOT NULL DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS cm_tours (id SERIAL PRIMARY KEY, chat_id BIGINT NOT NULL, fmt TEXT NOT NULL,
       status TEXT NOT NULL DEFAULT 'open', stage TEXT NOT NULL DEFAULT 'league', creator BIGINT,
       max_players INT NOT NULL DEFAULT 8, reg_msg BIGINT, next_at TIMESTAMPTZ, created_at TIMESTAMPTZ DEFAULT NOW())""",
    "ALTER TABLE cm_tours ADD COLUMN IF NOT EXISTS host_name TEXT",
    """CREATE TABLE IF NOT EXISTS cm_tour_players (tour_id INT NOT NULL, user_id BIGINT NOT NULL, name TEXT,
       xi TEXT NOT NULL, PRIMARY KEY (tour_id, user_id))""",
    """CREATE TABLE IF NOT EXISTS cm_tour_matches (id SERIAL PRIMARY KEY, tour_id INT NOT NULL, seq INT NOT NULL,
       stage TEXT NOT NULL, label TEXT, p1 BIGINT NOT NULL, p2 BIGINT NOT NULL, status TEXT NOT NULL DEFAULT 'scheduled',
       winner BIGINT, res TEXT)""",
])


def esc(s): return html.escape(str(s))
def _admins():
    return getattr(sys.modules.get("__main__"), "ADMIN_IDS", []) or []


async def _is_admin(context, chat_id, uid):
    if uid in _admins(): return True
    try:
        m = await context.bot.get_chat_member(chat_id, uid)
        return m.status in ("administrator", "creator")
    except Exception:
        return False


async def _say(chat_id, text, **kw):
    try:
        return await _app.bot.send_message(chat_id, text, parse_mode="HTML", **kw)
    except Exception as e:
        print(f"cm tour send error: {e}")


# ---------------- teams / snapshots ----------------
async def _snapshot(db, uid, fmt):
    """Returns (snapshot_dict, error)."""
    xi, meta = await M._load_xi(db, uid, fmt)
    if not xi: return None, f"Set your {fmt} XI first. Use /squad."
    err = core.validate_xi([c for _, c in xi])
    if err: return None, err
    ids = [i for i, _ in xi]
    cap = ids.index(meta["captain"]) if meta and meta["captain"] in ids else 0
    vice = ids.index(meta["vice"]) if meta and meta["vice"] in ids and ids.index(meta["vice"]) != cap else (1 if cap == 0 else 0)
    return {"keys": [c["k"] for _, c in xi], "cap": cap, "vice": vice}, None


def _team(name, snap):
    return E.make_team(name, [core.BY_KEY[k] for k in snap["keys"]], snap["cap"], snap["vice"])


# ---------------- rendering ----------------
def _ov(b): return f"{b // 6}.{b % 6}"


def _inn_block(res, i, names):
    inn = res["innings"][i]
    team = names[res["first"] if i % 2 == 0 else 1 - res["first"]]
    bats = sorted(inn["bat"], key=lambda x: (-x["runs"], x["balls"]))[:3]
    bowl = sorted(inn["bowl"], key=lambda x: (-x["wk"], x["runs"]))[:3]
    dec = "d" if inn.get("declared") else ""
    tag = f" · {'1st' if i < 2 else '2nd'} innings" if res["fmt"] == "TEST" else ""
    out = [f"<b>{esc(team)} — {inn['runs']}/{inn['wkts']}{dec} ({_ov(inn['balls'])} ov){tag}</b>", "", "🏏 Top Batters:"]
    for b in bats:
        out.append(f"{esc(b['name'])} {b['runs']}{'' if b['out'] else '*'} ({b['balls']}b, {b['fours']}x4, {b['sixes']}x6)")
    out += ["", "🎯 Top Bowlers:"]
    for b in bowl:
        out.append(f"{esc(b['name'])} {b['wk']}/{b['runs']} ({_ov(b['balls'])})")
    return "\n".join(out)


LINE = "━━━━━━━━━━━━━━━━"


def render_match(res, names, label, winner_banner=None):
    w = res["winner"]; t = names[res["toss"]]
    head = []
    if winner_banner and w is not None: head += [f"🎉 <b>{esc(names[w])} WON!</b>", ""]
    head += [f"🏆 <b>{esc(label)}</b> · {res['fmt']}", f"{esc(names[0])} vs {esc(names[1])}",
             f"🪙 {esc(t)} won the toss and chose to {'bat' if res['toss_bat'] else 'bowl'}", "", LINE, ""]
    if w is None and res["by"] == "draw": end = "🤝 <b>Match drawn</b>"
    elif w is None: end = "🤝 <b>Match tied</b>"
    elif res["by"] == "lead": end = f"✅ <b>{esc(names[w])} win on first innings lead</b> (match drawn)"
    elif res["by"] == "super": end = f"✅ <b>{esc(names[w])} won the Super Over</b>"
    else: end = f"✅ <b>{esc(names[w])} won by {res['margin']}</b>"
    body = f"\n\n{LINE}\n\n".join(_inn_block(res, i, names) for i in range(len(res["innings"])))
    return "\n".join(head) + body + f"\n\n{LINE}\n\n{end}"


def table_rows(players, matches):
    """players: {uid: name}; matches: rows with p1,p2,winner,res(json). Returns sorted rows."""
    T = {u: {"n": n, "p": 0, "w": 0, "l": 0, "t": 0, "pts": 0, "rf": 0, "bf": 0, "ra": 0, "bb": 0} for u, n in players.items()}
    for m in matches:
        res = json.loads(m["res"]); ov = res["overs"] * 6
        side = {m["p1"]: 0, m["p2"]: 1}
        for u, idx in side.items():
            if u not in T: continue
            t = T[u]; t["p"] += 1
            if res["fmt"] != "TEST":
                mine = res["innings"][0] if res["first"] == idx else res["innings"][1]
                opp = res["innings"][1] if res["first"] == idx else res["innings"][0]
                t["rf"] += mine["runs"]; t["bf"] += ov if mine["all_out"] else mine["balls"]
                t["ra"] += opp["runs"]; t["bb"] += ov if opp["all_out"] else opp["balls"]
            if m["winner"] is None: t["t"] += 1; t["pts"] += 1
            elif m["winner"] == u: t["w"] += 1; t["pts"] += 2
            else: t["l"] += 1
    rows = []
    for u, t in T.items():
        nrr = (t["rf"] / (t["bf"] / 6) if t["bf"] else 0) - (t["ra"] / (t["bb"] / 6) if t["bb"] else 0)
        rows.append({**t, "u": u, "nrr": nrr})
    rows.sort(key=lambda r: (-r["pts"], -r["nrr"], -r["w"]))
    return rows


def render_table(rows, title="📊 POINTS TABLE"):
    nrr = any(abs(r["nrr"]) > 1e-9 for r in rows)
    out = [f"{title}", "<pre>", "#  Player      P  W  L  Pts" + ("   NRR" if nrr else "")]
    for i, r in enumerate(rows, 1):
        out.append(f"{i:<2} {esc(r['n'][:10]):<10} {r['p']:>2} {r['w']:>2} {r['l']:>2} {r['pts']:>3}" + (f"  {r['nrr']:+.3f}" if nrr else ""))
    out.append("</pre>")
    return "\n".join(out)


# ---------------- /challenge ----------------
_toss = {}             # token -> pending toss choice


async def challenge_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    u = update.effective_user; msg = update.message
    fmt = next((a.upper() for a in (context.args or []) if a.upper() in E.MATCH_FORMATS), None)
    tgt = msg.reply_to_message.from_user if msg.reply_to_message else None
    if not fmt or not tgt:
        await msg.reply_text("⚔️ Usage: reply to a player's message with\n/challenge IPL  (or T20I, ODI, TEST)\n\nBoth players need a saved XI for that format (/squad)."); return
    if tgt.is_bot or tgt.id == u.id:
        await msg.reply_text("❌ Pick another real player."); return
    db = await M._db()
    try:
        if not await db.fetchval("SELECT 1 FROM users WHERE user_id=$1", u.id):
            await msg.reply_text("❌ Send /start first!"); return
        snap, err = await _snapshot(db, u.id, fmt)
    finally:
        await M._close_db(db)
    if err: await msg.reply_text("❌ " + err); return
    now = time.time()
    for t in [t for t, v in _chal.items() if v["exp"] < now]: _chal.pop(t, None)
    if any(v["a"] == u.id for v in _chal.values()):
        await msg.reply_text("⏳ You already have a pending challenge."); return
    tok = secrets.token_hex(4)
    _chal[tok] = {"a": u.id, "an": u.first_name, "b": tgt.id, "bn": tgt.first_name, "fmt": fmt, "exp": now + 120}
    kb = Markup([[Btn("✅ Accept", callback_data=f"cm|ca|{tok}"), Btn("❌ Decline", callback_data=f"cm|cd|{tok}")]])
    await msg.reply_text(f"⚔️ {u.first_name} challenges {tgt.first_name}\n{fmt} match · 1v1 · your saved XIs\n\n{tgt.first_name}, accept?", reply_markup=kb)


async def _stat(db, uid, name, res_kind):
    col = {"w": "wins", "l": "losses", "t": "ties"}[res_kind]
    await db.execute(f"INSERT INTO cm_stats (user_id, name, played, {col}) VALUES ($1,$2,1,1) "
                     f"ON CONFLICT (user_id) DO UPDATE SET name=$2, played=cm_stats.played+1, {col}=cm_stats.{col}+1", uid, name)


async def _challenge_cb(q, p):
    uid = q.from_user.id; c = _chal.get(p[2])
    if not c or c["exp"] < time.time():
        _chal.pop(p[2], None)
        await q.answer("⌛ Challenge expired.", show_alert=True)
        try: await q.edit_message_text("⌛ Challenge expired.")
        except Exception: pass
        return
    if p[1] == "cd":
        if uid not in (c["a"], c["b"]): await q.answer("❌ This button is not for you!", show_alert=True); return
        _chal.pop(p[2], None); await q.answer()
        await q.edit_message_text("❌ Challenge cancelled." if uid == c["a"] else f"❌ {c['bn']} declined."); return
    if uid != c["b"]: await q.answer("❌ This button is not for you!", show_alert=True); return
    _chal.pop(p[2], None); await q.answer()
    db = await M._db()
    try:
        sa, ea = await _snapshot(db, c["a"], c["fmt"]); sb, eb = await _snapshot(db, c["b"], c["fmt"])
        na = await M.team_name(db, c["a"], c["an"]); nb = await M.team_name(db, c["b"], c["bn"])
    finally:
        await M._close_db(db)
    if ea or eb:
        await q.edit_message_text(f"❌ Match cancelled.\n{c['bn'] if eb else c['an']}: {eb or ea}"); return
    tw = random.randint(0, 1); names = [na, nb]
    tok = secrets.token_hex(4)
    _toss[tok] = {"c": c, "sa": sa, "sb": sb, "names": names, "tw": tw, "msg": q.message}
    kb = Markup([[Btn("🏏 Bat", callback_data=f"cm|tc|{tok}|bat"), Btn("🎯 Bowl", callback_data=f"cm|tc|{tok}|bowl")]])
    await q.edit_message_text(f"⚔️ {na} vs {nb} · {c['fmt']}\n\n🪙 {names[tw]} won the toss!\n{(c['an'], c['bn'])[tw]}, choose:", reply_markup=kb)
    asyncio.get_running_loop().create_task(_toss_timeout(tok))


async def _toss_timeout(tok):
    await asyncio.sleep(60)
    v = _toss.pop(tok, None)
    if v:
        try: await _run_challenge(v["msg"], v, True, auto=True)
        except Exception as e: print(f"cm toss timeout error: {e}")


async def _toss_cb(q, p):
    v = _toss.get(p[2])
    if not v: await q.answer("⌛ This toss is over.", show_alert=True); return
    tw_uid = (v["c"]["a"], v["c"]["b"])[v["tw"]]
    if q.from_user.id != tw_uid: await q.answer("❌ This button is not for you!", show_alert=True); return
    _toss.pop(p[2], None); await q.answer()
    await _run_challenge(q.message, v, p[3] == "bat")


async def _run_challenge(msg, v, toss_bat, auto=False):
    c = v["c"]; names = v["names"]
    await msg.edit_text(f"🏏 {names[0]} vs {names[1]} · {c['fmt']}\n🪙 {names[v['tw']]} chose to {'bat' if toss_bat else 'bowl'}{' (auto)' if auto else ''}\n\n⏳ Match in progress...")
    await asyncio.sleep(2)
    res = E.play(_team(names[0], v["sa"]), _team(names[1], v["sb"]), c["fmt"], random, knockout=True, toss=v["tw"], toss_bat=toss_bat)
    db = await M._db()
    try:
        w = res["winner"]
        await _stat(db, c["a"], c["an"], "t" if w is None else "w" if w == 0 else "l")
        await _stat(db, c["b"], c["bn"], "t" if w is None else "w" if w == 1 else "l")
    finally:
        await M._close_db(db)
    await msg.edit_text(render_match(res, names, "1v1 Challenge", winner_banner=True), parse_mode="HTML")


async def cmtop_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    db = await M._db()
    try:
        rows = await db.fetch("SELECT name, wins, losses, ties, tours_won FROM cm_stats ORDER BY wins DESC, tours_won DESC, played ASC LIMIT 10")
    finally:
        await M._close_db(db)
    if not rows: await update.message.reply_text("📭 No matches played yet. Try /challenge."); return
    lines = ["🏆 CRICKET MANAGER TOP", "━━━━━━━━━━━━━━━━"]
    for i, r in enumerate(rows, 1):
        lines.append(f"{i}. {r['name'] or 'Player'} · {r['wins']}W {r['losses']}L" + (f" · 🏆×{r['tours_won']}" if r["tours_won"] else ""))
    await update.message.reply_text("\n".join(lines))


# ---------------- tournament ----------------
async def _active(db, chat_id):
    return await db.fetchrow("SELECT * FROM cm_tours WHERE chat_id=$1 AND status IN ('open','running') ORDER BY id DESC LIMIT 1", chat_id)


async def _reg_text(db, t):
    ps = await db.fetch("SELECT name FROM cm_tour_players WHERE tour_id=$1 ORDER BY user_id", t["id"])
    names = "\n".join(f"{i}. {esc(p['name'])}" for i, p in enumerate(ps, 1)) or "No players yet"
    return (f"🏆 <b>CL CRICKET TOURNAMENT</b> · {t['fmt']}\n{LINE}\n"
            f"Players {len(ps)}/{t['max_players']} (min {MIN_PLAYERS})\n{names}\n\n"
            f"Everyone plays with their own saved {t['fmt']} XI.\nLeague → Qualifier 1 · Eliminator · Qualifier 2 → Final\n"
            f"All matches, tables and the winner are posted by the bot automatically.\n\n👑 Host: {esc(t['host_name'] or 'Admin')}\nTap Join!")


def _reg_kb(tid):
    return Markup([[Btn("✅ Join", callback_data=f"cm|tj|{tid}"), Btn("🚪 Leave", callback_data=f"cm|tl|{tid}")],
                   [Btn("▶️ Start (host)", callback_data=f"cm|ts|{tid}"), Btn("❌ Cancel (host)", callback_data=f"cm|tx|{tid}")]])


async def tournament_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat; u = update.effective_user
    if chat.type not in ("group", "supergroup"): await update.message.reply_text("🏆 Tournaments run in groups. Use this command in a group."); return
    if not await _is_admin(context, chat.id, u.id): await update.message.reply_text("❌ Only group admins can start a tournament."); return
    fmt = next((a.upper() for a in (context.args or []) if a.upper() in E.MATCH_FORMATS), None)
    mx = next((int(a) for a in (context.args or []) if a.isdigit()), 8)
    if not fmt: await update.message.reply_text("Usage: /tournament IPL 8\nFormats: IPL, T20I, ODI, TEST · players 4 to 12"); return
    mx = max(MIN_PLAYERS, min(MAX_PLAYERS, mx))
    db = await M._db()
    try:
        if await _active(db, chat.id): await update.message.reply_text("⚠️ A tournament is already running in this group."); return
        tid = await db.fetchval("INSERT INTO cm_tours (chat_id, fmt, creator, max_players, host_name) VALUES ($1,$2,$3,$4,$5) RETURNING id", chat.id, fmt, u.id, mx, u.first_name)
        t = await db.fetchrow("SELECT * FROM cm_tours WHERE id=$1", tid)
        text = await _reg_text(db, t)
    finally:
        await M._close_db(db)
    m = await update.message.reply_text(text, parse_mode="HTML", reply_markup=_reg_kb(tid))
    db = await M._db()
    try: await db.execute("UPDATE cm_tours SET reg_msg=$1 WHERE id=$2", m.message_id, tid)
    finally: await M._close_db(db)


async def _join(uid, name, tid):
    """Returns (ok, text, tour_row)."""
    db = await M._db()
    try:
        async with db.transaction():
            t = await db.fetchrow("SELECT * FROM cm_tours WHERE id=$1 FOR UPDATE", tid)
            if not t or t["status"] != "open": return False, "Registration is closed.", t
            if not await db.fetchval("SELECT 1 FROM users WHERE user_id=$1", uid): return False, "Send /start to the bot first!", t
            snap, err = await _snapshot(db, uid, t["fmt"])
            if err: return False, err, t
            n = await db.fetchval("SELECT COUNT(*) FROM cm_tour_players WHERE tour_id=$1", tid)
            had = await db.fetchval("SELECT 1 FROM cm_tour_players WHERE tour_id=$1 AND user_id=$2", tid, uid)
            if not had and n >= t["max_players"]: return False, "Tournament is full.", t
            tname = await M.team_name(db, uid, name)
            await db.execute("INSERT INTO cm_tour_players (tour_id, user_id, name, xi) VALUES ($1,$2,$3,$4) "
                             "ON CONFLICT (tour_id, user_id) DO UPDATE SET name=$3, xi=$4", tid, uid, tname, json.dumps(snap))
            return True, "✅ You joined!" if not had else "✅ XI updated.", t
    finally:
        await M._close_db(db)


async def _leave(uid, tid):
    db = await M._db()
    try:
        async with db.transaction():
            t = await db.fetchrow("SELECT * FROM cm_tours WHERE id=$1 FOR UPDATE", tid)
            if not t or t["status"] != "open": return False, "Registration is closed.", t
            n = await db.fetchval("DELETE FROM cm_tour_players WHERE tour_id=$1 AND user_id=$2 RETURNING 1", tid, uid)
            return (True, "🚪 You left the tournament.", t) if n else (False, "You have not joined.", t)
    finally:
        await M._close_db(db)


async def _refresh_reg(bot, t):
    if not t or not t["reg_msg"]: return
    db = await M._db()
    try:
        t2 = await db.fetchrow("SELECT * FROM cm_tours WHERE id=$1", t["id"]); text = await _reg_text(db, t2)
    finally:
        await M._close_db(db)
    try: await bot.edit_message_text(text, chat_id=t["chat_id"], message_id=t["reg_msg"],
                                     parse_mode="HTML", reply_markup=_reg_kb(t["id"]))
    except Exception: pass


async def _start(tid):
    """Returns (ok, text). Creates the league fixtures and starts the runner for this tournament."""
    db = await M._db()
    try:
        async with db.transaction():
            t = await db.fetchrow("SELECT * FROM cm_tours WHERE id=$1 FOR UPDATE", tid)
            if not t or t["status"] != "open": return False, "This tournament is not open.", None
            ps = await db.fetch("SELECT user_id, name FROM cm_tour_players WHERE tour_id=$1", tid)
            if len(ps) < MIN_PLAYERS: return False, f"Need at least {MIN_PLAYERS} players. Joined: {len(ps)}", None
            ids = [p["user_id"] for p in ps]
            pairs = [(a, b) for i, a in enumerate(ids) for b in ids[i + 1:]]
            random.shuffle(pairs)
            for seq, (a, b) in enumerate(pairs, 1):
                if random.random() < 0.5: a, b = b, a
                await db.execute("INSERT INTO cm_tour_matches (tour_id, seq, stage, label, p1, p2) VALUES ($1,$2,'LEAGUE',$3,$4,$5)", tid, seq, f"League Match {seq}", a, b)
            await db.execute("UPDATE cm_tours SET status='running', stage='league', next_at=NOW() + INTERVAL '8 seconds' WHERE id=$1", tid)
            return True, (f"🏆 <b>TOURNAMENT STARTED</b> · {t['fmt']}\n{len(ps)} teams · {len(pairs)} league matches\n"
                          "Then Qualifier 1, Eliminator, Qualifier 2 and the Final.\n"
                          "The bot plays every match and posts the tables automatically. Good luck!"), t
    finally:
        await M._close_db(db)


async def canceltour_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if not await _is_admin(context, chat.id, update.effective_user.id): await update.message.reply_text("❌ Only group admins can do this."); return
    db = await M._db()
    try: n = await db.fetchval("UPDATE cm_tours SET status='cancelled' WHERE chat_id=$1 AND status IN ('open','running') RETURNING id", chat.id)
    finally: await M._close_db(db)
    await update.message.reply_text("🛑 Tournament cancelled." if n else "ℹ️ No active tournament.")


async def _players(db, tid):
    return {p["user_id"]: p["name"] for p in await db.fetch("SELECT user_id, name FROM cm_tour_players WHERE tour_id=$1", tid)}


# ---------------- runner ----------------
async def _play_match(db, t, m, pl):
    snaps = {r["user_id"]: json.loads(r["xi"]) for r in await db.fetch("SELECT user_id, xi FROM cm_tour_players WHERE tour_id=$1", t["id"])}
    a, b = _team(pl[m["p1"]], snaps[m["p1"]]), _team(pl[m["p2"]], snaps[m["p2"]])
    ko = m["stage"] != "LEAGUE"
    res = E.play(a, b, t["fmt"], random, knockout=ko)
    w = res["winner"]; winner = None if w is None else (m["p1"] if w == 0 else m["p2"])
    await db.execute("UPDATE cm_tour_matches SET status='done', winner=$1, res=$2 WHERE id=$3", winner, json.dumps(res), m["id"])
    return res, winner


async def _step(t):
    db = await M._db()
    try:
        tid = t["id"]; pl = await _players(db, tid)
        m = await db.fetchrow("SELECT * FROM cm_tour_matches WHERE tour_id=$1 AND status='scheduled' ORDER BY seq LIMIT 1", tid)
        if m:
            res, winner = await _play_match(db, t, m, pl)
            await _say(t["chat_id"], render_match(res, [pl[m["p1"]], pl[m["p2"]]], m["label"]))
            if m["stage"] == "LEAGUE":
                done = await db.fetchval("SELECT COUNT(*) FROM cm_tour_matches WHERE tour_id=$1 AND stage='LEAGUE' AND status='done'", tid)
                left = await db.fetchval("SELECT COUNT(*) FROM cm_tour_matches WHERE tour_id=$1 AND stage='LEAGUE' AND status='scheduled'", tid)
                if done % 4 == 0 and left > 0:
                    ms = await db.fetch("SELECT p1,p2,winner,res FROM cm_tour_matches WHERE tour_id=$1 AND status='done' AND stage='LEAGUE'", tid)
                    await _say(t["chat_id"], render_table(table_rows(pl, ms), f"📊 POINTS TABLE after {done} matches"))
            nm = await db.fetchrow("SELECT label, p1, p2 FROM cm_tour_matches WHERE tour_id=$1 AND status='scheduled' ORDER BY seq LIMIT 1", tid)
            if nm: note = f"⏳ <b>{esc(nm['label'])}</b>: {esc(pl[nm['p1']])} vs {esc(pl[nm['p2']])}\nMatch starting in {INTERVAL} seconds..."
            elif m["stage"] == "LEAGUE": note = f"🔥 Playoffs starting in {INTERVAL} seconds..."
            elif m["stage"] == "FINAL": note = f"🏆 Champions will be announced in {INTERVAL} seconds..."
            else: note = f"⏭ Next match starting in {INTERVAL} seconds..."
            await _say(t["chat_id"], note)
            await db.execute("UPDATE cm_tours SET next_at=NOW() + ($1 || ' seconds')::interval WHERE id=$2", str(INTERVAL), tid)
            return
        await _advance(db, t, pl)
    finally:
        await M._close_db(db)


async def _mk_match(db, tid, stage, label, p1, p2):
    seq = (await db.fetchval("SELECT COALESCE(MAX(seq),0) FROM cm_tour_matches WHERE tour_id=$1", tid)) + 1
    await db.execute("INSERT INTO cm_tour_matches (tour_id, seq, stage, label, p1, p2) VALUES ($1,$2,$3,$4,$5,$6)", tid, seq, stage, label, p1, p2)


async def _advance(db, t, pl):
    tid = t["id"]; chat = t["chat_id"]
    ko = {r["stage"]: r for r in await db.fetch("SELECT * FROM cm_tour_matches WHERE tour_id=$1 AND stage<>'LEAGUE'", tid)}
    nxt = "NOW() + INTERVAL '" + str(INTERVAL) + " seconds'"
    if not ko:   # league finished -> playoffs
        ms = await db.fetch("SELECT p1,p2,winner,res FROM cm_tour_matches WHERE tour_id=$1 AND status='done' AND stage='LEAGUE'", tid)
        rows = table_rows(pl, ms); top = [r["u"] for r in rows[:4]]
        await _mk_match(db, tid, "Q1", "Qualifier 1", top[0], top[1])
        await _mk_match(db, tid, "ELIM", "Eliminator", top[2], top[3])
        await db.execute(f"UPDATE cm_tours SET stage='playoffs', next_at={nxt} WHERE id=$1", tid)
        await _say(chat, render_table(rows, "📊 FINAL LEAGUE TABLE") +
                   f"\n🔥 <b>PLAYOFFS</b>\nQualifier 1: {esc(pl[top[0]])} vs {esc(pl[top[1]])}\nEliminator: {esc(pl[top[2]])} vs {esc(pl[top[3]])}\n\n⏳ Qualifier 1 starting in {INTERVAL} seconds...")
        return
    q1, el = ko.get("Q1"), ko.get("ELIM")
    if "Q2" not in ko and q1 and el and q1["status"] == "done" and el["status"] == "done":
        loser = q1["p1"] if q1["winner"] == q1["p2"] else q1["p2"]
        await _mk_match(db, tid, "Q2", "Qualifier 2", loser, el["winner"])
        await db.execute(f"UPDATE cm_tours SET next_at={nxt} WHERE id=$1", tid)
        await _say(chat, f"➡️ <b>Qualifier 2</b>: {esc(pl[loser])} vs {esc(pl[el['winner']])}\n\n⏳ Match starting in {INTERVAL} seconds...")
        return
    q2 = ko.get("Q2")
    if "FINAL" not in ko and q1 and q2 and q2["status"] == "done":
        await _mk_match(db, tid, "FINAL", "FINAL", q1["winner"], q2["winner"])
        await db.execute(f"UPDATE cm_tours SET next_at={nxt} WHERE id=$1", tid)
        await _say(chat, f"🔥 <b>THE FINAL</b>\n{esc(pl[q1['winner']])} vs {esc(pl[q2['winner']])}\n\n⏳ Final starting in {INTERVAL} seconds...")
        return
    fin = ko.get("FINAL")
    if fin and fin["status"] == "done":
        await _finish(db, t, pl, fin)


async def _finish(db, t, pl, fin):
    tid = t["id"]; champ = fin["winner"]
    runner = fin["p1"] if champ == fin["p2"] else fin["p2"]
    allm = await db.fetch("SELECT p1,p2,res FROM cm_tour_matches WHERE tour_id=$1 AND status='done'", tid)
    runs, wks = {}, {}
    for m in allm:
        r = json.loads(m["res"]); pm = {0: m["p1"], 1: m["p2"]}
        for i, inn in enumerate(r["innings"]):
            bat_owner = pm[r["first"] if i % 2 == 0 else 1 - r["first"]]; bowl_owner = pm[1 - (r["first"] if i % 2 == 0 else 1 - r["first"])]
            for b in inn["bat"]: k = (b["name"], pl[bat_owner]); runs[k] = runs.get(k, 0) + b["runs"]
            for b in inn["bowl"]: k = (b["name"], pl[bowl_owner]); wks[k] = wks.get(k, 0) + b["wk"]
    oc = max(runs.items(), key=lambda x: x[1]) if runs else None; pc = max(wks.items(), key=lambda x: x[1]) if wks else None
    await db.execute("UPDATE cm_tours SET status='done', stage='done' WHERE id=$1", tid)
    await db.execute("INSERT INTO cm_stats (user_id, name, tours_won) VALUES ($1,$2,1) ON CONFLICT (user_id) DO UPDATE SET name=$2, tours_won=cm_stats.tours_won+1", champ, pl[champ])
    lines = [f"🏆 <b>CHAMPIONS: {esc(pl[champ])}</b> 🏆", f"🥈 Runner-up: {esc(pl[runner])}", ""]
    if oc: lines.append(f"🧡 Orange Cap: {esc(oc[0][0])} ({esc(oc[0][1])}) · {oc[1]} runs")
    if pc: lines.append(f"💜 Purple Cap: {esc(pc[0][0])} ({esc(pc[0][1])}) · {pc[1]} wickets")
    lines.append("\nThanks for playing! Start another with /tournament")
    await _say(t["chat_id"], "\n".join(lines))


async def _tick():
    db = await M._db()
    try: due = await db.fetch("SELECT * FROM cm_tours WHERE status='running' AND next_at <= NOW() ORDER BY id")
    finally: await M._close_db(db)
    for t in due:
        try: await _step(t)
        except Exception as e:
            print(f"cm tour step error: {e}")
            try:
                db = await M._db()
                try: await db.execute("UPDATE cm_tours SET next_at=NOW() + INTERVAL '60 seconds' WHERE id=$1", t["id"])
                finally: await M._close_db(db)
            except Exception: pass


async def _runner():
    await asyncio.sleep(20)
    while True:
        try: await _tick()
        except Exception as e: print(f"cm tour tick error: {e}")
        await asyncio.sleep(5)


async def cb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; p = q.data.split("|"); uid = q.from_user.id
    try:
        if p[1] in ("ca", "cd"): await _challenge_cb(q, p)
        elif p[1] == "tc": await _toss_cb(q, p)
        elif p[1] == "tj":
            ok, text, t = await _join(uid, q.from_user.first_name, int(p[2]))
            await q.answer(text, show_alert=not ok)
            if ok: await _refresh_reg(context.bot, t)
        elif p[1] == "tl":
            ok, text, t = await _leave(uid, int(p[2]))
            await q.answer(text, show_alert=not ok)
            if ok: await _refresh_reg(context.bot, t)
        elif p[1] in ("ts", "tx"):
            db = await M._db()
            try: t = await db.fetchrow("SELECT * FROM cm_tours WHERE id=$1", int(p[2]))
            finally: await M._close_db(db)
            if not t: await q.answer("Tournament not found.", show_alert=True); return
            if uid != t["creator"]: await q.answer("❌ Only the host can do this!", show_alert=True); return
            if p[1] == "ts":
                ok, text, t = await _start(int(p[2]))
                if not ok: await q.answer("❌ " + text, show_alert=True); return
                await q.answer("Started!")
                try: await q.edit_message_reply_markup(None)
                except Exception: pass
                await _say(t["chat_id"], text)
            else:
                db = await M._db()
                try: await db.execute("UPDATE cm_tours SET status='cancelled' WHERE id=$1 AND status IN ('open','running')", int(p[2]))
                finally: await M._close_db(db)
                await q.answer()
                try: await q.edit_message_text("❌ Tournament cancelled by the host.")
                except Exception: pass
    except Exception as e:
        print(f"cm tour callback error: {e}")
        try: await q.answer("⚠️ Something went wrong. Try again.", show_alert=True)
        except Exception: pass


def register(app):
    global _app
    _app = app
    H = app.add_handler
    for name, fn in [("challenge", challenge_cmd), ("tournament", tournament_cmd),
                     ("canceltour", canceltour_cmd), ("cmtop", cmtop_cmd)]:
        H(CommandHandler(name, fn))
    H(CallbackQueryHandler(cb, pattern=r"^cm\|(ca|cd|tc|tj|tl|ts|tx)\|"))
    try: asyncio.get_running_loop().create_task(_runner())
    except RuntimeError as e: print(f"cm tour runner not started: {e}")
