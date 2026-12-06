import io, os, re, time, traceback
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from telegram import Update
from telegram.ext import ContextTypes

COOLDOWN = 600
_last = {}
_SC = dict(zip("ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡʏᴢ", "ABCDEFGHIJKLMNOPQRSTUVWYZ"))

def _font(size, bold=True):
    paths = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
             "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/dejavu/DejaVuSans.ttf",
             "/system/fonts/Roboto-Bold.ttf" if bold else "/system/fonts/Roboto-Regular.ttf",
             "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"]
    for p in paths:
        try:
            return ImageFont.truetype(p, size)
        except Exception:
            pass
    try:
        return ImageFont.load_default(size)
    except Exception:
        return ImageFont.load_default()

def _clean(name):
    import unicodedata
    n = unicodedata.normalize("NFKC", str(name or ""))
    n = "".join(_SC.get(c, c) for c in n)
    n = re.sub(r"[^A-Za-z0-9 _.\-]", "", n).strip()
    return (n or "PLAYER")[:16].upper()

def _ctext(d, cx, cy, text, font, fill):
    l, t, r, b = d.textbbox((0, 0), text, font=font)
    d.text((cx - (l + r) / 2, cy - (t + b) / 2), text, font=font, fill=fill)

def _num(v):
    try:
        return int(v or 0)
    except Exception:
        return 0

ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
_BG = None

def _afont(fname, size):
    for p in (os.path.join(ASSETS, fname), "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
              "/system/fonts/Roboto-Bold.ttf"):
        try:
            return ImageFont.truetype(p, size)
        except Exception:
            pass
    return _font(size)

def _fit(text, fname, max_w, max_h, start):
    size = start
    while size > 14:
        f = _afont(fname, size)
        l, t, r, b = f.getbbox(text)
        if r - l <= max_w and b - t <= max_h:
            return f
        size -= 2
    return _afont(fname, 14)

def _fx_text(img, cx, cy, text, font, top=(255, 255, 255), bot=(200, 205, 215), stroke=4, left=None):
    l, t, r, b = font.getbbox(text)
    w, h = r - l, b - t
    pad = stroke + 8
    W, H = w + pad * 2, h + pad * 2
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).text((pad - l, pad - t), text, font=font, fill=255)
    outline = Image.new("L", (W, H), 0)
    ImageDraw.Draw(outline).text((pad - l, pad - t), text, font=font, fill=255, stroke_width=stroke)
    grad = Image.new("RGB", (W, H))
    gd = ImageDraw.Draw(grad)
    for y in range(H):
        k = min(1, max(0, (y - pad) / max(1, h)))
        gd.line([(0, y), (W, y)], fill=tuple(int(top[i] + (bot[i] - top[i]) * k) for i in range(3)))
    x = int(cx - W / 2) if left is None else int(left - pad)
    y = int(cy - H / 2)
    shadow = Image.new("L", (W, H), 0)
    shadow.paste(outline, (0, 0))
    shadow = shadow.filter(ImageFilter.GaussianBlur(4))
    img.paste((0, 0, 0), (x + 3, y + 5), shadow.point(lambda v: int(v * 0.8)))
    img.paste((8, 14, 36), (x, y), outline)
    img.paste(grad, (x, y), mask)

def _circle_avatar(img, avatar_bytes, name, cx, cy, r):
    S = 3
    d = r * 2
    av = None
    if avatar_bytes:
        try:
            a = Image.open(io.BytesIO(avatar_bytes)).convert("RGB")
            m = min(a.size)
            a = a.crop(((a.width - m) // 2, (a.height - m) // 2, (a.width + m) // 2, (a.height + m) // 2))
            av = a.resize((d, d), Image.LANCZOS)
        except Exception:
            av = None
    if av is None:
        av = Image.new("RGB", (d, d))
        gd = ImageDraw.Draw(av)
        for y in range(d):
            gd.line([(0, y), (d, y)], fill=(30 + y // 6, 70 + y // 5, 150 + y // 4))
        _ctext(gd, r, r, _clean(name)[0], _afont("Inter-Black.otf", 150), "white")
    mask = Image.new("L", (d * S, d * S), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, d * S - 1, d * S - 1), fill=255)
    mask = mask.resize((d, d), Image.LANCZOS)
    img.paste(av, (cx - r, cy - r), mask)

def build_card(name, st, avatar_bytes=None, tg_id=None):
    global _BG
    if _BG is None:
        _BG = Image.open(os.path.join(ASSETS, "card_bg.jpg")).convert("RGB")
    img = _BG.copy()
    _circle_avatar(img, avatar_bytes, name, 240, 312, 131)
    nm = _clean(name)
    _fx_text(img, 635, 296, nm, _fit(nm, "Inter-BlackItalic.otf", 360, 84, 100))
    idt = f"ID: {tg_id}" if tg_id else "ID: -"
    f = _fit(idt, "Inter-Black.otf", 262, 40, 50)
    _fx_text(img, 0, 413, idt, f, top=(255, 226, 90), bot=(255, 178, 20), stroke=3, left=560)
    items = [st.get("runs"), st.get("wickets"), st.get("highest_score"), st.get("wins"), st.get("losses"), st.get("ducks")]
    xs = (240, 592, 940)
    ys = (676, 970)
    for i, v in enumerate(items):
        txt = str(_num(v))
        f = _fit(txt, "Inter-Black.otf", 225, 74, 96)
        _fx_text(img, xs[i % 3], ys[i // 3], txt, f)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=92)
    out.seek(0)
    return out

def make_mycard(get_db, close_db):
    async def mycard(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not update.message:
            return
        u = update.effective_user
        now = time.time()
        wait = COOLDOWN - (now - _last.get(u.id, 0))
        if wait > 0:
            mins, secs = divmod(int(wait), 60)
            await update.message.reply_text(f"⏳ Please wait {mins}m {secs}s before generating another card.")
            return
        _last[u.id] = now
        wait_msg = None
        try:
            wait_msg = await update.message.reply_text("⏳ Generating your player card...\nPlease wait a moment.")
        except Exception:
            pass
        db = None
        st = {}
        try:
            db = await get_db()
            row = await db.fetchrow("SELECT * FROM cricket_stats WHERE user_id = $1", u.id)
            st = dict(row) if row else {}
        except Exception as e:
            print(f"mycard db error: {e}")
        finally:
            if db:
                await close_db(db)
        avatar = None
        try:
            ph = await context.bot.get_user_profile_photos(u.id, limit=1)
            if ph.total_count:
                f = await context.bot.get_file(ph.photos[0][-1].file_id)
                avatar = bytes(await f.download_as_bytearray())
        except Exception:
            pass
        try:
            buf = build_card(u.first_name, st, avatar, u.id)
            await update.message.reply_photo(buf, caption="Your CL Bot player card")
        except Exception:
            _last.pop(u.id, None)
            print("mycard error:\n" + traceback.format_exc())
            try:
                await update.message.reply_text("❌ Could not generate your card. Please try again later.")
            except Exception:
                pass
        if wait_msg:
            try:
                await wait_msg.delete()
            except Exception:
                pass
    return mycard
