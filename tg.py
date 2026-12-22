from media import send_media, mention
import html
from telegram.ext import TypeHandler
from telegram.ext import ApplicationHandlerStop
import re as _re
import json as _json
import random as _random
import asyncio as _asyncio
from flask import Flask
import pytz
from datetime import datetime, timezone, timedelta

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    MessageHandler,
    filters,
    Application,
    CommandHandler,
    ContextTypes,
    CallbackQueryHandler
)

import random
import os
import threading
import json
import time
import asyncio
import asyncpg

# ============ IQ TRIVIA LOADER ============
import json
import random as _random_iq

# ============ LOAD FIXER WORDS ============
try:
    with open("data/fixer_words.json", "r", encoding="utf-8") as _f:
        FIXER_WORDS = _json.load(_f)
    print(f"✅ Loaded {len(FIXER_WORDS)} fixer word pairs")
except Exception as _e:
    FIXER_WORDS = []
    print(f"❌ Fixer words load error: {_e}")


with open("data/trivia_questions.json", "r", encoding="utf-8") as f:
    TRIVIA_QUESTIONS = json.load(f)

print(f"✅ Loaded {len(TRIVIA_QUESTIONS)} trivia questions")


# India Standard Time
IST = timezone(timedelta(hours=5, minutes=30))

# ============ TOKEN & ADMINS ============
TOKEN = os.environ["BOT_TOKEN"]
ADMIN_IDS = [7687078555, 1315564307, 7361215114, 8637977698]

# ============ DATABASE URL ============
DATABASE_URL = os.environ["DATABASE_URL"]

# ============ BAN SYSTEM ============
BAN_DURATIONS = {"m": 60, "h": 3600, "d": 86400}
BAN_MAX_SECONDS = 365 * 86400


def parse_duration(duration_str):
    """Parse '2m', '10h', '1d', 'perm'. Returns seconds, 'perm', or None."""
    duration_str = duration_str.lower().strip()

    if duration_str in ["perm", "permanent", "forever"]:
        return "perm"

    if not duration_str:
        return None

    unit = duration_str[-1]
    if unit not in BAN_DURATIONS:
        return None

    try:
        value = int(duration_str[:-1])
    except ValueError:
        return None

    if value <= 0:
        return None

    seconds = value * BAN_DURATIONS[unit]
    if seconds > BAN_MAX_SECONDS:
        return None

    return seconds


async def is_user_banned(user_id):
    """Check if user is currently banned"""
    db = await get_db()
    try:
        row = await db.fetchrow(
            "SELECT expires_at, is_active FROM banned_users WHERE user_id = $1",
            user_id
        )

        if not row or not row["is_active"]:
            await close_db(db)
            return False

        if row["expires_at"]:
            now_naive = datetime.now(IST).replace(tzinfo=None)
            expires = row["expires_at"]
            if isinstance(expires, str):
                expires = datetime.fromisoformat(expires)
            if expires.tzinfo is not None:
                expires = expires.replace(tzinfo=None)

            if now_naive >= expires:
                await db.execute(
                    "UPDATE banned_users SET is_active = FALSE WHERE user_id = $1",
                    user_id
                )
                await close_db(db)
                return False

        await close_db(db)
        return True
    except Exception as e:
        print(f"❌ is_user_banned error: {e}")
        try:
            await close_db(db)
        except:
            pass
        return False

async def ban_middleware(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Block banned users — runs first"""
    user = update.effective_user
    if not user:
        return

    if await is_user_banned(user.id):
        raise ApplicationHandlerStop


# ============ FLASK ============
flask_app = Flask(__name__)

@flask_app.route('/')
def home():
    return "Bot is running!"

def run_flask():
    port = int(os.environ.get("PORT", 8080))
    flask_app.run(host="0.0.0.0", port=port)

# ============ GLOBAL CONNECTION ============
db_conn = None

# ============ GLOBAL POOL ============
db_pool = None

async def get_db():
    """Get a connection from pool"""
    global db_pool
    if db_pool is None:
        db_pool = await asyncpg.create_pool(
            DATABASE_URL,
            min_size=1,
            max_size=10,
            statement_cache_size=0,
            command_timeout=15,
            max_inactive_connection_lifetime=60
        )
    return await db_pool.acquire(timeout=10)

def cm_mark(uid, kind, game=None):
    """CL Cricket Manager mission hook (never breaks a game)."""
    try:
        import cm_cmds
        asyncio.ensure_future(cm_cmds.mark(uid, kind, game))
    except Exception as _e:
        print(f"cm_mark error: {_e}")


async def close_db(db):
    """Release connection back to pool"""
    global db_pool
    if db_pool and db:
        try:
            await db_pool.release(db)
        except Exception as e:
            print(f"⚠️ DB release error: {e}")

# ============ DATABASE INIT ============
async def init_db():
    db = await get_db()
    
    # Users table
    await db.execute('''
        CREATE TABLE IF NOT EXISTS users (
            user_id BIGINT PRIMARY KEY,
            name TEXT,
            balance BIGINT DEFAULT 1000,
            points INT DEFAULT 0,
            won INT DEFAULT 0,
            total INT DEFAULT 0,
            photo TEXT,
            bio TEXT
        )
    ''')
    
    # Matches table
    await db.execute('''
        CREATE TABLE IF NOT EXISTS matches (
            id SERIAL PRIMARY KEY,
            team1 TEXT,
            team2 TEXT,
            date TEXT,
            status TEXT,
            locked INT DEFAULT 0
        )
    ''')
    
    # 🔥 ROB SYSTEM COLUMNS
    await db.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS rob_count_today INT DEFAULT 0")
    await db.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS last_rob_reset DATE")
    await db.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS protection_until TIMESTAMP")
    await db.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS last_robbed_time TIMESTAMP")
    await db.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS last_rob_attempt TIMESTAMP")

    # 🔥 ROB HISTORY TABLE
    await db.execute('''
        CREATE TABLE IF NOT EXISTS rob_history (
            id SERIAL PRIMARY KEY,
            robber_id BIGINT,
            target_id BIGINT,
            amount BIGINT,
            success BOOLEAN,
            robbed_at TIMESTAMP
        )
    ''')


    # 🔥 IMPOSTER GAME TABLE
    await db.execute('''
        CREATE TABLE IF NOT EXISTS imposter_games (
            chat_id BIGINT PRIMARY KEY,
            host_id BIGINT,
            status TEXT DEFAULT 'lobby',
            players TEXT DEFAULT '[]',
            fixer_id BIGINT,
            real_word TEXT,
            fake_word TEXT,
            clues TEXT DEFAULT '{}',
            votes TEXT DEFAULT '{}',
            created_at TIMESTAMP
        )
    ''')

    # 🔥 BANNED USERS TABLE
    await db.execute('''
       CREATE TABLE IF NOT EXISTS banned_users (
            user_id BIGINT PRIMARY KEY,
            banned_by BIGINT,
            reason TEXT,
            banned_at TIMESTAMP,
            expires_at TIMESTAMP,
            is_active BOOLEAN DEFAULT TRUE
        )
    ''')
    print("✅ Banned users table created!")

    await db.execute('''
        CREATE TABLE IF NOT EXISTS users (
            user_id BIGINT PRIMARY KEY,
            name TEXT,
            balance BIGINT DEFAULT 1000,
            points INT DEFAULT 0,
            won INT DEFAULT 0,
            total INT DEFAULT 0,
            photo TEXT,
            bio TEXT
        )
    ''')

    # 🔥 Fav player column
    await db.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS fav_player INT DEFAULT 0")
    await db.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS font TEXT DEFAULT '1'")
    # 🔥 Gift/Sell columns
    await db.execute("ALTER TABLE user_players ADD COLUMN IF NOT EXISTS purchased_price BIGINT DEFAULT 0")


    await db.execute('''
        CREATE TABLE IF NOT EXISTS auction_players (
            id SERIAL PRIMARY KEY,
            name TEXT,
            base_price INT,
            current_bid INT,
            highest_bidder BIGINT,
            added_by BIGINT,
            added_at TIMESTAMP,
            end_time TIMESTAMP,
            status TEXT DEFAULT 'active'  -- active, ended, sold
        )
    ''')

    # Photo column for auction players
    await db.execute("ALTER TABLE auction_players ADD COLUMN IF NOT EXISTS photo TEXT")

    await db.execute('''
        CREATE TABLE IF NOT EXISTS cricket_stats (
            user_id BIGINT PRIMARY KEY,
            name TEXT,
            runs INT DEFAULT 0,
            wickets INT DEFAULT 0,
            wins INT DEFAULT 0,
            losses INT DEFAULT 0,
            highest_score INT DEFAULT 0,
            ducks INT DEFAULT 0
        )
    ''')


    await db.execute('''
        CREATE TABLE IF NOT EXISTS sell_history (
            id SERIAL PRIMARY KEY,
            user_id BIGINT,
            player_id INT,
            player_name TEXT,
            bought_price BIGINT,
            sold_price BIGINT,
            fee BIGINT,
            sold_at TIMESTAMP
        )
    ''')

    await db.execute('''
        CREATE TABLE IF NOT EXISTS gift_history (
            id SERIAL PRIMARY KEY,
            from_user BIGINT,
            to_user BIGINT,
            player_id INT,
            player_name TEXT,
            gifted_at TIMESTAMP
        )
    ''')
    await db.execute('''
        CREATE TABLE IF NOT EXISTS login_tracker (
            user_id BIGINT PRIMARY KEY,
            last_login DATE
        )
    ''')

    await db.execute('''
        CREATE TABLE IF NOT EXISTS penalty_history (
            id SERIAL PRIMARY KEY,
            user_id BIGINT,
            amount INT,
            penalty_date DATE,
            balance_after INT
        )
    ''')

    await db.execute('''
        CREATE TABLE IF NOT EXISTS user_players (
            user_id BIGINT,
            player_id INT,
            purchased_at TIMESTAMP,
            PRIMARY KEY (user_id, player_id)
        )
    ''')

    # 🔥 Ensure columns exist (for old DB)
    await db.execute("ALTER TABLE user_players ADD COLUMN IF NOT EXISTS purchased_at TIMESTAMP")
    await db.execute("ALTER TABLE user_players ADD COLUMN IF NOT EXISTS type TEXT")
    await db.execute("ALTER TABLE auction_players ADD COLUMN IF NOT EXISTS locked INT DEFAULT 0")
    await db.execute("ALTER TABLE auction_players ADD COLUMN IF NOT EXISTS lock_time TEXT")

    # 🔥 Ensure PRIMARY KEY exists (for ON CONFLICT)
    try:
        await db.execute("""
            ALTER TABLE user_players 
            ADD CONSTRAINT user_players_pkey 
            PRIMARY KEY (user_id, player_id)
        """)
    except:
        pass


    await db.execute('''
        CREATE TABLE IF NOT EXISTS bid_history (
            id SERIAL PRIMARY KEY,
            player_id INT,
            user_id BIGINT,
            amount INT,
            bid_at TIMESTAMP
        )
    ''')

    # Bets table
    await db.execute('''
        CREATE TABLE IF NOT EXISTS bets (
            id SERIAL PRIMARY KEY,
            user_id BIGINT,
            match_id INT,
            team TEXT,
            amount INT
        )
    ''')
    
    
    await db.execute('''
        CREATE TABLE IF NOT EXISTS login_tracker (
            user_id BIGINT PRIMARY KEY,
            last_login DATE
        )
    ''')


    await db.execute('''
        CREATE TABLE IF NOT EXISTS user_cooldown (
            user_id BIGINT PRIMARY KEY,
            last_flip TIMESTAMP,
            last_dice TIMESTAMP
        )
    ''')

    # Claim table
    await db.execute('''
        CREATE TABLE IF NOT EXISTS claim (
            user_id BIGINT PRIMARY KEY,
            last_claim DATE
        )
    ''')
    
    await db.execute('''
        CREATE TABLE IF NOT EXISTS couple_data (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    ''')


    await db.execute('''
        CREATE TABLE IF NOT EXISTS rain_cooldown (
            chat_id BIGINT PRIMARY KEY,
            last_rain TIMESTAMP
        )
    ''')

    await db.execute('''
        CREATE TABLE IF NOT EXISTS user_activity (
            user_id BIGINT,
            chat_id BIGINT,
            activity_score INT DEFAULT 0,
            last_active TIMESTAMP,
            PRIMARY KEY (user_id, chat_id)
        )
    ''')


    await db.execute('''
        CREATE TABLE IF NOT EXISTS hilo_games (
            game_id TEXT PRIMARY KEY,
            user_id BIGINT,
            data TEXT,
            created_at TIMESTAMP
        )
    ''')


    await db.execute("""
        CREATE TABLE IF NOT EXISTS daily_couples (
            id SERIAL PRIMARY KEY,
            group_id BIGINT,
            couple1_id BIGINT,
            couple1_name TEXT,
            couple2_id BIGINT,
            couple2_name TEXT,
            date DATE,
            UNIQUE(group_id, date)
        )
    """)


    # Spin table
    await db.execute('''
        CREATE TABLE IF NOT EXISTS spin (
            user_id BIGINT PRIMARY KEY,
            last_claim TEXT
        )
    ''')
    
    # Shop tables
    await db.execute('''
        CREATE TABLE IF NOT EXISTS shop (
            id SERIAL PRIMARY KEY,
            name TEXT,
            price INT,
            category TEXT,
            type TEXT
        )
    ''')
    
    await db.execute('''
        CREATE TABLE IF NOT EXISTS daily (
            user_id BIGINT PRIMARY KEY,
            last_claim DATE
        )
    ''')


    await db.execute('''
        CREATE TABLE IF NOT EXISTS lottery_tickets (
            user_id BIGINT,
            ticket TEXT,
            purchased_at TIMESTAMP
        )
    ''')

    await db.execute('''
        CREATE TABLE IF NOT EXISTS lottery_participants (
            user_id BIGINT PRIMARY KEY,
            name TEXT
        )
    ''')

    await db.execute('''
        CREATE TABLE IF NOT EXISTS lottery_data (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    ''')

    await db.execute('''
        CREATE TABLE IF NOT EXISTS shop_women (
            id SERIAL PRIMARY KEY,
            name TEXT,
            price INT,
            country TEXT,
            type TEXT
        )
    ''')
    
    await db.execute('''
         CREATE TABLE IF NOT EXISTS shop2 (
            id SERIAL PRIMARY KEY,
            name TEXT,
            price INT
        )
    ''')
    
    await db.execute('''
        CREATE TABLE IF NOT EXISTS shop3 (
            id SERIAL PRIMARY KEY,
            name TEXT,
            price INT
        )
    ''')
    
    await db.execute('''
        CREATE TABLE IF NOT EXISTS shop4 (
            id SERIAL PRIMARY KEY,
            name TEXT,
            price INT
        )
    ''')
    
    # User players
    await db.execute('''
        CREATE TABLE IF NOT EXISTS user_players (
            user_id BIGINT,
            player_id INT,
            type TEXT
        )
    ''')
    
    await db.execute('''
        CREATE TABLE IF NOT EXISTS user_players2 (
            user_id BIGINT,
            player_id INT
        )
    ''')
    
    await db.execute('''
        CREATE TABLE IF NOT EXISTS user_players3 (
            user_id BIGINT,
            player_id INT
        )
    ''')
    
    await db.execute('''
        CREATE TABLE IF NOT EXISTS user_players4 (
            user_id BIGINT,
            player_id INT
        )
    ''')
    
    # Bank table
    await db.execute('''
        CREATE TABLE IF NOT EXISTS bank (
            user_id BIGINT PRIMARY KEY,
            balance BIGINT DEFAULT 0,
            last_interest TEXT
        )
    ''')
    
    # Achievements
    await db.execute('''
        CREATE TABLE IF NOT EXISTS achievements (
            user_id BIGINT,
            achievement TEXT
        )
    ''')
    
    # Claim codes
    await db.execute('''
        CREATE TABLE IF NOT EXISTS claim_codes (
            id SERIAL PRIMARY KEY,
            code TEXT UNIQUE,
            amount INT,
            max_claims INT,
            claimed_count INT DEFAULT 0,
            created_by BIGINT,
            created_at TEXT,
            expires_at TEXT
        )
    ''')
    
    await db.execute('''
        CREATE TABLE IF NOT EXISTS interest_history (
            id SERIAL PRIMARY KEY,
            user_id BIGINT,
            amount INT,
            type TEXT,
            claimed_at TIMESTAMP
        )
    ''')

    await db.execute('''
        CREATE TABLE IF NOT EXISTS code_claims (
            code TEXT,
            user_id BIGINT,
            claimed_at TEXT,
            PRIMARY KEY (code, user_id)
        )
    ''')
    
    # Hall of Fame
    await db.execute('''
        CREATE TABLE IF NOT EXISTS hall_of_fame (
            id SERIAL PRIMARY KEY,
            winner TEXT,
            added_by BIGINT,
            added_at TEXT
        )
    ''')
    
    # Numpuz progress
    await db.execute('''
        CREATE TABLE IF NOT EXISTS numpuz_progress (
            user_id BIGINT PRIMARY KEY,
            level INT DEFAULT 1,
            board TEXT,
            moves INT DEFAULT 0,
            chat_id BIGINT,
            owner_id BIGINT
        )
    ''')
    
    # Cricket stats
    await db.execute('''
        CREATE TABLE IF NOT EXISTS cricket_stats (
            user_id BIGINT PRIMARY KEY,
            name TEXT,
            runs INT DEFAULT 0,
            wickets INT DEFAULT 0,
            wins INT DEFAULT 0,
            losses INT DEFAULT 0,
            highest_score INT DEFAULT 0,
            ducks INT DEFAULT 0
        )
    ''')
    
    # Groups
    await db.execute('''
        CREATE TABLE IF NOT EXISTS groups (
            group_id BIGINT PRIMARY KEY,
            group_name TEXT,
            added_at TEXT
        )
    ''')
    
    # Referral
    await db.execute('''
        CREATE TABLE IF NOT EXISTS referral (
            user_id BIGINT PRIMARY KEY,
            referred_by BIGINT,
            referred_at TEXT
        )
    ''')
    
    # Lottery tables
    await db.execute('''
        CREATE TABLE IF NOT EXISTS lottery_tickets (
            user_id BIGINT,
            ticket TEXT,
            purchased_at TEXT
        )
    ''')
    
    await db.execute('''
        CREATE TABLE IF NOT EXISTS lottery_coupons (
            code TEXT PRIMARY KEY,
            quantity INT,
            used INT DEFAULT 0
        )
    ''')
    
    await db.execute('''
        CREATE TABLE IF NOT EXISTS coupon_used (
            code TEXT,
            user_id BIGINT,
            PRIMARY KEY (code, user_id)
        )
    ''')
    
    print("✅ PostgreSQL tables created!")
    await close_db(db)

# ============ HELPER FUNCTIONS ============
async def is_registered(user_id):
    db = await get_db()
    result = await db.fetchval("SELECT user_id FROM users WHERE user_id = $1", user_id)
    await close_db(db)
    return result is not None

async def get_user(user_id, name=""):
    db = await get_db()
    user = await db.fetchrow("SELECT * FROM users WHERE user_id = $1", user_id)
    if not user:
        await db.execute(
            "INSERT INTO users (user_id, name, balance, points, won, total) VALUES ($1, $2, 1000, 0, 0, 0)",
            user_id, name
        )
        user = await db.fetchrow("SELECT * FROM users WHERE user_id = $1", user_id)
    await close_db(db)
    return user

async def update_balance(user_id, amount):
    db = await get_db()
    await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", amount, user_id)
    await close_db(db)

async def get_balance(user_id):
    db = await get_db()
    balance = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
    await close_db(db)
    return balance if balance else 0

# ============ LOTTERY GLOBALS ==========
import random as rand
from datetime import timezone, timedelta
IST = timezone(timedelta(hours=5, minutes=30))
import string
from datetime import timezone, timedelta
IST = timezone(timedelta(hours=5, minutes=30))

lottery_active = False
lottery_tickets = {}
lottery_total_tickets = 0
lottery_participants = []
lottery_winner = None
lottery_start_time = None

def generate_ticket_number():
    return ''.join(rand.choices(string.ascii_uppercase + string.digits, k=8))

# ============ HILO GAME GLOBALS ==========
hilo_games = {}

CARD_VALUES = {
    'A': 1, '2': 2, '3': 3, '4': 4, '5': 5, '6': 6, '7': 7, '8': 8, '9': 9, '10': 10,
    'J': 11, 'Q': 12, 'K': 13
}

SUITS = ['♠️', '♥️', '♣️', '♦️']

def get_random_card():
    value = rand.choice(list(CARD_VALUES.keys()))
    suit = rand.choice(SUITS)
    return {'value': value, 'suit': suit, 'rank': CARD_VALUES[value]}

def get_multiplier_increase(diff):
    if diff == 0: return 0.50
    elif diff == 1: return 0.05
    elif diff <= 3: return 0.08
    elif diff <= 6: return 0.12
    elif diff <= 9: return 0.18
    else: return 0.25

# ============ REFER ==========
async def refer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
    bot_username = context.bot.username
    ref_link = f"https://t.me/{bot_username}?start=ref_{user_id}"
    await update.message.reply_text(f"👥 REFERRAL SYSTEM\n\nInvite friends and earn 1,000 credits each!\n\nYour Link: {ref_link}\n\nNew users get +500 bonus!")

# ============ START COMMAND ============
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    name = user.first_name if user.first_name else user.username or "User"
    user_id = user.id

    # 🔥 Escape name for Markdown
    name_escaped = escape_markdown(name)

    referred_by = None
    if context.args and len(context.args) > 0 and context.args[0].startswith("ref_"):
        try:
            referred_by = int(context.args[0].split("_")[1])
        except:
            pass

    db = await get_db()

    existing = await db.fetchrow("SELECT * FROM users WHERE user_id = $1", user_id)

    if not existing:
        await db.execute(
            "INSERT INTO users (user_id, name, balance, points, won, total) VALUES ($1, $2, 1000, 0, 0, 0)",
            user_id, name
        )

        if referred_by and referred_by != user_id:
            ref_exists = await db.fetchval("SELECT user_id FROM users WHERE user_id = $1", referred_by)
            if ref_exists:
                ref_used = await db.fetchval("SELECT user_id FROM referral WHERE user_id = $1", user_id)
                if not ref_used:
                    await db.execute(
                        "INSERT INTO referral (user_id, referred_by, referred_at) VALUES ($1, $2, $3)",
                        user_id, referred_by, datetime.now().isoformat()
                    )
                    await db.execute("UPDATE users SET balance = balance + 1000 WHERE user_id = $1", referred_by)
                    await db.execute("UPDATE users SET balance = balance + 500 WHERE user_id = $1", user_id)
                    try:
                        await context.bot.send_message(
                            referred_by,
                            f"🎉 *REFERRAL REWARD!*\n\n"
                            f"*@{name_escaped}* joined using your link!\n"
                            f"🪙 *+1,000 credits!*",
                            parse_mode="Markdown"
                        )
                    except:
                        pass
                    await update.message.reply_text(
                        "🎉 *WELCOME!*\n\n"
                        "*You joined with a referral!*\n"
                        "🪙 *+500 bonus credits!*",
                        parse_mode="Markdown"
                    )

        keyboard = [
            [InlineKeyboardButton("📢 UPDATES", url="https://t.me/clbotofficial")],
            [InlineKeyboardButton("👥 MAIN GROUP", url="https://t.me/+eTD1m8Cjc_wyOTNl")]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)

        await update.message.reply_text(
            f"✨ *WELCOME TO CL BOT* ✨\n\n"
            f"👑 *{name_escaped}*, you've joined the elite club!\n"
            f"🪙 *1000* credits | 🏆 *0* pts\n\n"
            f"🎯 */claim* — Daily rewards\n"
            f"🎡 */spin* — Daily spin\n"
            f"👤 */profile* — Your stats\n"
            f"🏆 */leaderboard* — Top players\n\n"
            f"📌 *Join our channels for exclusive updates!*",
            reply_markup=reply_markup,
            parse_mode="Markdown"
        )
    else:
        keyboard = [
            [InlineKeyboardButton("📢 UPDATES", url="https://t.me/clbotofficial")],
            [InlineKeyboardButton("👥 MAIN GROUP", url="https://t.me/+eTD1m8Cjc_wyOTNl")]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)

        await update.message.chat.send_message(
            f"✨ *WELCOME BACK TO CL BOT* ✨\n\n"
            f"👑 *{name_escaped}*\n"
            f"🪙 *{existing['balance']:,}* credits | 🏆 *{existing['points']}* pts\n\n"
            f"🎯 */claim* — Daily rewards\n"
            f"🎡 */spin* — Daily spin\n"
            f"👤 */profile* — Your stats\n"
            f"🏆 */leaderboard* — Top players\n\n"
            f"📌 *Stay connected with our community!*",
            reply_markup=reply_markup,
            parse_mode="Markdown"
        )

    await close_db(db)


import re
from datetime import timezone, timedelta
IST = timezone(timedelta(hours=5, minutes=30))

# ============ ESCAPE FUNCTION ==========
def escape_markdown(text):
    """Escape markdown special characters only"""
    # 🔥 . HATAO, SIRF SPECIAL CHARACTERS RAKHO
    special_chars = r'([_*\[\]()~`>#+\-=|{}])'
    return re.sub(special_chars, r'\\\1', text)

async def profile(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await is_registered(user_id):
        await update.message.reply_text("❌ *Send /start first!*", parse_mode="Markdown")
        return

    user = update.effective_user
    name = user.first_name if user.first_name else (user.username or "User")

    db = await get_db()
    data = await db.fetchrow(
        "SELECT balance, points, won, total, photo, bio, font FROM users WHERE user_id = $1",
        user_id
    )

    if not data:
        await close_db(db)
        await update.message.reply_text("❌ *Profile not found!*", parse_mode="Markdown")
        return

    bank_bal = await db.fetchval("SELECT balance FROM bank WHERE user_id = $1", user_id) or 0

    wallet_bal, points, won, total, photo, bio, font = data
    font = font or "1"

    total_wealth = wallet_bal + bank_bal

    # 🔥 Just for display, no auto-fix
    display_total = max(won, total)

    if display_total > 0:
        win_rate = int((won / display_total) * 100)
        if win_rate > 100:
            win_rate = 100
    else:
        win_rate = 0

    await close_db(db)

    DEFAULT_BIO = "I Play With CL Bot!"
    bio_text = bio if bio else DEFAULT_BIO

    # Apply font to labels only
    profile_label = apply_font("PROFILE", font)
    name_label = apply_font("Name", font)
    bio_label = apply_font("Bio", font)
    wallet_label = apply_font("Wallet", font)
    bank_label = apply_font("Bank", font)
    total_label = apply_font("Total", font)
    points_label = apply_font("Points", font)
    bets_label = apply_font("Bets", font)
    winrate_label = apply_font("Win Rate", font)

    name_escaped = escape_markdown(name)

    profile_text = f"👤 *{profile_label}*\n\n"
    profile_text += f"*{name_label}:* {name_escaped}\n"
    profile_text += f"*{bio_label}:* {bio_text}\n\n"
    profile_text += f"🪙 *{wallet_label}:* {wallet_bal:,}\n"
    profile_text += f"🏦 *{bank_label}:* {bank_bal:,}\n"
    profile_text += f"💎 *{total_label}:* {total_wealth:,}\n\n"
    profile_text += f"🏆 *{points_label}:* {points}\n"
    profile_text += f"📊 *{bets_label}:* {won}/{display_total}\n"
    profile_text += f"📈 *{winrate_label}:* {win_rate}%"

    keyboard = [
        [InlineKeyboardButton("🎨 Change Font", callback_data="font_menu")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    if photo:
        await update.message.reply_photo(
            photo=photo,
            caption=profile_text,
            parse_mode="Markdown",
            reply_markup=reply_markup
        )
    else:
        await update.message.reply_text(
            profile_text,
            parse_mode="Markdown",
            reply_markup=reply_markup
        )

# ============ SETBIO ==========
async def setbio(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await is_registered(user_id):
        await update.message.reply_text('❌ *Send /start first!*', parse_mode="Markdown")
        return
    
    args = context.args
    if len(args) < 1:
        await update.message.reply_text("❌ *Usage:* /setbio <your bio>", parse_mode="Markdown")
        return
    
    bio = " ".join(args)
    if len(bio) > 100:
        await update.message.reply_text("❌ *Bio too long!*", parse_mode="Markdown")
        return
    
    db = await get_db()
    await db.execute("UPDATE users SET bio = $1 WHERE user_id = $2", bio, user_id)
    await close_db(db)
    
    bio_escaped = escape_markdown(bio)
    await update.message.reply_text(f"✅ *Bio updated!*\n\n{bio_escaped}", parse_mode="Markdown")


# ============ RMBIO ==========
async def rmbio(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await is_registered(user_id):
        await update.message.reply_text('❌ *Send /start first!*', parse_mode="Markdown")
        return
    
    db = await get_db()
    await db.execute("UPDATE users SET bio = 'I Play With CL Bot!' WHERE user_id = $1", user_id)
    await close_db(db)
    
    await update.message.reply_text("✅ *Bio reset to default!*\n\n*I Play With CL Bot!*", parse_mode="Markdown")


async def setpfp(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
    if not update.message.reply_to_message:
        await update.message.reply_text('❌ Reply to a photo with /setpfp')
        return
    if not update.message.reply_to_message.photo:
        await update.message.reply_text('❌ Reply to a PHOTO with /setpfp')
        return
    photo = update.message.reply_to_message.photo[-1].file_id
    db = await get_db()
    await db.execute("UPDATE users SET photo = $1 WHERE user_id = $2", photo, user_id)
    await close_db(db)
    await update.message.reply_text('✅ Profile photo updated!')

async def rmpfp(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
    db = await get_db()
    await db.execute("UPDATE users SET photo = NULL WHERE user_id = $1", user_id)
    await close_db(db)
    await update.message.reply_text('❌ Profile photo removed!')

def _reset_in():
    _n = datetime.now(IST)
    _s = int((datetime(_n.year, _n.month, _n.day, tzinfo=IST) + timedelta(days=1) - _n).total_seconds())
    return f"{_s // 3600}h {_s % 3600 // 60}m"

# ============ CLAIM ==========
async def claim(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    chat_id = update.message.chat.id
    chat_type = update.message.chat.type

    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return

    CL_GROUP_ID = -1001661258033

    db = await get_db()

    last = await db.fetchval("SELECT last_claim FROM claim WHERE user_id = $1", user_id)

    today = datetime.now(IST).date()
    today_str = today.strftime("%m/%d/%y")

    if last:
        if last == today:
            await update.message.reply_text(f"*⚠️ Already claimed today!*\n*Next claim in {_reset_in()} (resets 12:00 AM IST).*", parse_mode="Markdown")
            await close_db(db)
            return

    if chat_type in ['group', 'supergroup'] and chat_id == CL_GROUP_ID:
        reward = 1000
        extra_note = "\n\n*💡 You got BONUS 1000 credits in CL Zone Group!*"
        keyboard = None  # 🔥 GC MEIN BUTTON NAHI
    else:
        reward = 500
        extra_note = "\n\n*💡 Tip: Use /claim in CL Zone Group to get 1000 credits!*"
        # 🔥 PRIVATE CHAT MEIN BUTTON
        keyboard = [
            [InlineKeyboardButton("👥 JOIN CL ZONE GROUP", url="https://t.me/+eTD1m8Cjc_wyOTNl")]
        ]

    await db.execute("INSERT INTO claim (user_id, last_claim) VALUES ($1, $2) ON CONFLICT (user_id) DO UPDATE SET last_claim = $2", user_id, today)
    await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", reward, user_id)

    new_bal = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
    await close_db(db)

    await update.message.reply_text(
        f"*✅ Claimed Daily Rewards!*\n\n"
        f"*🪙 +{reward} credits*\n"
        f"*📅 {today_str}*\n"
        f"*💳 New balance: {new_bal:,}*"
        f"{extra_note}\n\n"
        f"*🔄 Next claim in {_reset_in()} (12:00 AM IST)*",
        disable_web_page_preview=True,
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(keyboard) if keyboard else None
    )

# ============ ACHIEVE COMMAND (ADMIN) ==========
async def achieve(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text('❌ Admin only!')
        return
    if not update.message.reply_to_message:
        await update.message.reply_text('❌ Reply to user with /achieve ACHIEVEMENT_NAME')
        return
    args = context.args
    if len(args) < 1:
        await update.message.reply_text('❌ /achieve ACHIEVEMENT_NAME')
        return
    achievement = ' '.join(args)
    target = update.message.reply_to_message.from_user
    db = await get_db()
    await db.execute("INSERT INTO achievements (user_id, achievement) VALUES ($1, $2)", target.id, achievement)
    await close_db(db)
    await update.message.reply_text(f"✅ ACHIEVEMENT GIVEN!\n\nUser: {target.first_name}\nAchievement: {achievement} 🏆")

# ============ RMACHIEVE COMMAND (ADMIN) ==========
async def rmachieve(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text('❌ Admin only!')
        return
    args = context.args
    if len(args) < 1:
        await update.message.reply_text('❌ /rmachieve <number>')
        return
    try:
        num = int(args[0])
    except:
        await update.message.reply_text('❌ Invalid number')
        return
    target_id = update.effective_user.id
    if update.message.reply_to_message:
        target_id = update.message.reply_to_message.from_user.id
    db = await get_db()
    achievements = await db.fetch("SELECT row_number() OVER () as rowid, achievement FROM achievements WHERE user_id = $1", target_id)
    if num < 1 or num > len(achievements):
        await update.message.reply_text(f'❌ Choose 1-{len(achievements)}')
        await close_db(db)
        return
    removed = achievements[num-1]
    await db.execute("DELETE FROM achievements WHERE user_id = $1 AND achievement = $2", target_id, removed['achievement'])
    await close_db(db)
    await update.message.reply_text(f"✅ ACHIEVEMENT REMOVED!\n\nRemoved: {removed['achievement']} 🏆")


# ============ CODELER COMMANDS (ADMIN) ==========
async def deletecode(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("❌ Admin only!")
        return
    args = context.args
    if len(args) < 1:
        await update.message.reply_text("❌ Usage: /deletecode CODE123")
        return
    code = args[0].upper()
    db = await get_db()
    exists = await db.fetchval("SELECT code FROM claim_codes WHERE code = $1", code)
    if not exists:
        await update.message.reply_text(f"❌ Code '{code}' not found!")
        await close_db(db)
        return
    await db.execute("DELETE FROM claim_codes WHERE code = $1", code)
    await db.execute("DELETE FROM code_claims WHERE code = $1", code)
    await close_db(db)
    await update.message.reply_text(f"✅ Code '{code}' deleted!")

async def codestats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("❌ Admin only!")
        return
    db = await get_db()
    total_codes = await db.fetchval("SELECT COUNT(*) FROM claim_codes")
    active_codes = await db.fetchval("SELECT COUNT(*) FROM claim_codes WHERE expires_at > now() AND claimed_count < max_claims")
    total_claims = await db.fetchval("SELECT COUNT(*) FROM code_claims")
    total_given = await db.fetchval("SELECT COALESCE(SUM(amount), 0) FROM code_claims cc JOIN claim_codes c ON cc.code = c.code")
    unique_users = await db.fetchval("SELECT COUNT(DISTINCT user_id) FROM code_claims")
    await close_db(db)
    await update.message.reply_text(f"📊 CODE STATS\n\n📝 Total codes: {total_codes}\n🟢 Active codes: {active_codes}\n🎯 Total claims: {total_claims}\n🪙 Credits given: {total_given:,}\n👥 Unique users: {unique_users}")

# ============ SPIN ==========
async def spin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id

    if not await is_registered(user_id):
        await update.message.reply_text(
            '*❌ Send /start first!*',
            parse_mode="Markdown"
        )
        return

    db = await get_db()

    last = await db.fetchval(
        "SELECT last_claim FROM spin WHERE user_id = $1",
        user_id
    )

    now = datetime.now(IST)
    today_str = now.strftime("%m/%d/%y")

    # 🔥 DAILY RESET
    if last:
        try:
            # Database mein saved value string hai
            last_date = datetime.fromisoformat(str(last)).date()

            if last_date == now.date():
                await update.message.reply_text(
                    "*⚠️ Already spin today!*\n"
                    f"*Next spin in {_reset_in()} (resets 12:00 AM IST).*",
                    parse_mode="Markdown"
                )
                await close_db(db)
                return

        except ValueError:
            # Agar old/invalid date saved ho toh ignore karke spin allow
            pass

    # 🎁 Random reward
    amount = random.randint(1000, 10000)

    # 🔥 IMPORTANT: datetime ko string mein convert karke save karo
    now_str = now.isoformat()

    await db.execute(
        """
        INSERT INTO spin (user_id, last_claim)
        VALUES ($1, $2)
        ON CONFLICT (user_id)
        DO UPDATE SET last_claim = $2
        """,
        user_id,
        now_str
    )

    # 🪙 Add reward
    await db.execute(
        """
        UPDATE users
        SET balance = balance + $1
        WHERE user_id = $2
        """,
        amount,
        user_id
    )

    new_bal = await db.fetchval(
        "SELECT balance FROM users WHERE user_id = $1",
        user_id
    )

    await close_db(db)

    await update.message.reply_text(
        f"*✅ Claimed Daily Spin Rewards of {amount:,} Credits*\n"
        f"*at {today_str}*\n\n"
        f"*🪙 New balance: {new_bal:,} 🪙*\n"
        f"*🎡 Next spin in {_reset_in()} (12:00 AM IST)*",
        parse_mode="Markdown"
    )

# ============ DICE ==========
async def dice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id

    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return

    # 🔥 COOLDOWN CHECK (4 seconds)
    db = await get_db()
    last_dice = await db.fetchval("SELECT last_dice FROM user_cooldown WHERE user_id = $1", user_id)
    
    if last_dice and (datetime.now() - last_dice).seconds < 4:
        await update.message.reply_text("⏰ You are on cooldown of few seconds.")
        await close_db(db)
        return

    args = context.args
    if len(args) < 1:
        await update.message.reply_text('🎲 /dice <amount>\n\nMultipliers: 1(0x) 2(0.25x) 3(0.5x) 4(1.25x) 5(1.5x) 6(2.5x)\n🪙 Min: 100 | Max: 20,000')
        await close_db(db)
        return

    try:
        amount = int(args[0])
    except:
        await update.message.reply_text('❌ Invalid amount')
        await close_db(db)
        return

    if amount < 100:
        await update.message.reply_text('❌ Minimum 100 credits')
        await close_db(db)
        return

    if amount > 20000:
        await update.message.reply_text('❌ Maximum 20,000 credits')
        await close_db(db)
        return

    balance = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)

    if balance < amount:
        await update.message.reply_text(f'❌ Need {amount:,}, have {balance:,}')
        await close_db(db)
        return

    roll = random.randint(1, 6)
    dice_emoji = {1:'⚀', 2:'⚁', 3:'⚂', 4:'⚃', 5:'⚄', 6:'⚅'}
    multi = {1:0, 2:0.25, 3:0.5, 4:1.25, 5:1.5, 6:2.5}
    win = int(amount * multi[roll])
    new_bal = balance - amount + win

    await db.execute("UPDATE users SET balance = $1 WHERE user_id = $2", new_bal, user_id)
    
    # 🔥 UPDATE LAST USED TIME
    await db.execute("INSERT INTO user_cooldown (user_id, last_dice) VALUES ($1, $2) ON CONFLICT (user_id) DO UPDATE SET last_dice = $2", user_id, datetime.now())
    await close_db(db)

    if win > 0:
        await update.message.reply_text(f"🎲 DICE\n\n🎲 Rolled: {roll} {dice_emoji[roll]}\n✨ You won {win:,} 🪙 ({multi[roll]}x)\n🪙 New balance: {new_bal:,} 🪙")
    else:
        await update.message.reply_text(f"🎲 DICE\n\n🎲 Rolled: {roll} {dice_emoji[roll]}\n💀 You lost {amount:,} 🪙\n🪙 New balance: {new_bal:,} 🪙")

# ============ FLIP ==========
async def flip(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id

    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return

    # 🔥 COOLDOWN CHECK (4 seconds)
    db = await get_db()
    last_flip = await db.fetchval("SELECT last_flip FROM user_cooldown WHERE user_id = $1", user_id)
    
    if last_flip and (datetime.now() - last_flip).seconds < 4:
        await update.message.reply_text("⏰ You are on cooldown of few seconds.")
        await close_db(db)
        return
    
    args = context.args
    if len(args) < 2:
        await update.message.reply_text('🪙 /flip heads/tails <amount>\nExample: /flip heads 1000\n\n🪙 Min: 100 | Max: 20,000')
        await close_db(db)
        return

    choice = args[0].lower()
    if choice not in ['heads', 'tails']:
        await update.message.reply_text('❌ Choose heads or tails')
        await close_db(db)
        return

    try:
        amount = int(args[1])
    except:
        await update.message.reply_text('❌ Invalid amount')
        await close_db(db)
        return

    if amount < 100:
        await update.message.reply_text('❌ Minimum 100 credits')
        await close_db(db)
        return

    if amount > 20000:
        await update.message.reply_text('❌ Maximum 20,000 credits')
        await close_db(db)
        return

    balance = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)

    if balance < amount:
        await update.message.reply_text(f'❌ Need {amount:,}, have {balance:,}')
        await close_db(db)
        return

    result = random.choice(['heads', 'tails'])

    if choice == result:
        win = amount * 2
        new_bal = balance - amount + win
        await db.execute("UPDATE users SET balance = $1 WHERE user_id = $2", new_bal, user_id)
        # 🔥 UPDATE LAST USED TIME
        await db.execute("INSERT INTO user_cooldown (user_id, last_flip) VALUES ($1, $2) ON CONFLICT (user_id) DO UPDATE SET last_flip = $2", user_id, datetime.now())
        await close_db(db)
        await update.message.reply_text(f"🪙 {result.upper()}! You won {win:,} 🪙\n🪙 New balance: {new_bal:,} 🪙")
    else:
        new_bal = balance - amount
        await db.execute("UPDATE users SET balance = $1 WHERE user_id = $2", new_bal, user_id)
        await db.execute("INSERT INTO user_cooldown (user_id, last_flip) VALUES ($1, $2) ON CONFLICT (user_id) DO UPDATE SET last_flip = $2", user_id, datetime.now())
        await close_db(db)
        await update.message.reply_text(f"😞 {result.upper()}! You lost {amount:,} 🪙\n🪙 New balance: {new_bal:,} 🪙")

# ============ HELP COMMAND ==========
# ============ HELP COMMAND ==========
async def help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return

    msg = (
        "*📋 CL BOT - COMMAND LIST*\n\n"
        "*👤 PROFILE*\n"
        "• /start - Start bot\n"
        "• /profile - Your stats & collection\n"
        "• /balance - Check wallet balance\n"
        "• /leaderboard - Top 10 Richest users\n"
        "• /setbio <text> - Set bio\n"
        "• /rmbio - Remove bio\n"
        "• /setpfp - Set photo (reply to pic)\n"
        "• /rmpfp - Remove photo\n\n"
        "*🪙 EARN CREDITS*\n"
        "• /claim - 500 daily\n"
        "• /spin - 1,000-10,000 daily\n"
        "• /dice <amount> - 0x to 2.5x\n"
        "• /flip heads/tails <amount> - 2x\n"
        "• /tip <amount> (reply) - Send credits\n\n"
        "*🏏 CRICKET BETTING*\n"
        "• /matches - Live matches\n"
        "• /bet <team> <amount> - Place bet\n"
        "• /mybets - Your bets\n"
        "• /cancel <number> - Cancel bet\n"
        "• /allbets - All bets\n"
        "• /history - Win/loss record\n"
        "• /top_fantasy - Fantasy points ranking\n\n"
        "*🏆 ACHIEVEMENTS*\n"
        "• /achievements - Your badges\n"
        "• /hof - Hall of Fame\n\n"
        "*🛒 SHOP*\n"
        "• /shop - Buy players\n"
        "• /buy <id> - Purchase mens player\n"
        "• /buyw <id> - Purchase women player\n"
        "• /myteam - Your collection\n"
        "• /top - Top collectors\n\n"
        "*🛍️ AFFORDABLE STORE*\n"
        "• /shop2 - Budget players\n"
        "• /buy2 <id> - Purchase\n"
        "• /myteam2 - Your collection\n"
        "• /top2 - Top collectors\n\n"
        "*🛒 TG PLAYERS*\n"
        "• /shop3 - Telegram players\n"
        "• /buy3 <id> - Purchase\n"
        "• /myteam3 - Your collection\n"
        "• /top3 - Top collectors\n\n"
        "*🏦 BANK*\n"
        "• /bank - Check balance\n"
        "• /deposit <amount> - Add to bank\n"
        "• /withdraw <amount> - Take from bank\n"
        "• /claim_interest - 5% daily\n\n"
        "*🎰 LOTTERY*\n"
        "• /lottery - Lottery menu\n"
        "• /buy_ticket <qty> - Buy tickets (20k each)\n"
        "• /mytickets - Your tickets\n"
        "• /lottery_info - Lottery stats\n"
        "• /claim_coupon <code> - Claim free tickets\n\n"
        "*🎮 GAMES*\n"
        "• /hilo <bet> - HiLo card game (100-10k bet)\n"
        "• /ttt [amount] - Tic Tac Toe\n"
        "• /mines <amount> <bombs> - Mines game\n"
        "• /CLcricket [amount] - Cricket game\n"
        "• /rps [amount] - Rock Paper Scissors\n"
        "• /numguess - Number guessing game\n"
        "• /ng <number> - Make a guess\n"
        "• /claimcode <code> - Claim rewards\n"
        "• /activecodes - Active codes\n"
        "• /numpuz - Number puzzle\n"
        "• /tower - Tower climb game\n\n"
        "*🎁 REFERRAL*\n"
        "• /refer - Get your link (1k per refer)\n\n"
        "*💡 Need help? @clbothelp*"
    )

    # 🔥 BUTTON - GROUP LINK
    keyboard = [
        [InlineKeyboardButton("👥 JOIN CL ZONE GROUP", url="https://t.me/+EsC9tYVccrJmNDY1")]
    ]

    await update.message.reply_text(
        msg,
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

# ============ LEADERBOARD ==========
async def leaderboard(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return

    db = await get_db()

    # 🔥 TOP 10 USERS (Wallet + Bank)
    users_data = await db.fetch("""
        SELECT u.name, u.balance + COALESCE(b.balance, 0) as total_wealth
        FROM users u
        LEFT JOIN bank b ON u.user_id = b.user_id
        ORDER BY total_wealth DESC
        LIMIT 10
    """)

    msg = "🌍 *Global Top 10 — Coins 🪙*\n"
    msg += "━━━━━━━━━━━━━━━━━━━━━━\n"

    # 🔥 EMOJIS
    emojis = ["👑", "🥈", "🥉", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]

    for i, u in enumerate(users_data):
        name = u['name']
        wealth = u['total_wealth']
        msg += f"{emojis[i]} {name} : *{wealth:,}*\n"

    # 🔥 USER RANK
    user_total = await db.fetchval("""
        SELECT u.balance + COALESCE(b.balance, 0)
        FROM users u
        LEFT JOIN bank b ON u.user_id = b.user_id
        WHERE u.user_id = $1
    """, user_id)

    rank = await db.fetchval("""
        SELECT COUNT(*) + 1 FROM (
            SELECT u.balance + COALESCE(b.balance, 0) as total
            FROM users u
            LEFT JOIN bank b ON u.user_id = b.user_id
        ) t WHERE total > $1
    """, user_total)

    msg += "━━━━━━━━━━━━━━━━━━━━━━\n"
    msg += f"📌 Your Position: #{rank}\n"
    msg += f"🪙 Total wealth : *{user_total:,}*"

    await update.message.reply_text(msg, parse_mode="Markdown")
    await close_db(db)

# ============ TOP FANTASY ==========
async def top_fantasy(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return

    db = await get_db()
    
    users_data = await db.fetch("SELECT name, points FROM users ORDER BY points DESC LIMIT 20")

    if not users_data:
        await update.message.reply_text('📭 No fantasy points yet!')
        await close_db(db)
        return

    msg = "🏆 FANTASY LEADERBOARD\n\n"
    for i, u in enumerate(users_data, 1):
        msg += f"{i}. {u['name']} - {u['points']} pts\n"

    # 🔥 DIRECT DB SE USER POINTS LE
    user_points = await db.fetchval("SELECT points FROM users WHERE user_id = $1", user_id)
    
    if user_points is not None:
        rank = await db.fetchval("SELECT COUNT(*) + 1 FROM users WHERE points > $1", user_points)
        if rank is None:
            rank = 1
        msg += f"\n━━━━━━━━━━━━━━━━━━━━━━\n📊 Your points: {user_points} | Rank: #{rank}"
    else:
        msg += f"\n━━━━━━━━━━━━━━━━━━━━━━\n📊 You are not registered yet!"
    
    await close_db(db)
    await update.message.reply_text(msg)

import re
from datetime import timezone, timedelta
IST = timezone(timedelta(hours=5, minutes=30))

def escape_md(text):
    """Escape markdown special characters"""
    special_chars = r'([_*\[\]()~`>#+\-=|{}.!])'
    return re.sub(special_chars, r'\\\1', str(text))


# ============ TIP ==========
async def tip(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if not msg:
        return

    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    chat_type = update.effective_chat.type

    ALLOWED_GROUP_ID = -1001661258033
    GROUP_LINK = "https://t.me/+eTD1m8Cjc_wyOTNl"

    if chat_type != 'supergroup' or chat_id != ALLOWED_GROUP_ID:
        await msg.reply_text(
            "🚫 Access Denied!\n\nThe /tip command can only be used in the Official Group Chat.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("👥 JOIN CL ZONE GROUP", url=GROUP_LINK)]
            ])
        )
        return

    if not await is_registered(user_id):
        await msg.reply_text('❌ Send /start first!')
        return

    if not msg.reply_to_message:
        await msg.reply_text('❌ Reply to user with /tip AMOUNT')
        return

    args = context.args
    if len(args) < 1:
        await msg.reply_text('❌ /tip AMOUNT\nExample: /tip 500')
        return

    try:
        amount = int(args[0])
    except:
        await msg.reply_text('❌ Invalid amount')
        return

    if amount <= 0:
        await msg.reply_text('❌ Amount must be greater than 0!')
        return

    sender = update.effective_user
    receiver = msg.reply_to_message.from_user

    if sender.id == receiver.id:
        await msg.reply_text('❌ Cannot tip yourself!')
        return

    db = await get_db()
    sender_bal = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", sender.id)

    if sender_bal is None:
        await msg.reply_text("❌ You are not registered! Send /start first.")
        await close_db(db)
        return

    if sender_bal < amount:
        await msg.reply_text(f'❌ Need {amount:,}, have {sender_bal:,}')
        await close_db(db)
        return

    fee = int(amount * 0.05)
    receiver_amount = amount - fee

    await db.execute("UPDATE users SET balance = balance - $1 WHERE user_id = $2", amount, sender.id)
    await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", receiver_amount, receiver.id)
    sender_new_bal = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", sender.id)
    await close_db(db)

    sender_name = f"@{sender.username}" if sender.username else sender.first_name
    receiver_name = f"@{receiver.username}" if receiver.username else receiver.first_name

    caption = (
        f"💝 TIP SENT!\n\n"
        f"FROM: {sender_name}\n"
        f"TO: {receiver_name}\n"
        f"🪙 Amount: {amount:,}\n"
        f"💸 Fee (5%): {fee:,}\n"
        f"📥 Received: {receiver_amount:,}\n\n"
        f"📊 Your balance: {sender_new_bal:,} 🪙"
    )

    await msg.reply_text(caption)

# ============ ACHIEVEMENTS ==========
async def achievements(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await is_registered(user_id):
        await update.message.reply_text('*❌ Send /start first!*', parse_mode="Markdown")
        return

    db = await get_db()
    ach = await db.fetch("SELECT achievement FROM achievements WHERE user_id = $1", user_id)
    await close_db(db)

    if not ach:
        await update.message.reply_text(
            "*🏆 MY ACHIEVEMENTS*\n\n"
            "*No achievements yet!*",
            parse_mode="Markdown"
        )
        return

    msg = "*🏆 MY ACHIEVEMENTS*\n\n"
    for i, a in enumerate(ach, 1):
        msg += f"*{i}. {a['achievement']} 🏆*\n"
    msg += f"\n*━━━━━━━━━━━━━━━━━━━━━━*\n"
    msg += f"*Total: {len(ach)} achievements*"
    
    await update.message.reply_text(msg, parse_mode="Markdown")


# ============ BANK SYSTEM ============

async def bank(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    db = None

    try:
        if not await is_registered(user_id):
            await update.message.reply_text("❌ Send /start first!")
            return

        db = await get_db()

        # Current IST time
        now = datetime.now(IST)

        # Bank account create if not exists
        # last_interest column is TEXT, so store string
        await db.execute(
            """
            INSERT INTO bank (user_id, balance, last_interest)
            VALUES ($1, $2, $3)
            ON CONFLICT (user_id) DO NOTHING
            """,
            user_id,
            0,
            now.isoformat()
        )

        # Get bank data
        row = await db.fetchrow(
            """
            SELECT balance, last_interest
            FROM bank
            WHERE user_id = $1
            """,
            user_id
        )

        if not row:
            await update.message.reply_text(
                "❌ Bank account not found!"
            )
            return

        bank_bal = row["balance"] or 0
        last_interest = row["last_interest"]

        # Get wallet balance
        wallet_bal = await db.fetchval(
            """
            SELECT balance
            FROM users
            WHERE user_id = $1
            """,
            user_id
        )

        wallet_bal = wallet_bal or 0

        # Default
        next_time_str = "Available now"

        # ==========================================
        # INTEREST TIMER
        # ==========================================

        if last_interest:

            # Convert DB string -> datetime
            last = datetime.fromisoformat(
                str(last_interest)
            )

            # Make timezone-aware
            if last.tzinfo is None:
                last = last.replace(tzinfo=IST)
            else:
                last = last.astimezone(IST)

            # 24 hour cooldown
            next_time = last + timedelta(hours=24)

            if now < next_time:

                remaining = next_time - now

                total_seconds = max(
                    0,
                    int(remaining.total_seconds())
                )

                hours = total_seconds // 3600
                minutes = (total_seconds % 3600) // 60

                next_time_str = (
                    f"{hours}h {minutes}m"
                )

            else:
                next_time_str = "Available now"

        # ==========================================
        # SEND BANK
        # ==========================================

        await update.message.reply_text(
            f"🏦 *MY BANK ACCOUNT*\n\n"
            f"🪙 Bank Balance: *{bank_bal:,}* 🪙\n"
            f"👛 Wallet Balance: *{wallet_bal:,}* 🪙\n"
            f"📈 Interest Rate: *5% daily*\n"
            f"⏰ Next interest: *{next_time_str}*\n\n"
            f"━━━━━━━━━━━━━━━━━━━━",
            parse_mode="Markdown"
        )

    except Exception as e:

        import traceback

        print("========== BANK ERROR ==========")
        print(f"User ID: {user_id}")
        print(f"Error Type: {type(e).__name__}")
        print(f"Error: {e}")
        traceback.print_exc()
        print("================================")

        await update.message.reply_text(
            f"❌ *BANK ERROR*\n\n"
            f"`{type(e).__name__}: {e}`",
            parse_mode="Markdown"
        )

    finally:
        if db is not None:
            try:
                await close_db(db)
            except Exception:
                pass

async def deposit(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
    
    args = context.args
    if len(args) < 1:
        await update.message.reply_text('❌ /deposit <amount>\nExample: /deposit 5000')
        return
    
    try:
        amount = int(args[0])
    except:
        await update.message.reply_text('❌ Invalid amount')
        return
    
    if amount < 100:
        await update.message.reply_text('❌ Minimum deposit is 100 credits')
        return
    
    db = await get_db()
    await db.execute("INSERT INTO bank (user_id, balance, last_interest) VALUES ($1, 0, $2) ON CONFLICT (user_id) DO NOTHING", user_id, datetime.now().isoformat())
    
    wallet_bal = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
    
    if wallet_bal < amount:
        await update.message.reply_text(f'❌ Insufficient wallet balance!\n\nNeed: {amount:,} 🪙\nHave: {wallet_bal:,} 🪙')
        await close_db(db)
        return
    
    await db.execute("UPDATE users SET balance = balance - $1 WHERE user_id = $2", amount, user_id)
    await db.execute("UPDATE bank SET balance = balance + $1 WHERE user_id = $2", amount, user_id)
    
    new_wallet = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
    new_bank = await db.fetchval("SELECT balance FROM bank WHERE user_id = $1", user_id)
    await close_db(db)
    
    await update.message.reply_text(f"✅ DEPOSITED!\n\nAmount: +{amount:,} 🪙\nWallet: {wallet_bal:,} → {new_wallet:,} 🪙\nBank: {new_bank - amount:,} → {new_bank:,} 🪙")

async def withdraw(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
    
    args = context.args
    if len(args) < 1:
        await update.message.reply_text('❌ /withdraw <amount>\nExample: /withdraw 5000')
        return
    
    try:
        amount = int(args[0])
    except:
        await update.message.reply_text('❌ Invalid amount')
        return
    
    if amount < 100:
        await update.message.reply_text('❌ Minimum withdrawal is 100 credits')
        return
    
    db = await get_db()
    await db.execute("INSERT INTO bank (user_id, balance, last_interest) VALUES ($1, 0, $2) ON CONFLICT (user_id) DO NOTHING", user_id, datetime.now().isoformat())
    
    bank_bal = await db.fetchval("SELECT balance FROM bank WHERE user_id = $1", user_id)
    
    if bank_bal < amount:
        await update.message.reply_text(f'❌ Insufficient bank balance!\n\nNeed: {amount:,} 🪙\nHave: {bank_bal:,} 🪙')
        await close_db(db)
        return
    
    await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", amount, user_id)
    await db.execute("UPDATE bank SET balance = balance - $1 WHERE user_id = $2", amount, user_id)
    
    new_bank = await db.fetchval("SELECT balance FROM bank WHERE user_id = $1", user_id)
    new_wallet = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
    await close_db(db)
    
    await update.message.reply_text(f"✅ WITHDRAWN!\n\nAmount: -{amount:,} 🪙\nBank: {bank_bal:,} → {new_bank:,} 🪙\nWallet: {new_wallet - amount:,} → {new_wallet:,} 🪙")

# ============ CLAIM INTEREST (SIMPLE) ==========
async def claim_interest(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id

    if not await is_registered(user_id):
        await update.message.reply_text(
            '**❌ Send /start first!**',
            parse_mode="Markdown"
        )
        return

    db = await get_db()

    # Current time
    now = datetime.now(IST)

    # Create bank record if it doesn't exist
    await db.execute(
        """
        INSERT INTO bank (user_id, balance, last_interest)
        VALUES ($1, 0, $2)
        ON CONFLICT (user_id) DO NOTHING
        """,
        user_id,
        now.isoformat()
    )

    row = await db.fetchrow(
        "SELECT balance, last_interest FROM bank WHERE user_id = $1",
        user_id
    )

    if not row:
        await update.message.reply_text(
            '**❌ No bank account found! Use /bank first.**',
            parse_mode="Markdown"
        )
        await close_db(db)
        return

    bank_bal = row['balance']
    last_interest = row['last_interest']

    # ============ 24 HOUR CHECK ============
    if last_interest:
        last = datetime.fromisoformat(last_interest)

        # Make sure datetime is timezone-aware
        if last.tzinfo is None:
            last = last.replace(tzinfo=IST)

        next_time = last + timedelta(hours=24)

        if now < next_time:
            remaining = next_time - now

            total_seconds = int(remaining.total_seconds())
            hours = total_seconds // 3600
            mins = (total_seconds % 3600) // 60

            await update.message.reply_text(
                f"**⏰ Interest not ready yet!**\n\n"
                f"**Come back in {hours}h {mins}m**",
                parse_mode="Markdown"
            )

            await close_db(db)
            return

    # ============ TIER SYSTEM ============
    if bank_bal <= 1000000:
        rate = 0.05

    elif bank_bal <= 5000000:
        rate = 0.03

    elif bank_bal <= 10000000:
        rate = 0.015

    elif bank_bal <= 20000000:
        rate = 0.01

    else:
        rate = 0.005

    # ============ CALCULATE INTEREST ============
    interest = int(bank_bal * rate)
    new_bank = bank_bal + interest

    # Update balance + claim time
    await db.execute(
        """
        UPDATE bank
        SET balance = $1,
            last_interest = $2
        WHERE user_id = $3
        """,
        new_bank,
        now.isoformat(),
        user_id
    )

    await close_db(db)

    # ============ RESULT ============
    await update.message.reply_text(
        f"**🪙 INTEREST CLAIMED!**\n\n"
        f"**Rate: {rate * 100:g}%**\n"
        f"**Interest: +{interest:,} 🪙**\n"
        f"**New Bank Balance: {new_bank:,} 🪙**\n\n"
        f"**⏰ Next interest: 24h**",
        parse_mode="Markdown"
    )

async def lottery(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return

    db = await get_db()
    balance = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
    tickets_count = await db.fetchval("SELECT COUNT(*) FROM lottery_tickets WHERE user_id = $1", user_id) or 0
    active_status = await db.fetchval("SELECT value FROM lottery_data WHERE key = 'active'")
    await close_db(db)

    is_active = (active_status == 'true')
    status_text = "🟢 ACTIVE" if is_active else "🔴 NOT ACTIVE"

    msg = (
        f"🎰 <b>LOTTERY SYSTEM</b>\n\n"
        f"🪙 <b>Balance:</b> {balance:,}\n"
        f"🎫 <b>Your tickets:</b> {tickets_count}\n"
        f"📊 <b>Status:</b> {status_text}\n\n"
        f"🎟️ <b>Ticket price:</b> 20,000 credits\n"
        f"🏆 <b>Winner gets:</b> ALL ticket money\n\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📌 <b>COMMANDS:</b>\n"
        f"/buy_ticket &lt;qty&gt; - Buy tickets\n"
        f"/mytickets - Your tickets\n"
        f"/lottery_info - Lottery stats"
    )
    await update.message.reply_text(msg, parse_mode="HTML")

async def buy_ticket(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    name = update.effective_user.first_name
    
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
    
    args = context.args
    if len(args) < 1:
        await update.message.reply_text("❌ Usage: /buy_ticket <quantity>\nExample: /buy_ticket 5\n\n⚠️ Max 5 tickets per user!")
        return
    
    try:
        quantity = int(args[0])
    except:
        await update.message.reply_text("❌ Invalid quantity!")
        return
    
    if quantity < 1 or quantity > 5:
        await update.message.reply_text("❌ Quantity must be 1-5 (max 5 tickets per user!)")
        return
    
    db = await get_db()
    
    # Database se active check karo
    active_status = await db.fetchval("SELECT value FROM lottery_data WHERE key = 'active'")
    if active_status != 'true':
        await update.message.reply_text("❌ Lottery not active! Wait for admin to start.")
        await close_db(db)
        return
    
    # Check tickets already bought
    user_tickets_count = await db.fetchval("SELECT COUNT(*) FROM lottery_tickets WHERE user_id = $1", user_id)
    
    if user_tickets_count + quantity > 5:
        remaining = 5 - user_tickets_count
        await update.message.reply_text(f"❌ You can only buy maximum 5 tickets!\nYou already have {user_tickets_count} tickets.\nYou can buy {remaining} more.")
        await close_db(db)
        return
    
    cost = quantity * 20000
    balance = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
    
    if balance < cost:
        await update.message.reply_text(f"❌ Need {cost:,} credits! You have {balance:,}")
        await close_db(db)
        return
    
    await db.execute("UPDATE users SET balance = balance - $1 WHERE user_id = $2", cost, user_id)
    await db.execute("INSERT INTO lottery_participants (user_id, name) VALUES ($1, $2) ON CONFLICT (user_id) DO NOTHING", user_id, name)
    
    new_tickets = []
    for _ in range(quantity):
        ticket = generate_ticket_number()
        await db.execute("INSERT INTO lottery_tickets (user_id, ticket, purchased_at) VALUES ($1, $2, $3)", user_id, ticket, datetime.now().isoformat())
        new_tickets.append(ticket)
    
    total_tickets = await db.fetchval("SELECT COUNT(*) FROM lottery_tickets")
    await db.execute("UPDATE lottery_data SET value = $1 WHERE key = 'total_tickets'", str(total_tickets))
    
    await close_db(db)
    
    ticket_list = "\n".join([f"🎫 {t}" for t in new_tickets])
    
    await update.message.reply_text(
        f"✅ <b>BOUGHT {quantity} TICKETS!</b>\n\n"
        f"🪙 Cost: {cost:,} credits\n"
        f"🎫 Your tickets:\n{ticket_list}\n\n"
        f"📊 Total tickets you have: {user_tickets_count + quantity}/5\n"
        f"📊 Total tickets sold: {total_tickets}\n\n"
        f"💡 /mytickets - Check all tickets",
        parse_mode="HTML"
    )

async def mytickets_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
    
    db = await get_db()
    tickets = await db.fetch("SELECT ticket FROM lottery_tickets WHERE user_id = $1", user_id)
    total = await db.fetchval("SELECT COUNT(*) FROM lottery_tickets WHERE user_id = $1", user_id)
    await close_db(db)
    
    if not tickets:
        await update.message.reply_text("🎫 You don't have any tickets!\nUse /buy_ticket to buy.")
        return
    
    ticket_list = "\n".join([f"🎫 {t['ticket']}" for t in tickets[:10]])
    if len(tickets) > 10:
        ticket_list += f"\n... and {len(tickets)-10} more"
    
    await update.message.reply_text(
        f"🎫 <b>MY TICKETS</b>\n\n"
        f"Total: {total}\n"
        f"Spent: {total * 20000:,}\n\n"
        f"{ticket_list}",
        parse_mode="HTML"
    )

async def lottery_info_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
    
    db = await get_db()
    
    active_status = await db.fetchval("SELECT value FROM lottery_data WHERE key = 'active'")
    is_active = (active_status == 'true')
    
    # Database se direct count nikalo
    total_tickets = await db.fetchval("SELECT COUNT(*) FROM lottery_tickets") or 0
    participant_count = await db.fetchval("SELECT COUNT(DISTINCT user_id) FROM lottery_tickets") or 0
    user_tickets = await db.fetchval("SELECT COUNT(*) FROM lottery_tickets WHERE user_id = $1", user_id) or 0
    
    await close_db(db)
    
    prize_pool = total_tickets * 20000
    win_chance = (user_tickets / total_tickets * 100) if total_tickets > 0 else 0
    status_text = "🟢 ACTIVE" if is_active else "🔴 NOT ACTIVE"
    
    msg = (
        f"🎰 <b>LOTTERY INFO</b>\n\n"
        f"Status: {status_text}\n"
        f"Total tickets: {total_tickets}\n"
        f"Participants: {participant_count}\n"
        f"Prize pool: {prize_pool:,}\n\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"📊 <b>YOUR STATS:</b>\n"
        f"Your tickets: {user_tickets}\n"
        f"Contribution: {user_tickets * 20000:,}\n"
        f"Win chance: {win_chance:.1f}%"
    )
    await update.message.reply_text(msg, parse_mode="HTML")

async def start_lottery(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("❌ Admin only!")
        return
    
    db = await get_db()
    
    # Check karo pehle se active toh nahi hai
    active_status = await db.fetchval("SELECT value FROM lottery_data WHERE key = 'active'")
    if active_status == 'true':
        await update.message.reply_text("❌ Lottery already active!")
        await close_db(db)
        return
    
    # Database clear karo
    await db.execute("DELETE FROM lottery_tickets")
    await db.execute("DELETE FROM lottery_participants")
    await db.execute("INSERT INTO lottery_data (key, value) VALUES ('active', 'true') ON CONFLICT (key) DO UPDATE SET value = 'true'")
    await db.execute("INSERT INTO lottery_data (key, value) VALUES ('total_tickets', '0') ON CONFLICT (key) DO UPDATE SET value = '0'")
    await db.execute("INSERT INTO lottery_data (key, value) VALUES ('start_time', $1) ON CONFLICT (key) DO UPDATE SET value = $1", datetime.now().isoformat())
    await close_db(db)
    
    await update.message.reply_text(
        "✅ <b>LOTTERY STARTED!</b>\n\n"
        "🎟️ Ticket price: 20,000 credits\n"
        "🏆 Winner gets: ALL prize pool\n"
        "📢 Users can buy tickets:\n"
        "/buy_ticket &lt;quantity&gt;\n\n"
        "💡 /draw_winner - Draw winner",
        parse_mode="HTML"
    )


async def draw_winner(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("❌ Admin only!")
        return
    
    global lottery_active
    
    db = await get_db()
    
    total_tickets = await db.fetchval("SELECT value FROM lottery_data WHERE key = 'total_tickets'")
    total_tickets = int(total_tickets) if total_tickets else 0
    
    if total_tickets == 0:
        await update.message.reply_text("❌ No tickets sold!")
        await close_db(db)
        return
    
    all_tickets = await db.fetch("SELECT user_id, ticket FROM lottery_tickets")
    
    winner = random.choice(all_tickets)
    winner_id = winner['user_id']
    winner_ticket = winner['ticket']
    prize_pool = total_tickets * 20000
    
    winner_name = await db.fetchval("SELECT name FROM users WHERE user_id = $1", winner_id)
    current_bal = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", winner_id)
    await db.execute("UPDATE users SET balance = $1 WHERE user_id = $2", current_bal + prize_pool, winner_id)
    
    # Clear lottery data
    await db.execute("DELETE FROM lottery_tickets")
    await db.execute("DELETE FROM lottery_participants")
    await db.execute("UPDATE lottery_data SET value = 'false' WHERE key = 'active'")
    await close_db(db)
    
    lottery_active = False
    
    try:
        await context.bot.send_message(
            winner_id,
            f"🎉 YOU WON THE LOTTERY! 🎉\n\n"
            f"🏆 Ticket: {winner_ticket}\n"
            f"🪙 Prize: {prize_pool:,}\n"
            f"💳 New balance: {current_bal + prize_pool:,}"
        )
    except:
        pass
    
    await update.message.reply_text(
        f"🎉 LOTTERY WINNER! 🎉\n\n"
        f"🏆 Winner: {winner_name}\n"
        f"🎫 Ticket: {winner_ticket}\n"
        f"🪙 Prize: {prize_pool:,}\n\n"
        f"💡 /reset_lottery - Start new lottery"
    )

async def reset_lottery(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("❌ Admin only!")
        return
    
    db = await get_db()
    
    # Database se sab clear karo
    await db.execute("DELETE FROM lottery_tickets")
    await db.execute("DELETE FROM lottery_participants")
    await db.execute("UPDATE lottery_data SET value = 'false' WHERE key = 'active'")
    await db.execute("UPDATE lottery_data SET value = '0' WHERE key = 'total_tickets'")
    
    await close_db(db)
    
    await update.message.reply_text("✅ <b>Lottery Reset!</b>\n\nAll tickets and participants cleared. Use /start_lottery to begin.", parse_mode="HTML")

async def lottery_coupon(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("❌ Admin only!")
        return
    
    args = context.args
    if len(args) < 1:
        await update.message.reply_text("Usage: /lottery_coupon <quantity>\nExample: /lottery_coupon 5")
        return
    
    try:
        quantity = int(args[0])
    except:
        await update.message.reply_text("❌ Invalid quantity!")
        return
    
    coupon_code = ''.join(random.choices(string.ascii_uppercase + string.digits, k=10))
    
    db = await get_db()
    await db.execute("CREATE TABLE IF NOT EXISTS lottery_coupons (code TEXT PRIMARY KEY, quantity INT, used INT DEFAULT 0)")
    await db.execute("INSERT INTO lottery_coupons (code, quantity) VALUES ($1, $2)", coupon_code, quantity)
    await close_db(db)
    
    await update.message.reply_text(
        f"✅ COUPON GENERATED!\n\n"
        f"🔑 Code: {coupon_code}\n"
        f"🎫 Free tickets: {quantity}\n\n"
        f"Claim: /claim_coupon {coupon_code}"
    )

async def claim_coupon(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
    
    args = context.args
    if len(args) < 1:
        await update.message.reply_text("❌ /claim_coupon <code>")
        return
    
    coupon_code = args[0].upper()
    
    db = await get_db()
    coupon = await db.fetchrow("SELECT quantity, used FROM lottery_coupons WHERE code = $1", coupon_code)
    
    if not coupon:
        await update.message.reply_text("❌ Invalid coupon code!")
        await close_db(db)
        return
    
    quantity, used = coupon['quantity'], coupon['used']
    
    if used >= quantity:
        await update.message.reply_text("❌ This coupon has been fully used!")
        await close_db(db)
        return
    
    await db.execute("CREATE TABLE IF NOT EXISTS coupon_used (code TEXT, user_id BIGINT, PRIMARY KEY (code, user_id))")
    already_used = await db.fetchval("SELECT code FROM coupon_used WHERE code = $1 AND user_id = $2", coupon_code, user_id)
    if already_used:
        await update.message.reply_text("❌ You already used this coupon!")
        await close_db(db)
        return
    
    await db.execute("INSERT INTO coupon_used (code, user_id) VALUES ($1, $2)", coupon_code, user_id)
    await db.execute("UPDATE lottery_coupons SET used = used + 1 WHERE code = $1", coupon_code)
    await close_db(db)
    
    if not lottery_active:
        await update.message.reply_text(f"✅ Coupon claimed! You got {quantity} free tickets.\nBut lottery is not active. Wait for /start_lottery")
        return
    
    if user_id not in lottery_tickets:
        lottery_tickets[user_id] = []
        if user_id not in lottery_participants:
            lottery_participants.append(user_id)
    
    new_tickets = []
    for _ in range(quantity):
        ticket = generate_ticket_number()
        lottery_tickets[user_id].append(ticket)
        new_tickets.append(ticket)
    
    global lottery_total_tickets
    lottery_total_tickets += quantity
    
    ticket_list = "\n".join([f"🎫 {t}" for t in new_tickets])
    
    await update.message.reply_text(
        f"✅ COUPON CLAIMED!\n\n"
        f"🎫 Free tickets: {quantity}\n"
        f"{ticket_list}\n\n"
        f"Total tickets: {len(lottery_tickets[user_id])}"
    )

# ============ HILO GAME (Fixed - Game ID based, others can't affect) ==========
# ============ HILO GAME ==========
import random
from datetime import timezone, timedelta
IST = timezone(timedelta(hours=5, minutes=30))

hilo_games = {}

CARD_VALUES = {'A':1, '2':2, '3':3, '4':4, '5':5, '6':6, '7':7, '8':8, '9':9, '10':10, 'J':11, 'Q':12, 'K':13}
SUITS = ['♠️', '♥️', '♣️', '♦️']

def get_random_card():
    value = random.choice(list(CARD_VALUES.keys()))
    suit = random.choice(SUITS)
    return {'value': value, 'suit': suit, 'rank': CARD_VALUES[value]}

def get_multiplier(diff):
    if diff == 0: return 0.50
    elif diff == 1: return 0.05
    elif diff <= 3: return 0.08
    elif diff <= 6: return 0.12
    elif diff <= 9: return 0.18
    else: return 0.25

async def hilo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    args = context.args
    
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
    
    if len(args) < 1:
        await update.message.reply_text("📈 HiLo Game\n\n/hilo <bet>\nMin: 100 | Max: 10,000")
        return
    
    try:
        bet = int(args[0])
    except:
        await update.message.reply_text("❌ Invalid bet!")
        return
    
    if bet < 100 or bet > 10000:
        await update.message.reply_text("❌ Bet must be 100-10,000!")
        return
    
    db = await get_db()
    balance = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
    
    if balance < bet:
        await update.message.reply_text(f"❌ Need {bet:,} credits! You have {balance:,}")
        await close_db(db)
        return
    
    await db.execute("UPDATE users SET balance = balance - $1 WHERE user_id = $2", bet, user_id)
    await close_db(db)
    
    first_card = get_random_card()
    
    hilo_games[user_id] = {
        'bet': bet,
        'multiplier': 1.0,
        'current_card': first_card,
        'logs': [first_card],
        'owner': user_id
    }
    
    keyboard = [
        [InlineKeyboardButton("🔼 HIGH", callback_data=f"hilo_H_{user_id}"),
         InlineKeyboardButton("🔽 LOW", callback_data=f"hilo_L_{user_id}")],
        [InlineKeyboardButton("🪙 CASHOUT", callback_data=f"hilo_C_{user_id}")]
    ]
    
    msg = f"📈 HiLo Game 📉\n\n🪙 Bet: {bet:,}\n📈 Multiplier: None\n\n🃏 Your card: {first_card['suit']}{first_card['value']}"
    await update.message.reply_text(msg, reply_markup=InlineKeyboardMarkup(keyboard))

async def hilo_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user_id = update.effective_user.id
    data = query.data
    
    parts = data.split("_")
    action = parts[1]  # H, L, C
    owner_id = int(parts[2])
    
    if owner_id != user_id:
        await query.answer("❌ Not your game!", show_alert=True)
        return
    
    if owner_id not in hilo_games:
        await query.answer("❌ No active game! Use /hilo", show_alert=True)
        return
    
    game = hilo_games[owner_id]
    await query.answer()
    
    # CASHOUT
    if action == "C":
        win_amount = int(game['bet'] * game['multiplier'])
        if win_amount > 0:
            db = await get_db()
            await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", win_amount, owner_id)
            await close_db(db)
        
        log_str = "".join([f"|{c['suit']}{c['value']}" for c in game['logs']])
        msg = f"📈 HiLo Game 📉\n\n🪙 Bet: {game['bet']:,}\n📈 Multiplier: {game['multiplier']:.3f}x\n🎉 You won: {win_amount:,} 🪙\n\n📜 Logs: {log_str}|"
        await query.edit_message_text(msg)
        del hilo_games[owner_id]
        return
    
    # PLAY (HIGH or LOW)
    guess = "HIGH" if action == "H" else "LOW"
    new_card = get_random_card()
    game['logs'].append(new_card)
    
    current_rank = game['current_card']['rank']
    new_rank = new_card['rank']
    
    # Check win
    if (action == "H" and new_rank > current_rank) or (action == "L" and new_rank < current_rank) or (new_rank == current_rank):
        diff = abs(new_rank - current_rank)
        increase = get_multiplier(diff)
        game['multiplier'] += increase
        game['current_card'] = new_card
        
        win_amount = int(game['bet'] * game['multiplier'])
        log_str = "".join([f"|{c['suit']}{c['value']}" for c in game['logs']])
        
        msg = f"📈 HiLo Game 📉\n\n🪙 Bet: {game['bet']:,}\n📈 Multiplier: {game['multiplier']:.3f}x\n🏆 Winning: {win_amount:,} 🪙\n\n✅ Card: {new_card['suit']}{new_card['value']} ({guess} won!)\n🃏 Your card: {game['current_card']['suit']}{game['current_card']['value']}\n\n📜 Logs: {log_str}|"
        
        keyboard = [
            [InlineKeyboardButton("🔼 HIGH", callback_data=f"hilo_H_{owner_id}"),
             InlineKeyboardButton("🔽 LOW", callback_data=f"hilo_L_{owner_id}")],
            [InlineKeyboardButton("🪙 CASHOUT", callback_data=f"hilo_C_{owner_id}")]
        ]
        
        await query.edit_message_text(msg, reply_markup=InlineKeyboardMarkup(keyboard))
    else:
        log_str = "".join([f"|{c['suit']}{c['value']}" for c in game['logs']])
        msg = f"📈 HiLo Game 📉\n\n🪙 Bet: {game['bet']:,}\n📈 Multiplier: 0x\n\n💀 Game Over!\n❌ You bet {guess} on {new_card['suit']}{new_card['value']} and lost!\n\n📜 Logs: {log_str}|"
        
        await query.edit_message_text(msg)
        del hilo_games[owner_id]

# ============ MINES GAME (With Cashout Button) ==========
active_mines = {}
mines_owner = {}
mines_next_id = 1

MINES_PROGRESSION = {
    1: [1.03, 1.08, 1.12, 1.18, 1.24, 1.30, 1.37, 1.46, 1.55, 1.65, 1.77, 1.90, 2.06, 2.25, 2.47, 2.75, 3.09, 3.54, 4.12, 4.95, 6.19, 8.25, 12.37, 24.75],
    2: [1.08, 1.17, 1.29, 1.41, 1.56, 1.74, 1.94, 2.18, 2.47, 2.83, 3.26, 3.81, 4.50, 5.40, 6.60, 8.25, 10.61, 14.14, 19.80, 29.70, 49.50, 99.00, 297.00],
    3: [1.12, 1.29, 1.48, 1.71, 2.00, 2.35, 2.79, 3.35, 4.07, 5.00, 6.26, 7.96, 10.35, 13.80, 18.97, 27.11, 40.66, 65.06, 113.85, 227.70, 596.25, 2277.00],
    4: [1.18, 1.41, 1.71, 2.09, 2.58, 3.23, 4.09, 5.26, 6.88, 9.17, 12.51, 17.52, 25.30, 37.95, 59.64, 99.39, 178.91, 357.81, 834.90, 2504.70, 12523.50],
    5: [1.24, 1.56, 2.00, 2.58, 3.39, 4.52, 6.14, 8.50, 12.04, 17.52, 26.27, 40.87, 66.41, 113.85, 208.72, 417.45, 939.26, 2504.70, 8766.45, 52598.70],
    6: [1.30, 1.74, 2.35, 3.32, 4.52, 6.46, 9.44, 14.17, 21.89, 35.03, 58.38, 102.17, 189.75, 379.50, 834.90, 2087.25, 6261.75, 25047.00, 175329.00],
    7: [1.37, 1.94, 2.79, 4.09, 6.14, 9.44, 14.95, 24.47, 41.60, 73.95, 138.66, 277.33, 600.87, 1442.10, 3965.77, 13219.25, 59486.62, 475893.00],
    8: [1.46, 2.18, 3.35, 5.26, 8.50, 14.17, 24.47, 44.05, 83.20, 166.40, 356.56, 831.98, 2163.15, 6489.45, 23794.65, 118973.25, 1070759.25],
    9: [1.55, 2.47, 4.07, 6.88, 12.04, 21.89, 41.60, 83.20, 176.80, 404.10, 1010.26, 2828.73, 9193.39, 36773.55, 202254.52, 2022545.25],
    10: [1.65, 2.83, 5.00, 9.17, 17.52, 35.03, 73.95, 166.50, 404.10, 1077.61, 3232.84, 11314.94, 49301.40, 294188.40, 3236072.40],
    11: [1.77, 3.26, 6.26, 15.21, 26.27, 58.38, 138.66, 356.56, 1010.26, 3232.84, 12123.15, 56574.69, 367735.50, 4412826],
    12: [1.90, 3.81, 7.96, 17.52, 40.87, 102.17, 277.33, 831.98, 2828.73, 11314.94, 56574.69, 396022.85, 5148297],
    13: [2.06, 4.50, 10.35, 25.30, 66.41, 189.75, 600.87, 2163.15, 9139.39, 49031.40, 367735.50, 5148297],
    14: [2.25, 5.40, 13.80, 37.95, 113.85, 379.50, 1442.10, 6489.45, 36773.55, 294188.40, 4412826],
    15: [2.47, 6.60, 18.97, 59.64, 208.72, 834.90, 3965.77, 23794.65, 202254.52, 3236072.40],
    16: [2.75, 8.25, 27.11, 99.39, 417.45, 2087.25, 13219.25, 118973.25, 2022545.25],
    17: [3.09, 10.61, 40.66, 178.91, 939.26, 6261.75, 59486.62, 1070759.25],
    18: [3.54, 14.14, 65.06, 357.81, 2504.70, 25047, 475893],
    19: [4.12, 19.80, 113.85, 834.90, 8766.45, 175329],
    20: [4.95, 29.70, 227.70, 2504.70, 52598.70],
    21: [6.19, 49.50, 569.25, 12523.50],
    22: [8.25, 99, 2277],
    23: [12.38, 297],
    24: [24.75],
}

async def mines(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    chat_id = update.message.chat.id
    
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
    
    args = context.args
    if len(args) < 2:
        await update.message.reply_text(
            "💣 MINES\n"
            "/mines <amount> <bombs>\n"
            "Example: /mines 1000 3\n\n"
            "Min: 100 | Max: 10,000\n"
            "Bombs: 1-24"
        )
        return
    
    try:
        bet = int(args[0])
        bombs = int(args[1])
    except:
        await update.message.reply_text("❌ Invalid amount or bombs!")
        return
    
    if bet < 100 or bet > 10000:
        await update.message.reply_text("❌ Bet must be between 100 and 10,000!")
        return
    
    if bombs < 1 or bombs > 24:
        await update.message.reply_text("❌ Bombs must be between 1 and 24!")
        return
    
    db = await get_db()
    balance = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
    
    if balance < bet:
        await update.message.reply_text(f"❌ Need {bet:,}, you have {balance:,}")
        await close_db(db)
        return
    
    await db.execute("UPDATE users SET balance = balance - $1 WHERE user_id = $2", bet, user_id)
    await close_db(db)
    
    global mines_next_id
    game_id = mines_next_id
    mines_next_id += 1
    
    bomb_positions = random.sample(range(25), bombs)
    progression = MINES_PROGRESSION.get(bombs, [1.0] * 25)
    
    active_mines[game_id] = {
        'bet': bet,
        'bombs': bomb_positions,
        'revealed': [],
        'active': True,
        'bomb_count': bombs,
        'progression': progression,
        'owner_id': user_id,
        'chat_id': chat_id,
        'game_over': False
    }
    mines_owner[game_id] = user_id
    
    # 🔥 KEYBOARD WITH CASHOUT BUTTON
    keyboard = []
    for i in range(5):
        row = []
        for j in range(5):
            pos = i * 5 + j
            row.append(InlineKeyboardButton("❓", callback_data=f"mine_{game_id}_{pos}"))
        keyboard.append(row)
    keyboard.append([InlineKeyboardButton("🪙 CASHOUT", callback_data=f"mine_cashout_{game_id}")])
    
    await update.message.reply_text(
        f"💣 MINES\n\n"
        f"🪙 Bet: {bet:,}\n"
        f"📈 Multiplier: 1.00x\n"
        f"💎 Cashout: {bet:,}\n\n"
        f"Click tiles to reveal safe spots. Don't hit a bomb!",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def mine_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    user_id = update.effective_user.id
    data = query.data

    parts = data.split("_")

    # Handle cashout
    if parts[1] == "cashout":
        game_id = int(parts[2])

        if game_id not in active_mines:
            await query.answer("Game expired!", show_alert=True)
            return

        game = active_mines[game_id]

        if game['owner_id'] != user_id:
            await query.answer("❌ Not your game!", show_alert=True)
            return

        if game['game_over']:
            await query.answer("Game already over!", show_alert=True)
            return

        safe_count = len([t for t in game['revealed'] if t not in game['bombs']])
        progression = game['progression']

        if safe_count <= len(progression):
            multiplier = progression[safe_count - 1] if safe_count > 0 else 1.0
        else:
            multiplier = progression[-1]

        win_amount = int(game['bet'] * multiplier)

        db = await get_db()
        current_balance = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
        new_balance = current_balance + win_amount
        await db.execute("UPDATE users SET balance = $1 WHERE user_id = $2", new_balance, user_id)
        await close_db(db)

        await query.edit_message_text(
            f"🪙 CASHOUT SUCCESSFUL!\n\n"
            f"🪙 Bet: {game['bet']:,}\n"
            f"📈 Multiplier: {multiplier:.2f}x\n"
            f"💎 Won: {win_amount:,}\n"
            f"💳 New balance: {new_balance:,}"
        )
        cm_mark(user_id, 'game', 'mines')
        del active_mines[game_id]
        del mines_owner[game_id]
        return

    # Regular tile click
    game_id = int(parts[1])
    position = int(parts[2])

    if game_id not in active_mines:
        await query.answer("Game expired!", show_alert=True)
        await query.edit_message_text("❌ Game expired. Use /mines to start new game.")
        return

    game = active_mines[game_id]

    if game['owner_id'] != user_id:
        await query.answer("❌ Not your game!", show_alert=True)
        return

    if game['game_over']:
        await query.answer("Game already over!", show_alert=True)
        return

    if position in game['revealed']:
        await query.answer("Already revealed!", show_alert=True)
        return

    game['revealed'].append(position)

    # Check if bomb
    if position in game['bombs']:
        # Reveal all bombs
        keyboard = []
        for i in range(5):
            row = []
            for j in range(5):
                pos = i * 5 + j
                if pos in game['bombs']:
                    row.append(InlineKeyboardButton("💣", callback_data=f"mine_{game_id}_{pos}"))
                elif pos in game['revealed']:
                    row.append(InlineKeyboardButton("💎", callback_data=f"mine_{game_id}_{pos}"))
                else:
                    row.append(InlineKeyboardButton("❓", callback_data=f"mine_{game_id}_{pos}"))
            keyboard.append(row)


        await query.edit_message_text(
            f"💣 BOOM! GAME OVER!\n\n"
            f"🪙 Bet: {game['bet']:,}\n"
            f"💣 You hit a bomb!\n\n"
            f"Use /mines to play again!",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        cm_mark(user_id, 'game', 'mines')
        game['game_over'] = True
        return

    # Safe tile
    safe_count = len([t for t in game['revealed'] if t not in game['bombs']])
    progression = game['progression']

    if safe_count <= len(progression):
        multiplier = progression[safe_count - 1] if safe_count > 0 else 1.0
    else:
        multiplier = progression[-1]

    cashout = int(game['bet'] * multiplier)

    # Update keyboard with cashout button
    keyboard = []
    for i in range(5):
        row = []
        for j in range(5):
            pos = i * 5 + j
            if pos in game['revealed']:
                row.append(InlineKeyboardButton("💎", callback_data=f"mine_{game_id}_{pos}"))
            else:
                row.append(InlineKeyboardButton("❓", callback_data=f"mine_{game_id}_{pos}"))
        keyboard.append(row)
    keyboard.append([InlineKeyboardButton("🪙 CASHOUT", callback_data=f"mine_cashout_{game_id}")])

    total_safe = 25 - game['bomb_count']

    # Check perfect win
    if safe_count >= total_safe:
        db = await get_db()
        current_balance = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
        new_balance = current_balance + cashout
        await db.execute("UPDATE users SET balance = $1 WHERE user_id = $2", new_balance, user_id)
        await close_db(db)

        # Reveal all as 💎
        keyboard = []
        for i in range(5):
            row = []
            for j in range(5):
                pos = i * 5 + j
                if pos in game['bombs']:
                    row.append(InlineKeyboardButton("💣", callback_data=f"mine_{game_id}_{pos}"))
                else:
                    row.append(InlineKeyboardButton("💎", callback_data=f"mine_{game_id}_{pos}"))
            keyboard.append(row)

        await query.edit_message_text(
            f"🎉 PERFECT WIN! 🎉\n\n"
            f"🪙 Bet: {game['bet']:,}\n"
            f"📈 Multiplier: {multiplier:.2f}x\n"
            f"💎 Won: {cashout:,}\n\n"
            f"All safe tiles revealed!",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        cm_mark(user_id, 'game', 'mines')
        del active_mines[game_id]
        del mines_owner[game_id]
        return

    await query.edit_message_text(
        f"💣 MINES\n\n"
        f"🪙 Bet: {game['bet']:,}\n"
        f"📈 Multiplier: {multiplier:.2f}x\n"
        f"💎 Cashout: {cashout:,}\n\n"
        f"✅ Safe tiles: {safe_count}/{total_safe}\n"
        f"Click a tile or CASHOUT!",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

# ============ CLCRICKET GAME ==========
cricket_games = {}
cricket_lobby = {}
cricket_next_id = 1

DELIVERIES = {
    "RS": {"name": "RS", "out_on": 0},
    "BNC": {"name": "BNC", "out_on": 1},
    "YRK": {"name": "YRK", "out_on": 2},
    "SHT": {"name": "SHT", "out_on": 3},
    "SLW": {"name": "SLW", "out_on": 4},
    "LC": {"name": "LC", "out_on": 5},
    "KNC": {"name": "KNC", "out_on": 6},
}

async def update_cricket_stats_realtime(user_id, name, runs_added=0, wickets_added=0, current_match_runs=0, ducks_added=0):
    db = await get_db()
    stats = await db.fetchrow("SELECT * FROM cricket_stats WHERE user_id = $1", user_id)
    if stats:
        new_runs = stats['runs'] + runs_added
        new_wickets = stats['wickets'] + wickets_added
        new_highest = stats['highest_score']
        new_ducks = (stats['ducks'] or 0) + ducks_added
        if current_match_runs > new_highest:
            new_highest = current_match_runs
        await db.execute(
            "UPDATE cricket_stats SET runs = $1, wickets = $2, highest_score = $3, ducks = $4, name = COALESCE($6, name) WHERE user_id = $5",
            new_runs, new_wickets, new_highest, new_ducks, user_id, (name or None)
        )
    else:
        await db.execute(
            "INSERT INTO cricket_stats (user_id, name, runs, wickets, highest_score, ducks) VALUES ($1, $2, $3, $4, $5, $6)",
            user_id, name, runs_added, wickets_added, current_match_runs, ducks_added
        )
    await close_db(db)

async def update_wins_losses_realtime(user_id, name, won):
    db = await get_db()
    stats = await db.fetchrow("SELECT * FROM cricket_stats WHERE user_id = $1", user_id)
    if stats:
        if won:
            await db.execute("UPDATE cricket_stats SET wins = wins + 1, name = COALESCE($2, name) WHERE user_id = $1", user_id, (name or None))
        else:
            await db.execute("UPDATE cricket_stats SET losses = losses + 1, name = COALESCE($2, name) WHERE user_id = $1", user_id, (name or None))
    else:
        await db.execute("INSERT INTO cricket_stats (user_id, name, wins, losses) VALUES ($1, $2, $3, $4)", user_id, name, 1 if won else 0, 0 if won else 1)
    await close_db(db)

class CricketGame:
    def __init__(self, game_id, player1_id, player1_name, bet, chat_id, mode):
        self.game_id = game_id
        self.player1_id = player1_id
        self.player1_name = player1_name
        self.player2_id = None
        self.player2_name = None
        self.bet = bet
        self.chat_id = chat_id
        self.mode = mode
        self.toss_winner = None
        self.current_bowler = None
        self.current_batsman = None
        self.score = 0
        self.wickets = 0
        self.balls = 0
        self.target = None
        self.game_active = False
        self.waiting_for = None
        self.pending_delivery = None
        self.player1_match_runs = 0
        self.player2_match_runs = 0
        self.player1_wickets_taken = 0
        self.player2_wickets_taken = 0
        self.innings1_balls = 0
        self.innings2_balls = 0
        self.is_superover = False
        self.innings = 1
        self.pending_bat_number = None
        self.current_over_shots = []
        self.recent_events = []
        self.player1_fifty_scored = False
        self.player1_hundred_scored = False
        self.player2_fifty_scored = False
        self.player2_hundred_scored = False
    def get_deliveries(self):
        if self.mode == "1-3": return {"1": {"name": "1", "out_on": 1}, "2": {"name": "2", "out_on": 2}, "3": {"name": "3", "out_on": 3}}
        elif self.mode == "1-5": return {"0": {"name": "0", "out_on": 0}, "1": {"name": "1", "out_on": 1}, "2": {"name": "2", "out_on": 2}, "3": {"name": "3", "out_on": 3}, "4": {"name": "4", "out_on": 4}, "6": {"name": "6", "out_on": 6}}
        elif self.mode == "1-9": return {"1": {"name": "1", "out_on": 1}, "2": {"name": "2", "out_on": 2}, "3": {"name": "3", "out_on": 3}, "4": {"name": "4", "out_on": 4}, "5": {"name": "5", "out_on": 5}, "6": {"name": "6", "out_on": 6}, "7": {"name": "7", "out_on": 7}, "8": {"name": "8", "out_on": 8}, "9": {"name": "9", "out_on": 9}}
        else: return {"1": {"name": "1", "out_on": 1}, "2": {"name": "2", "out_on": 2}, "3": {"name": "3", "out_on": 3}, "4": {"name": "4", "out_on": 4}, "5": {"name": "5", "out_on": 5}, "6": {"name": "6", "out_on": 6}}
    def get_bat_numbers(self):
        if self.mode == "1-3": return [1, 2, 3]
        elif self.mode == "1-5": return [0, 1, 2, 3, 4, 6]
        elif self.mode == "1-9": return [1, 2, 3, 4, 5, 6, 7, 8, 9]
        else: return [1, 2, 3, 4, 5, 6]
    def get_overs(self, innings=None):
        if innings == 1: balls = self.innings1_balls
        elif innings == 2: balls = self.innings2_balls
        else: balls = self.balls
        overs = balls // 6
        rem_balls = balls % 6
        return f"{overs}.{rem_balls}"

def safe_name(n):
    n = str(n or "Player")
    return n.replace("&", "＆").replace("<", "＜").replace(">", "＞")

def _num_style(v):
    return {"1": "danger", "6": "success"}.get(str(v))

def bat_btn(game_id, num):
    st = _num_style(num)
    kw = {"api_kwargs": {"style": st}} if st else {}
    return InlineKeyboardButton(str(num), callback_data=f"cricket_bat_{game_id}_{num}", **kw)

def bowl_btn(game_id, key, name):
    st = _num_style(name)
    kw = {"api_kwargs": {"style": st}} if st else {}
    return InlineKeyboardButton(name, callback_data=f"cricket_bowl_{game_id}_{key}", **kw)

async def oneover(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    user_name = safe_name(update.effective_user.first_name)
    chat_id = update.message.chat.id
    
    user_name_escaped = escape_md(user_name)
    
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
        
    args = context.args
    bet = 0
    if args:
        try:
            bet = int(args[0])
            if bet < 100:
                await update.message.reply_text("*❌ Minimum bet is 100 credits!*", parse_mode="Markdown")
                return
        except:
            await update.message.reply_text("*❌ Invalid bet amount!*", parse_mode="Markdown")
            return
            
    if bet > 0:
        db = await get_db()
        balance = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
        await close_db(db)
        if balance < bet:
            await update.message.reply_text(f"*❌ You need {bet:,} credits to play!*", parse_mode="Markdown")
            return
            
    global cricket_next_id
    game_id = cricket_next_id
    cricket_next_id += 1
    
    # Lobby create karte waqt hi mode set kar do
    cricket_lobby[game_id] = {"creator_id": user_id, "creator_name": user_name, "bet": bet, "chat_id": chat_id, "is_superover": True}
    
    bet_text = f"🪙 Bet: {bet} | Prize: {bet*2}" if bet > 0 else "🎮 Normal Game"

    await update.message.reply_text(
        f"*🏏 ONE OVER MATCH!*\n\n"
        f"*👑 Host:* {user_name_escaped}\n"
        f"{bet_text}\n\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"*⚡ Select Mode*",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("1-3 Mode", callback_data=f"cricket_mode_{game_id}_1-3"), InlineKeyboardButton("No 5 Mode", callback_data=f"cricket_mode_{game_id}_1-5")],
            [InlineKeyboardButton("1-9 Mode", callback_data=f"cricket_mode_{game_id}_1-9"), InlineKeyboardButton("Default Mode", callback_data=f"cricket_mode_{game_id}_default")]
        ]),
        parse_mode="Markdown"
    )

async def clcricket(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    user_name = safe_name(update.effective_user.first_name)
    chat_id = update.message.chat.id
    
    # 🔥 ESCAPE NAME
    user_name_escaped = escape_md(user_name)
    
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
    args = context.args
    bet = 0
    if args:
        try:
            bet = int(args[0])
            if bet < 100:
                await update.message.reply_text("*❌ Minimum bet is 100 credits!*", parse_mode="Markdown")
                return
        except:
            await update.message.reply_text("*❌ Invalid bet amount!*", parse_mode="Markdown")
            return
    if bet > 0:
        db = await get_db()
        balance = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
        await close_db(db)
        if balance < bet:
            await update.message.reply_text(f"*❌ You need {bet:,} credits to play!*", parse_mode="Markdown")
            return
    global cricket_next_id
    game_id = cricket_next_id
    cricket_next_id += 1
    cricket_lobby[game_id] = {"creator_id": user_id, "creator_name": user_name, "bet": bet, "chat_id": chat_id}
    bet_text = f"🪙 Bet: {bet} | Prize: {bet*2}" if bet > 0 else "🎮 Normal Game"

    await update.message.reply_text(
        f"*🏏 CRICKET GAME*\n\n"
        f"*👑 Host:* {user_name_escaped}\n"  # 🔥 ESCAPED NAME
        f"{bet_text}\n\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"*⚡ Select Mode (or JOIN directly for Default)*",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("1-3 Mode", callback_data=f"cricket_mode_{game_id}_1-3"), InlineKeyboardButton("No 5 Mode", callback_data=f"cricket_mode_{game_id}_1-5")],
            [InlineKeyboardButton("1-9 Mode", callback_data=f"cricket_mode_{game_id}_1-9"), InlineKeyboardButton("🟢 JOIN GAME", callback_data=f"cricket_join_{game_id}", api_kwargs={"style": "success"})]
        ]),
        parse_mode="Markdown"
    )

async def cricket_mode_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    parts = data.split("_")
    game_id = int(parts[2])
    mode = parts[3]

    if game_id not in cricket_lobby:
        await query.edit_message_text("*❌ Game expired!*", parse_mode="Markdown")
        return

    lobby = cricket_lobby[game_id]
    if update.effective_user.id != lobby["creator_id"]:
        await query.answer("Only host can select mode!", show_alert=True)
        return

    lobby["mode"] = mode
    bet_text = f"🪙 Bet: {lobby['bet']} | Prize: {lobby['bet']*2}" if lobby['bet'] > 0 else "🎮 Normal Game"

    await query.edit_message_text(
        f"*🏏 CRICKET GAME*\n\n"
        f"*👑 Host:* {lobby['creator_name']}\n"
        f"{bet_text}\n\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"*⚡ Waiting for opponent...*",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🟢 JOIN GAME", callback_data=f"cricket_join_{game_id}", api_kwargs={"style": "success"})]]),
        parse_mode="Markdown"
    )

async def cricket_join_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    import html
    query = update.callback_query
    pass

    try:
        await query.answer()
    except Exception as e:
        print(f"⚠️ query.answer error: {e}", flush=True)

    user_id = update.effective_user.id
    user_name = safe_name(update.effective_user.first_name or "Player")
    data = query.data

    try:
        game_id = int(data.split("_")[2])
    except Exception as e:
        pass
        return

    if game_id in cricket_games:
        await query.answer("⏳ Game already started!", show_alert=True)
        return

    if game_id not in cricket_lobby:
        pass
        await query.answer("❌ Game expired or lobby lost!", show_alert=True)
        return

    lobby = cricket_lobby[game_id]
    creator_id = lobby["creator_id"]
    creator_name = lobby["creator_name"] or "Host"
    bet = lobby["bet"]
    chat_id = lobby.get("chat_id") or (query.message.chat_id if query.message else update.effective_chat.id)
    mode = lobby.get("mode", "default")

    if creator_id == user_id:
        await query.answer("You cannot join your own game!", show_alert=True)
        return

    cricket_lobby.pop(game_id, None)
    if bet > 0:
        db = None
        err = None
        try:
            db = await get_db()
            ub = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
            cb = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", creator_id)
            if ub is None:
                err = "❌ Send /start first!"
            elif ub < bet:
                err = f"❌ Need {bet} credits!"
            elif cb is None or cb < bet:
                err = "❌ Host does not have enough credits anymore!"
            else:
                async with db.transaction():
                    await db.execute("UPDATE users SET balance = balance - $1 WHERE user_id = $2", bet, creator_id)
                    await db.execute("UPDATE users SET balance = balance - $1 WHERE user_id = $2", bet, user_id)
        except Exception as e:
            print(f"join bet error: {e}", flush=True)
            err = "❌ Something went wrong, please try again."
        finally:
            if db:
                await close_db(db)
        if err:
            cricket_lobby[game_id] = lobby
            await query.answer(err, show_alert=True)
            return

    if game_id in cricket_games:
        if bet > 0:
            db = await get_db()
            await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", bet, user_id)
            await close_db(db)
        await query.answer("⏳ Game already started!", show_alert=True)
        return
    game = CricketGame(game_id, creator_id, creator_name, bet, chat_id, mode)
    game.player2_id = user_id
    game.player2_name = user_name
    cricket_games[game_id] = game
    cricket_lobby.pop(game_id, None)

    keyboard = [
        [
            InlineKeyboardButton("🪙 HEADS", callback_data=f"cricket_toss_{game_id}_heads"),
            InlineKeyboardButton("🪙 TAILS", callback_data=f"cricket_toss_{game_id}_tails")
        ]
    ]

    p1 = html.escape(str(creator_name))
    p2 = html.escape(str(user_name))
    bet_text = f"🪙 <b>Bet:</b> {bet:,}" if bet > 0 else "🎮 <b>Normal Game</b>"

    text = (
        f"🏏 <b>MATCH READY!</b>\n\n"
        f"👤 <b>Host:</b> {p1}\n"
        f"👤 <b>Opponent:</b> {p2}\n\n"
        f"📋 <b>Mode:</b> {mode.upper()}\n"
        f"{bet_text}\n\n"
        f"👉 <b>{p1}, choose Heads or Tails for the Toss:</b>"
    )

    try:
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="HTML")
    except Exception as e:
        pass
        try:
            if query.message:
                await query.message.delete()
        except Exception:
            pass
        await context.bot.send_message(chat_id=chat_id, text=text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="HTML")



async def cricket_choice_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    try:
        await query.answer()
    except Exception:
        pass

    data = query.data
    parts = data.split("_")
    game_id = int(parts[2])
    choice = parts[3]

    if game_id not in cricket_games:
        await query.edit_message_text("❌ Game expired!", parse_mode="HTML")
        return

    game = cricket_games[game_id]

    if update.effective_user.id != game.toss_winner:
        await query.answer("❌ Only toss winner can choose!", show_alert=True)
        return

    # Assign roles
    if choice == "bat":
        game.current_batsman = game.toss_winner
        game.current_bowler = game.player2_id if game.toss_winner == game.player1_id else game.player1_id
    else:
        game.current_bowler = game.toss_winner
        game.current_batsman = game.player2_id if game.toss_winner == game.player1_id else game.player1_id

    # Sync manual board if exists
    chat_id = query.message.chat.id
    if 'live_matches' in globals() and chat_id in live_matches:
        board = live_matches[chat_id]
        if board and board.get("active"):
            board["batter_id"] = game.current_batsman
            board["bowler_id"] = game.current_bowler
            board["batter"] = game.player1_name if game.current_batsman == game.player1_id else game.player2_name
            board["bowler"] = game.player1_name if game.current_bowler == game.player1_id else game.player2_name

    game.score = 0
    game.wickets = 0
    game.balls = 0
    game.target = None
    game.waiting_for = "bat"
    game.pending_delivery = None
    game.innings = 1
    game.player1_match_runs = 0
    game.player2_match_runs = 0
    game.player1_wickets_taken = 0
    game.player2_wickets_taken = 0
    game.innings1_balls = 0
    game.innings2_balls = 0
    batsman_name = html.escape(str(game.player1_name if game.current_batsman == game.player1_id else game.player2_name))
    bowler_name = html.escape(str(game.player1_name if game.current_bowler == game.player1_id else game.player2_name))

    bat_numbers = game.get_bat_numbers()
    keyboard = []
    row = []
    for num in bat_numbers:
        row.append(bat_btn(game_id, num))
        if len(row) == 3:
            keyboard.append(row)
            row = []
    if row:
        keyboard.append(row)

    text = (
        f"🏏 <b>Match Started!</b>\n"
        f"📋 <b>{game.mode.upper()} MODE</b>\n\n"
        f"👤 <b>Batter:</b> {batsman_name}\n"
        f"🧤 <b>Bowler:</b> {bowler_name}\n\n"
        f"🏏 <b>{batsman_name}, choose your shot:</b>"
    )

    try:
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="HTML")
    except Exception:
        try:
            await query.message.delete()
        except Exception:
            pass
        await context.bot.send_message(chat_id=chat_id, text=text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="HTML")

async def cricket_toss_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    import html
    import random
    query = update.callback_query
    try:
        await query.answer()
    except Exception:
        pass

    data = query.data
    parts = data.split("_")
    game_id = int(parts[2])
    choice = parts[3]

    if game_id not in cricket_games:
        await query.edit_message_text("❌ Game expired!", parse_mode="HTML")
        return

    game = cricket_games[game_id]
    if update.effective_user.id != game.player1_id:
        await query.answer("❌ Only host can choose Heads or Tails!", show_alert=True)
        return

    toss = random.choice(["heads", "tails"])
    winner_id = game.player1_id if choice == toss else game.player2_id
    winner_name = game.player1_name if winner_id == game.player1_id else game.player2_name
    game.toss_winner = winner_id

    keyboard = [
        [
            InlineKeyboardButton("🏏 BAT", callback_data=f"cricket_choice_{game_id}_bat"),
            InlineKeyboardButton("🎯 BOWL", callback_data=f"cricket_choice_{game_id}_bowl")
        ]
    ]

    w_name = html.escape(str(winner_name or "Player"))
    chat_id = query.message.chat_id if query.message else update.effective_chat.id

    text = (
        f"🏏 <b>TOSS RESULT</b>\n\n"
        f"🪙 <b>Coin landed on: {toss.upper()}!</b>\n"
        f"🏆 <b>{w_name} won the toss!</b>\n\n"
        f"👉 <b>{w_name}, choose to Bat or Bowl:</b>"
    )

    try:
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="HTML")
    except Exception:
        try:
            if query.message:
                await query.message.delete()
        except Exception:
            pass
        if chat_id:
            await context.bot.send_message(chat_id=chat_id, text=text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="HTML")


def get_pstats(board, name):
    s = board.setdefault("player_stats", {}).setdefault(name, {})
    s.setdefault("runs", 0)
    s.setdefault("balls", 0)
    s.setdefault("wkts", 0)
    s.setdefault("runs_given", 0)
    s.setdefault("stint_runs", 0)
    return s


async def manual_finish(context, chat_id, board, game, game_id, result_line, winner_id=None):
    summary = f"🏆 ✅ <b>MATCH ENDED!</b> ✅ 🏆\n\n{result_line}\n\n"
    stats = board.get("player_stats", {})
    batsmen = [(n, s) for n, s in stats.items() if s.get("balls", 0) > 0]
    batsmen.sort(key=lambda x: x[1]["runs"], reverse=True)
    bowlers = [(n, s) for n, s in stats.items() if s.get("wkts", 0) > 0]
    bowlers.sort(key=lambda x: x[1]["wkts"], reverse=True)

    summary += "━━━━━━━━━━━━━━━━━━━━\n🏏 <b>Top Scorers:</b>\n"
    for i, (n, s) in enumerate(batsmen[:3]):
        summary += f"> {i+1}. {n} - <b>{s['runs']}</b> ({s['balls']})\n"
    summary += "\n🎯 <b>Top Wicket Takers:</b>\n"
    if bowlers:
        for i, (n, s) in enumerate(bowlers[:3]):
            summary += f"> {i+1}. {n} - <b>{s['wkts']} Wkts</b>\n"
    else:
        summary += "> None\n"

    try:
        new_msg = None
        if len(summary) <= 1000:
            new_msg = await send_media(context.bot, chat_id, "summary", summary)
        else:
            await send_media(context.bot, chat_id, "summary")
        if not new_msg:
            new_msg = await context.bot.send_message(chat_id, summary, parse_mode="HTML")
        if board.get("pinned_msg_id"):
            try:
                await context.bot.unpin_chat_message(chat_id, board["pinned_msg_id"])
            except Exception:
                pass
        try:
            await context.bot.pin_chat_message(chat_id, new_msg.message_id, disable_notification=True)
        except Exception:
            pass
    except Exception as e:
        print(f"manual_finish send error: {e}")

    if winner_id:
        wname = game.player1_name if winner_id == game.player1_id else game.player2_name
        try:
            await update_wins_losses_realtime(winner_id, wname, True)
        except Exception as e:
            print(f"manual_finish stats error: {e}")

    if game.bet > 0:
        db = None
        try:
            db = await get_db()
            if winner_id:
                await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", game.bet * 2, winner_id)
            else:
                await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", game.bet, game.player1_id)
                await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", game.bet, game.player2_id)
        except Exception as e:
            print(f"manual_finish pay error: {e}")
        finally:
            if db:
                await close_db(db)

    for _n, _s in stats.items():
        _uid = _s.get("uid")
        _best = max(_s.get("best_stint", 0), _s.get("stint_runs", 0))
        if _uid and _best > 0:
            _db = None
            try:
                _db = await get_db()
                await _db.execute("UPDATE cricket_stats SET highest_score = GREATEST(highest_score, $1) WHERE user_id = $2", _best, _uid)
            except Exception as e:
                print(f"highest score update error: {e}")
            finally:
                if _db:
                    await close_db(_db)

    live_matches.pop(chat_id, None)
    cricket_games.pop(game_id, None)


async def cricket_bowl_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    import html
    import random
    query = update.callback_query
    try:
        await query.answer()
    except Exception:
        pass

    data = query.data
    parts = data.split("_")
    game_id = int(parts[2])
    delivery_key = parts[3]

    if game_id not in cricket_games:
        await query.edit_message_text("❌ Game expired!", parse_mode="HTML")
        return

    game = cricket_games[game_id]
    user_id = update.effective_user.id
    chat_id = (query.message.chat_id if query.message else None) or (update.effective_chat.id if update.effective_chat else getattr(game, 'chat_id', None))
    manual_board = live_matches.get(chat_id) if 'live_matches' in globals() else None
    manual_active = bool(manual_board and manual_board.get("active"))

    if game.pending_bat_number is None:
        await query.answer("❌ Wait for the batsman to play shot first!", show_alert=True)
        return

    if manual_active:
        actual_bowler = manual_board.get("bowler_id") or game.current_bowler
        if user_id != actual_bowler:
            await query.answer("❌ Not your turn! You are not the bowler.", show_alert=True)
            return
        game.current_bowler = actual_bowler
        game.current_batsman = manual_board.get("batter_id") or game.current_batsman
        current_batsman_name = html.escape(str(manual_board.get("batter") or (game.player1_name if game.current_batsman == game.player1_id else game.player2_name)))
        current_bowler_name = html.escape(str(update.effective_user.first_name or "Bowler"))
    else:
        if user_id != game.current_bowler:
            await query.answer("❌ Not your turn to bowl!", show_alert=True)
            return
        current_batsman_name = html.escape(str(game.player1_name if game.current_batsman == game.player1_id else game.player2_name))
        current_bowler_name = html.escape(str(game.player1_name if game.current_bowler == game.player1_id else game.player2_name))

    bat_number = game.pending_bat_number
    game.pending_bat_number = None

    deliveries = game.get_deliveries()
    bowl_number = deliveries[delivery_key]["out_on"]
    is_out = (bat_number == bowl_number)

    ball_batsman_id = game.current_batsman
    ball_bowler_id = game.current_bowler
    manual_end = None
    innings_changed_now = False
    is_duck = None
    shown_wkts = None
    board_ball_no = None

    ball_before_inns_calc = game.balls + 1
    game.balls += 1
    if game.innings == 1:
        game.innings1_balls += 1
    else:
        game.innings2_balls += 1
    if manual_active:
        bat_stats = get_pstats(manual_board, current_batsman_name)
        bat_stats["uid"] = ball_batsman_id
        bowl_stats = get_pstats(manual_board, current_bowler_name)

        bat_stats["balls"] += 1
        manual_board["balls"] = manual_board.get("balls", 0) + 1
        board_ball_no = manual_board["balls"]
        is_wicket_event = False
        is_over_event = False

        if is_out:
            bowl_stats["wkts"] += 1
            manual_board["wkts"] = manual_board.get("wkts", 0) + 1
            is_wicket_event = True
            manual_board.setdefault("out_batters", []).append(current_batsman_name)

            is_duck = (bat_stats["stint_runs"] == 0)
            if is_duck and chat_id:
                m_balls_val = manual_board.get("balls", 0)
                caption_duck = (
                    f"🦆 ✅ <b>DUCK OUT!</b> ✅ 🦆\n\n"
                    f"🏏 <b>{mention(ball_batsman_id, current_batsman_name)}</b> walks back on 0! <b>{mention(ball_bowler_id, current_bowler_name)}</b> strikes!\n\n"
                    f"📊 <b>Score:</b> {manual_board['runs']}/{manual_board['wkts']} ({m_balls_val // 6}.{m_balls_val % 6} Ov)"
                )
                try:
                    await send_media(context.bot, chat_id, "duck", caption_duck)
                except Exception:
                    pass

            _sr_out = bat_stats["stint_runs"]
            _sb_out = bat_stats.get("stint_balls", bat_stats["balls"])
            bat_stats["best_stint"] = max(bat_stats.get("best_stint", 0), _sr_out)
            bat_stats["stint_runs"] = 0
            if chat_id and (not is_duck or bowl_stats["wkts"] == 5):
                _bt = mention(ball_batsman_id, current_batsman_name)
                _bw = mention(ball_bowler_id, current_bowler_name)
                _mb = manual_board.get("balls", 0)
                _sc = f"{manual_board.get('runs', 0)}/{manual_board.get('wkts', 0)} ({_mb // 6}.{_mb % 6} Ov)"
                _sr = _sr_out
                _sb = _sb_out
                if bowl_stats["wkts"] == 5:
                    await send_media(context.bot, chat_id, "fifer",
                        f"🔥 ✅ <b>FIFER!</b> ✅ 🔥\n\n🎯 <b>{_bw}</b> takes 5 wickets!\n\n📊 <b>Score:</b> {_sc}")
                elif _sr >= 50:
                    await send_media(context.bot, chat_id, "wellplayed",
                        f"👏 ✅ <b>WELL PLAYED!</b> ✅ 👏\n\n🏏 <b>{_bt}</b> walks back after a brilliant {_sr} ({_sb} balls).\n\n📊 <b>Score:</b> {_sc}")
                else:
                    await send_media(context.bot, chat_id, "wicket",
                        f"☝️ ✅ <b>WICKET!</b> ✅ ☝️\n\n🏏 <b>{_bt}</b> is out! <b>{_bw}</b> strikes!\n\n📊 <b>Score:</b> {_sc}")

            manual_board["batter"] = None
            manual_board["batter_id"] = None
        else:
            prev_runs = bat_stats["stint_runs"]
            bat_stats["runs"] += bat_number
            bat_stats["stint_runs"] += bat_number
            bowl_stats["runs_given"] += bat_number
            manual_board["runs"] = manual_board.get("runs", 0) + bat_number
            manual_board["batter"] = current_batsman_name
            new_runs = bat_stats["stint_runs"]

            m_balls_val = manual_board.get("balls", 0)
            if prev_runs < 50 and new_runs >= 50 and chat_id:
                caption_50 = (
                    f"🏏 ✅ <b>FIFTY UP!</b> ✅ 🏏\n\n"
                    f"🔥 <b>WHAT A KNOCK by {mention(ball_batsman_id, current_batsman_name)}!</b> Completes half-century!\n\n"
                    f"📊 <b>Score:</b> {manual_board['runs']}/{manual_board['wkts']} ({m_balls_val // 6}.{m_balls_val % 6} Ov)"
                )
                try:
                    await send_media(context.bot, chat_id, "fifty", caption_50, pin=True)
                except Exception:
                    pass

            if prev_runs < 100 and new_runs >= 100 and chat_id:
                caption_100 = (
                    f"🏆 ✅ <b>CENTURY!</b> ✅ 🏆\n\n"
                    f"👑 <b>SENSATIONAL 100 by {mention(ball_batsman_id, current_batsman_name)}!</b>\n\n"
                    f"📊 <b>Score:</b> {manual_board['runs']}/{manual_board['wkts']} ({m_balls_val // 6}.{m_balls_val % 6} Ov)"
                )
                try:
                    await send_media(context.bot, chat_id, "century", caption_100, pin=True)
                except Exception:
                    pass

        m_balls = manual_board.get("balls", 0)
        max_wkts = manual_board.get("wickets", 3)
        max_overs = manual_board.get("overs", 5)

        # Chase successful
        if manual_board.get("innings") == 2 and manual_board.get("target") and manual_board.get("runs", 0) >= manual_board["target"]:
            wkts_left = max(0, max_wkts - manual_board.get("wkts", 0))
            balls_left = max(0, max_overs * 6 - manual_board.get("balls", 0))
            manual_end = (
                f"🏏 <b>{html.escape(str(manual_board['batting_team']))}</b> <b>won the match by "
                f"{wkts_left} wicket{'s' if wkts_left != 1 else ''}</b> ({balls_left} balls left)",
                ball_batsman_id
            )
        if not manual_end:
            is_all_out = manual_board.get("wkts", 0) >= max_wkts
            is_overs_done = manual_board.get("balls", 0) >= (max_overs * 6)

            # 2nd innings over, chase failed or tied
            if manual_board.get("innings") == 2 and manual_board.get("target") and (is_all_out or is_overs_done):
                if manual_board["runs"] == manual_board["target"] - 1:
                    manual_end = ("🤝 <b>MATCH TIED!</b>", None)
                else:
                    margin = manual_board["target"] - 1 - manual_board["runs"]
                    manual_end = (
                        f"🏏 <b>{html.escape(str(manual_board['bowling_team']))}</b> <b>won the match by "
                        f"{margin} run{'s' if margin != 1 else ''}</b>",
                        ball_bowler_id
                    )

            # 1st innings over
            elif (is_all_out or is_overs_done) and manual_board.get("innings") == 1:
                is_over_event = True
                innings_changed_now = True
                manual_board["target"] = manual_board.get("runs", 0) + 1

                new_b = ball_bowler_id
                new_bw = ball_batsman_id

                manual_board["innings"] = 2
                manual_board["batting_team"], manual_board["bowling_team"] = manual_board.get("bowling_team", "Team B"), manual_board.get("batting_team", "Team A")
                manual_board["runs"] = 0
                manual_board["wkts"] = 0
                manual_board["balls"] = 0
                manual_board["batter"] = None
                manual_board["bowler"] = None
                manual_board["batter_id"] = new_b
                manual_board["bowler_id"] = new_bw

                game.innings = 2
                game.target = manual_board["target"]
                game.current_batsman = new_b
                game.current_bowler = new_bw
                game.score = 0
                game.wickets = 0
                game.balls = 0
                game.innings2_balls = 0
                game.pending_bat_number = None
                game.waiting_for = "bat"

            m_balls = manual_board.get("balls", 0)
            if m_balls > 0 and m_balls % 6 == 0 and not is_over_event and not manual_end:
                is_over_event = True
                manual_board["bowler"] = None

        if (is_wicket_event or is_over_event) and not manual_end:
            title = "☝️ ✅ <b>WICKET!</b> ✅ ☝️" if is_wicket_event else "⏱️ ✅ <b>END OF OVER</b> ✅ ⏱️"
            if innings_changed_now:
                title = "🔄 ✅ <b>INNINGS CHANGED!</b> ✅ 🔄"

            batter_txt = html.escape(str(manual_board.get('batter') or 'Waiting...'))
            bowler_txt = html.escape(str(manual_board.get('bowler') or 'Waiting...'))
            team_txt = html.escape(str(manual_board.get('batting_team') or 'Batting'))

            score_txt = (
                f"{title}\n\n"
                f"🏏 <b>Batting:</b> {team_txt}\n"
                f"📊 <b>Score:</b> {manual_board.get('runs', 0)}/{manual_board.get('wkts', 0)} ({m_balls // 6}.{m_balls % 6} Ov)\n"
                f"🏃 <b>Batter:</b> {batter_txt}\n"
                f"🧤 <b>Bowler:</b> {bowler_txt}\n"
            )
            if manual_board.get('target'):
                score_txt += f"🎯 <b>Target:</b> {manual_board['target']}"

            if chat_id:
                try:
                    new_msg = await context.bot.send_message(chat_id, score_txt, parse_mode="HTML")
                    if manual_board.get("pinned_msg_id"):
                        try:
                            await context.bot.unpin_chat_message(chat_id, manual_board["pinned_msg_id"])
                        except Exception:
                            pass
                    try:
                        await context.bot.pin_chat_message(chat_id, new_msg.message_id, disable_notification=True)
                        manual_board["pinned_msg_id"] = new_msg.message_id
                    except Exception:
                        pass
                except Exception:
                    pass
    # ============ OVER COUNTERS (over ke runs / wickets) ============
    if (ball_before_inns_calc - 1) % 6 == 0 or not hasattr(game, "over_runs"):
        game.over_runs = 0
        game.over_wkts = 0

    ov_balls = ball_before_inns_calc
    ov_display = f"{ov_balls // 6}.{ov_balls % 6}"

    if is_out:
        game.over_wkts += 1
        duck_now = is_duck if is_duck is not None else (game.score == 0)
        if duck_now:
            db = None
            try:
                db = await get_db()
                await db.execute("UPDATE cricket_stats SET ducks = ducks + 1 WHERE user_id = $1", ball_batsman_id)
            except Exception:
                pass
            finally:
                if db:
                    await close_db(db)

        if ball_bowler_id == game.player1_id:
            game.player1_wickets_taken += 1
            await update_cricket_stats_realtime(game.player1_id, game.player1_name, 0, 1, 0)
        else:
            game.player2_wickets_taken += 1
            await update_cricket_stats_realtime(game.player2_id, game.player2_name, 0, 1, 0)

        if not innings_changed_now:
            game.wickets += 1
        msg = f"<b>🏏 Over {ov_display}</b>\n\n<b>{current_batsman_name} played: {bat_number}  | {current_bowler_name} bowled: {bowl_number}</b>\n\n<b>❌ OUT!</b>\n\n"
    else:
        runs = bat_number
        game.over_runs += runs
        if not innings_changed_now:
            game.score += runs
        msg = f"<b>🏏 Over {ov_display}</b>\n\n<b>{current_batsman_name} played: {bat_number}  | {current_bowler_name} bowled: {bowl_number}</b>\n\n<b>✅ {runs} runs!</b>\n\n"
        if ball_batsman_id == game.player1_id:
            game.player1_match_runs += runs
            await update_cricket_stats_realtime(game.player1_id, game.player1_name, runs, 0, game.player1_match_runs)
        else:
            game.player2_match_runs += runs
            await update_cricket_stats_realtime(game.player2_id, game.player2_name, runs, 0, game.player2_match_runs)

    if not hasattr(game, "current_over_shots"):
        game.current_over_shots = []
    game.current_over_shots.append(str(bat_number))

    msg += f"<b>📊 Score: {game.over_runs}/{game.over_wkts}</b>\n"
    shots_display = ', '.join(game.current_over_shots)
    msg += f"<b>🎯 This Over: {shots_display}</b>\n\n"

    if ball_before_inns_calc % 6 == 0 or innings_changed_now:
        game.current_over_shots = []

    # ============ MANUAL MODE (/stmatch) ============
    if manual_active:
        if manual_end:
            result_line, winner_id = manual_end
            try:
                await query.edit_message_text(msg, parse_mode="HTML")
            except Exception as e:
                print(f"last ball edit error: {e}")
            await manual_finish(context, chat_id, manual_board, game, game_id, result_line, winner_id)
            return

        game.waiting_for = "bat"
        if not manual_board.get("batter_id"):
            manual_board["batter_id"] = game.player1_id if manual_board.get("bowler_id") == game.player2_id else game.player2_id
            game.current_batsman = manual_board["batter_id"]
            manual_board["batter"] = game.player1_name if game.current_batsman == game.player1_id else game.player2_name

        bat_numbers = game.get_bat_numbers()
        keyboard = []
        row = []
        for num in bat_numbers:
            row.append(bat_btn(game_id, num))
            if len(row) == 3:
                keyboard.append(row)
                row = []
        if row:
            keyboard.append(row)

        msg += "<b>🎮 Choose your shot :-</b>"
        try:
            await query.edit_message_text(msg, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="HTML")
        except Exception as e:
            if "Message is not modified" not in str(e):
                if query.message:
                    await query.message.reply_text(msg, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="HTML")
        return
    # ============ NORMAL MATCH: 1st innings end ============
    innings_balls = 6 if getattr(game, 'is_superover', False) else 60
    if game.innings == 1 and (game.wickets >= 1 or game.balls >= innings_balls):
        first_batsman = game.player1_name if game.current_batsman == game.player1_id else game.player2_name
        first_bowler = game.player1_name if game.current_bowler == game.player1_id else game.player2_name
        last_ov = f"{game.balls // 6}.{game.balls % 6}"
        game.innings = 2
        game.current_over_shots = []
        game.target = game.score + 1
        innings_score = game.score
        first_innings_wickets = game.wickets
        game.score = 0
        game.wickets = 0
        game.balls = 0
        game.waiting_for = "bat"

        old_batsman = game.current_batsman
        old_bowler = game.current_bowler
        game.current_batsman = old_bowler
        game.current_bowler = old_batsman

        batsman_name = html.escape(str(game.player1_name if game.current_batsman == game.player1_id else game.player2_name))

        msg = (
            f"<b>🏏 Over {last_ov} (FIRST INNINGS ENDED)</b>\n\n"
            f"<b>{first_batsman} played: {bat_number}  | {first_bowler} bowled: {bowl_number}</b>\n\n"
            f"<b>📊 Score: {innings_score}/{first_innings_wickets}</b>\n"
            f"<b>🎯 Target: {game.target} runs</b>\n\n"
            f"<b>🔄 Innings Changed</b>\n\n"
            f"<b>🏏 {batsman_name}, choose your shot.</b>"
        )
        bat_numbers = game.get_bat_numbers()
        keyboard = []
        row = []
        for num in bat_numbers:
            row.append(bat_btn(game_id, num))
            if len(row) == 3:
                keyboard.append(row)
                row = []
        if row:
            keyboard.append(row)

        await query.edit_message_text(msg, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="HTML")
        return

    # ============ NORMAL MATCH: target chased ============
    if game.innings == 2 and game.score >= game.target:
        game.game_active = False
        winner_id = game.current_batsman
        winner_name = html.escape(str(game.player1_name if winner_id == game.player1_id else game.player2_name))
        await update_wins_losses_realtime(winner_id, winner_name, True)
        if game.bet > 0:
            db = None
            try:
                db = await get_db()
                await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", game.bet * 2, winner_id)
            except Exception:
                pass
            finally:
                if db:
                    await close_db(db)

        margin = abs(game.player1_match_runs - game.player2_match_runs)
        player1_overs = game.get_overs(1)
        player2_overs = game.get_overs(2)
        p1_wickets = game.wickets if game.player1_id == winner_id else game.player2_wickets_taken
        p2_wickets = game.player2_wickets_taken if game.player1_id == winner_id else game.wickets

        summary = (
            f"<b>🏆 MATCH RESULT</b>\n"
            f"━━━━━━━━━━━━━━━━\n"
            f"<b>{game.player1_name} — {game.player1_match_runs}/{p1_wickets} ({player1_overs} ov)</b>\n"
            f"<b>{game.player2_name} — {game.player2_match_runs}/{p2_wickets} ({player2_overs} ov)</b>\n"
            f"━━━━━━━━━━━━━━━━\n"
            f"<b>🏆 {winner_name} won by {margin} runs!</b>\n"
        )
        if game.bet > 0:
            summary += f"<b>🪙 Prize: {game.bet * 2:,}</b>"
        await query.edit_message_text(summary, parse_mode="HTML")
        if game_id in cricket_games:
            cm_mark(game.player1_id, 'match'); cm_mark(getattr(game, 'player2_id', None), 'match')
            del cricket_games[game_id]
        return

    # ============ NORMAL MATCH: 2nd innings out ============
    if game.innings == 2 and game.wickets >= 1:
        game.game_active = False
        winner_id = game.current_bowler
        winner_name = html.escape(str(game.player1_name if winner_id == game.player1_id else game.player2_name))
        await update_wins_losses_realtime(winner_id, winner_name, True)
        if game.bet > 0:
            db = None
            try:
                db = await get_db()
                await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", game.bet * 2, winner_id)
            except Exception:
                pass
            finally:
                if db:
                    await close_db(db)

        runs_left = abs(game.player1_match_runs - game.player2_match_runs)
        player1_overs = game.get_overs(1)
        player2_overs = game.get_overs(2)
        p1_wickets = game.player1_wickets_taken if game.player1_id == winner_id else game.wickets
        p2_wickets = game.wickets if game.player1_id == winner_id else game.player2_wickets_taken

        summary = (
            f"<b>🏆 MATCH RESULT</b>\n"
            f"━━━━━━━━━━━━━━━━\n"
            f"<b>{game.player1_name} — {game.player1_match_runs}/{p1_wickets} ({player1_overs} ov)</b>\n"
            f"<b>{game.player2_name} — {game.player2_match_runs}/{p2_wickets} ({player2_overs} ov)</b>\n"
            f"━━━━━━━━━━━━━━━━\n"
        )
        if game.player1_match_runs == game.player2_match_runs:
            summary += "<b>🤝 It's a Draw!</b>\n"
            if game.bet > 0:
                db = None
                try:
                    db = await get_db()
                    await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", game.bet, game.player1_id)
                    await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", game.bet, game.player2_id)
                except Exception:
                    pass
                finally:
                    if db:
                        await close_db(db)
                summary += f"<b>🪙 Refunded: {game.bet:,} each</b>"
        else:
            summary += f"<b>🏆 {winner_name} won by {runs_left} runs!</b>\n"
            if game.bet > 0:
                summary += f"<b>🪙 Prize: {game.bet * 2:,}</b>"

        await query.edit_message_text(summary, parse_mode="HTML")
        if game_id in cricket_games:
            cm_mark(game.player1_id, 'match'); cm_mark(getattr(game, 'player2_id', None), 'match')
            del cricket_games[game_id]
        return

    # ============ NEXT BALL PROMPT ============
    game.waiting_for = "bat"
    bat_numbers = game.get_bat_numbers()
    keyboard = []
    row = []
    for num in bat_numbers:
        row.append(bat_btn(game_id, num))
        if len(row) == 3:
            keyboard.append(row)
            row = []
    if row:
        keyboard.append(row)

    msg += f"<b>🎮 {current_batsman_name} choose your shot :-</b>"
    try:
        await query.edit_message_text(msg, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="HTML")
    except Exception as e:
        if "Message is not modified" not in str(e):
            if query.message:
                await query.message.reply_text(msg, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="HTML")



async def cricket_bat_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    try:
        await query.answer()
    except Exception:
        pass

    data = query.data
    parts = data.split("_")
    game_id = int(parts[2])
    shot = int(parts[3])

    if game_id not in cricket_games:
        await query.answer("❌ Game expired!", show_alert=True)
        return

    game = cricket_games[game_id]
    user_id = update.effective_user.id
    chat_id = (query.message.chat_id if query.message else None) or (update.effective_chat.id if update.effective_chat else getattr(game, 'chat_id', None))
    manual_board = live_matches.get(chat_id) if 'live_matches' in globals() else None
    manual_active = bool(manual_board and manual_board.get("active"))

    # Debounce / Duplicate Click Protection
    if game.waiting_for == "bowl" and game.pending_bat_number is not None:
        return

    if manual_active:
        actual_batter = manual_board.get("batter_id")
        if not actual_batter:
            actual_batter = user_id
            manual_board["batter_id"] = actual_batter
            manual_board["bowler_id"] = game.player1_id if actual_batter == game.player2_id else game.player2_id

        if user_id != actual_batter:
            await query.answer("❌ Not your turn! You are the bowler.", show_alert=True)
            return

        game.current_batsman = actual_batter
        game.current_bowler = manual_board.get("bowler_id")
        manual_board["batter"] = update.effective_user.first_name
    else:
        if user_id != game.current_batsman:
            await query.answer("❌ Not your turn!", show_alert=True)
            return
        if game.waiting_for != "bat":
            await query.answer("⏳ Wait for your turn!", show_alert=True)
            return

    game.pending_bat_number = shot
    game.waiting_for = "bowl"

    batsman_name = html.escape(str(update.effective_user.first_name or "Batter"))
    bowler_name = html.escape(str(game.player1_name if game.current_bowler == game.player1_id else game.player2_name))

    deliveries = game.get_deliveries()
    keyboard = []
    row = []
    for key, d in deliveries.items():
        row.append(bowl_btn(game_id, key, d["name"]))
        if len(row) == 3:
            keyboard.append(row)
            row = []
    if row:
        keyboard.append(row)

    current_inns = manual_board.get("innings", game.innings) if manual_active else game.innings
    target_val = manual_board.get("target") if manual_active else game.target

    innings_tag = "FIRST INNINGS" if current_inns == 1 else f"TARGET : {target_val}"
    overs_display = game.get_overs(1) if current_inns == 1 else game.get_overs(2)

    text = (
        f"<b>🏏 Over {overs_display} ({innings_tag})</b>\n\n"
        f"<b>🏏 Batter:</b> {batsman_name}\n"
        f"<b>🧤 Bowler:</b> {bowler_name}\n\n"
        f"<b>✅ {batsman_name} has selected a number.</b>\n\n"
        f"<b>🧤 {bowler_name}, it's your turn to bowl.</b>"
    )

    try:
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="HTML")
    except Exception as e:
        if "Message is not modified" not in str(e):
            try:
                if query.message:
                    await query.message.delete()
            except Exception:
                pass
            if chat_id:
                await context.bot.send_message(chat_id=chat_id, text=text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="HTML")


# ============ NUMPUZ GAME ==========
def get_size_for_level(level):
    if level == 1: return 3
    elif level == 2: return 4
    elif level == 3: return 5
    elif level == 4: return 6
    elif level == 5: return 7
    elif level == 6: return 8
    else: return 9

def get_shuffled_board(size):
    max_num = size * size - 1
    numbers = list(range(1, max_num + 1)) + [0]
    random.shuffle(numbers)
    board = []
    for i in range(size):
        row = []
        for j in range(size):
            row.append(numbers[i * size + j])
        board.append(row)
    return board

def is_solvable(board):
    size = len(board)
    flat = []
    for row in board:
        for num in row:
            if num != 0:
                flat.append(num)
    inversions = 0
    for i in range(len(flat)):
        for j in range(i + 1, len(flat)):
            if flat[i] > flat[j]:
                inversions += 1
    if size % 2 == 1:
        return inversions % 2 == 0
    blank_row = 0
    for i in range(size):
        if 0 in board[i]:
            blank_row = size - i
            break
    return (blank_row % 2 == 0) == (inversions % 2 == 1)

def is_win(board):
    size = len(board)
    expected = 1
    for i in range(size):
        for j in range(size):
            if i == size - 1 and j == size - 1:
                if board[i][j] != 0:
                    return False
            else:
                if board[i][j] != expected:
                    return False
                expected += 1
    return True

def get_blank_position(board):
    size = len(board)
    for i in range(size):
        for j in range(size):
            if board[i][j] == 0:
                return i, j
    return None, None

def can_move(board, row, col):
    blank_row, blank_col = get_blank_position(board)
    if blank_row is None:
        return False
    return (abs(row - blank_row) + abs(col - blank_col)) == 1

def move_tile(board, row, col):
    blank_row, blank_col = get_blank_position(board)
    if can_move(board, row, col):
        board[blank_row][blank_col], board[row][col] = board[row][col], board[blank_row][blank_col]
        return True
    return False

def get_board_keyboard(board, level):
    size = len(board)
    keyboard = []
    for i in range(size):
        row = []
        for j in range(size):
            num = board[i][j]
            text = "⬜" if num == 0 else str(num)
            row.append(InlineKeyboardButton(text, callback_data=f"numpuz_{level}_{i}_{j}"))
        keyboard.append(row)
    return InlineKeyboardMarkup(keyboard)

async def numpuz(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
    
    db = await get_db()
    
    # Add columns if not exists
    try:
        await db.execute("ALTER TABLE numpuz_progress ADD COLUMN chat_id BIGINT")
    except:
        pass
    try:
        await db.execute("ALTER TABLE numpuz_progress ADD COLUMN owner_id BIGINT")
    except:
        pass
    
    # 🔥 FIX: Always create new game, ignore existing
    saved = None
    
    if saved and saved['board']:
        level = saved['level']
        board = json.loads(saved['board'])
        owner_id = saved['owner_id']
        
        owner_name = await db.fetchval("SELECT name FROM users WHERE user_id = $1", owner_id)
        owner_name = owner_name if owner_name else "Someone"
        
        keyboard = get_board_keyboard(board, level)
        size = len(board)
        await close_db(db)
        
        await update.message.reply_text(
            f"🧩 NUMBER PUZZLE - LEVEL {level}\n"
            f"🎮 Game started by: {owner_name}\n"
            f"🔒 Only {owner_name} can play this game!\n"
            f"Arrange numbers from 1 to {size*size - 1}\n"
            f"⬜ is the empty space.",
            reply_markup=keyboard
        )
        return
    
    # Create new game for this chat
    level = 1
    size = get_size_for_level(level)
    while True:
        board = get_shuffled_board(size)
        if is_solvable(board):
            break
    
    # Delete any existing game for this user first
    await db.execute("DELETE FROM numpuz_progress WHERE user_id = $1", user_id)
    
    await db.execute("""
        INSERT INTO numpuz_progress (user_id, level, board, moves, chat_id, owner_id) 
        VALUES ($1, $2, $3, $4, $5, $6)
    """, user_id, level, json.dumps(board), 0, chat_id, user_id)
    
    await close_db(db)
    
    keyboard = get_board_keyboard(board, level)
    await update.message.reply_text(
        f"🧩 NUMBER PUZZLE - LEVEL {level}\n"
        f"👑 Game started by: {update.effective_user.first_name}\n"
        f"🔒 Only you can play this game!\n"
        f"Arrange numbers from 1 to {size*size - 1}\n"
        f"⬜ is the empty space. Click adjacent tiles to move.",
        reply_markup=keyboard
    )

async def numpuz_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    data = query.data
    
    if not data.startswith("numpuz_"):
        return
    
    parts = data.split("_")
    level = int(parts[1])
    row = int(parts[2])
    col = int(parts[3])
    
    db = await get_db()
    
    # Get game for this user
    saved = await db.fetchrow("SELECT level, board, moves, owner_id FROM numpuz_progress WHERE user_id = $1", user_id)
    
    if not saved:
        await query.answer("No active game! Use /numpuz", show_alert=True)
        await close_db(db)
        return
    
    db_level, board_json, moves, owner_id = saved['level'], saved['board'], saved['moves'], saved['owner_id']
    
    if owner_id != user_id:
        await query.answer("❌ This is not your game!", show_alert=True)
        await close_db(db)
        return
    
    board = json.loads(board_json)
    
    if db_level != level:
        await query.answer("Invalid move!", show_alert=True)
        await close_db(db)
        return
    
    if move_tile(board, row, col):
        moves += 1
        
        if is_win(board):
            next_level = db_level + 1
            next_size = get_size_for_level(next_level)
            
            while True:
                new_board = get_shuffled_board(next_size)
                if is_solvable(new_board):
                    break
            
            await db.execute("UPDATE numpuz_progress SET level = $1, board = $2, moves = $3, owner_id = $4 WHERE user_id = $5",
                             next_level, json.dumps(new_board), 0, user_id, user_id)
            await close_db(db)
            
            keyboard = get_board_keyboard(new_board, next_level)
            await query.edit_message_text(
                f"🎉 LEVEL {db_level} COMPLETE! 🎉\n\n"
                f"📊 Moves taken: {moves}\n"
                f"✨ Moving to LEVEL {next_level}!",
                reply_markup=keyboard
            )
            return
        
        await db.execute("UPDATE numpuz_progress SET board = $1, moves = $2 WHERE user_id = $3",
                         json.dumps(board), moves, user_id)
        await close_db(db)
        
        keyboard = get_board_keyboard(board, db_level)
        await query.edit_message_text(
            f"🧩 NUMBER PUZZLE - LEVEL {db_level}\n"
            f"📊 Moves: {moves}",
            reply_markup=keyboard
        )
    else:
        await close_db(db)
        await query.answer("Invalid move! Click tile adjacent to ⬜", show_alert=True)

# ============ TIC TAC TOE ==========
ttt_games = {}
ttt_lobby = {}
ttt_next_id = 1

class TicTacToe:
    def __init__(self, game_id, player1_id, player1_name, player2_name, bet, chat_id):
        self.game_id = game_id
        self.player1_id = player1_id
        self.player1_name = player1_name
        self.player2_id = None
        self.player2_name = player2_name
        self.bet = bet
        self.chat_id = chat_id
        self.board = ['⬜', '⬜', '⬜', '⬜', '⬜', '⬜', '⬜', '⬜', '⬜']
        self.current_turn = player1_id
        self.game_active = False
        self.winner = None
    
    def make_move(self, position, user_id):
        if not self.game_active:
            return False, "Game not active"
        if user_id != self.current_turn:
            return False, "Not your turn!"
        if self.board[position] != '⬜':
            return False, "Position taken!"
        
        symbol = '❌' if user_id == self.player1_id else '⭕'
        self.board[position] = symbol
        
        wins = [(0,1,2), (3,4,5), (6,7,8), (0,3,6), (1,4,7), (2,5,8), (0,4,8), (2,4,6)]
        for a,b,c in wins:
            if self.board[a] == symbol and self.board[b] == symbol and self.board[c] == symbol:
                self.winner = user_id
                self.game_active = False
                return True, "win"
        
        if all(cell != '⬜' for cell in self.board):
            self.game_active = False
            return True, "draw"
        
        self.current_turn = self.player2_id if user_id == self.player1_id else self.player1_id
        return True, "continue"
    
    def get_keyboard(self):
        keyboard = []
        row = []
        for i in range(9):
            row.append(InlineKeyboardButton(self.board[i], callback_data=f"ttt_{self.game_id}_{i}"))
            if len(row) == 3:
                keyboard.append(row)
                row = []
        return InlineKeyboardMarkup(keyboard)

async def ttt(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    user_name = update.effective_user.first_name
    chat_id = update.message.chat.id
    
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
    
    args = context.args
    bet = 0
    if args:
        try:
            bet = int(args[0])
            if bet < 100:
                await update.message.reply_text("❌ Minimum bet 100 credits!")
                return
        except:
            await update.message.reply_text("❌ Invalid bet!")
            return
    
    if bet > 0:
        db = await get_db()
        balance = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
        await close_db(db)
        if balance < bet:
            await update.message.reply_text(f"❌ Need {bet:,} credits!")
            return
    
    global ttt_next_id
    game_id = ttt_next_id
    ttt_next_id += 1
    
    ttt_lobby[game_id] = {"creator_id": user_id, "creator_name": user_name, "bet": bet, "chat_id": chat_id}
    bet_text = f"🪙 Bet: {bet:,} | Prize: {bet*2:,}" if bet > 0 else "🎮 Normal Game"
    await update.message.reply_text(
        f"🎯 TIC TAC TOE\n\n👑 {user_name} (❌)\n{bet_text}\n\n⚡ Waiting for opponent...",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔵 JOIN", callback_data=f"ttt_join_{game_id}")]])
    )

async def ttt_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = update.effective_user.id
    user_name = update.effective_user.first_name
    data = query.data

    # 🔥 JOIN HANDLER
    if data.startswith("ttt_join_"):
        game_id = int(data.split("_")[2])

        # 🔥 Check if game already started (race condition)
        if game_id in ttt_games:
            await query.answer("⏳ Game already started!", show_alert=True)
            return

        if game_id not in ttt_lobby:
            await query.answer("❌ Lobby expired!", show_alert=True)
            return

        lobby = ttt_lobby[game_id]
        creator_id = lobby["creator_id"]
        creator_name = lobby["creator_name"]
        bet = lobby["bet"]
        chat_id = lobby["chat_id"]

        if creator_id == user_id:
            await query.answer("Can't join own game!", show_alert=True)
            return

        if bet > 0:
            db = await get_db()
            balance = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
            if balance is None:
                await query.answer("❌ Send /start first!", show_alert=True)
                await close_db(db)
                return
            if balance < bet:
                await query.answer(f"❌ Need {bet:,} credits!", show_alert=True)
                await close_db(db)
                return
            await db.execute("UPDATE users SET balance = balance - $1 WHERE user_id = $2", bet, creator_id)
            await db.execute("UPDATE users SET balance = balance - $1 WHERE user_id = $2", bet, user_id)
            await close_db(db)

        # 🔥 Double-check race condition
        if game_id in ttt_games:
            if bet > 0:
                db = await get_db()
                await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", bet, user_id)
                await close_db(db)
            await query.answer("⏳ Game already started!", show_alert=True)
            return

        game = TicTacToe(game_id, creator_id, creator_name, user_name, bet, chat_id)
        game.player2_id = user_id
        game.game_active = True
        ttt_games[game_id] = game

        if game_id in ttt_lobby:
            del ttt_lobby[game_id]

        bet_text = f"🪙 Bet: {bet:,} | Prize: {bet*2:,}" if bet > 0 else "🎮 Normal Game"
        await query.edit_message_text(
            f"🎯 TIC TAC TOE\n❌ {creator_name} vs ⭕ {user_name}\n{bet_text}\n🎯 {creator_name}'s Turn",
            reply_markup=game.get_keyboard()
        )
        return

    # 🔥 GAME MOVE HANDLER
    if data.startswith("ttt_"):
        parts = data.split("_")
        game_id = int(parts[1])
        pos = int(parts[2])

        if game_id not in ttt_games:
            await query.answer("Game not found!", show_alert=True)
            return

        game = ttt_games[game_id]

        # 🔥 Check if user is player
        if user_id != game.player1_id and user_id != game.player2_id:
            await query.answer("❌ Not your game!", show_alert=True)
            return

        # 🔥 Check if it's user's turn
        if user_id != game.current_turn:
            await query.answer("❌ Not your turn!", show_alert=True)
            return

        result, msg = game.make_move(pos, user_id)
        if not result:
            await query.answer(msg, show_alert=True)
            return

        if msg == "win":
            winner_id = game.winner
            winner_name = game.player1_name if winner_id == game.player1_id else game.player2_name

            if game.bet > 0:
                db = await get_db()
                current_bal = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", winner_id)
                new_bal = current_bal + (game.bet * 2)
                await db.execute("UPDATE users SET balance = $1 WHERE user_id = $2", new_bal, winner_id)
                await close_db(db)
                result_text = f"🏆 WINNER: {winner_name.upper()} 🏆\n🪙 +{game.bet*2:,} credits"
            else:
                result_text = f"🏆 WINNER: {winner_name.upper()} 🏆"

            await query.edit_message_text(
                f"🎯 TIC TAC TOE\n\n❌ {game.player1_name} vs ⭕ {game.player2_name}\n\n{result_text}",
                reply_markup=game.get_keyboard()
            )
            cm_mark(game.player1_id, 'game', 'ttt'); cm_mark(game.player2_id, 'game', 'ttt')
            del ttt_games[game_id]
            return

        elif msg == "draw":
            if game.bet > 0:
                db = await get_db()
                await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", game.bet, game.player1_id)
                await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", game.bet, game.player2_id)
                await close_db(db)

            await query.edit_message_text(
                f"🎯 TIC TAC TOE\n\n❌ {game.player1_name} vs ⭕ {game.player2_name}\n\n🤝 DRAW 🤝",
                reply_markup=game.get_keyboard()
            )
            cm_mark(game.player1_id, 'game', 'ttt'); cm_mark(game.player2_id, 'game', 'ttt')
            del ttt_games[game_id]
            return

        else:
            turn_name = game.player1_name if game.current_turn == game.player1_id else game.player2_name
            turn_symbol = "❌" if game.current_turn == game.player1_id else "⭕"
            bet_text = f"🪙 Bet: {game.bet:,} | Prize: {game.bet*2:,}" if game.bet > 0 else "🎮 Normal Game"
            await query.edit_message_text(
                f"🎯 TIC TAC TOE\n❌ {game.player1_name} vs ⭕ {game.player2_name}\n{bet_text}\n🎯 {turn_name}'s Turn ({turn_symbol})",
                reply_markup=game.get_keyboard()
            )

# ============ RPS GAME ==========
rps_games = {}
rps_lobby = {}
rps_next_id = 1

class RPSGame:
    def __init__(self, game_id, player1_id, player1_name, bet, chat_id):
        self.game_id = game_id
        self.player1_id = player1_id
        self.player1_name = player1_name
        self.player2_id = None
        self.player2_name = None
        self.bet = bet
        self.chat_id = chat_id
        self.player1_choice = None
        self.player2_choice = None
        self.game_active = False
        self.waiting_for = player1_id
    
    def check_winner(self):
        if self.player1_choice == self.player2_choice:
            return "draw"
        if (self.player1_choice == "rock" and self.player2_choice == "scissors") or \
           (self.player1_choice == "paper" and self.player2_choice == "rock") or \
           (self.player1_choice == "scissors" and self.player2_choice == "paper"):
            return self.player1_id
        return self.player2_id
    
    def get_result_text(self):
        p1_emoji = {"rock": "✊", "paper": "📄", "scissors": "✂️"}[self.player1_choice]
        p2_emoji = {"rock": "✊", "paper": "📄", "scissors": "✂️"}[self.player2_choice]
        winner = self.check_winner()
        if winner == "draw":
            return f"{p1_emoji} {self.player1_name}: {self.player1_choice.upper()}\n{p2_emoji} {self.player2_name}: {self.player2_choice.upper()}\n\n🤝 DRAW! 🤝"
        else:
            winner_name = self.player1_name if winner == self.player1_id else self.player2_name
            return f"{p1_emoji} {self.player1_name}: {self.player1_choice.upper()}\n{p2_emoji} {self.player2_name}: {self.player2_choice.upper()}\n\n🏆 WINNER: {winner_name.upper()} 🏆"

async def rps(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    user_name = update.effective_user.first_name
    chat_id = update.message.chat.id
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
    args = context.args
    bet = 0
    if args:
        try:
            bet = int(args[0])
            if bet < 100:
                await update.message.reply_text("❌ Minimum bet 100 credits!")
                return
        except:
            await update.message.reply_text("❌ Invalid bet!")
            return
    if bet > 0:
        db = await get_db()
        balance = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
        await close_db(db)
        if balance < bet:
            await update.message.reply_text(f"❌ Need {bet:,} credits!")
            return
    global rps_next_id
    game_id = rps_next_id
    rps_next_id += 1
    rps_lobby[game_id] = {"creator_id": user_id, "creator_name": user_name, "bet": bet, "chat_id": chat_id}
    bet_text = f"🪙 Bet: {bet:,} | Prize: {bet*2:,}" if bet > 0 else "🎮 Free Play"
    await update.message.reply_text(f"✊ ROCK PAPER SCISSORS\n\n👑 Host: {user_name}\n{bet_text}\n\n⚡ Waiting for opponent...", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔵 JOIN", callback_data=f"rps_join_{game_id}")]]))

async def rps_join_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = update.effective_user.id
    user_name = update.effective_user.first_name
    data = query.data

    if data.startswith("rps_join_"):
        game_id = int(data.split("_")[2])

        # 🔥 Check if game already started (race condition)
        if game_id in rps_games:
            await query.answer("⏳ Game already started!", show_alert=True)
            return

        if game_id not in rps_lobby:
            await query.answer("❌ Lobby expired!", show_alert=True)
            return

        lobby = rps_lobby[game_id]
        creator_id = lobby["creator_id"]
        creator_name = lobby["creator_name"]
        bet = lobby["bet"]
        chat_id = lobby["chat_id"]

        if creator_id == user_id:
            await query.answer("Can't join own game!", show_alert=True)
            return

        if bet > 0:
            db = await get_db()
            balance = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)

            if balance is None:
                await query.answer("❌ Send /start first!", show_alert=True)
                await close_db(db)
                return

            if balance < bet:
                await query.answer(f"❌ Need {bet} credits!", show_alert=True)
                await close_db(db)
                return

            await db.execute("UPDATE users SET balance = balance - $1 WHERE user_id = $2", bet, creator_id)
            await db.execute("UPDATE users SET balance = balance - $1 WHERE user_id = $2", bet, user_id)
            await close_db(db)

        # 🔥 Double-check race condition after DB operations
        if game_id in rps_games:
            if bet > 0:
                db = await get_db()
                await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", bet, user_id)
                await close_db(db)
            await query.answer("⏳ Game already started!", show_alert=True)
            return

        game = RPSGame(game_id, creator_id, creator_name, bet, chat_id)
        game.player2_id = user_id
        game.player2_name = user_name
        game.game_active = True
        rps_games[game_id] = game

        if game_id in rps_lobby:
            del rps_lobby[game_id]

        keyboard = [
            [InlineKeyboardButton("✊ ROCK", callback_data=f"rps_move_{game_id}_rock")],
            [InlineKeyboardButton("📄 PAPER", callback_data=f"rps_move_{game_id}_paper")],
            [InlineKeyboardButton("✂️ SCISSORS", callback_data=f"rps_move_{game_id}_scissors")]
        ]

        bet_text = f"🪙 Bet: {bet:,} | Prize: {bet*2:,}" if bet > 0 else "🎮 Free Play"

        await query.edit_message_text(
            f"✊ RPS\n\n{creator_name} vs {user_name}\n{bet_text}\n🎯 {creator_name}'s turn!",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )

async def rps_move_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = update.effective_user.id
    data = query.data
    parts = data.split("_")
    game_id = int(parts[2])
    choice = parts[3]
    if game_id not in rps_games:
        await query.edit_message_text("❌ Game not found!")
        return
    game = rps_games[game_id]
    if user_id != game.waiting_for:
        await query.answer("Not your turn!", show_alert=True)
        return
    if user_id == game.player1_id:
        game.player1_choice = choice
        game.waiting_for = game.player2_id
        keyboard = [
            [InlineKeyboardButton("✊ ROCK", callback_data=f"rps_move_{game_id}_rock")],
            [InlineKeyboardButton("📄 PAPER", callback_data=f"rps_move_{game_id}_paper")],
            [InlineKeyboardButton("✂️ SCISSORS", callback_data=f"rps_move_{game_id}_scissors")]
        ]
        bet_text = f"🪙 Bet: {game.bet:,} | Prize: {game.bet*2:,}" if game.bet > 0 else "🎮 Free Play"
        await query.edit_message_text(f"✊ RPS\n\n{game.player1_name} vs {game.player2_name}\n{bet_text}\n✅ {game.player1_name} chose!\n🎯 {game.player2_name}'s turn!", reply_markup=InlineKeyboardMarkup(keyboard))
    else:
        game.player2_choice = choice
        game.waiting_for = None
        game.game_active = False
        result_text = game.get_result_text()
        winner = game.check_winner()
        if game.bet > 0 and winner != "draw":
            db = await get_db()
            await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", game.bet*2, winner)
            await close_db(db)
            winner_name = game.player1_name if winner == game.player1_id else game.player2_name
            result_text += f"\n\n🪙 Prize: {game.bet*2:,} credits\n🏆 {winner_name} +{game.bet*2:,}"
        elif game.bet > 0 and winner == "draw":
            db = await get_db()
            await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", game.bet, game.player1_id)
            await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", game.bet, game.player2_id)
            await close_db(db)
            result_text += f"\n\n🪙 Money returned: {game.bet:,} each"
        await query.edit_message_text(f"✊ RPS\n\n{result_text}")
        cm_mark(game.player1_id, 'game', 'rps'); cm_mark(game.player2_id, 'game', 'rps')
        del rps_games[game_id]

async def rps_none_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer("Game Over!", show_alert=True)

# ============ ADD MATCH ==========
async def addmatch(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("❌ Admin only!")
        return

    args = context.args

    if len(args) < 3:
        await update.message.reply_text(
            "❌ Usage:\n"
            "/addmatch TEAM1 vs TEAM2 YYYY-MM-DD\n"
            "/addmatch TEAM1 TEAM2 YYYY-MM-DD\n\n"
            "Example:\n"
            "/addmatch Sri Lanka vs India 2026-08-15\n"
            "/addmatch India A Afghanistan B 2026-08-15"
        )
        return

    # 🔥 LAST ARG = DATE
    date = args[-1]

    # Date validate karo (YYYY-MM-DD)
    try:
        datetime.strptime(date, "%Y-%m-%d")
    except:
        await update.message.reply_text(
            "❌ Invalid date format!\n"
            "Use: YYYY-MM-DD (Example: 2026-08-15)"
        )
        return

    # 🔥 TEAMS PART (date ke pehle tak)
    teams_part = args[:-1]

    # 🔥 "vs" DHUNDHO (case insensitive)
    vs_index = None
    for i, word in enumerate(teams_part):
        if word.lower() == "vs":
            vs_index = i
            break

    if vs_index is not None:
        # ✅ "vs" mila — usse split karo
        team1 = " ".join(teams_part[:vs_index]).strip()
        team2 = " ".join(teams_part[vs_index + 1:]).strip()
    else:
        # 🔥 "vs" NAHI mila — aadhe mein split karo
        if len(teams_part) < 2:
            await update.message.reply_text(
                "❌ Both team names required!\n\n"
                "Example:\n"
                "/addmatch Sri Lanka vs India 2026-08-15\n"
                "/addmatch India A Afghanistan B 2026-08-15"
            )
            return
        
        # Middle point pe split
        mid = len(teams_part) // 2
        team1 = " ".join(teams_part[:mid]).strip()
        team2 = " ".join(teams_part[mid:]).strip()

    if not team1 or not team2:
        await update.message.reply_text(
            "❌ Both team names required!\n\n"
            "Example:\n"
            "/addmatch Sri Lanka vs India 2026-08-15"
        )
        return

    db = await get_db()

    await db.execute(
        """
        INSERT INTO matches
        (team1, team2, date, status, locked)
        VALUES ($1, $2, $3, 'upcoming', 0)
        """,
        team1,
        team2,
        date
    )

    await close_db(db)

    await update.message.reply_text(
        f"✅ MATCH ADDED!\n\n"
        f"🏏 {team1} vs {team2}\n"
        f"📅 {date}\n"
        f"🔓 Status: OPEN"
    )

# ============ DELETE MATCH (Auto Refund) ==========
async def deletematch(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("❌ Admin only!")
        return

    args = context.args

    if len(args) < 3:
        await update.message.reply_text(
            "❌ Usage: /deletematch TEAM1 vs TEAM2\n\n"
            "Example:\n"
            "/deletematch India vs Afghanistan\n\n"
            "Multi-word teams:\n"
            "/deletematch Front Man vs Recruiter"
        )
        return

    # Find "vs"
    try:
        vs_index = next(
            i for i, arg in enumerate(args)
            if arg.lower() == "vs"
        )
    except StopIteration:
        await update.message.reply_text(
            '❌ Use "vs" between the teams!\n\n'
            "Example:\n"
            "/deletematch Front Man vs Recruiter"
        )
        return

    if vs_index == 0 or vs_index == len(args) - 1:
        await update.message.reply_text(
            "❌ Invalid format!\n\n"
            "Example:\n"
            "/deletematch Front Man vs Recruiter"
        )
        return

    # Full team names
    team1 = " ".join(args[:vs_index]).strip()
    team2 = " ".join(args[vs_index + 1:]).strip()

    if not team1 or not team2:
        await update.message.reply_text(
            "❌ Both team names are required!"
        )
        return

    db = await get_db()

    try:
        # =====================================================
        # FIND MATCH - CASE INSENSITIVE + TRIM
        # =====================================================

        match = await db.fetchrow(
            """
            SELECT id, team1, team2
            FROM matches
            WHERE (
                TRIM(LOWER(team1)) = TRIM(LOWER($1))
                AND
                TRIM(LOWER(team2)) = TRIM(LOWER($2))
            )
            OR (
                TRIM(LOWER(team1)) = TRIM(LOWER($2))
                AND
                TRIM(LOWER(team2)) = TRIM(LOWER($1))
            )
            """,
            team1,
            team2
        )

        if not match:
            await update.message.reply_text(
                f"❌ Match {team1} vs {team2} not found!"
            )
            return

        # =====================================================
        # GET ALL BETS
        # =====================================================

        bets = await db.fetch(
            """
            SELECT user_id, amount
            FROM bets
            WHERE match_id = $1
            """,
            match["id"]
        )

        refund_count = 0
        refund_total = 0

        # =====================================================
        # REFUND ALL BETS
        # =====================================================

        for bet in bets:
            user_id = bet["user_id"]
            amount = bet["amount"]

            await db.execute(
                """
                UPDATE users
                SET balance = balance + $1
                WHERE user_id = $2
                """,
                amount,
                user_id
            )

            refund_count += 1
            refund_total += amount

        # =====================================================
        # DELETE BETS
        # =====================================================

        await db.execute(
            "DELETE FROM bets WHERE match_id = $1",
            match["id"]
        )

        # =====================================================
        # DELETE MATCH
        # =====================================================

        await db.execute(
            "DELETE FROM matches WHERE id = $1",
            match["id"]
        )

        # =====================================================
        # SUCCESS MESSAGE
        # =====================================================

        await update.message.reply_text(
            f"🗑️ *MATCH DELETED + REFUNDED!*\n\n"
            f"🏏 {match['team1']} vs {match['team2']}\n"
            f"👥 Refunded: {refund_count} users\n"
            f"🪙 Total refund: {refund_total:,} credits",
            parse_mode="Markdown"
        )

    except Exception as e:
        print(f"❌ DELETEMATCH ERROR: {e}")

        await update.message.reply_text(
            "❌ Something went wrong while deleting the match."
        )

    finally:
        await close_db(db)

# ============ LOCK MATCH ============
async def lockmatch(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("❌ Admin only!")
        return

    if not context.args:
        await update.message.reply_text(
            "❌ Usage:\n"
            "/lockmatch TEAM1 vs TEAM2\n\n"
            "Example:\n"
            "/lockmatch India vs Afghanistan"
        )
        return

    # Full command after /lockmatch
    text = " ".join(context.args).strip()

    # Find "vs" / "VS" / "Vs"
    parts = re.split(r"\s+vs\s+", text, flags=re.IGNORECASE)

    if len(parts) != 2:
        await update.message.reply_text(
            "❌ Wrong format!\n\n"
            "Use:\n"
            "/lockmatch India vs Afghanistan"
        )
        return

    team1 = parts[0].strip()
    team2 = parts[1].strip()

    if not team1 or not team2:
        await update.message.reply_text(
            "❌ Both team names are required!\n\n"
            "Example:\n"
            "/lockmatch India vs Afghanistan"
        )
        return

    db = await get_db()

    try:
        # 🔥 CASE + EXTRA SPACE INSENSITIVE SEARCH
        match = await db.fetchrow("""
            SELECT id, team1, team2, locked
            FROM matches
            WHERE TRIM(LOWER(team1)) = TRIM(LOWER($1))
              AND TRIM(LOWER(team2)) = TRIM(LOWER($2))
        """, team1, team2)

        # 🔄 Also check reverse order
        if not match:
            match = await db.fetchrow("""
                SELECT id, team1, team2, locked
                FROM matches
                WHERE TRIM(LOWER(team1)) = TRIM(LOWER($1))
                  AND TRIM(LOWER(team2)) = TRIM(LOWER($2))
            """, team2, team1)

        if not match:
            await update.message.reply_text(
                f"❌ Match not found!\n\n"
                f"🔎 Searched:\n"
                f"🏏 {team1} vs {team2}"
            )
            return

        if match["locked"]:
            await update.message.reply_text(
                "⚠️ Match is already *LOCKED*!",
                parse_mode="Markdown"
            )
            return

        # 🔒 LOCK MATCH
        await db.execute(
            "UPDATE matches SET locked = 1 WHERE id = $1",
            match["id"]
        )

        # 📊 TOTAL BETS
        total = await db.fetchval(
            """
            SELECT COALESCE(SUM(amount), 0)
            FROM bets
            WHERE match_id = $1
            """,
            match["id"]
        )

        count = await db.fetchval(
            """
            SELECT COUNT(*)
            FROM bets
            WHERE match_id = $1
            """,
            match["id"]
        )

        await update.message.reply_text(
            f"🔒 *MATCH LOCKED!*\n\n"
            f"🏏 {match['team1']} vs {match['team2']}\n"
            f"📊 Bets: {count}\n"
            f"🪙 Pool: {total:,} 🪙\n"
            f"❌ No more bets accepted!",
            parse_mode="Markdown"
        )

    except Exception as e:
        print(f"❌ LOCKMATCH ERROR: {e}")
        await update.message.reply_text(
            f"❌ Error locking match!\n\n`{str(e)}`",
            parse_mode="Markdown"
        )

    finally:
        await close_db(db)

# ============ UNLOCKMATCH COMMAND (ADMIN) ============
async def unlockmatch(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("❌ Admin only!")
        return

    if not context.args:
        await update.message.reply_text(
            "❌ Usage:\n"
            "/unlockmatch TEAM1 vs TEAM2\n\n"
            "Example:\n"
            "/unlockmatch India vs Afghanistan"
        )
        return

    text = " ".join(context.args).strip()

    # Handle: vs / VS / Vs + extra spaces
    parts = re.split(r"\s+vs\s+", text, flags=re.IGNORECASE)

    if len(parts) != 2:
        await update.message.reply_text(
            "❌ Wrong format!\n\n"
            "Use:\n"
            "/unlockmatch India vs Afghanistan"
        )
        return

    team1 = parts[0].strip()
    team2 = parts[1].strip()

    if not team1 or not team2:
        await update.message.reply_text(
            "❌ Both team names are required!"
        )
        return

    db = await get_db()

    try:
        match = await db.fetchrow(
            """
            SELECT id, team1, team2, locked
            FROM matches
            WHERE TRIM(LOWER(team1)) = TRIM(LOWER($1))
              AND TRIM(LOWER(team2)) = TRIM(LOWER($2))
            """,
            team1,
            team2
        )

        if not match:
            await update.message.reply_text(
                f"❌ Match not found!\n\n"
                f"🔎 Searched:\n"
                f"🏏 {team1} vs {team2}"
            )
            return

        if match["locked"] == 0:
            await update.message.reply_text(
                "⚠️ Match is already UNLOCKED!"
            )
            return

        await db.execute(
            "UPDATE matches SET locked = 0 WHERE id = $1",
            match["id"]
        )

        total = await db.fetchval(
            """
            SELECT COALESCE(SUM(amount), 0)
            FROM bets
            WHERE match_id = $1
            """,
            match["id"]
        )

        count = await db.fetchval(
            """
            SELECT COUNT(*)
            FROM bets
            WHERE match_id = $1
            """,
            match["id"]
        )

        await update.message.reply_text(
            f"🔓 MATCH UNLOCKED!\n\n"
            f"🏏 {match['team1']} vs {match['team2']}\n"
            f"📊 Current Bets: {count}\n"
            f"🪙 Current Pool: {total:,} 🪙\n"
            f"✅ New bets are now accepted again!"
        )

    except Exception as e:
        print(f"❌ UNLOCKMATCH ERROR: {e}")
        await update.message.reply_text(
            f"❌ Error unlocking match!\n\n{e}"
        )

    finally:
        await close_db(db)

async def result(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("❌ Admin only!")
        return

    args = context.args

    if len(args) < 4:
        await update.message.reply_text(
            "❌ Usage: /result TEAM1 vs TEAM2 WINNER\n"
            "Example: /result India vs Afghanistan India\n\n"
            "Multi-word teams also supported:\n"
            "/result Front Man vs Recruiter Front Man"
        )
        return

    # Find "vs"
    try:
        vs_index = next(
            i for i, arg in enumerate(args)
            if arg.lower() == "vs"
        )
    except StopIteration:
        await update.message.reply_text(
            '❌ Use "vs" between the teams!\n\n'
            "Example:\n"
            "/result India vs Afghanistan India"
        )
        return

    if vs_index == 0 or vs_index == len(args) - 1:
        await update.message.reply_text(
            "❌ Invalid format!\n\n"
            "Example:\n"
            "/result India vs Afghanistan India"
        )
        return

    team1 = " ".join(args[:vs_index]).strip()
    after_vs = " ".join(args[vs_index + 1:]).strip()

    if not after_vs:
        await update.message.reply_text("❌ Team 2 and winner are required!")
        return

    db = await get_db()

    try:
        # =====================================================
        # FIND MATCH
        # =====================================================

        matches = await db.fetch(
            """
            SELECT id, team1, team2, locked
            FROM matches
            WHERE TRIM(LOWER(team1)) = TRIM(LOWER($1))
            """,
            team1
        )

        match = None
        winner = None
        team2 = None

        for m in matches:
            db_team2 = m["team2"].strip()
            remaining = after_vs.strip()

            if remaining.lower().startswith(db_team2.lower()):
                possible_winner = remaining[len(db_team2):].strip()

                if possible_winner.lower() == team1.lower():
                    match = m
                    team2 = db_team2
                    winner = team1
                    break

                if possible_winner.lower() == db_team2.lower():
                    match = m
                    team2 = db_team2
                    winner = db_team2
                    break

            if remaining.lower().endswith(db_team2.lower()):
                possible_winner = remaining[:-len(db_team2)].strip()

                if possible_winner.lower() == team1.lower():
                    match = m
                    team2 = db_team2
                    winner = team1
                    break

        if not match:
            words = args[vs_index + 1:]

            for split in range(1, len(words)):
                possible_team2 = " ".join(words[:split]).strip()
                possible_winner = " ".join(words[split:]).strip()

                found = await db.fetchrow(
                    """
                    SELECT id, team1, team2, locked
                    FROM matches
                    WHERE (
                        TRIM(LOWER(team1)) = TRIM(LOWER($1))
                        AND TRIM(LOWER(team2)) = TRIM(LOWER($2))
                    )
                    OR (
                        TRIM(LOWER(team1)) = TRIM(LOWER($2))
                        AND TRIM(LOWER(team2)) = TRIM(LOWER($1))
                    )
                    """,
                    team1,
                    possible_team2
                )

                if found:
                    if possible_winner.lower() in (
                        found["team1"].lower(),
                        found["team2"].lower()
                    ):
                        match = found
                        winner = possible_winner
                        team2 = possible_team2
                        break

        if not match:
            await update.message.reply_text(
                f"❌ Match {team1} vs {after_vs} not found!"
            )
            return

        # =====================================================
        # CHECK WINNER
        # =====================================================

        if winner.lower() not in (
            match["team1"].lower(),
            match["team2"].lower()
        ):
            await update.message.reply_text(
                f'❌ Winner must be "{match["team1"]}" '
                f'or "{match["team2"]}"!'
            )
            return

        if winner.lower() == match["team1"].lower():
            winner = match["team1"]
        else:
            winner = match["team2"]

        # =====================================================
        # 🔥 PREVENT DOUBLE RESULT
        # =====================================================

        result_declared = await db.fetchval(
            "SELECT id FROM matches WHERE id = $1 AND locked = 1",
            match["id"]
        )

        if not result_declared:
            await update.message.reply_text(
                "⚠️ Match is not locked yet! Lock it before declaring result."
            )
            return

        # =====================================================
        # GET ALL BETS
        # =====================================================

        bets = await db.fetch(
            """
            SELECT user_id, amount, team
            FROM bets
            WHERE match_id = $1
            """,
            match["id"]
        )

        winners_count = 0
        losers_count = 0
        total_paid = 0

        for bet in bets:
            user_id = bet["user_id"]
            amount = bet["amount"]
            bet_team = bet["team"]

            user = await db.fetchrow(
                """
                SELECT balance, won, total, points
                FROM users
                WHERE user_id = $1
                """,
                user_id
            )

            if not user:
                continue

            # ---------------- WINNING BET ----------------
            if bet_team.strip().lower() == winner.strip().lower():
                win_amount = amount * 2

                new_balance = user["balance"] + win_amount
                new_won = user["won"] + 1
                new_total = user["total"] + 1
                new_points = user["points"] + 10

                await db.execute(
                    """
                    UPDATE users
                    SET balance = $1,
                        won = $2,
                        total = $3,
                        points = $4
                    WHERE user_id = $5
                    """,
                    new_balance,
                    new_won,
                    new_total,
                    new_points,
                    user_id
                )

                total_paid += win_amount
                try:
                    await db.execute("INSERT INTO bet_log (user_id, team1, team2, bet_team, amount, payout, won) VALUES ($1,$2,$3,$4,$5,$6,1)", user_id, match["team1"], match["team2"], bet_team, amount, win_amount)
                except Exception as _e:
                    print(f"bet_log error: {_e}")
                winners_count += 1

            # ---------------- LOSING BET ----------------
            else:
                new_total = user["total"] + 1
                new_points = user["points"] - 5

                await db.execute(
                    """
                    UPDATE users
                    SET total = $1,
                        points = $2
                    WHERE user_id = $3
                    """,
                    new_total,
                    new_points,
                    user_id
                )

                losers_count += 1
                try:
                    await db.execute("INSERT INTO bet_log (user_id, team1, team2, bet_team, amount, payout, won) VALUES ($1,$2,$3,$4,$5,0,0)", user_id, match["team1"], match["team2"], bet_team, amount)
                except Exception as _e:
                    print(f"bet_log error: {_e}")

        # =====================================================
        # DELETE BETS + MATCH
        # =====================================================

        await db.execute(
            "DELETE FROM bets WHERE match_id = $1",
            match["id"]
        )

        await db.execute(
            "DELETE FROM matches WHERE id = $1",
            match["id"]
        )

        # =====================================================
        # RESULT MESSAGE
        # =====================================================

        await update.message.reply_text(
            f"📢 *MATCH RESULT!*\n\n"
            f"🏏 *{match['team1']}* vs *{match['team2']}*\n"
            f"🏆 *WINNER:* {winner.upper()}\n\n"
            f"✅ *WINNERS (+10 pts):* {winners_count} users\n"
            f"❌ *LOSERS (-5 pts):* {losers_count} users\n\n"
            f"🪙 *TOTAL PAYOUT:* {total_paid:,} 🪙",
            parse_mode="Markdown"
        )

    except Exception as e:
        import traceback
        traceback.print_exc()
        print(f"❌ RESULT ERROR: {e}")

        try:
            await update.message.reply_text(
                "❌ Something went wrong while processing the result."
            )
        except:
            pass

    finally:
        try:
            await close_db(db)
        except:
            pass

async def add(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        return  # ❌ SIRF CHUP RAHEGA, KUCH NAHI BOLEGA
    
    if not update.message.reply_to_message:
        return  # ❌ SIRF CHUP RAHEGA
    
    args = context.args
    if len(args) < 1:
        return  # ❌ SIRF CHUP RAHEGA
    
    try:
        amount = int(args[0])
    except:
        return
    
    target = update.message.reply_to_message.from_user
    
    db = await get_db()
    old = await db.fetchrow("SELECT balance, name FROM users WHERE user_id = $1", target.id)
    if not old:
        await update.message.reply_text('❌ User not found!')
        await close_db(db)
        return
    
    await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", amount, target.id)
    new_bal = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", target.id)
    await close_db(db)
    
    await update.message.reply_text(
        f"✅ ADDED {amount:,} to {old['name']}\n"
        f"🪙 Balance: {old['balance']:,} → {new_bal:,} 🪙"
    )

# ============ REMOVE FROM WALLET ONLY ==========
async def removew(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        return
    
    if not update.message.reply_to_message:
        return
    
    args = context.args
    if len(args) < 1:
        return
    
    try:
        amount = int(args[0])
    except:
        return
    
    target = update.message.reply_to_message.from_user
    target_id = target.id
    
    db = await get_db()
    
    user = await db.fetchrow("SELECT balance FROM users WHERE user_id = $1", target_id)
    if not user:
        await update.message.reply_text('❌ User not found!')
        await close_db(db)
        return
    
    wallet_bal = user['balance']
    
    if wallet_bal < amount:
        await update.message.reply_text(f'❌ Insufficient wallet balance! Have: {wallet_bal:,}')
        await close_db(db)
        return
    
    await db.execute("UPDATE users SET balance = balance - $1 WHERE user_id = $2", amount, target_id)
    new_wallet = wallet_bal - amount
    
    await close_db(db)
    
    await update.message.reply_text(
        f"❌ REMOVED {amount:,} from {target.first_name}'s WALLET\n\n"
        f"🪙 Wallet: {wallet_bal:,} → {new_wallet:,}"
    )


# ============ REMOVE FROM BANK ONLY ==========
async def removeb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        return
    
    if not update.message.reply_to_message:
        return
    
    args = context.args
    if len(args) < 1:
        return
    
    try:
        amount = int(args[0])
    except:
        return
    
    target = update.message.reply_to_message.from_user
    target_id = target.id
    
    db = await get_db()
    
    bank = await db.fetchrow("SELECT balance FROM bank WHERE user_id = $1", target_id)
    if not bank:
        await update.message.reply_text('❌ No bank account found!')
        await close_db(db)
        return
    
    bank_bal = bank['balance']
    
    if bank_bal < amount:
        await update.message.reply_text(f'❌ Insufficient bank balance! Have: {bank_bal:,}')
        await close_db(db)
        return
    
    await db.execute("UPDATE bank SET balance = balance - $1 WHERE user_id = $2", amount, target_id)
    new_bank = bank_bal - amount
    
    await close_db(db)
    
    await update.message.reply_text(
        f"❌ REMOVED {amount:,} from {target.first_name}'s BANK\n\n"
        f"🏦 Bank: {bank_bal:,} → {new_bank:,}"
    )

# ============ HALL OF FAME ==========
async def hof(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
    db = await get_db()
    winners = await db.fetch("SELECT id, winner FROM hall_of_fame ORDER BY id ASC")
    await close_db(db)
    if not winners:
        await update.message.reply_text("🏆 HALL OF FAME 🏆\n\nNo winners yet!")
        return
    msg = "🏆 HALL OF FAME 🏆\n\n"
    for i, w in enumerate(winners, 1):
        msg += f"{i}. {w['winner']}\n"
    msg += f"\n📊 Total Winners: {len(winners)}"
    await update.message.reply_text(msg)

async def addhof(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("❌ Admin only!")
        return
    args = context.args
    if len(args) < 1:
        await update.message.reply_text("Usage: /addhof <winner_name>")
        return
    winner = " ".join(args)
    db = await get_db()
    await db.execute("INSERT INTO hall_of_fame (winner, added_by, added_at) VALUES ($1, $2, $3)", winner, update.effective_user.id, datetime.now().isoformat())
    count = await db.fetchval("SELECT COUNT(*) FROM hall_of_fame")
    await close_db(db)
    await update.message.reply_text(f"✅ Added to Hall of Fame!\n\n🏆 {winner}\n\n📊 Total Winners: {count}")

async def rmhof(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("❌ Admin only!")
        return
    args = context.args
    if len(args) < 1:
        await update.message.reply_text("Usage: /rmhof <number>")
        return
    try:
        num = int(args[0])
    except:
        await update.message.reply_text("❌ Invalid number!")
        return
    db = await get_db()
    winners = await db.fetch("SELECT id, winner FROM hall_of_fame ORDER BY id ASC")
    if num < 1 or num > len(winners):
        await update.message.reply_text(f"❌ Invalid! Choose 1-{len(winners)}")
        await close_db(db)
        return
    winner_id = winners[num-1]['id']
    winner_text = winners[num-1]['winner']
    await db.execute("DELETE FROM hall_of_fame WHERE id = $1", winner_id)
    count = await db.fetchval("SELECT COUNT(*) FROM hall_of_fame")
    await close_db(db)
    await update.message.reply_text(f"🗑️ Removed from Hall of Fame!\n\n❌ Removed: {winner_text}\n\n📊 Total Winners: {count}")

async def edithof(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("❌ Admin only!")
        return
    args = context.args
    if len(args) < 2:
        await update.message.reply_text("Usage: /edithof <number> <new_text>")
        return
    try:
        num = int(args[0])
        new_text = " ".join(args[1:])
    except:
        await update.message.reply_text("❌ Invalid number!")
        return
    db = await get_db()
    winners = await db.fetch("SELECT id, winner FROM hall_of_fame ORDER BY id ASC")
    if num < 1 or num > len(winners):
        await update.message.reply_text(f"❌ Invalid! Choose 1-{len(winners)}")
        await close_db(db)
        return
    winner_id = winners[num-1]['id']
    old_text = winners[num-1]['winner']
    await db.execute("UPDATE hall_of_fame SET winner = $1 WHERE id = $2", new_text, winner_id)
    await close_db(db)
    await update.message.reply_text(f"✏️ EDITED HALL OF FAME!\n\n❌ Old: {old_text}\n✅ New: {new_text}")



# ============ CLAIM CODES ==========
async def createcode(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("❌ Admin only!")
        return
    args = context.args
    if len(args) < 2:
        await update.message.reply_text("📝 Usage: /createcode <amount> <code>\nExample: /createcode 1000 FESTIVAL10")
        return
    try:
        amount = int(args[0])
        code = args[1].upper()
    except:
        await update.message.reply_text("❌ Invalid!")
        return
    if amount < 100:
        await update.message.reply_text("❌ Minimum amount 100 credits!")
        return
    db = await get_db()
    exists = await db.fetchval("SELECT code FROM claim_codes WHERE code = $1", code)
    if exists:
        await update.message.reply_text(f"❌ Code '{code}' already exists!")
        await close_db(db)
        return
    now = datetime.now()
    expires_at = now + timedelta(hours=24)
    await db.execute("INSERT INTO claim_codes (code, amount, max_claims, created_by, created_at, expires_at) VALUES ($1, $2, 5, $3, $4, $5)", code, amount, update.effective_user.id, now.isoformat(), expires_at.isoformat())
    await close_db(db)
    await update.message.reply_text(f"✅ CODE CREATED!\n\n🔑 Code: {code}\n🪙 Amount: {amount:,} credits\n👥 Max claims: 5 users\n⏰ Expires: 24 hours\n\nClaim: /claimcode {code}")

async def claimcode(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
    args = context.args
    if len(args) < 1:
        await update.message.reply_text("❌ Usage: /claimcode <code>")
        return
    code = args[0].upper()
    db = await get_db()
    result = await db.fetchrow("SELECT code, amount, max_claims, claimed_count, expires_at FROM claim_codes WHERE code = $1", code)
    if not result:
        await update.message.reply_text(f"❌ Code '{code}' not found!")
        await close_db(db)
        return
    expires = datetime.fromisoformat(result['expires_at'])
    if datetime.now() > expires:
        await update.message.reply_text(f"❌ Code '{code}' expired!")
        await close_db(db)
        return
    claimed = await db.fetchval("SELECT code FROM code_claims WHERE code = $1 AND user_id = $2", code, user_id)
    if claimed:
        await update.message.reply_text(f"❌ You already claimed '{code}'!")
        await close_db(db)
        return
    if result['claimed_count'] >= result['max_claims']:
        await update.message.reply_text(f"❌ Code '{code}' max claims reached!")
        await close_db(db)
        return
    await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", result['amount'], user_id)
    await db.execute("UPDATE claim_codes SET claimed_count = claimed_count + 1 WHERE code = $1", code)
    await db.execute("INSERT INTO code_claims (code, user_id, claimed_at) VALUES ($1, $2, $3)", code, user_id, datetime.now().isoformat())
    new_bal = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
    remaining = result['max_claims'] - (result['claimed_count'] + 1)
    await close_db(db)
    await update.message.reply_text(f"🎉 CODE CLAIMED!\n\n🔑 Code: {code}\n🪙 +{result['amount']:,} credits\n💳 New balance: {new_bal:,}\n📊 Remaining: {remaining}/{result['max_claims']}")

# ============ ACTIVECODES ==========
# ============ ACTIVECODES ==========
async def activecodes(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
    
    db = await get_db()
    
    # 🔥 FIX: expires_at ko text se timestamp mein cast karo
    codes = await db.fetch("""
        SELECT code, amount, max_claims, claimed_count, expires_at 
        FROM claim_codes 
        WHERE expires_at::timestamptz > NOW() AND claimed_count < max_claims 
        ORDER BY created_at DESC 
        LIMIT 10
    """)
    
    await close_db(db)
    
    if not codes:
        await update.message.reply_text(
            "📭 NO ACTIVE CODES\n\n"
            "No codes available right now!\n"
            "Check back later for rewards! 🎁"
        )
        return
    
    msg = "🎁 ACTIVE CLAIM CODES\n\n"
    for code in codes:
        remaining = code['max_claims'] - code['claimed_count']
        msg += f"🔑 Code: `{code['code']}`\n"
        msg += f"🪙 Amount: {code['amount']:,} credits\n"
        msg += f"👥 Remaining: {remaining}/{code['max_claims']} claims\n"
        msg += f"💡 /claimcode {code['code']}\n\n"
    
    msg += "━━━━━━━━━━━━━━━━━━━━━━\n"
    msg += "Use /claimcode <code> to claim rewards!"
    
    await update.message.reply_text(msg, parse_mode='Markdown')

# ============ NUMBER GUESS GAME ==========
game_data = {}

async def numguess(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id
    user_name = update.effective_user.first_name
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
    if chat_id in game_data:
        await update.message.reply_text(f"❌ Game active! Started by: {game_data[chat_id]['player_name']}\nUse /ngstop to stop.")
        return
    number = random.randint(1, 100)
    game_data[chat_id] = {"number": number, "attempts": 0, "player_id": user_id, "player_name": user_name, "chat_id": chat_id}
    await update.message.reply_text(f"🎲 Number Guessing Game!\n👤 Host: {user_name}\n📊 Number 1-100\n💡 /ng <number> to guess!\n🛑 /ngstop to end")

async def ng(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
    if chat_id not in game_data:
        await update.message.reply_text("❌ No active game! Use /numguess")
        return
    game = game_data[chat_id]
    args = context.args
    if len(args) < 1:
        await update.message.reply_text("❌ /ng <number>")
        return
    try:
        guess = int(args[0])
    except:
        await update.message.reply_text("❌ Invalid number!")
        return
    if guess < 1 or guess > 100:
        await update.message.reply_text("❌ Number 1-100!")
        return
    game["attempts"] += 1
    target = game["number"]
    if guess == target:
        attempts = game["attempts"]
        if attempts == 1:
            reward = 5000
            msg = f"🎉 PERFECT! {user_id} guessed {target} in FIRST attempt! +{reward} coins!"
        elif attempts <= 3:
            reward = 2000
            msg = f"🎉 AMAZING! +{reward} coins!"
        elif attempts <= 5:
            reward = 1000
            msg = f"🎉 EXCELLENT! +{reward} coins!"
        elif attempts <= 7:
            reward = 500
            msg = f"🎉 GOOD JOB! +{reward} coins!"
        elif attempts <= 10:
            reward = 300
            msg = f"🎉 NOT BAD! +{reward} coins!"
        elif attempts <= 15:
            reward = 150
            msg = f"🎉 OKAY! +{reward} coins!"
        else:
            reward = 50
            msg = f"🎉 FINALLY! +{reward} coins!"
        db = await get_db()
        await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", reward, user_id)
        await close_db(db)
        del game_data[chat_id]
        await update.message.reply_text(msg)
    elif guess < target:
        await update.message.reply_text(f"📈 Too low! Attempts: {game['attempts']}")
    else:
        await update.message.reply_text(f"📉 Too high! Attempts: {game['attempts']}")

async def ngstop(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
    if chat_id not in game_data:
        await update.message.reply_text("❌ No active game!")
        return
    game = game_data[chat_id]
    if user_id not in ADMIN_IDS and game["player_id"] != user_id:
        await update.message.reply_text("❌ Only host or admin can stop!")
        return
    target = game["number"]
    attempts = game["attempts"]
    host_name = game["player_name"]
    del game_data[chat_id]
    await update.message.reply_text(f"🛑 Game Stopped!\n👤 Host: {host_name}\n🔢 Number was: {target}\n📊 Attempts: {attempts}")

# ============ GROUP TRACKING ==========
async def track_group(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.message and update.message.chat.type in ['group', 'supergroup']:
        group_id = update.message.chat.id
        group_name = update.message.chat.title or "Unknown Group"
        db = await get_db()
        await db.execute("INSERT INTO groups (group_id, group_name, added_at) VALUES ($1, $2, $3) ON CONFLICT (group_id) DO NOTHING", group_id, group_name, datetime.now().isoformat())
        await close_db(db)

# ============ BROADCAST ============
async def broadcast_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("❌ Admin only!")
        return

    msg = update.message

    # Get content
    is_photo = False
    photo = None
    caption = ""
    content = ""

    if msg.reply_to_message and msg.reply_to_message.photo:
        is_photo = True
        photo = msg.reply_to_message.photo[-1].file_id
        caption = msg.reply_to_message.caption or ""
    else:
        content = msg.reply_to_message.text if msg.reply_to_message else " ".join(context.args)

    if not content and not photo:
        await update.message.reply_text("❌ No content to broadcast!")
        return

    # Fetch users + groups
    db = await get_db()
    users = [row['user_id'] for row in await db.fetch("SELECT user_id FROM users")]
    groups = [row['group_id'] for row in await db.fetch("SELECT group_id FROM groups")]
    await close_db(db)

    all_targets = users + groups
    total = len(all_targets)

    if total == 0:
        await update.message.reply_text("❌ No users or groups found!")
        return

    # Send initial message
    status_msg = await update.message.reply_text(
        f"📢 *BROADCAST STARTED!*\n\n"
        f"🎯 Total: {total}\n"
        f"📤 Sending: 0/{total}\n"
        f"✅ Success: 0\n"
        f"❌ Failed: 0\n\n"
        f"💡 Bot is running in background...",
        parse_mode="Markdown"
    )

    # 🔥 START BACKGROUND TASK (keep a reference so it is never garbage-collected)
    task = asyncio.create_task(
        broadcast_worker(context, all_targets, is_photo, photo, caption, content, status_msg)
    )
    _BG_TASKS.add(task)
    task.add_done_callback(_BG_TASKS.discard)


_BG_TASKS = set()


async def broadcast_worker(context, targets, is_photo, photo, caption, content, status_msg):
    """Fast broadcast: 20 parallel sends per second, handles flood-wait, progress every few seconds."""
    from telegram.error import RetryAfter
    total = len(targets)
    st = {"sent": 0, "failed": 0, "done": 0}
    BATCH = 20

    async def one(target_id):
        for attempt in range(3):
            try:
                if is_photo:
                    await asyncio.wait_for(context.bot.send_photo(target_id, photo, caption=caption), 15)
                else:
                    await asyncio.wait_for(context.bot.send_message(target_id, content), 15)
                st["sent"] += 1
                return
            except RetryAfter as e:
                await asyncio.sleep(min(int(getattr(e, "retry_after", 3)) + 1, 30))
            except Exception:
                break
        st["failed"] += 1

    async def progress(final=False):
        try:
            if final:
                await status_msg.edit_text(
                    f"✅ *BROADCAST COMPLETE!*\n\n"
                    f"🎯 Total: {total}\n"
                    f"✅ Success: {st['sent']}\n"
                    f"❌ Failed: {st['failed']}\n"
                    f"📊 Success Rate: {int((st['sent'] / max(1, total)) * 100)}%\n\n"
                    f"🎉 All messages sent!",
                    parse_mode="Markdown")
            else:
                await status_msg.edit_text(
                    f"📢 *BROADCAST IN PROGRESS*\n\n"
                    f"🎯 Total: {total}\n"
                    f"📤 Sending: {st['done']}/{total}\n"
                    f"✅ Success: {st['sent']}\n"
                    f"❌ Failed: {st['failed']}\n\n"
                    f"💡 Bot is running in background...",
                    parse_mode="Markdown")
        except Exception:
            pass

    last = time.time()
    try:
        for i in range(0, total, BATCH):
            chunk = targets[i:i + BATCH]
            t0 = time.time()
            await asyncio.gather(*(one(t) for t in chunk))
            st["done"] += len(chunk)
            if time.time() - last >= 4:
                last = time.time()
                await progress()
            spent = time.time() - t0
            if spent < 1.0:
                await asyncio.sleep(1.0 - spent)
    except Exception as e:
        print(f"broadcast error: {e}")
    await progress(final=True)


async def broadcast_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("❌ Admin only!")
        return
    db = await get_db()
    users = await db.fetchval("SELECT COUNT(*) FROM users")
    groups = await db.fetchval("SELECT COUNT(*) FROM groups")
    await close_db(db)
    await update.message.reply_text(f"📊 BROADCAST STATS\n\n👤 Users: {users}\n👥 Groups: {groups}\n📡 Total: {users + groups}")

# ============================================================
# ============ IMPOSTER / MATCH FIXER GAME ===================
# ============================================================

imposter_lobbies = {}


def imposter_get_player(lobby, user_id):
    for p in lobby["players"]:
        if p["id"] == user_id:
            return p
    return None

def normalize_word(text):
    """Normalize word — lowercase, remove special chars, keep spaces"""
    text = str(text).lower().strip()
    text = _re.sub(r'[^a-z0-9\s]', '', text)
    text = _re.sub(r'\s+', ' ', text).strip()
    return text


def word_matches(guess, real_word):
    """
    Check if guess matches real_word.
    Supports:
    - Exact match: "virat kohli" == "virat kohli"
    - Any single word match: "virat" or "kohli" matches "virat kohli"
    - No-space match: "viratkohli" matches "virat kohli"
    """
    guess_norm = normalize_word(guess)
    real_norm = normalize_word(real_word)

    if not guess_norm or not real_norm:
        return False

    # 1. Exact match
    if guess_norm == real_norm:
        return True

    # 2. No-space match (viratkohli == virat kohli)
    if guess_norm.replace(" ", "") == real_norm.replace(" ", ""):
        return True

    # 3. Word-level match (any word matches)
    guess_words = guess_norm.split()
    real_words = real_norm.split()

    # If guess is single word, check if matches any word in real
    if len(guess_words) == 1:
        if guess_words[0] in real_words:
            return True

    # If real is single word, check if guess contains it
    if len(real_words) == 1:
        if real_words[0] in guess_words:
            return True

    return False


def imposter_tag(user_id, name):
    return f'<a href="tg://user?id={user_id}">{name}</a>'


def imposter_lobby_text(lobby):
    host_id = lobby["host_id"]
    players = lobby["players"]

    host = imposter_get_player(lobby, host_id)
    host_name = host["name"] if host else "Unknown"

    text = (
        f"🕵️ <b>IMPOSTER LOBBY</b> 🕵️\n"
        f"━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👑 <b>Host:</b> {imposter_tag(host_id, host_name)}\n"
        f"👥 <b>Players:</b> {len(players)} / 3 minimum\n\n"
    )

    for i, p in enumerate(players, 1):
        text += f"{i}. {imposter_tag(p['id'], p['name'])}\n"

    if len(players) < 3:
        text += f"\n⚠️ <i>Need at least 3 players to start.</i>\n"

    text += (
        f"\n━━━━━━━━━━━━━━━━━━━━\n"
        f"💰 <b>Buy-in:</b> 1,000 credits\n"
        f"🏆 <b>Prize Pool:</b> {len(players) * 1000:,} credits\n"
        f"━━━━━━━━━━━━━━━━━━━━"
    )
    return text


def imposter_lobby_keyboard(host_id):
    keyboard = [
        [
            InlineKeyboardButton("✅ JOIN", callback_data="imp_join"),
            InlineKeyboardButton("🚪 LEAVE", callback_data="imp_leave"),
        ],
        [
            InlineKeyboardButton("🚀 START (Host)", callback_data="imp_start"),
            InlineKeyboardButton("❌ CANCEL (Host)", callback_data="imp_cancel"),
        ]
    ]
    return InlineKeyboardMarkup(keyboard)


# ============ /imposter COMMAND ============
async def imposter(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.message.chat.id
    user = update.effective_user

    if chat_id in imposter_lobbies:
        await update.message.reply_text(
            "⚠️ <b>Lobby already active in this chat!</b>\n\n"
            "Wait for it to finish.",
            parse_mode="HTML"
        )
        return

    lobby = {
        "host_id": user.id,
        "status": "lobby",
        "players": [
            {"id": user.id, "name": user.first_name}
        ],
        "fixer_id": None,
        "real_word": None,
        "fake_word": None,
        "clues": {},
        "votes": {},
        "vote_msg_id": None,
    }
    imposter_lobbies[chat_id] = lobby

    await update.message.reply_text(
        imposter_lobby_text(lobby),
        reply_markup=imposter_lobby_keyboard(user.id),
        parse_mode="HTML"
    )

# ============ LOBBY CALLBACKS ============
async def imposter_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user = update.effective_user
    chat_id = query.message.chat.id
    data = query.data

    if chat_id not in imposter_lobbies:
        await query.answer("❌ No active lobby!", show_alert=True)
        return

    lobby = imposter_lobbies[chat_id]

    # ============ JOIN ============
    if data == "imp_join":
        if lobby["status"] != "lobby":
            await query.answer("❌ Game already started!", show_alert=True)
            return

        if imposter_get_player(lobby, user.id):
            await query.answer("❌ Already in lobby!", show_alert=True)
            return

        db = await get_db()

        # Wallet + Bank dono check karo
        wallet = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user.id) or 0
        bank = await db.fetchval("SELECT COALESCE(balance, 0) FROM bank WHERE user_id = $1", user.id) or 0
        total_bal = wallet + bank

        if total_bal < 1000:
            await close_db(db)
            await query.answer(f"❌ Need 1,000 credits. You have {total_bal:,}", show_alert=True)
            return

        # Wallet se pehle, phir bank se
        if wallet >= 1000:
            await db.execute("UPDATE users SET balance = balance - 1000 WHERE user_id = $1", user.id)
        else:
            wallet_taken = wallet
            bank_taken = 1000 - wallet_taken

            await db.execute("UPDATE users SET balance = 0 WHERE user_id = $1", user.id)
            await db.execute(
                "INSERT INTO bank (user_id, balance) VALUES ($1, 0) ON CONFLICT (user_id) DO NOTHING",
                user.id
            )
            await db.execute("UPDATE bank SET balance = balance - $1 WHERE user_id = $2", bank_taken, user.id)

        await close_db(db)

        lobby["players"].append({"id": user.id, "name": user.first_name})

        try:
            await query.edit_message_text(
                imposter_lobby_text(lobby),
                reply_markup=imposter_lobby_keyboard(lobby["host_id"]),
                parse_mode="HTML"
            )
        except:
            pass

        await query.answer("✅ Joined! 1,000 credits deducted.")
        return

    # ============ LEAVE ============
    if data == "imp_leave":
        if user.id == lobby["host_id"]:
            await query.answer("❌ Host cannot leave! Use CANCEL.", show_alert=True)
            return

        player = imposter_get_player(lobby, user.id)
        if not player:
            await query.answer("❌ You're not in this lobby!", show_alert=True)
            return

        if lobby["status"] != "lobby":
            await query.answer("❌ Game already started!", show_alert=True)
            return

        # Refund wallet mein
        db = await get_db()
        await db.execute("UPDATE users SET balance = balance + 1000 WHERE user_id = $1", user.id)
        await close_db(db)

        lobby["players"] = [p for p in lobby["players"] if p["id"] != user.id]

        try:
            await query.edit_message_text(
                imposter_lobby_text(lobby),
                reply_markup=imposter_lobby_keyboard(lobby["host_id"]),
                parse_mode="HTML"
            )
        except:
            pass

        await query.answer("✅ Left! 1,000 credits refunded.")
        return

    # ============ START ============
    if data == "imp_start":
        if user.id != lobby["host_id"]:
            await query.answer("❌ Only host can start!", show_alert=True)
            return

        if lobby["status"] != "lobby":
            await query.answer("❌ Game already started!", show_alert=True)
            return

        if len(lobby["players"]) < 3:
            await query.answer("❌ Minimum 3 players required!", show_alert=True)
            return

        await query.answer("🚀 Starting...")
        await imposter_start_game(context, chat_id, lobby, query.message.message_id)
        return

    # ============ CANCEL ============
    if data == "imp_cancel":
        if user.id != lobby["host_id"]:
            await query.answer("❌ Only host can cancel!", show_alert=True)
            return

        db = await get_db()
        for p in lobby["players"]:
            await db.execute("UPDATE users SET balance = balance + 1000 WHERE user_id = $1", p["id"])
        await close_db(db)

        del imposter_lobbies[chat_id]

        try:
            await query.edit_message_text(
                "❌ <b>Game cancelled by host.</b>\n\n💰 All players refunded 1,000 credits.",
                parse_mode="HTML"
            )
        except:
            pass
        return



# ============ END IMPOSTER (Group Admin / Bot Admin / Host) ============
async def end_imposter(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """End imposter game — only group admin, bot admin, or host"""
    chat_id = update.message.chat.id
    user = update.effective_user
    
    if chat_id not in imposter_lobbies:
        await update.message.reply_text("❌ No active game!")
        return
    
    lobby = imposter_lobbies[chat_id]
    
    # Check permission
    is_bot_admin = user.id in ADMIN_IDS
    is_host = user.id == lobby["host_id"]
    
    # Check group admin
    is_group_admin = False
    try:
        member = await context.bot.get_chat_member(chat_id, user.id)
        if member.status in ["administrator", "creator"]:
            is_group_admin = True
    except:
        pass
    
    if not (is_bot_admin or is_host or is_group_admin):
        await update.message.reply_text("❌ Only admins or host can end the game!")
        return
    
    # Cancel vote timer
    if lobby.get("vote_task") and not lobby["vote_task"].done():
        lobby["vote_task"].cancel()
        lobby["vote_task"] = None
    
    # Refund all players
    db = await get_db()
    for p in lobby["players"]:
        await db.execute("UPDATE users SET balance = balance + 1000 WHERE user_id = $1", p["id"])
    await close_db(db)
    
    # Send end message
    await context.bot.send_message(
        chat_id,
        f"🛑 <b>GAME ENDED!</b>\n\n"
        f"Ended by: {imposter_tag(user.id, user.first_name)}\n\n"
        f"💰 All {len(lobby['players'])} players refunded 1,000 credits each.",
        parse_mode="HTML"
    )
    
    # Delete lobby
    if chat_id in imposter_lobbies:
        del imposter_lobbies[chat_id]

# ============ LOBBY CALLBACKS ============
# ============ GAME START LOGIC ==============================
# ============================================================

async def imposter_start_game(context, chat_id, lobby, lobby_msg_id):
    """Start the game — assign words, send DMs, collect clues"""

    lobby["status"] = "playing"
    players = lobby["players"]

    # Pick random pair
    if not FIXER_WORDS:
        await context.bot.send_message(chat_id, "❌ No words loaded!")
        imposter_lobbies.pop(chat_id, None)
        return

    pair = _random.choice(FIXER_WORDS)
    lobby["real_word"] = pair[0]
    lobby["fake_word"] = pair[1]

    # Pick fixer
    fixer = _random.choice(players)
    lobby["fixer_id"] = fixer["id"]

    # Send "distributing" message
    await context.bot.send_message(
        chat_id,
        "🎲 <b>Lobby Locked!</b>\n\n"
        "📩 Secret words are being sent to DMs...\n"
        "<i>Make sure you have started the bot in DM!</i>",
        parse_mode="HTML"
    )

    # Send DMs
    dm_failed = []
    dm_failed_ids = []

    for p in players:
        is_fixer = (p["id"] == fixer["id"])
        word = lobby["fake_word"] if is_fixer else lobby["real_word"]

        if is_fixer:
            dm_text = (
                f"🕵️ <b>YOU ARE THE IMPOSTOR!</b> 🕵️\n"
                f"━━━━━━━━━━━━━━━━━━━━\n\n"
                f"🎯 <b>Theme:</b> Cricket\n"
                f"🔑 <b>Your Secret Word:</b> <code>{word}</code>\n\n"
                f"<b>INSTRUCTIONS:</b>\n"
                f"1. This word is your identity.\n"
                f"2. Reply to this message with ONE WORD describing it.\n"
                f"3. Blend in — don't let them catch you!\n\n"
                f"🏆 If you survive, you win the entire pool!"
            )
        else:
            dm_text = (
                f"🕵️ <b>Imposter Game</b> 🕵️\n"
                f"━━━━━━━━━━━━━━━━━━━━\n\n"
                f"🎯 <b>Theme:</b> Cricket\n"
                f"🔑 <b>Your Secret Word:</b> <code>{word}</code>\n\n"
                f"<b>INSTRUCTIONS:</b>\n"
                f"1. This word is your identity.\n"
                f"2. Reply to this message with ONE WORD describing it.\n"
                f"3. Do not make your clue too obvious, or the Impostor will guess it and win!"
            )

        try:
            sent = await context.bot.send_message(
                p["id"],
                dm_text,
                parse_mode="HTML"
            )
            p["dm_msg_id"] = sent.message_id
        except Exception as e:
            dm_failed.append(p["name"])
            dm_failed_ids.append(p["id"])
            print(f"❌ DM failed for {p['name']}: {e}")

    # 🔥 DM FAIL HANDLING — refund and continue
    if dm_failed:
        failed_names = ", ".join(dm_failed)

        # Refund failed players
        db = await get_db()
        for fid in dm_failed_ids:
            await db.execute("UPDATE users SET balance = balance + 1000 WHERE user_id = $1", fid)
        await close_db(db)

        # Remove failed from lobby
        lobby["players"] = [p for p in players if p["id"] not in dm_failed_ids]

        await context.bot.send_message(
            chat_id,
            f"⚠️ <b>DM Failed for:</b> {failed_names}\n\n"
            f"💰 Refunded 1,000 credits to them.\n"
            f"✅ Game continues with {len(lobby['players'])} players!",
            parse_mode="HTML"
        )

        # Check if enough players remain
        if len(lobby["players"]) < 3:
            await context.bot.send_message(
                chat_id,
                "❌ <b>Not enough players left (need 3)!</b>\n\nRefunding...",
                parse_mode="HTML"
            )
            await imposter_refund_all(context, chat_id, lobby)
            return

        # 🔥 If fixer was removed, pick new fixer
        if fixer["id"] in dm_failed_ids:
            new_fixer = _random.choice(lobby["players"])
            lobby["fixer_id"] = new_fixer["id"]

            try:
                await context.bot.send_message(
                    new_fixer["id"],
                    f"🕵️ <b>YOU ARE THE IMPOSTOR!</b> 🕵️\n\n"
                    f"🎯 <b>Theme:</b> Cricket\n"
                    f"🔑 <b>Your Secret Word:</b> <code>{lobby['fake_word']}</code>\n\n"
                    f"Send ONE WORD clue. Blend in!",
                    parse_mode="HTML"
                )
            except:
                pass

    await context.bot.send_message(
        chat_id,
        "✅ <b>All secret words sent to DMs!</b>\n\n"
        "📩 Check your DM and reply with <b>ONE WORD</b> clue.\n"
        "⏰ You have 60 seconds!",
        parse_mode="HTML"
    )

    # Start clue timer
    _asyncio.create_task(imposter_clue_timer(context, chat_id, lobby))


# ============================================================
# ============ CLUE COLLECTION ===============================
# ============================================================

async def imposter_clue_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle user's DM clue (no reply needed)"""
    msg = update.message
    if not msg:
        return
    
    user = update.effective_user
    chat_id = None
    lobby = None
    
    # Find lobby where this user is playing
    for cid, lb in imposter_lobbies.items():
        if lb["status"] != "collecting_clues":
            continue
        p = imposter_get_player(lb, user.id)
        if p:
            chat_id = cid
            lobby = lb
            break
    
    if not lobby:
        return
    
    player = imposter_get_player(lobby, user.id)
    if not player:
        return
    
    if user.id in lobby["clues"]:
        await msg.reply_text("✋ You already submitted your clue!")
        return
    
    clue = msg.text.strip()
    if not clue or len(clue) > 50:
        await msg.reply_text("⚠️ Send ONE WORD (max 50 chars).")
        return
    
    lobby["clues"][user.id] = clue
    
    await msg.reply_text(
        f"✅ <b>Got your clue!</b>\n"
        f"I will reveal it in the group once everyone is ready.",
        parse_mode="HTML"
    )
    
    # Check if all submitted
    if len(lobby["clues"]) >= len(lobby["players"]):
        await imposter_reveal_clues(context, chat_id, lobby)


async def imposter_clue_timer(context, chat_id, lobby):
    """Timer for clue collection — 60 sec"""
    lobby["status"] = "collecting_clues"

    await _asyncio.sleep(60)

    if chat_id not in imposter_lobbies:
        return

    if lobby["status"] != "collecting_clues":
        return

    # 🔥 Check who didn't submit clue
    missing = [p for p in lobby["players"] if p["id"] not in lobby["clues"]]

    if missing:
        # Eliminate each missing player
        missing_names = ", ".join([imposter_tag(p["id"], p["name"]) for p in missing])

        await context.bot.send_message(
            chat_id,
            f"⏰ <b>TIME UP!</b>\n\n"
            f"❌ No clue submitted:\n{missing_names}\n\n"
            f"🚫 <b>Eliminated for not giving a hint!</b>",
            parse_mode="HTML"
        )

        # Remove missing players from lobby
        missing_ids = [p["id"] for p in missing]
        lobby["players"] = [p for p in lobby["players"] if p["id"] not in missing_ids]

        # 🔥 Check if fixer was eliminated
        fixer_id = lobby["fixer_id"]
        if fixer_id in missing_ids:
            # Fixer didn't give clue — fixer loses
            fixer = imposter_get_player(lobby, fixer_id) or {"id": fixer_id, "name": "Unknown"}
            fans = [p for p in lobby["players"] if p["id"] != fixer_id]

            if fans:
                pool = (len(fans) + 1) * 1000
                share = pool // len(fans)

                db = await get_db()
                for fan in fans:
                    await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", share, fan["id"])
                await close_db(db)

                fan_mentions = ", ".join([imposter_tag(f["id"], f["name"]) for f in fans])

                await context.bot.send_message(
                    chat_id,
                    f"🎉 <b>THE MAJORITY WINS!</b> 🎉\n\n"
                    f"The Impostor {imposter_tag(fixer_id, fixer['name'])} "
                    f"didn't give a clue in time!\n\n"
                    f"🎯 <b>Real word was:</b> {lobby['real_word']}\n"
                    f"<i>(Impostor's word was: {lobby['fake_word']})</i>\n\n"
                    f"💰 <b>Fans split the pool: {share:,} credits each!</b>\n\n"
                    f"🏆 Winners: {fan_mentions}",
                    parse_mode="HTML"
                )
            else:
                await imposter_refund_all(context, chat_id, lobby)
                return

            imposter_lobbies.pop(chat_id, None)
            return

        # If too few players remain, refund and end
        if len(lobby["players"]) < 2:
            await context.bot.send_message(
                chat_id,
                "⚠️ <b>Too few players left!</b>\n\nGame over. Refunding...",
                parse_mode="HTML"
            )
            await imposter_refund_all(context, chat_id, lobby)
            return

        # Continue with players who did submit
        if len(lobby["clues"]) >= 1:
            await imposter_reveal_clues(context, chat_id, lobby)
        else:
            await context.bot.send_message(
                chat_id,
                "⚠️ <b>Nobody gave a clue!</b>\n\nGame over. Refunding...",
                parse_mode="HTML"
            )
            await imposter_refund_all(context, chat_id, lobby)
        return

    # All submitted — reveal
    await imposter_reveal_clues(context, chat_id, lobby)

async def imposter_reveal_clues(context, chat_id, lobby):
    """Reveal all clues, then start voting"""
    
    # 🔥 FIX: "voting_phase" use karo, "voting" nahi
    lobby["status"] = "voting_phase"
    players = lobby["players"]
    clues = lobby["clues"]
    
    text = (
        "🕵️ <b>All Clues Revealed!</b>\n\n"
        "Look closely... One of these players is the Impostor with a slightly different word!\n\n"
    )
    
    for p in players:
        clue = clues.get(p["id"], "—")
        text += f"• {imposter_tag(p['id'], p['name'])}: <b>{clue}</b>\n"
    
    text += (
        f"\n💬 <b>DISCUSSION PHASE:</b>\n"
        f"You have exactly <b>30 seconds</b> to discuss!"
    )
    
    await context.bot.send_message(chat_id, text, parse_mode="HTML")
    
    # Discussion timer
    _asyncio.create_task(imposter_discussion_timer(context, chat_id, lobby))


async def imposter_discussion_timer(context, chat_id, lobby):
    """30 sec discussion, then voting"""
    await _asyncio.sleep(30)
    
    if chat_id not in imposter_lobbies:
        return
    
    if lobby["status"] != "voting_phase":
        return
    
    await imposter_start_voting(context, chat_id, lobby)


async def imposter_start_voting(context, chat_id, lobby):
    """Send voting message with buttons"""
    
    lobby["status"] = "voting_phase"
    players = lobby["players"]
    
    keyboard = []
    for p in players:
        keyboard.append([
            InlineKeyboardButton(
                f"🗳️ Vote {p['name']}",
                callback_data=f"imp_vote_{p['id']}"
            )
        ])
    
    text = (
        "🗳️ <b>VOTING TIME!</b>\n\n"
        "You have <b>50 seconds</b> to lock in your vote below.\n"
        "One vote per player!\n\n"
        "⚠️ <i>Whoever gets the most votes will be eliminated.</i>"
    )
    
    sent = await context.bot.send_message(
        chat_id,
        text,
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode="HTML"
    )
    
    lobby["vote_msg_id"] = sent.message_id
    lobby["votes"] = {}
    
    # Save task for cancellation
    lobby["vote_task"] = _asyncio.create_task(imposter_vote_timer(context, chat_id, lobby))

async def imposter_vote_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user = update.effective_user
    chat_id = query.message.chat.id
    data = query.data
    
    if chat_id not in imposter_lobbies:
        await query.answer("❌ No active game!", show_alert=True)
        return
    
    lobby = imposter_lobbies[chat_id]
    
    if lobby["status"] != "voting_phase":
        await query.answer("❌ Voting not active!", show_alert=True)
        return
    
    voter = imposter_get_player(lobby, user.id)
    if not voter:
        await query.answer("❌ You're not in this game!", show_alert=True)
        return
    
    if user.id in lobby["votes"]:
        await query.answer("❌ You already voted! No changes allowed.", show_alert=True)
        return
    
    target_id = int(data.replace("imp_vote_", ""))
    
    if target_id == user.id:
        await query.answer("❌ You can't vote for yourself!", show_alert=True)
        return
    
    target = imposter_get_player(lobby, target_id)
    if not target:
        await query.answer("❌ Invalid target!", show_alert=True)
        return
    
    lobby["votes"][user.id] = target_id
    
    await query.answer(f"✅ Voted for {target['name']}")
    
    await context.bot.send_message(
        chat_id,
        f"🗳️ {imposter_tag(user.id, user.first_name)} publicly voted for {imposter_tag(target_id, target['name'])}!",
        parse_mode="HTML"
    )
    
    # 🔥 If all voted, cancel timer and resolve
    if len(lobby["votes"]) >= len(lobby["players"]):
        if lobby.get("vote_task") and not lobby["vote_task"].done():
            lobby["vote_task"].cancel()
            lobby["vote_task"] = None
        
        # 🔥 RACE CONDITION FIX
        if not lobby.get("resolved_flag"):
            await imposter_resolve_votes(context, chat_id, lobby)

async def imposter_vote_timer(context, chat_id, lobby):
    """50 sec vote timer with reminders + auto-eliminate"""
    
    try:
        # Wait 30 sec → remind at 20s
        await _asyncio.sleep(30)
        
        if chat_id not in imposter_lobbies:
            return
        if lobby["status"] != "voting_phase":
            return
        
        # 20s reminder
        pending = [p for p in lobby["players"] if p["id"] not in lobby["votes"]]
        if pending:
            text = f"⏰ <b>20 SECONDS REMAINING!</b>\n\nStill waiting:\n"
            for p in pending:
                text += f"• {imposter_tag(p['id'], p['name'])}\n"
            await context.bot.send_message(chat_id, text, parse_mode="HTML")
        
        # Auto-eliminate if only 1 pending
        if len(pending) == 1:
            await _asyncio.sleep(5)
            if chat_id not in imposter_lobbies:
                return
            if lobby["status"] != "voting_phase":
                return
            if lobby.get("resolved_flag"):
                return
            
            if pending[0]["id"] not in lobby["votes"]:
                await context.bot.send_message(
                    chat_id,
                    f"⏰ <b>Time's up!</b>\n\n"
                    f"{imposter_tag(pending[0]['id'], pending[0]['name'])} didn't vote — auto-eliminated!",
                    parse_mode="HTML"
                )
                lobby["vote_task"] = None
                await imposter_resolve_votes(context, chat_id, lobby, force_eliminate=pending[0]["id"])
                return
        
        # Wait 10 sec → 10s reminder
        await _asyncio.sleep(10)
        if chat_id not in imposter_lobbies:
            return
        if lobby["status"] != "voting_phase":
            return
        
        pending = [p for p in lobby["players"] if p["id"] not in lobby["votes"]]
        if pending:
            text = f"⏰ <b>10 SECONDS REMAINING!</b>\n\nStill waiting:\n"
            for p in pending:
                text += f"• {imposter_tag(p['id'], p['name'])}\n"
            await context.bot.send_message(chat_id, text, parse_mode="HTML")
        
        # Wait 10 sec → end
        await _asyncio.sleep(10)
        if chat_id not in imposter_lobbies:
            return
        if lobby["status"] != "voting_phase":
            return
        
        lobby["vote_task"] = None
        
        # 🔥 RACE CONDITION FIX
        if not lobby.get("resolved_flag"):
            await imposter_resolve_votes(context, chat_id, lobby)
    
    except _asyncio.CancelledError:
        print(f"✅ Vote timer cancelled: {chat_id}")
        return
    except Exception as e:
        print(f"❌ Vote timer error: {e}")



async def imposter_vote_reminder(context, chat_id, lobby, secs):
    """Send reminder with pending voters tagged"""
    players = lobby["players"]
    votes = lobby["votes"]
    
    pending = [p for p in players if p["id"] not in votes]
    
    if not pending:
        return  # Everyone voted
    
    text = f"⏰ <b>{secs} SECONDS REMAINING!</b>\n\n"
    text += "Still waiting for votes from:\n"
    for p in pending:
        text += f"• {imposter_tag(p['id'], p['name'])}\n"
    text += f"\n⏳ <i>Hurry up!</i>"
    
    await context.bot.send_message(chat_id, text, parse_mode="HTML")


async def imposter_resolve_votes(context, chat_id, lobby, force_eliminate=None):
    """Count votes, eliminate highest, check winner"""

    if lobby.get("resolved_flag"):
        return

    if lobby["status"] != "voting_phase":
        return

    lobby["resolved_flag"] = True
    lobby["status"] = "resolved"

    players = lobby["players"]
    votes = lobby["votes"]
    fixer_id = lobby["fixer_id"]

    # Force eliminate (auto-eliminate)
    if force_eliminate:
        eliminated_id = force_eliminate
        eliminated = imposter_get_player(lobby, eliminated_id)

        if not eliminated:
            await imposter_refund_all(context, chat_id, lobby)
            return

        if eliminated_id == fixer_id:
            await context.bot.send_message(
                chat_id,
                f"🎯 <b>CORRECT VOTE!</b>\n\n"
                f"Brilliant deduction! You caught the Impostor: "
                f"{imposter_tag(eliminated_id, eliminated['name'])}!\n"
                f"<i>(Their unique word was {lobby['fake_word']})</i>\n\n"
                f"🚨 <b>BUT WAIT...</b>\n"
                f"{imposter_tag(eliminated_id, eliminated['name'])}, you have exactly "
                f"<b>ONE CHANCE</b>.\n"
                f"Type what you think the group's word was right here in the chat!\n"
                f"<b>(You have 30 seconds!)</b>",
                parse_mode="HTML"
            )
            lobby["status"] = "fixer_guessing"
            lobby["awaiting_fixer_guess"] = True
            _asyncio.create_task(imposter_fixer_guess_timer(context, chat_id, lobby))
            return
        else:
            await imposter_eliminate_innocent(context, chat_id, lobby, eliminated_id)
            return

    # Count votes
    vote_count = {}
    for target_id in votes.values():
        vote_count[target_id] = vote_count.get(target_id, 0) + 1

    if not vote_count:
        await context.bot.send_message(
            chat_id,
            "⚠️ <b>No votes were cast!</b>\n\nNobody eliminated. Game over.",
            parse_mode="HTML"
        )
        await imposter_refund_all(context, chat_id, lobby)
        return

    max_votes = max(vote_count.values())
    top_voted = [uid for uid, c in vote_count.items() if c == max_votes]

    # 🔥 TIE = IMPOSTER WINS
    if len(top_voted) > 1:
        fixer = imposter_get_player(lobby, fixer_id) or {"id": fixer_id, "name": "Unknown"}
        pool = len(players) * 1000

        db = await get_db()
        await db.execute(
            "UPDATE users SET balance = balance + $1 WHERE user_id = $2",
            pool, fixer_id
        )
        await close_db(db)

        await context.bot.send_message(
            chat_id,
            f"⚖️ <b>TIE!</b>\n\n"
            f"No clear majority. The confusion favors the Impostor!\n\n"
            f"🕵️ <b>The Impostor was:</b> "
            f"{imposter_tag(fixer_id, fixer['name'])}\n"
            f"<i>(Their unique word was {lobby['fake_word']}, "
            f"the group word was {lobby['real_word']})</i>\n\n"
            f"💰 <b>The Impostor wins the entire pool: {pool:,} credits!</b>",
            parse_mode="HTML"
        )
        imposter_lobbies.pop(chat_id, None)
        return

    eliminated_id = top_voted[0]
    eliminated = imposter_get_player(lobby, eliminated_id)

    if not eliminated:
        await imposter_refund_all(context, chat_id, lobby)
        return

    if eliminated_id == fixer_id:
        # FIXER CAUGHT
        await context.bot.send_message(
            chat_id,
            f"🎯 <b>CORRECT VOTE!</b>\n\n"
            f"Brilliant deduction! You caught the Impostor: "
            f"{imposter_tag(eliminated_id, eliminated['name'])}!\n"
            f"<i>(Their unique word was {lobby['fake_word']})</i>\n\n"
            f"🚨 <b>BUT WAIT...</b>\n"
            f"{imposter_tag(eliminated_id, eliminated['name'])}, you have exactly "
            f"<b>ONE CHANCE</b>.\n"
            f"Type what you think the group's word was right here in the chat!\n"
            f"<b>(You have 30 seconds!)</b>",
            parse_mode="HTML"
        )
        lobby["status"] = "fixer_guessing"
        lobby["awaiting_fixer_guess"] = True
        _asyncio.create_task(imposter_fixer_guess_timer(context, chat_id, lobby))
        return
    else:
        await imposter_eliminate_innocent(context, chat_id, lobby, eliminated_id)

async def imposter_eliminate_innocent(context, chat_id, lobby, eliminated_id):
    """Innocent was voted out — check if fixer wins or game continues"""

    fixer_id = lobby["fixer_id"]
    players = lobby["players"]

    eliminated = imposter_get_player(lobby, eliminated_id)
    if not eliminated:
        await imposter_refund_all(context, chat_id, lobby)
        return

    lobby["players"] = [p for p in players if p["id"] != eliminated_id]
    remaining = lobby["players"]

    if len(remaining) <= 2:
        fixer_still_in = any(p["id"] == fixer_id for p in remaining)

        if fixer_still_in:
            pool = len(players) * 1000

            db = await get_db()
            await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", pool, fixer_id)
            await close_db(db)

            fixer = imposter_get_player(lobby, fixer_id) or {"id": fixer_id, "name": "Unknown"}

            await context.bot.send_message(
                chat_id,
                f"💀 <b>THE IMPOSTOR WINS!</b> 💀\n\n"
                f"You eliminated {imposter_tag(eliminated_id, eliminated['name'])} — an innocent fan!\n\n"
                f"🕵️ <b>The real Impostor was:</b> "
                f"{imposter_tag(fixer_id, fixer['name'])}\n"
                f"<i>(Their unique word was {lobby['fake_word']}, "
                f"the group word was {lobby['real_word']})</i>\n\n"
                f"💰 <b>The Impostor steals the entire pool: {pool:,} credits!</b>",
                parse_mode="HTML"
            )

            imposter_lobbies.pop(chat_id, None)
            return
        else:
            await imposter_refund_all(context, chat_id, lobby)
            return

    await context.bot.send_message(
        chat_id,
        f"❌ <b>WRONG VOTE!</b>\n\n"
        f"{imposter_tag(eliminated_id, eliminated['name'])} was an innocent fan!\n\n"
        f"👥 <b>Remaining players:</b> {len(remaining)}\n"
        f"🔄 <b>Next round starting... Same Impostor, new word!</b>",
        parse_mode="HTML"
    )

    await _asyncio.sleep(3)

    # 🔥 SAME imposter, NEW word
    if FIXER_WORDS:
        new_pair = _random.choice(FIXER_WORDS)
        lobby["real_word"] = new_pair[0]
        lobby["fake_word"] = new_pair[1]
        print(f"🔍 NEW ROUND WORD → Real: {new_pair[0]} | Fake: {new_pair[1]}")
    else:
        print("❌ FIXER_WORDS empty — cannot assign new word!")

    lobby["clues"] = {}
    lobby["votes"] = {}
    lobby["status"] = "playing"
    lobby["resolved_flag"] = False
    lobby["vote_task"] = None
    lobby["awaiting_fixer_guess"] = False

    await imposter_request_new_clues(context, chat_id, lobby)

async def imposter_request_new_clues(context, chat_id, lobby):
    """Ask remaining players for new clues with NEW word"""

    fixer_id = int(lobby["fixer_id"])
    real_word = lobby["real_word"]
    fake_word = lobby["fake_word"]

    await context.bot.send_message(
        chat_id,
        "📩 <b>New Round — Check your DMs!</b>\n\n"
        "Send ONE WORD clue about your NEW word.\n"
        "⏰ You have 60 seconds!",
        parse_mode="HTML"
    )

    dm_failed = []
    for p in lobby["players"]:
        is_fixer = (int(p["id"]) == fixer_id)
        word = fake_word if is_fixer else real_word

        print(f"🔍 ROUND DM → {p['name']} | p_id={p['id']} | fixer_id={fixer_id} | is_fixer={is_fixer} | word={word}")

        if is_fixer:
            dm_text = (
                f"🕵️ <b>YOU ARE STILL THE IMPOSTOR!</b> 🕵️\n"
                f"━━━━━━━━━━━━━━━━━━━━\n\n"
                f"🎯 <b>Theme:</b> Cricket\n"
                f"🔑 <b>Your NEW Secret Word:</b> <code>{word}</code>\n\n"
                f"<b>NEW ROUND — INSTRUCTIONS:</b>\n"
                f"1. You are STILL the impostor (same role).\n"
                f"2. Your word has CHANGED for this round.\n"
                f"3. Reply with ONE WORD describing the new word.\n"
                f"4. Blend in — don't get caught!\n\n"
                f"🏆 If you survive, you win the entire pool!"
            )
        else:
            dm_text = (
                f"🔄 <b>NEW ROUND — Imposter Game</b>\n\n"
                f"🎯 <b>Theme:</b> Cricket\n"
                f"🔑 <b>Your NEW Secret Word:</b> <code>{word}</code>\n\n"
                f"Your word has CHANGED. Send ONE WORD clue.\n"
                f"<i>(You have 60 seconds)</i>"
            )

        try:
            sent = await context.bot.send_message(
                p["id"],
                dm_text,
                parse_mode="HTML"
            )
            p["dm_msg_id"] = sent.message_id
        except Exception as e:
            dm_failed.append(p["name"])
            print(f"❌ DM failed for {p['name']}: {e}")

    if dm_failed:
        await context.bot.send_message(
            chat_id,
            f"⚠️ <b>DM Failed for:</b> {', '.join(dm_failed)}\n\n"
            f"❌ Game aborted. Refunding...",
            parse_mode="HTML"
        )
        await imposter_refund_all(context, chat_id, lobby)
        return

    lobby["status"] = "collecting_clues"
    _asyncio.create_task(imposter_new_round_timer(context, chat_id, lobby))


async def imposter_new_round_timer(context, chat_id, lobby):
    """60 sec for new clues"""
    await _asyncio.sleep(60)

    if chat_id not in imposter_lobbies:
        return
    if lobby["status"] != "collecting_clues":
        return

    # Reveal and vote again
    await imposter_reveal_clues(context, chat_id, lobby)

async def imposter_fixer_guess_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Fixer guess handler with partial match support"""
    msg = update.message
    if not msg:
        return

    chat_id = msg.chat.id
    user = msg.from_user
    text = msg.text or ""
    reply_msg = msg.reply_to_message

    lobby = imposter_lobbies.get(chat_id)
    if not lobby:
        return
    if lobby.get("status") != "fixer_guessing":
        return
    if not lobby.get("awaiting_fixer_guess"):
        return
    if user.id != lobby.get("fixer_id"):
        return

    # Reply-to-bot enforce
    if not reply_msg or not reply_msg.from_user or reply_msg.from_user.id != context.bot.id:
        return

    # Non-text skip
    if not msg.text:
        await msg.reply_text(
            "⚠️ Guess <b>text</b> mein likh ke bhej. Sticker/GIF se guess nahi hota!",
            parse_mode="HTML"
        )
        return

    guess = text.strip()
    if not normalize_word(guess):
        await msg.reply_text(
            "⚠️ Valid word likh bhai (khali/sirf emoji nahi chalega).",
            parse_mode="HTML"
        )
        return

    lobby["awaiting_fixer_guess"] = False
    lobby["status"] = "resolved"

    real_word = lobby["real_word"]
    fake_word = lobby["fake_word"]

    fixer_id = lobby["fixer_id"]
    players = lobby["players"]
    pool = len(players) * 1000

    fixer = imposter_get_player(lobby, fixer_id) or {"id": fixer_id, "name": "Unknown"}

    # 🔥 PARTIAL MATCH CHECK
    if word_matches(guess, real_word):
        # FIXER WINS
        db = await get_db()
        await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", pool, fixer_id)
        await close_db(db)

        await context.bot.send_message(
            chat_id,
            f"😱 <b>THE FIXER STEALS THE WIN!</b> 😱\n\n"
            f"{imposter_tag(fixer_id, fixer['name'])} correctly guessed the group's word: "
            f"<b>{real_word}</b>!\n\n"
            f"<i>(Impostor's word was: {fake_word})</i>\n\n"
            f"💰 <b>The Impostor takes the entire pool: {pool:,} credits!</b>",
            parse_mode="HTML"
        )
    else:
        # FIXER LOSES
        fans = [p for p in players if p["id"] != fixer_id]

        if not fans:
            db = await get_db()
            await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", pool, fixer_id)
            await close_db(db)
        else:
            share = pool // len(fans)
            db = await get_db()
            for fan in fans:
                await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", share, fan["id"])
            await close_db(db)

            fan_mentions = ", ".join([imposter_tag(f["id"], f["name"]) for f in fans])

            await context.bot.send_message(
                chat_id,
                f"🎉 <b>THE MAJORITY WINS!</b> 🎉\n\n"
                f"The Impostor was {imposter_tag(fixer_id, fixer['name'])}.\n"
                f"They guessed <b>\"{text}\"</b>, but the real group word was "
                f"<b>{real_word}</b>!\n\n"
                f"<i>(Impostor's word was: {fake_word})</i>\n\n"
                f"💰 <b>Fans split the pool: {share:,} credits each!</b>\n\n"
                f"🏆 Winners: {fan_mentions}",
                parse_mode="HTML"
            )

    imposter_lobbies.pop(chat_id, None)

async def imposter_fixer_guess_timer(context, chat_id, lobby):
    """30 sec for fixer to guess"""
    await _asyncio.sleep(30)

    if chat_id not in imposter_lobbies:
        return
    if lobby["status"] != "fixer_guessing":
        return
    if not lobby.get("awaiting_fixer_guess"):
        return

    lobby["awaiting_fixer_guess"] = False
    lobby["status"] = "resolved"

    fixer_id = lobby["fixer_id"]
    players = lobby["players"]
    pool = len(players) * 1000

    fixer = imposter_get_player(lobby, fixer_id) or {"id": fixer_id, "name": "Unknown"}
    fans = [p for p in players if p["id"] != fixer_id]

    if fans:
        share = pool // len(fans)
        db = await get_db()
        for fan in fans:
            await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", share, fan["id"])
        await close_db(db)

        fan_mentions = ", ".join([imposter_tag(f["id"], f["name"]) for f in fans])

        await context.bot.send_message(
            chat_id,
            f"⏰ <b>TIME'S UP!</b>\n\n"
            f"The Impostor {imposter_tag(fixer_id, fixer['name'])} failed to guess in time.\n\n"
            f"🎯 <b>Correct word was:</b> {lobby['real_word']}\n"
            f"<i>(Impostor's word was: {lobby['fake_word']})</i>\n\n"
            f"🎉 <b>Fans win! {share:,} credits each.</b>\n\n"
            f"🏆 Winners: {fan_mentions}",
            parse_mode="HTML"
        )

    imposter_lobbies.pop(chat_id, None)

# ============================================================

async def imposter_refund_all(context, chat_id, lobby):
    """Refund all players and delete lobby"""
    db = await get_db()
    for p in lobby["players"]:
        await db.execute("UPDATE users SET balance = balance + 1000 WHERE user_id = $1", p["id"])
    await close_db(db)
    
    if chat_id in imposter_lobbies:
        del imposter_lobbies[chat_id]



# ============ STATS ==========
async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return

    keyboard = [
        [InlineKeyboardButton("🏏 MOST RUNS", callback_data="stats_runs")],
        [InlineKeyboardButton("🎯 MOST WICKETS", callback_data="stats_wickets")],
        [InlineKeyboardButton("⭐ HIGHEST SCORE", callback_data="stats_highest")],
        [InlineKeyboardButton("✅ MOST WINS", callback_data="stats_wins")],
        [InlineKeyboardButton("❌ MOST LOSSES", callback_data="stats_losses")],
        [InlineKeyboardButton("🦆 MOST DUCKS", callback_data="stats_ducks")],
        [InlineKeyboardButton("🏆 OVERALL TOP 5", callback_data="stats_mvp")],
    ]
    await update.message.reply_text("🏏 CRICKET STATS LEADERBOARD\n\nSelect stat to view:", reply_markup=InlineKeyboardMarkup(keyboard))

async def stats_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    user_id = query.from_user.id
    db = await get_db()

    if data == "stats_runs":
        top = await db.fetch("SELECT name, runs FROM cricket_stats ORDER BY runs DESC LIMIT 5")
        msg = "🏏 MOST RUNS LEADERBOARD\n\n"
        medals = ["1.", "2.", "3.", "4.", "5."]
        for i, t in enumerate(top):
            msg += f"{medals[i]} {t['name']} - {t['runs']} runs\n"
        keyboard = [[InlineKeyboardButton("◀️ BACK TO MENU", callback_data="stats_back")]]
        await query.edit_message_text(msg, reply_markup=InlineKeyboardMarkup(keyboard))

    elif data == "stats_wickets":
        top = await db.fetch("SELECT name, wickets FROM cricket_stats ORDER BY wickets DESC LIMIT 5")
        msg = "🎯 MOST WICKETS LEADERBOARD\n\n"
        medals = ["1.", "2.", "3.", "4.", "5."]
        for i, t in enumerate(top):
            msg += f"{medals[i]} {t['name']} - {t['wickets']} wickets\n"
        keyboard = [[InlineKeyboardButton("◀️ BACK TO MENU", callback_data="stats_back")]]
        await query.edit_message_text(msg, reply_markup=InlineKeyboardMarkup(keyboard))

    elif data == "stats_highest":
        top = await db.fetch("SELECT name, highest_score FROM cricket_stats ORDER BY highest_score DESC LIMIT 5")
        msg = "⭐ HIGHEST SCORE LEADERBOARD\n\n"
        medals = ["1.", "2.", "3.", "4.", "5."]
        for i, t in enumerate(top):
            msg += f"{medals[i]} {t['name']} - {t['highest_score']} runs\n"
        keyboard = [[InlineKeyboardButton("◀️ BACK TO MENU", callback_data="stats_back")]]
        await query.edit_message_text(msg, reply_markup=InlineKeyboardMarkup(keyboard))

    elif data == "stats_wins":
        top = await db.fetch("SELECT name, wins FROM cricket_stats ORDER BY wins DESC LIMIT 5")
        msg = "✅ MOST WINS LEADERBOARD\n\n"
        medals = ["1.", "2.", "3.", "4.", "5."]
        for i, t in enumerate(top):
            msg += f"{medals[i]} {t['name']} - {t['wins']} wins\n"
        keyboard = [[InlineKeyboardButton("◀️ BACK TO MENU", callback_data="stats_back")]]
        await query.edit_message_text(msg, reply_markup=InlineKeyboardMarkup(keyboard))

    elif data == "stats_losses":
        top = await db.fetch("SELECT name, losses FROM cricket_stats ORDER BY losses DESC LIMIT 5")
        msg = "❌ MOST LOSSES LEADERBOARD\n\n"
        medals = ["1.", "2.", "3.", "4.", "5."]
        for i, t in enumerate(top):
            msg += f"{medals[i]} {t['name']} - {t['losses']} losses\n"
        keyboard = [[InlineKeyboardButton("◀️ BACK TO MENU", callback_data="stats_back")]]
        await query.edit_message_text(msg, reply_markup=InlineKeyboardMarkup(keyboard))

    elif data == "stats_ducks":
        top = await db.fetch("SELECT name, ducks FROM cricket_stats WHERE ducks > 0 ORDER BY ducks DESC LIMIT 5")
        msg = "🦆 MOST DUCKS LEADERBOARD\n\n"
        medals = ["1.", "2.", "3.", "4.", "5."]
        for i, t in enumerate(top):
            msg += f"{medals[i]} {t['name']} - {t['ducks']} ducks\n"
        keyboard = [[InlineKeyboardButton("◀️ BACK TO MENU", callback_data="stats_back")]]
        await query.edit_message_text(msg, reply_markup=InlineKeyboardMarkup(keyboard))

    elif data == "stats_mvp":
        # 🔥 FIXED: LOSSES AND DUCKS ARE NEGATIVE
        players = await db.fetch("""
            SELECT name, runs, wickets, highest_score, wins, losses, ducks,
                   (runs * 2) + (wickets * 3) + (highest_score * 2) + (wins * 2) - (losses * 2) - (ducks * 5) as total_score
            FROM cricket_stats
            ORDER BY total_score DESC
            LIMIT 5
        """)

        msg = "🏆 OVERALL TOP 5 PLAYERS\n\n"
        medals = ["1.", "2.", "3.", "4.", "5."]

        for i, p in enumerate(players):
            msg += f"{medals[i]} {p['name']}\n"
            msg += f"   Runs: *{p['runs']}*  Wickets: *{p['wickets']}*  HS: *{p['highest_score']}*  Wins: *{p['wins']}*  Losses: *{p['losses']}*"
            if p['ducks'] > 0:
                msg += f"  Ducks: *{p['ducks']}*"
            msg += f"\n\n"

        keyboard = [[InlineKeyboardButton("◀️ BACK TO MENU", callback_data="stats_back")]]
        await query.edit_message_text(msg, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="Markdown")

    elif data == "stats_back":
        keyboard = [
            [InlineKeyboardButton("🏏 MOST RUNS", callback_data="stats_runs")],
            [InlineKeyboardButton("🎯 MOST WICKETS", callback_data="stats_wickets")],
            [InlineKeyboardButton("⭐ HIGHEST SCORE", callback_data="stats_highest")],
            [InlineKeyboardButton("✅ MOST WINS", callback_data="stats_wins")],
            [InlineKeyboardButton("❌ MOST LOSSES", callback_data="stats_losses")],
            [InlineKeyboardButton("🦆 MOST DUCKS", callback_data="stats_ducks")],
            [InlineKeyboardButton("🏆 OVERALL TOP 5", callback_data="stats_mvp")],
        ]
        await query.edit_message_text("🏏 CRICKET STATS LEADERBOARD\n\nSelect stat to view:", reply_markup=InlineKeyboardMarkup(keyboard))

    await close_db(db)

# ============ MYSTATS ==========
async def mystats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    user = update.effective_user
    name = user.first_name if user.first_name else (user.username or "User")

    if not await is_registered(user_id):
        await update.message.reply_text('*❌ Send /start first!*', parse_mode="Markdown")
        return

    db = await get_db()
    stats = await db.fetchrow("SELECT runs, wickets, highest_score, wins, losses, ducks FROM cricket_stats WHERE user_id = $1", user_id)

    if not stats:
        await close_db(db)
        await update.message.reply_text(
            f"*🏏 MY CRICKET STATS*\n\n"
            f"*👤 {name}*\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"*🏏 Runs:* 0 *(📊 Rank: N/A)*\n"
            f"*🎯 Wickets:* 0 *(📊 Rank: N/A)*\n"
            f"*⭐ Highest Score:* 0 *(📊 Rank: N/A)*\n"
            f"*✅ Wins:* 0 *(📊 Rank: N/A)*\n"
            f"*❌ Losses:* 0 *(📊 Rank: N/A)*\n"
            f"*🦆 Ducks:* 0 *(📊 Rank: N/A)*\n"
            f"━━━━━━━━━━━━━━━━━━━━\n\n"
            f"*💡 Play /CLcricket to start!*",
            parse_mode="Markdown"
        )
        return

    runs = stats['runs']
    wickets = stats['wickets']
    highest_score = stats['highest_score']
    wins = stats['wins']
    losses = stats['losses']
    ducks = stats['ducks'] or 0

    runs_rank = await db.fetchval("SELECT COUNT(*) + 1 FROM cricket_stats WHERE runs > $1", runs) if runs > 0 else None
    wickets_rank = await db.fetchval("SELECT COUNT(*) + 1 FROM cricket_stats WHERE wickets > $1", wickets) if wickets > 0 else None
    highest_rank = await db.fetchval("SELECT COUNT(*) + 1 FROM cricket_stats WHERE highest_score > $1", highest_score) if highest_score > 0 else None
    wins_rank = await db.fetchval("SELECT COUNT(*) + 1 FROM cricket_stats WHERE wins > $1", wins) if wins > 0 else None
    losses_rank = await db.fetchval("SELECT COUNT(*) + 1 FROM cricket_stats WHERE losses > $1", losses) if losses > 0 else None
    ducks_rank = await db.fetchval("SELECT COUNT(*) + 1 FROM cricket_stats WHERE ducks > $1", ducks) if ducks > 0 else None

    await close_db(db)

    msg = f"*🏏 MY CRICKET STATS*\n\n"
    msg += f"*👤 {name}*\n"
    msg += f"━━━━━━━━━━━━━━━━━━━━\n"
    msg += f"*🏏 Runs:* {runs} *(📊 Rank: #{runs_rank if runs_rank else 'N/A'})*\n"
    msg += f"*🎯 Wickets:* {wickets} *(📊 Rank: #{wickets_rank if wickets_rank else 'N/A'})*\n"
    msg += f"*⭐ Highest Score:* {highest_score} *(📊 Rank: #{highest_rank if highest_rank else 'N/A'})*\n"
    msg += f"*✅ Wins:* {wins} *(📊 Rank: #{wins_rank if wins_rank else 'N/A'})*\n"
    msg += f"*❌ Losses:* {losses} *(📊 Rank: #{losses_rank if losses_rank else 'N/A'})*\n"
    if ducks > 0:
        msg += f"*🦆 Ducks:* {ducks} *(📊 Rank: #{ducks_rank if ducks_rank else 'N/A'})*\n"
    msg += f"━━━━━━━━━━━━━━━━━━━━"

    await update.message.reply_text(msg, parse_mode="Markdown")


# ============ MATCHES ==========
async def matches(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await is_registered(user_id):
        await update.message.reply_text('*❌ Send /start first!*', parse_mode="Markdown")
        return

    db = await get_db()
    matches_data = await db.fetch("SELECT id, team1, team2, date, locked FROM matches")

    if not matches_data:
        await update.message.reply_text('*📭 No matches found!*', parse_mode="Markdown")
        await close_db(db)
        return

    msg = "*🏏 LIVE MATCHES*\n\n"
    for m in matches_data:
        status = "🔒 LOCKED" if m['locked'] == 1 else "🔓 OPEN"
        msg += f"*🔥 {m['team1']} vs {m['team2']}*\n"
        msg += f"*📅 {m['date']} | {status}*\n"
        if m['locked'] == 0:
            msg += f"*🪙 /bet {m['team1']} <amount> | /bet {m['team2']} <amount>*\n"
        else:
            msg += f"*⚠️ Betting closed!*\n"
        msg += "\n"

    user = await get_user(user_id)
    msg += f"━━━━━━━━━━━━━━━━━━━━━━\n*🪙 Your balance: {user['balance']:,} 🪙*"
    
    await update.message.reply_text(msg, parse_mode="Markdown")
    await close_db(db)

# ============ MYBETS ==========
async def mybets(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
    
    db = await get_db()
    
    bets_data = await db.fetch("""
        SELECT b.id, b.team, b.amount, m.team1, m.team2, m.date, m.locked
        FROM bets b 
        JOIN matches m ON b.match_id = m.id 
        WHERE b.user_id = $1
        ORDER BY m.date DESC
    """, user_id)
    
    await close_db(db)
    
    if not bets_data:
        await update.message.reply_text('📭 No bets placed yet!')
        return
    
    msg = f"🎯 MY BETS ({len(bets_data)})\n\n"
    for i, bet in enumerate(bets_data, 1):
        status = "🔒 LOCKED" if bet['locked'] == 1 else "🔓 OPEN"
        msg += f"{i}️⃣ {bet['team1']} vs {bet['team2']}\n"
        msg += f"   🎯 {bet['team']} | 🪙 {bet['amount']:,}\n"
        msg += f"   📅 {bet['date']} | {status}\n\n"
    
    msg += "━━━━━━━━━━━━━━━━━━━━━━\n"
    msg += "💡 /cancel <number> to cancel bet (only if match is OPEN)"
    
    await update.message.reply_text(msg)

# ============ BET ============
async def bet(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id

    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return

    args = context.args

    if len(args) < 2:
        await update.message.reply_text(
            '❌ Usage: /bet TEAM AMOUNT\n'
            'Example: /bet Sri Lanka 1000\n\n'
            '🪙 Min: 100 | Max: 35,000'
        )
        return

    # Last argument = amount
    try:
        amount = int(args[-1])
    except:
        await update.message.reply_text('❌ Invalid amount')
        return

    # Everything before amount = team name
    team = " ".join(args[:-1]).strip()

    if amount < 100:
        await update.message.reply_text('❌ Minimum 100 credits')
        return

    if amount > 35000:
        await update.message.reply_text(
            '❌ Maximum 35,000 credits per bet!'
        )
        return

    db = await get_db()

    match = await db.fetchrow("""
        SELECT id, team1, team2, locked
        FROM matches
        WHERE LOWER(team1) = LOWER($1)
           OR LOWER(team2) = LOWER($1)
    """, team)

    if not match:
        await update.message.reply_text(
            f'❌ Match with {team} not found!'
        )
        await close_db(db)
        return

    if match['locked'] == 1:
        await update.message.reply_text(
            f'🔒 Match is LOCKED!\n'
            f'Betting closed for {match["team1"]} vs {match["team2"]}'
        )
        await close_db(db)
        return

    bet_count = await db.fetchval("""
        SELECT COUNT(*) FROM bets
        WHERE user_id = $1 AND match_id = $2
    """, user_id, match['id'])

    if bet_count >= 2:
        await update.message.reply_text(
            "❌ You can only place up to 2 bets per match!"
        )
        await close_db(db)
        return

    balance = await db.fetchval(
        "SELECT balance FROM users WHERE user_id = $1",
        user_id
    )

    if balance is None:
        await update.message.reply_text(
            "❌ Your balance could not be found!"
        )
        await close_db(db)
        return

    if balance < amount:
        keyboard = [
        ]

        await update.message.reply_text(
            f"❌ *Insufficient Balance!*\n\n"
            f"🪙 *Need:* {amount:,}\n"
            f"💳 *Have:* {balance:,}\n\n"
            f"💡 *Play games to earn credits!*",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        await close_db(db)
        return

    # Determine selected team
    if match['team1'].lower() == team.lower():
        bet_team = match['team1']
    else:
        bet_team = match['team2']

    await db.execute("""
        INSERT INTO bets (user_id, match_id, team, amount)
        VALUES ($1, $2, $3, $4)
    """, user_id, match['id'], bet_team, amount)

    await db.execute(
        "UPDATE users SET balance = balance - $1 WHERE user_id = $2",
        amount,
        user_id
    )

    # 🔥 INCREMENT TOTAL BETS
    await db.execute(
        "UPDATE users SET total = total + 1 WHERE user_id = $1",
        user_id
    )

    new_bal = await db.fetchval(
        "SELECT balance FROM users WHERE user_id = $1",
        user_id
    )

    await close_db(db)

    team1_escaped = escape_markdown(match['team1'])
    team2_escaped = escape_markdown(match['team2'])
    bet_team_escaped = escape_markdown(bet_team)

    # 🔥 EARN BUTTON
    keyboard = [
    ]

    await update.message.reply_text(
        f"✅ *BET PLACED\\! \\(PENDING\\)*\n\n"
        f"🏏 *{team1_escaped}* vs *{team2_escaped}*\n"
        f"🎯 *{bet_team_escaped}*\n"
        f"🪙 *{amount:,}* 🪙\n\n"
        f"📊 Status: ⏳ *PENDING*\n"
        f"💡 Result will be announced after match ends\\!\n\n"
        f"📊 Current balance: *{new_bal:,}* 🪙",
        parse_mode="MarkdownV2",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # 🔥 FIX: CHECK KARO update.message HAI YA NAHI
    if update.message is None:
        return

    user_id = update.effective_user.id
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return

    args = context.args
    if len(args) < 1:
        await update.message.reply_text('❌ /cancel <bet_number>')
        return

    try:
        bet_number = int(args[0])
    except:
        await update.message.reply_text('❌ Invalid number')
        return

    db = await get_db()
    bets_data = await db.fetch("""
        SELECT b.id, b.amount, m.team1, m.team2, m.locked
        FROM bets b JOIN matches m ON b.match_id = m.id
        WHERE b.user_id = $1 AND m.locked = 0
    """, user_id)

    if bet_number < 1 or bet_number > len(bets_data):
        await update.message.reply_text(f'❌ Choose 1-{len(bets_data)}')
        await close_db(db)
        return

    bet_to_cancel = bets_data[bet_number - 1]
    await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", bet_to_cancel['amount'], user_id)
    await db.execute("DELETE FROM bets WHERE id = $1", bet_to_cancel['id'])

    # 🔥 SAFE DECREMENT (total won se kam nahi hoga)
    await db.execute(
        "UPDATE users SET total = GREATEST(total - 1, won) WHERE user_id = $1",
        user_id
    )

    new_bal = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
    await close_db(db)

    await update.message.reply_text(
        f"✅ BET CANCELLED!\n\n"
        f"🏏 {bet_to_cancel['team1']} vs {bet_to_cancel['team2']}\n"
        f"🪙 Refund: {bet_to_cancel['amount']:,} 🪙\n"
        f"📊 New balance: {new_bal:,} 🪙"
    )


# ============ ALLBETS WITH BUTTONS ============
async def allbets(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show all matches with buttons"""
    user_id = update.effective_user.id
    
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
    
    db = await get_db()
    matches = await db.fetch("SELECT id, team1, team2, locked FROM matches ORDER BY id DESC")
    
    if not matches:
        await update.message.reply_text('📭 No matches found!')
        await close_db(db)
        return
    
    # Summary message
    total_pool = 0
    total_users = set()
    summary_msg = "📊 ALL BETS\n\n"
    
    for i, m in enumerate(matches, 1):
        bets = await db.fetch("SELECT team, amount, user_id FROM bets WHERE match_id = $1", m['id'])
        
        team1_total = sum(b['amount'] for b in bets if b['team'] == m['team1'])
        team2_total = sum(b['amount'] for b in bets if b['team'] == m['team2'])
        unique_users = len(set(b['user_id'] for b in bets))
        
        total_pool += team1_total + team2_total
        for b in bets:
            total_users.add(b['user_id'])
        
        status = "🔓 OPEN" if m['locked'] == 0 else "🔒 LOCKED"
        summary_msg += f"{i}️⃣ {m['team1']} vs {m['team2']} [{status}]\n"
        summary_msg += f"🪙 {m['team1']}: {team1_total:,} | {m['team2']}: {team2_total:,}\n"
        summary_msg += f"👥 Users: {unique_users} | Pool: {team1_total + team2_total:,}\n\n"
    
    summary_msg += f"━━━━━━━━━━━━━━━━━━━━━━\n"
    summary_msg += f"🪙 Total Pool: {total_pool:,}\n"
    summary_msg += f"👥 Total Bets: {len(total_users)} users"
    
    # 🔥 BUTTONS - SIRF MATCHES KE (NO BACK TO SUMMARY)
    keyboard = []
    for i, m in enumerate(matches, 1):
        status = "🔓" if m['locked'] == 0 else "🔒"
        btn_text = f"{i}️⃣ {m['team1']} vs {m['team2']} {status}"
        keyboard.append([InlineKeyboardButton(btn_text, callback_data=f"allbets_detail_{m['id']}")])
    
    # 🔥 YEH LINE HATAO (BACK TO SUMMARY)
    # keyboard.append([InlineKeyboardButton("📊 BACK TO SUMMARY", callback_data="allbets_summary")])
    
    await close_db(db)
    await update.message.reply_text(summary_msg, reply_markup=InlineKeyboardMarkup(keyboard))

async def allbets_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle allbets button clicks"""
    query = update.callback_query
    await query.answer()
    data = query.data
    
    db = await get_db()
    
    # Handle Match Detail
    if data.startswith("allbets_detail_"):
        match_id = int(data.split("_")[2])
        
        match = await db.fetchrow("SELECT id, team1, team2, locked FROM matches WHERE id = $1", match_id)
        
        if not match:
            await query.edit_message_text("❌ Match not found!")
            await close_db(db)
            return
        
        bets_data = await db.fetch("""
            SELECT b.team, b.amount, u.name
            FROM bets b
            JOIN users u ON b.user_id = u.user_id
            WHERE b.match_id = $1
            ORDER BY b.amount DESC
        """, match_id)
        
        team1_amount = 0
        team2_amount = 0
        team1_users = []
        team2_users = []
        
        for bet in bets_data:
            if bet['team'] == match['team1']:
                team1_amount += bet['amount']
                team1_users.append(f"• {bet['name']} - {bet['amount']:,}")
            else:
                team2_amount += bet['amount']
                team2_users.append(f"• {bet['name']} - {bet['amount']:,}")
        
        status = "🔓 OPEN" if match['locked'] == 0 else "🔒 LOCKED"
        
        msg = f"📊 MATCH DETAILS\n\n"
        msg += f"🏏 {match['team1']} vs {match['team2']} [{status}]\n\n"
        
        msg += f"🎯 {match['team1']} (Total: {team1_amount:,} 🪙):\n"
        if team1_users:
            msg += "\n".join(team1_users) + "\n"
        else:
            msg += "   No bets\n"
        
        msg += f"\n🎯 {match['team2']} (Total: {team2_amount:,} 🪙):\n"
        if team2_users:
            msg += "\n".join(team2_users) + "\n"
        else:
            msg += "   No bets\n"
        
        msg += f"\n💣 Total Pool: {team1_amount + team2_amount:,} 🪙"
        
        # 🔥 NO BACK BUTTON - SIRF MESSAGE
        await query.edit_message_text(msg)
        await close_db(db)
        return
    
    # 🔥 SUMMARY HANDLER HATAO (AB ZAROORAT NAHI)
    # if data == "allbets_summary":
    #     ...

async def track_all_activity(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        if update.message and update.message.from_user:
            user_id = update.message.from_user.id
            chat_id = update.message.chat.id

            if not await is_registered(user_id):
                return

            db = await get_db()
            await db.execute("""
                INSERT INTO user_activity (user_id, chat_id, activity_score, last_active)
                VALUES ($1, $2, 1, NOW())
                ON CONFLICT (user_id, chat_id) DO UPDATE SET
                    activity_score = user_activity.activity_score + 1,
                    last_active = NOW()
            """, user_id, chat_id)
            await close_db(db)
    except Exception as e:
        print(f"⚠️ Activity tracking error: {e}")

async def rain(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    chat_type = update.effective_chat.type

    if chat_type not in ['group', 'supergroup']:
        await update.message.reply_text("❌ Groups only!")
        return

    if user_id not in ADMIN_IDS:
        await update.message.reply_text("❌ Admin only!")
        return

    db = await get_db()

    # Check cooldown
    last_rain = await db.fetchval("SELECT last_rain FROM rain_cooldown WHERE chat_id = $1", chat_id)

    if last_rain:
        last_time = last_rain
        next_time = last_time + timedelta(hours=1)
        if datetime.now() < next_time:
            remaining = next_time - datetime.now()
            minutes = remaining.seconds // 60
            await update.message.reply_text(f"⏰ Next rain in {minutes} minutes!")
            await close_db(db)
            return

    # Get active users (last 24 hours) - TOP 10 ONLY
    active_users = await db.fetch("""
        SELECT u.user_id, u.name, ua.activity_score
        FROM user_activity ua
        JOIN users u ON ua.user_id = u.user_id
        WHERE ua.chat_id = $1 AND ua.last_active > NOW() - INTERVAL '24 hours'
        ORDER BY ua.activity_score DESC
        LIMIT 10
    """, chat_id)

    if not active_users:
        await update.message.reply_text("❌ No active users!")
        await close_db(db)
        return

    # 🔥 HAR USER KO 1,000 CREDITS
    per_user_coins = 1000

    results = []

    for user in active_users:
        results.append({
            'user_id': user['user_id'],
            'name': user['name'],
            'coins': per_user_coins
        })

    # Update cooldown
    await db.execute("INSERT INTO rain_cooldown (chat_id, last_rain) VALUES ($1, $2) ON CONFLICT (chat_id) DO UPDATE SET last_rain = $2",
                     chat_id, datetime.now())

    # Send message and update balances
    msg = "🌧️🪙 THE COIN RAIN HAS FALLEN! 🪙🌧️\n\n"

    for i, r in enumerate(results, 1):
        await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", r['coins'], r['user_id'])
        msg += f"{i}. {r['name']} - 🪙 {r['coins']:,} credits\n"

    await close_db(db)
    await update.message.reply_text(msg)


# ============ HISTORY ==========
async def history(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
    
    db = await get_db()
    user = await db.fetchrow("SELECT won, total, points FROM users WHERE user_id = $1", user_id)
    await close_db(db)
    
    if not user:
        await update.message.reply_text('❌ User not found!')
        return
    
    # 🔥 FIX 1: Lost positive karo
    lost = user['total'] - user['won']
    if lost < 0:
        lost = 0
    
    # 🔥 FIX 2: Win rate max 100%
    if user['total'] > 0:
        win_rate = int((user['won'] / user['total']) * 100)
        if win_rate > 100:
            win_rate = 100
    else:
        win_rate = 0
    
    msg = f"📜 BET HISTORY\n\n"
    msg += f"✅ Won: {user['won']}\n"
    msg += f"❌ Lost: {lost}\n"
    msg += f"📊 Win Rate: {win_rate}%\n\n"
    msg += f"🏆 Fantasy Points: {user['points']}"
    
    await update.message.reply_text(msg)


# ============ TOWER CLIMB GAME ============

import random
from datetime import timezone, timedelta
IST = timezone(timedelta(hours=5, minutes=30))
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import CallbackQueryHandler, CommandHandler

# Store active games
tower_games = {}

# Floor configurations
FLOORS = [
    {"floor": 1, "safe": 2, "bombs": 1, "multiplier": 1.3},
    {"floor": 2, "safe": 2, "bombs": 1, "multiplier": 1.7},
    {"floor": 3, "safe": 2, "bombs": 1, "multiplier": 2.2},
    {"floor": 4, "safe": 2, "bombs": 1, "multiplier": 3.4},
    {"floor": 5, "safe": 1, "bombs": 2, "multiplier": 4.0},
    {"floor": 6, "safe": 1, "bombs": 2, "multiplier": 5.0},
]

class TowerGame:
    def __init__(self, user_id, bet):
        self.user_id = user_id
        self.bet = bet
        self.current_floor = 0
        self.multiplier = 1.0
        self.win_amount = bet
        self.game_active = True
        self.doors = self.generate_doors(0)
    
    def generate_doors(self, floor_index):
        """Generate doors for current floor (1=safe, 0=bomb)"""
        floor = FLOORS[floor_index]
        doors = [1] * floor["safe"] + [0] * floor["bombs"]
        random.shuffle(doors)
        return doors
    
    def open_door(self, door_index):
        """Open a door, return (is_safe, win_amount)"""
        if not self.game_active:
            return False, 0
        
        if self.current_floor >= len(FLOORS):
            return False, 0
        
        # Check if door is safe
        is_safe = self.doors[door_index] == 1
        
        if is_safe:
            self.current_floor += 1
            if self.current_floor < len(FLOORS):
                floor = FLOORS[self.current_floor]
                self.multiplier = floor["multiplier"]
                self.win_amount = int(self.bet * self.multiplier)
                self.doors = self.generate_doors(self.current_floor)
            else:
                # All floors completed!
                self.game_active = False
                self.win_amount = int(self.bet * 5.0)
            return True, self.win_amount
        else:
            # Bomb hit
            self.game_active = False
            self.win_amount = 0
            return False, 0
    
    def cashout(self):
        """Cashout current winnings"""
        if not self.game_active:
            return 0
        self.game_active = False
        return self.win_amount
    
    def get_current_floor_data(self):
        if self.current_floor >= len(FLOORS):
            return None
        return FLOORS[self.current_floor]
    
    def get_floor_display(self):
        floor_data = self.get_current_floor_data()
        if not floor_data:
            return "🏆 COMPLETED!"
        
        floor_num = floor_data["floor"]
        safe = floor_data["safe"]
        bombs = floor_data["bombs"]
        multi = floor_data["multiplier"]
        
        if floor_num <= 4:
            emoji = ["🟢", "🟡", "🟠", "🔴"][floor_num - 1]
        else:
            emoji = "💀" if floor_num == 5 else "☠️"
        
        return f"{emoji} FLOOR {floor_num}\n🚪 {safe} Safe | 💣 {bombs} Bombs\n💸 Multiplier: {multi}x"


def get_tower_keyboard(game):
    """Create keyboard for tower game"""
    keyboard = [
        [
            InlineKeyboardButton("🚪 1", callback_data=f"tower_door_{game.user_id}_0"),
            InlineKeyboardButton("🚪 2", callback_data=f"tower_door_{game.user_id}_1"),
            InlineKeyboardButton("🚪 3", callback_data=f"tower_door_{game.user_id}_2")
        ],
        [InlineKeyboardButton("🪙 CASHOUT", callback_data=f"tower_cashout_{game.user_id}")]
    ]
    return InlineKeyboardMarkup(keyboard)


async def tower(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Start Tower Climb game - /tower <amount>"""
    user_id = update.effective_user.id
    
    # 🔥 FIX 1: await lagao
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
    
    args = context.args
    if len(args) < 1:
        await update.message.reply_text(
            "🏰 **TOWER CLIMB**\n\n"
            "Usage: `/tower <amount>`\n"
            "Example: `/tower 500`\n\n"
            "⚡ Min bet: 100\n"
            "⚡ Max bet: 7,000\n"
            "🎯 Climb 6 floors to win 5x!\n"
            "💀 One wrong door = lose all!\n"
            "🪙 Cashout anytime!",
            parse_mode="Markdown"
        )
        return
    
    try:
        bet = int(args[0])
    except:
        await update.message.reply_text("❌ Invalid bet amount!")
        return
    
    if bet < 100:
        await update.message.reply_text("❌ Minimum bet is 100 coins!")
        return
    
    if bet > 7000:
        await update.message.reply_text("❌ Maximum bet is 7,000 coins!")
        return
    
    # 🔥 FIX 2: asyncpg style use karo
    db = await get_db()
    balance = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
    
    if balance is None:
        await update.message.reply_text("❌ User not found! Send /start first!")
        await close_db(db)
        return
    
    if balance < bet:
        await update.message.reply_text(f"❌ Need {bet:,} coins, have {balance:,}")
        await close_db(db)
        return
    
    # Deduct bet
    await db.execute("UPDATE users SET balance = balance - $1 WHERE user_id = $2", bet, user_id)
    await close_db(db)
    
    # Create game
    game = TowerGame(user_id, bet)
    tower_games[user_id] = game
    
    floor_display = game.get_floor_display()
    keyboard = get_tower_keyboard(game)
    
    await update.message.reply_text(
        f"🏰 **TOWER CLIMB**\n\n"
        f"🪙 Bet: {bet:,} coins\n"
        f"📊 {floor_display}\n"
        f"💎 Win: {game.win_amount:,} coins\n\n"
        f"Choose a door:",
        reply_markup=keyboard,
        parse_mode="Markdown"
    )


async def tower_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle tower game button clicks"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    data = query.data
    
    if data.startswith("tower_"):
        parts = data.split("_")
        action = parts[1]
        game_user_id = int(parts[2])
        
        if user_id != game_user_id:
            await query.answer("Not your game!", show_alert=True)
            return
        
        if user_id not in tower_games:
            await query.edit_message_text(
                "❌ No active game!\nUse `/tower <amount>` to start!",
                parse_mode="Markdown"
            )
            return
        
        game = tower_games[user_id]
        
        if not game.game_active:
            await query.edit_message_text(
                "❌ Game already ended!\nUse `/tower <amount>` to start!",
                parse_mode="Markdown"
            )
            return
        
        # Handle cashout
        if action == "cashout":
            win_amount = game.cashout()
            
            if win_amount > 0:
                # 🔥 FIX 3: asyncpg style
                db = await get_db()
                current_bal = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
                await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", win_amount, user_id)
                await close_db(db)
                
                await query.edit_message_text(
                    f"🪙 **CASHOUT!**\n\n"
                    f"🛗 Climbed {game.current_floor}/6 floors\n"
                    f"📈 Multiplier: {game.multiplier}x\n"
                    f"💎 You won: {win_amount:,} coins\n"
                    f"💳 Balance: {current_bal + win_amount:,}\n\n"
                    f"💡 /tower to play again!",
                    parse_mode="Markdown"
                )
                cm_mark(user_id, 'game', 'tower')
                del tower_games[user_id]
                return
            else:
                await query.edit_message_text(
                    f"❌ No winnings to cashout!\n"
                    f"💡 /tower to play again!",
                    parse_mode="Markdown"
                )
                del tower_games[user_id]
                return
        
        # Handle door click
        if action == "door":
            door_index = int(parts[3])
            
            is_safe, win_amount = game.open_door(door_index)
            
            if is_safe:
                # Check if all floors completed
                if game.current_floor >= len(FLOORS):
                    # Full win!
                    # 🔥 FIX 4: asyncpg style
                    db = await get_db()
                    current_bal = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
                    await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", win_amount, user_id)
                    await close_db(db)
                    
                    await query.edit_message_text(
                        f"🎉 **YOU CONQUERED THE TOWER!** 🎉\n\n"
                        f"🏆 All 6 floors cleared!\n"
                        f"💎 You won: {win_amount:,} coins!\n"
                        f"📈 Multiplier: 5x\n"
                        f"💳 Balance: {current_bal + win_amount:,}\n\n"
                        f"👑 YOU ARE THE TOWER MASTER!",
                        parse_mode="Markdown"
                    )
                    cm_mark(user_id, 'game', 'tower')
                    del tower_games[user_id]
                    return
                
                # Continue to next floor
                floor_display = game.get_floor_display()
                keyboard = get_tower_keyboard(game)
                
                await query.edit_message_text(
                    f"🏰 **TOWER CLIMB**\n\n"
                    f"✅ **SAFE!** Floor {game.current_floor}/{len(FLOORS)} cleared!\n\n"
                    f"🪙 Bet: {game.bet:,} coins\n"
                    f"📊 {floor_display}\n"
                    f"💎 Win: {game.win_amount:,} coins\n\n"
                    f"Choose a door:",
                    reply_markup=keyboard,
                    parse_mode="Markdown"
                )
            else:
                # Bomb hit - game over
                await query.edit_message_text(
                    f"💣 **BOOM!**\n\n"
                    f"💀 You hit a bomb on Floor {game.current_floor + 1}!\n"
                    f"💔 Lost: {game.bet:,} coins\n"
                    f"🛗 Climbed: {game.current_floor}/6 floors\n\n"
                    f"😵 Game Over!\n"
                    f"💡 /tower to try again!",
                    parse_mode="Markdown"
                )
                cm_mark(user_id, 'game', 'tower')
                del tower_games[user_id]
                return
        else:
            await query.answer("Invalid action!", show_alert=True)

# ============ BALANCE COMMAND ==========
async def balance(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Check your wallet balance only"""
    user_id = update.effective_user.id
    
    if not await is_registered(user_id):
        await update.message.reply_text('❌ Send /start first!')
        return
    
    db = await get_db()
    balance = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
    await close_db(db)
    
    if balance is None:
        await update.message.reply_text("❌ User not found! Send /start first.")
        return
    
    user = update.effective_user
    name = user.first_name if user.first_name else (user.username or "User")
    
    await update.message.reply_text(
        f"🪙 **BALANCE**\n\n"
        f"👤 {name}\n"
        f"💳 Wallet: **{balance:,}** credits\n\n"
        f"💡 Use /bank to check bank balance",
        parse_mode="Markdown"
    )



# ============ REMOVE DUPLICATE PLAYERS ==========
async def fix_duplicates(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        return
    
    db = await get_db()
    
    # 🔥 Find duplicates with COUNT
    duplicates = await db.fetch("""
        SELECT user_id, player_id, type, COUNT(*) as count
        FROM user_players
        GROUP BY user_id, player_id, type
        HAVING COUNT(*) > 1
    """)
    
    if not duplicates:
        await update.message.reply_text("✅ No duplicate players found!")
        await close_db(db)
        return
    
    removed = 0
    for dup in duplicates:
        user_id = dup['user_id']
        player_id = dup['player_id']
        ptype = dup['type']
        count = dup['count']
        
        # 🔥 Keep only 1, delete rest using CTID
        await db.execute("""
            DELETE FROM user_players 
            WHERE ctid IN (
                SELECT ctid FROM user_players 
                WHERE user_id = $1 AND player_id = $2 AND type = $3
                LIMIT $4 OFFSET 1
            )
        """, user_id, player_id, ptype, count - 1)
        
        removed += count - 1
    
    await close_db(db)
    
    await update.message.reply_text(
        f"✅ FIXED DUPLICATES!\n\n"
        f"🗑️ Removed: {removed} duplicate entries"
    )
async def fix_achievements(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Fix all achievement duplicates - Admin only"""
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text('❌ Admin only!')
        return
    
    db = await get_db()
    
    # 1️⃣ DELETE ALL DUPLICATES (Keep only 1 per user)
    await db.execute("""
        DELETE FROM achievements a
        USING achievements b
        WHERE a.user_id = b.user_id 
        AND a.achievement = b.achievement
        AND a.ctid > b.ctid
    """)
    
    # 2️⃣ ADD UNIQUE CONSTRAINT (Prevent future duplicates)
    try:
        await db.execute("""
            ALTER TABLE achievements 
            ADD CONSTRAINT unique_user_achievement 
            UNIQUE (user_id, achievement)
        """)
    except:
        pass  # Already exists
    
    # 3️⃣ GET FINAL COUNT
    count = await db.fetchval("SELECT COUNT(*) FROM achievements")
    await close_db(db)
    
    await update.message.reply_text(
        f"✅ ACHIEVEMENTS FIXED!\n\n"
        f"📊 Total achievements: {count}\n"
        f"🔒 Duplicate protection added!\n\n"
        f"💡 Now /achievements will show correctly."
    )

# ============ ADD PLAYER ============
async def add_player(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id

    if user_id not in ADMIN_IDS:
        await update.message.reply_text(
            "*❌ Admin only!*",
            parse_mode="Markdown"
        )
        return

    args = context.args

    import cm_core as _cmc
    if len(args) < 4 or args[-3].upper() not in _cmc.FORMATS:
        await update.message.reply_text(
            "*❌ Usage:* `/add_player <player name> <IPL|T20I|ODI|TEST> <OVR> <base_price>`\n\n"
            "*Example:* `/add_player Kohli IPL 95 5000`\n\n"
            "*💡 OVR 1-100 (you set it). Minimum price: 1,000 (or the card's release value if higher)*",
            parse_mode="Markdown"
        )
        return

    try:
        base_price = int(args[-1]); ovr_set = int(args[-2])
    except (ValueError, TypeError):
        await update.message.reply_text("*❌ OVR and price must be numbers!*", parse_mode="Markdown")
        return
    if not 1 <= ovr_set <= 100:
        await update.message.reply_text("*❌ OVR must be between 1 and 100!*", parse_mode="Markdown")
        return

    fmt_a = args[-3].upper()
    q_name = " ".join(args[:-3]).strip().lower()
    cands = [c for c in _cmc.CATALOG if c["f"] == fmt_a and q_name and q_name in c["n"].lower()]
    exact = [c for c in cands if c["n"].lower() == q_name]
    if len(exact) == 1: cands = exact
    if not cands:
        await update.message.reply_text(f"*❌ No {fmt_a} card found for that name!*", parse_mode="Markdown")
        return
    if len(cands) > 1:
        lst = "\n".join(f"• {c['n']}" for c in cands[:10])
        await update.message.reply_text(f"*❌ Many cards match, type the full name:*\n{lst}", parse_mode="Markdown")
        return
    base_card = cands[0]
    card_key = base_card["k"] if ovr_set == base_card["o"] else f"{base_card['k']}@{ovr_set}"
    card = _cmc.BY_KEY[card_key]
    min_price = max(1000, _cmc.release_value(card))
    if base_price < min_price:
        await update.message.reply_text(f"*❌ Base price must be at least {min_price:,} for this card!*", parse_mode="Markdown")
        return
    name = f"{_cmc.EMOJI[_cmc.card_rarity(card)]} {card['n']} · {card['f']} · {card['r']} · OVR {card['o']}"

    db = await get_db()

    # 🔥 CHECK: SIRF 1 ACTIVE PLAYER ALLOWED
    active_count = await db.fetchval(
        "SELECT COUNT(*) FROM auction_players WHERE status = 'active'"
    )

    if active_count >= 1:
        active_player = await db.fetchrow(
            "SELECT id, name, end_time FROM auction_players WHERE status = 'active' LIMIT 1"
        )

        if active_player:
            # Time remaining check
            if active_player['end_time']:
                end_time = active_player['end_time']
                if isinstance(end_time, str):
                    end_time = datetime.fromisoformat(end_time)
                if end_time.tzinfo is None:
                    end_time = end_time.replace(tzinfo=IST)

                remaining = int((end_time - datetime.now(IST)).total_seconds())

                if remaining > 0:
                    h = remaining // 3600
                    m = (remaining % 3600) // 60
                    s = remaining % 60

                    if h > 0:
                        time_str = f"{h}h {m}m {s}s"
                    elif m > 0:
                        time_str = f"{m}m {s}s"
                    else:
                        time_str = f"{s}s"

                    await update.message.reply_text(
                        f"*⚠️ AUCTION ALREADY RUNNING!*\n\n"
                        f"🏏 *Active Player:* {active_player['name']}\n"
                        f"🆔 *ID:* `{active_player['id']}`\n"
                        f"⏰ *Time left:* {time_str}\n\n"
                        f"💡 Wait for auction to end or use `/result_auction {active_player['id']}` to end it manually.",
                        parse_mode="Markdown"
                    )
                    await close_db(db)
                    return

        # Agar active player ka time khatam ho gaya hai
        await update.message.reply_text(
            f"*⚠️ Previous player is still active!*\n\n"
            f"🏏 *Player:* {active_player['name']}\n"
            f"🆔 *ID:* `{active_player['id']}`\n\n"
            f"💡 Use `/result_auction {active_player['id']}` first.",
            parse_mode="Markdown"
        )
        await close_db(db)
        return

    # Check duplicate ID
    await db.execute("ALTER TABLE auction_players ADD COLUMN IF NOT EXISTS card_key TEXT")
    player_id = int(await db.fetchval("SELECT COALESCE(MAX(id), 0) + 1 FROM auction_players"))

    now = datetime.now()

    await db.execute(
        """
        INSERT INTO auction_players
        (id, name, base_price, current_bid, added_by, added_at, end_time, status, card_key)
        VALUES ($1, $2, $3, $4, $5, $6, NULL, 'active', $7)
        """,
        player_id,
        name,
        base_price,
        base_price,
        user_id,
        now,
        card_key
    )

    await close_db(db)

    await update.message.reply_text(
        f"*✅ PLAYER ADDED!*\n\n"
        f"*🏏 Name:* {name}\n"
        f"*🪙 Base Price:* {base_price:,}\n"
        f"*🆔 ID:* {player_id}\n"
        f"*⏰ Time:* TBD\n\n"
        f"*💡 Use /players to see player*\n"
        f"*💡 Use /settime {player_id} 2H to set timer*",
        parse_mode="Markdown"
    )

# ============ PLAYERS LIST ============
# ============ PLAYERS LIST ============
async def players(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await is_registered(user_id):
        await update.message.reply_text('*❌ Send /start first!*', parse_mode="Markdown")
        return

    db = await get_db()

    players_data = await db.fetch("""
        SELECT id, name, base_price, current_bid, highest_bidder, end_time, photo, locked, lock_time
        FROM auction_players
        WHERE status = 'active'
        ORDER BY id
    """)

    if not players_data:
        await update.message.reply_text("*📭 No players available right now!*", parse_mode="Markdown")
        await close_db(db)
        return

    now_naive_ist = datetime.now(IST).replace(tzinfo=None)

    for p in players_data:
        # ============ COUNTDOWN ============
        if p['end_time']:
            end_time = p['end_time']
            if isinstance(end_time, str):
                end_time = datetime.fromisoformat(end_time)

            if end_time.tzinfo is not None:
                end_time = end_time.replace(tzinfo=None)

            remaining = int((end_time - now_naive_ist).total_seconds())

            if remaining <= 0:
                time_left = "⌛ *ENDED*"
            else:
                h = remaining // 3600
                m = (remaining % 3600) // 60
                s = remaining % 60
                if h > 0:
                    time_left = f"⏰ *{h}h {m}m {s}s*"
                elif m > 0:
                    time_left = f"⏰ *{m}m {s}s*"
                else:
                    time_left = f"⏰ *{s}s*"
        else:
            time_left = "*⏰ TBD*"

        # ============ BIDDER NAME ============
        bidder_name = "No bids"
        if p['highest_bidder']:
            bidder = await db.fetchval(
                "SELECT name FROM users WHERE user_id = $1",
                p['highest_bidder']
            )
            bidder_name = bidder if bidder else "Unknown"

        # ============ LOCKED STATUS ============
        if p.get('locked') == 1:
            lock_time = p.get('lock_time') or "9:00 PM IST"
            lock_status = f"🔒 *Bidding will start at {lock_time}*"
        else:
            lock_status = "🔓 *Bidding open*"

        # ============ CAPTION ============
        caption = (
            f"🏏 *PLAYER #{p['id']}*\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 *Name:* {p['name']}\n"
            f"🪙 *Base Price:* {p['base_price']:,}\n"
            f"🔥 *Current Bid:* {p['current_bid']:,}\n"
            f"👑 *Highest Bidder:* {bidder_name}\n"
            f"{time_left}\n"
            f"{lock_status}\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"💡 `/bid {p['id']} <amount>` to bid"
        )

        # ============ SEND ============
        if p['photo']:
            try:
                await update.message.reply_photo(
                    photo=p['photo'],
                    caption=caption,
                    parse_mode="Markdown"
                )
            except:
                await update.message.reply_text(caption, parse_mode="Markdown")
        else:
            await update.message.reply_text(caption, parse_mode="Markdown")

    await close_db(db)

# ============ FAV PLAYER ============
async def fav(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id

    if not await is_registered(user_id):
        await update.message.reply_text('*❌ Send /start first!*', parse_mode="Markdown")
        return

    args = context.args
    if len(args) < 1:
        await update.message.reply_text(
            "*❌ Usage:* `/fav <player_id>`\n\n"
            "*Example:* `/fav 1`\n\n"
            "*💡 Use /myteam to see your players*",
            parse_mode="Markdown"
        )
        return

    try:
        player_id = int(args[0])
    except:
        await update.message.reply_text("*❌ Invalid player ID!*", parse_mode="Markdown")
        return

    db = await get_db()

    # Check if user owns this player
    owns = await db.fetchval("""
        SELECT player_id FROM user_players
        WHERE user_id = $1 AND player_id = $2
    """, user_id, player_id)

    if not owns:
        await update.message.reply_text(
            "*❌ You don't own this player!*\n\n"
            "*💡 Use /myteam to see your players*",
            parse_mode="Markdown"
        )
        await close_db(db)
        return

    # Get player name
    player_name = await db.fetchval(
        "SELECT name FROM auction_players WHERE id = $1",
        player_id
    )

    # Save as fav
    await db.execute(
        "UPDATE users SET fav_player = $1 WHERE user_id = $2",
        player_id, user_id
    )

    await close_db(db)

    await update.message.reply_text(
        f"⭐ *FAV PLAYER SET!*\n\n"
        f"🏏 *{player_name}*\n"
        f"🆔 ID: `{player_id}`\n\n"
        f"💡 Use `/myteam` to see your fav player's photo",
        parse_mode="Markdown"
    )


# ============ UNFAV PLAYER ============
async def unfav(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id

    if not await is_registered(user_id):
        await update.message.reply_text('*❌ Send /start first!*', parse_mode="Markdown")
        return

    db = await get_db()
    await db.execute("UPDATE users SET fav_player = 0 WHERE user_id = $1", user_id)
    await close_db(db)

    await update.message.reply_text(
        "✅ *Favourite player removed!*",
        parse_mode="Markdown"
    )

# ============ SET AUCTION TIME ============
async def settime(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("*❌ Admin only!*", parse_mode="Markdown")
        return

    args = context.args

    if len(args) < 2:
        await update.message.reply_text(
            "*❌ Usage:* `/settime <player_id> <time>`\n\n"
            "*Examples:*\n"
            "`/settime 1 30S` → 30 seconds\n"
            "`/settime 1 5M` → 5 minutes\n"
            "`/settime 1 2H` → 2 hours\n"
            "`/settime 1 1D` → 1 day",
            parse_mode="Markdown"
        )
        return

    try:
        player_id = int(args[0])
    except:
        await update.message.reply_text("*❌ Invalid player ID!*", parse_mode="Markdown")
        return

    time_str = args[1].upper().strip()

    try:
        if time_str.endswith("S"):
            seconds = int(time_str[:-1])
        elif time_str.endswith("M"):
            seconds = int(time_str[:-1]) * 60
        elif time_str.endswith("H"):
            seconds = int(time_str[:-1]) * 3600
        elif time_str.endswith("D"):
            seconds = int(time_str[:-1]) * 86400
        else:
            await update.message.reply_text(
                "*❌ Invalid time format!*\nUse: `30S` / `5M` / `2H` / `1D`",
                parse_mode="Markdown"
            )
            return
    except:
        await update.message.reply_text("*❌ Invalid time!*", parse_mode="Markdown")
        return

    if seconds <= 0:
        await update.message.reply_text("*❌ Time must be greater than 0!*", parse_mode="Markdown")
        return

    db = await get_db()

    player = await db.fetchrow(
        "SELECT name, status FROM auction_players WHERE id = $1",
        player_id
    )

    if not player:
        await update.message.reply_text("*❌ Player not found!*", parse_mode="Markdown")
        await close_db(db)
        return

    if player["status"] != "active":
        await update.message.reply_text(
            "*❌ Player is not active anymore!*",
            parse_mode="Markdown"
        )
        await close_db(db)
        return

    # 🔥 FIX: Calculate end_time properly
    # Current IST time (aware)
    now_ist = datetime.now(IST)
    # end_time in IST (aware) — for display
    end_time_ist = now_ist + timedelta(seconds=seconds)
    # end_time naive IST — for DB (strips timezone info, keeps IST clock time)
    end_time_db = end_time_ist.replace(tzinfo=None)

    await db.execute(
        "UPDATE auction_players SET end_time = $1 WHERE id = $2",
        end_time_db,
        player_id
    )

    await close_db(db)

    # 🔥 Pretty duration display
    if seconds >= 86400:
        pretty = f"{seconds // 86400}D"
    elif seconds >= 3600:
        pretty = f"{seconds // 3600}H"
    elif seconds >= 60:
        pretty = f"{seconds // 60}M"
    else:
        pretty = f"{seconds}S"

    # 🔥 Display IST time directly (NO extra add)
    await update.message.reply_text(
        f"*✅ TIME SET!*\n\n"
        f"*🏏 Player:* {player['name']} (ID: `{player_id}`)\n"
        f"*⏰ Duration:* {pretty} ({seconds}s)\n"
        f"*📅 Ends at:* {end_time_ist.strftime('%d %b %Y, %I:%M:%S %p')} IST\n\n"
        f"*🔒 Player will auto-lock when timer ends*\n"
        f"*📩 Admin will be notified*",
        parse_mode="Markdown"
    )


# ============ SET PLAYER PHOTO ============
async def setplayer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("*❌ Admin only!*", parse_mode="Markdown")
        return

    if not update.message.reply_to_message:
        await update.message.reply_text(
            "*❌ Reply to a photo with:* `/setplayer <player_id>`\n\n"
            "*Example:*\n"
            "1. Reply to player's photo\n"
            "2. Send: `/setplayer 1`",
            parse_mode="Markdown"
        )
        return

    if not update.message.reply_to_message.photo:
        await update.message.reply_text(
            "*❌ Reply must be to a PHOTO!*",
            parse_mode="Markdown"
        )
        return

    args = context.args
    if len(args) < 1:
        await update.message.reply_text(
            "*❌ Usage:* `/setplayer <player_id>`",
            parse_mode="Markdown"
        )
        return

    try:
        player_id = int(args[0])
    except:
        await update.message.reply_text("*❌ Invalid player ID!*", parse_mode="Markdown")
        return

    photo_file_id = update.message.reply_to_message.photo[-1].file_id

    db = await get_db()

    player = await db.fetchrow(
        "SELECT name, status FROM auction_players WHERE id = $1",
        player_id
    )

    if not player:
        await update.message.reply_text("*❌ Player not found!*", parse_mode="Markdown")
        await close_db(db)
        return

    await db.execute(
        "UPDATE auction_players SET photo = $1 WHERE id = $2",
        photo_file_id,
        player_id
    )

    await close_db(db)

    await update.message.reply_text(
        f"*✅ PLAYER PHOTO SET!*\n\n"
        f"*🏏 Player:* {player['name']}\n"
        f"*🆔 ID:* `{player_id}`\n\n"
        f"*💡 Photo will now appear in /players and /bid*",
        parse_mode="Markdown"
    )

# ============ AUCTION AUTO-LOCK BACKGROUND TASK ============
async def auction_auto_lock(app):
    while True:
        try:
            await asyncio.sleep(15)

            db = await get_db()

            now_naive_ist = datetime.now(IST).replace(tzinfo=None)

            expired = await db.fetch("""
                SELECT id, name, current_bid, highest_bidder, end_time
                FROM auction_players
                WHERE status = 'active'
                  AND end_time IS NOT NULL
            """)

            for player in expired:
                end_time = player["end_time"]
                if end_time is None:
                    continue
                if isinstance(end_time, str):
                    end_time = datetime.fromisoformat(end_time)
                if end_time.tzinfo is not None:
                    end_time = end_time.replace(tzinfo=None)

                if now_naive_ist < end_time:
                    continue

                player_id = player["id"]
                player_name = player["name"]
                current_bid = player["current_bid"]
                highest_bidder = player["highest_bidder"]

                await db.execute(
                    "UPDATE auction_players SET status = 'ended' WHERE id = $1",
                    player_id
                )

                winner_name = "No bids"
                if highest_bidder:
                    winner_name = await db.fetchval(
                        "SELECT name FROM users WHERE user_id = $1",
                        highest_bidder
                    ) or "Unknown"

                for admin_id in ADMIN_IDS:
                    try:
                        await app.bot.send_message(
                            admin_id,
                            f"🔔 *AUCTION ENDED!*\n\n"
                            f"🏏 *Player:* {player_name}\n"
                            f"🆔 *ID:* `{player_id}`\n"
                            f"🪙 *Final Bid:* {current_bid:,}\n"
                            f"👤 *Highest Bidder:* {winner_name}\n\n"
                            f"💡 Use `/result_auction {player_id}` to declare winner",
                            parse_mode="Markdown"
                        )
                    except:
                        pass

            try:
                await close_db(db)
            except:
                pass

        except Exception as e:
            print(f"⚠️ Auto-lock error: {e}")
            await asyncio.sleep(5)

# ============ BID ============
# ============ BID ============
async def bid(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    chat_id = update.message.chat.id
    chat_type = update.message.chat.type

    # 🔥 ONLY ALLOWED IN CL PLAYZONE GROUP
    CL_PLAYZONE_GC_ID = -1003011263365

    if chat_type not in ['group', 'supergroup'] or chat_id != CL_PLAYZONE_GC_ID:
        await update.message.reply_text(
            "*🚫 BID ONLY IN CL PLAYZONE!*\n\n"
            "*Join here to bid:*",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("👥 JOIN CL PLAYZONE", url="https://t.me/clbotplayzone")]
            ])
        )
        return

    if not await is_registered(user_id):
        await update.message.reply_text(
            "*❌ Send /start first!*",
            parse_mode="Markdown"
        )
        return

    args = context.args

    if len(args) < 2:
        await update.message.reply_text(
            "*❌ Usage:* `/bid <player_id> <amount>`\n\n"
            "*Example:* `/bid 1 60000`",
            parse_mode="Markdown"
        )
        return

    try:
        player_id = int(args[0])
        amount = int(args[1])
    except (ValueError, TypeError):
        await update.message.reply_text(
            "*❌ Invalid input! Use numbers only.*",
            parse_mode="Markdown"
        )
        return

    if amount < 1000:
        await update.message.reply_text(
            "*❌ Minimum bid is 1,000!*",
            parse_mode="Markdown"
        )
        return

    db = await get_db()

    player = await db.fetchrow(
        "SELECT * FROM auction_players WHERE id = $1 AND status = 'active'",
        player_id
    )

    if not player:
        await update.message.reply_text(
            "*❌ Player not found or auction ended!*",
            parse_mode="Markdown"
        )
        await close_db(db)
        return

    # ============ CHECK IF LOCKED ============
    if player.get("locked") == 1:
        lock_time = player.get("lock_time") or "9:00 PM IST"
        await update.message.reply_text(
            f"🔒 *BIDDING LOCKED*\n\n"
            f"🏏 *Player:* {player['name']}\n\n"
            f"⏰ *Bidding will start at {lock_time}*\n"
            f"*Stay tuned!*",
            parse_mode="Markdown"
        )
        await close_db(db)
        return

    # ============ END TIME CHECK ============
    end_time = player["end_time"]

    if end_time is not None and isinstance(end_time, str):
        end_time = datetime.fromisoformat(end_time)

    if end_time is not None:
        if end_time.tzinfo is not None:
            end_time = end_time.replace(tzinfo=None)

        now_naive_ist = datetime.now(IST).replace(tzinfo=None)

        if now_naive_ist > end_time:
            await update.message.reply_text(
                "*⏰ Auction for this player has ended!*",
                parse_mode="Markdown"
            )
            await close_db(db)
            return

        remaining_seconds = int((end_time - now_naive_ist).total_seconds())
        if remaining_seconds < 0:
            remaining_seconds = 0

        hours = remaining_seconds // 3600
        minutes = (remaining_seconds % 3600) // 60
        seconds = remaining_seconds % 60

        if hours > 0:
            remaining_time = f"{hours}h {minutes}m"
        elif minutes > 0:
            remaining_time = f"{minutes}m {seconds}s"
        else:
            remaining_time = f"{seconds}s"
    else:
        remaining_time = "TBD"

    # ============ BID CHECK ============
    if amount <= player["current_bid"]:
        await update.message.reply_text(
            f"*❌ Bid must be higher than current bid!*\n\n"
            f"*Current Bid:* {player['current_bid']:,}\n"
            f"*Minimum Bid:* {player['current_bid'] + 1:,}",
            parse_mode="Markdown"
        )
        await close_db(db)
        return

    # ============ SAVE PREVIOUS INFO ============
    previous_bidder = player["highest_bidder"]
    previous_bid = player["current_bid"]

    # ============ CALCULATE DEDUCTION ============
    # Logic:
    # - Same user re-bid → only pay difference
    # - New user bid → refund previous, deduct full

    if previous_bidder == user_id:
        # 🔥 SAME USER — sirf difference
        deduct_amount = amount - previous_bid
        refund_amount = 0
        refund_to = None
    else:
        # 🔥 NEW USER
        deduct_amount = amount
        refund_amount = previous_bid
        refund_to = previous_bidder

    # ============ CHECK BALANCE ============
    balance = await db.fetchval(
        "SELECT balance FROM users WHERE user_id = $1",
        user_id
    )

    if balance is None:
        balance = 0

    if balance < deduct_amount:
        await update.message.reply_text(
            f"*❌ Insufficient balance!*\n\n"
            f"*Your Balance:* {balance:,}\n"
            f"*Required:* {deduct_amount:,}",
            parse_mode="Markdown"
        )
        await close_db(db)
        return

    # ============ REFUND PREVIOUS BIDDER ============
    if refund_to and refund_amount > 0:
        await db.execute(
            "UPDATE users SET balance = balance + $1 WHERE user_id = $2",
            refund_amount,
            refund_to
        )

    # ============ DEDUCT FROM CURRENT BIDDER ============
    await db.execute(
        "UPDATE users SET balance = balance - $1 WHERE user_id = $2",
        deduct_amount,
        user_id
    )

    # ============ UPDATE CURRENT BID ============
    await db.execute(
        "UPDATE auction_players SET current_bid = $1, highest_bidder = $2 WHERE id = $3",
        amount,
        user_id,
        player_id
    )

    # ============ SAVE BID HISTORY ============
    await db.execute(
        "INSERT INTO bid_history (player_id, user_id, amount, bid_at) VALUES ($1, $2, $3, $4)",
        player_id,
        user_id,
        amount,
        datetime.now(IST).replace(tzinfo=None)
    )

    # ============ GET NEW BALANCE ============
    new_balance = await db.fetchval(
        "SELECT balance FROM users WHERE user_id = $1",
        user_id
    )

    await close_db(db)

    # ============ SEND OUTBID ALERT (DM) ============
    if refund_to and refund_to != user_id:
        try:
            await context.bot.send_message(
                refund_to,
                f"⚠️ *YOU'VE BEEN OUTBID!*\n\n"
                f"🏏 *Player:* {player['name']}\n"
                f"🪙 *Your Bid:* {previous_bid:,}\n"
                f"🔥 *New Bid:* {amount:,}\n\n"
                f"✅ *Refunded:* {previous_bid:,} credits\n\n"
                f"💡 Bid again to reclaim!\n"
                f"`/bid {player_id} {amount + 1000}`",
                parse_mode="Markdown"
            )
        except:
            pass

    # ============ OUTPUT WITH PHOTO ============
    caption = (
        f"✅ *BID PLACED!*\n\n"
        f"🏏 *Player:* {player['name']}\n"
        f"🪙 *Your Bid:* {amount:,}\n"
        f"👤 *Current Highest:* You\n"
        f"⏰ *Time left:* {remaining_time}\n\n"
        f"💳 *Your balance:* {new_balance:,}"
    )

    if player["photo"]:
        await update.message.reply_photo(
            photo=player["photo"],
            caption=caption,
            parse_mode="Markdown"
        )
    else:
        await update.message.reply_text(caption, parse_mode="Markdown")

# ============ RESULT AUCTION ============
async def result_auction(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id not in ADMIN_IDS:
        await update.message.reply_text("*❌ Admin only!*", parse_mode="Markdown")
        return

    args = context.args
    if len(args) < 1:
        await update.message.reply_text(
            "*❌ Usage:* `/result_auction <player_id>`",
            parse_mode="Markdown"
        )
        return

    try:
        player_id = int(args[0])
    except:
        await update.message.reply_text("*❌ Invalid player ID!*", parse_mode="Markdown")
        return

    db = await get_db()

    # 🔥 FIX: Accept both 'active' and 'ended'
    player = await db.fetchrow(
        "SELECT * FROM auction_players WHERE id = $1 AND status IN ('active', 'ended')",
        player_id
    )

    if not player:
        await update.message.reply_text(
            "*❌ Player not found or already sold!*",
            parse_mode="Markdown"
        )
        await close_db(db)
        return

    if not player['highest_bidder']:
        await update.message.reply_text(
            "*❌ No bids placed on this player!*",
            parse_mode="Markdown"
        )
        await close_db(db)
        return

    try:
        card_key = player['card_key']
    except Exception:
        card_key = None
    if not card_key:
        await update.message.reply_text("*❌ Old players were removed. Only card auctions work now (/add_player).*", parse_mode="Markdown")
        await close_db(db)
        return

    winner_id = player['highest_bidder']
    winner_name = await db.fetchval("SELECT name FROM users WHERE user_id = $1", winner_id)
    winning_bid = player['current_bid']

    # 🔥 Mark as sold
    await db.execute(
        "UPDATE auction_players SET status = 'sold' WHERE id = $1",
        player_id
    )

    # 🔥 Give the CARD to the winner (credits were already held when bidding)
    import cm_cmds as _cmm
    _cmm._close_db and await _cmm._close_db(await _cmm._db())
    await db.execute(
        "INSERT INTO cm_cards (user_id, card_key, source) VALUES ($1, $2, 'auction')",
        winner_id, card_key
    )

    await close_db(db)

    # 🔥 DM winner
    try:
        await context.bot.send_message(
            winner_id,
            f"🎉 *CONGRATULATIONS!*\n\n"
            f"🏏 You won *{player['name']}*!\n"
            f"🪙 Winning Bid: *{winning_bid:,}*\n\n"
            f"💡 Card added! Check /mycards",
            parse_mode="Markdown"
        )
    except:
        pass

    # 🔥 Public announcement
    await update.message.reply_text(
        f"🏆 *AUCTION RESULT!*\n\n"
        f"🏏 *Player:* {player['name']}\n"
        f"👤 *Winner:* {winner_name} 🎉\n"
        f"🪙 *Winning Bid:* {winning_bid:,}\n\n"
        f"✅ *Card added to {winner_name}'s collection!*",
        parse_mode="Markdown"
    )

# ============ MY TEAM ============
async def myteam(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await is_registered(user_id):
        await update.message.reply_text('*❌ Send /start first!*', parse_mode="Markdown")
        return

    db = await get_db()

    # Get fav player ID
    fav_id = await db.fetchval(
        "SELECT fav_player FROM users WHERE user_id = $1",
        user_id
    )

    # Get all players owned
    players = await db.fetch("""
        SELECT p.id, p.name, p.base_price, p.current_bid, p.photo, up.purchased_at
        FROM user_players up
        JOIN auction_players p ON up.player_id = p.id
        WHERE up.user_id = $1
        ORDER BY up.purchased_at DESC
    """, user_id)

    if not players:
        await update.message.reply_text(
            "*📭 You haven't won any players yet!*\n\n"
            "*💡 Bid on players using /players*",
            parse_mode="Markdown"
        )
        await close_db(db)
        return

    total = sum(p['current_bid'] for p in players)
    count = len(players)

    user = update.effective_user
    name = user.first_name if user.first_name else (user.username or "User")

    # ============ FIND FAV PLAYER ============
    fav_player = None
    if fav_id:
        for p in players:
            if p['id'] == fav_id:
                fav_player = p
                break

    # ============ BUILD TEXT ============
    msg = (
        f"🏏 *{name}'s CRICKET TEAM*\n"
        f"━━━━━━━━━━━━━━━━━━━━\n\n"
    )

    for i, p in enumerate(players, 1):
        try:
            purchased_date = p['purchased_at']
            if purchased_date:
                if hasattr(purchased_date, 'strftime'):
                    date_str = purchased_date.strftime("%d %b %Y")
                else:
                    date_str = str(purchased_date)[:10]
            else:
                date_str = "N/A"
        except:
            date_str = "N/A"

        star = "⭐ " if p['id'] == fav_id else ""

        msg += (
            f"{star}*{i}. {p['name']}*\n"
            f"   🪙 Bought: {p['current_bid']:,}\n"
            f"   📊 Base: {p['base_price']:,}\n"
            f"   📅 {date_str}\n\n"
        )

    msg += (
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🏆 *Total Players:* {count}\n"
        f"🪙 *Total Value:* {total:,}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"💡 `/fav <id>` to set favourite player"
    )

    # ============ SEND ============
    if fav_player and fav_player['photo']:
        # Photo + caption (single message)
        try:
            await update.message.reply_photo(
                photo=fav_player['photo'],
                caption=msg,
                parse_mode="Markdown"
            )
        except:
            await update.message.reply_text(msg, parse_mode="Markdown")
    else:
        await update.message.reply_text(msg, parse_mode="Markdown")

    await close_db(db)

# ============ RESET AUCTION (ADMIN) ============
async def reset_auction(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("*❌ Admin only!*", parse_mode="Markdown")
        return

    # Confirm with args
    args = context.args
    if len(args) < 1 or args[0].lower() != "confirm":
        await update.message.reply_text(
            "*⚠️ WARNING!*\n\n"
            "Ye command **SAARA DATA** delete karegi:\n"
            "• Saare auction players\n"
            "• Saare bids\n"
            "• Saare user teams (myteam)\n"
            "• Saare fav players\n\n"
            "*Confirm karne ke liye:*\n"
            "`/reset_auction confirm`",
            parse_mode="Markdown"
        )
        return

    db = await get_db()

    try:
        # Delete all auction data
        await db.execute("DELETE FROM bid_history")
        await db.execute("DELETE FROM user_players")
        await db.execute("DELETE FROM auction_players")

        # Reset fav_player for all users
        await db.execute("UPDATE users SET fav_player = 0")

        await close_db(db)

        await update.message.reply_text(
            "*✅ AUCTION RESET COMPLETE!*\n\n"
            "🗑️ Deleted:\n"
            "• All auction players\n"
            "• All bids\n"
            "• All user teams\n"
            "• All fav players\n\n"
            "*💡 Ab aap naye player add kar sakte ho:*\n"
            "`/add_player 1 Virat 5000`",
            parse_mode="Markdown"
        )

    except Exception as e:
        import traceback
        traceback.print_exc()
        try:
            await close_db(db)
        except:
            pass
        await update.message.reply_text(
            f"❌ Error: `{type(e).__name__}: {e}`",
            parse_mode="Markdown"
        )

# ============ TOP COLLECTORS ==========
async def top(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await is_registered(user_id):
        await update.message.reply_text('*❌ Send /start first!*', parse_mode="Markdown")
        return

    db = await get_db()

    tops = await db.fetch("""
        SELECT u.name, COUNT(up.player_id) as count, COALESCE(SUM(p.current_bid), 0) as total
        FROM user_players up
        JOIN auction_players p ON up.player_id = p.id
        JOIN users u ON up.user_id = u.user_id
        GROUP BY u.user_id, u.name
        ORDER BY total DESC
        LIMIT 10
    """)

    if not tops:
        await update.message.reply_text("*🏆 TOP COLLECTORS*\n\n*No one has won any players yet!*", parse_mode="Markdown")
        await close_db(db)
        return

    msg = "*🏆 TOP COLLECTORS*\n\n"
    medals = ["🥇", "🥈", "🥉"]
    for i, t in enumerate(tops, 1):
        medal = medals[i-1] if i <= 3 else f"{i}."
        msg += f"*{medal} {t['name']} - {t['count']} players ({t['total']:,} 🪙)*\n"

    await update.message.reply_text(msg, parse_mode="Markdown")
    await close_db(db)

# ============ REMOVE PLAYER WITH REFUND ==========
async def rmplayer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id not in ADMIN_IDS:
        await update.message.reply_text("*❌ Admin only!*", parse_mode="Markdown")
        return

    args = context.args
    if len(args) < 1:
        await update.message.reply_text(
            "*❌ Usage:* `/rmplayer <player_id>`\n\n"
            "*Example:* `/rmplayer 1`\n\n"
            "*💡 All bidders will get a refund.*",
            parse_mode="Markdown"
        )
        return

    try:
        player_id = int(args[0])
    except:
        await update.message.reply_text("*❌ Invalid player ID!*", parse_mode="Markdown")
        return

    db = await get_db()

    player = await db.fetchrow("SELECT name, highest_bidder, current_bid FROM auction_players WHERE id = $1", player_id)
    if not player:
        await update.message.reply_text("*❌ Player not found!*", parse_mode="Markdown")
        await close_db(db)
        return

    # 🔥 GET ALL BIDDERS
    bidders = await db.fetch("SELECT DISTINCT user_id, amount FROM bid_history WHERE player_id = $1", player_id)

    refund_count = 0
    refund_total = 0

    # 🔥 REFUND ALL BIDDERS
    for bid in bidders:
        await db.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", bid['amount'], bid['user_id'])
        refund_count += 1
        refund_total += bid['amount']

    # 🔥 DELETE FROM AUCTION_PLAYERS
    await db.execute("DELETE FROM auction_players WHERE id = $1", player_id)

    # 🔥 DELETE FROM USER_PLAYERS (AGAR KISI NE KHARIDA HO)
    await db.execute("DELETE FROM user_players WHERE player_id = $1", player_id)

    # 🔥 DELETE BID HISTORY
    await db.execute("DELETE FROM bid_history WHERE player_id = $1", player_id)

    await close_db(db)

    await update.message.reply_text(
        f"*🗑️ PLAYER REMOVED + REFUNDED!*\n\n"
        f"*🏏 Name:* {player['name']}\n"
        f"*🆔 ID:* {player_id}\n\n"
        f"*🪙 Refunded {refund_count} users*\n"
        f"*🪙 Total Refund: {refund_total:,} 🪙*\n\n"
        f"*✅ Removed from auction, teams, and history!*",
        parse_mode="Markdown"
    )


# ============ PING ==========
async def ping(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if not msg:
        return

    try:
        import time
        start_time = time.time()

        # Send initial message
        temp_msg = await msg.reply_text("🏓 Pinging...")

        end_time = time.time()
        latency = (end_time - start_time) * 1000

        await temp_msg.edit_text(
            f"*🏓 Pong!*\n"
            f"*⏱️ Latency:* {latency:.2f}ms\n"
            f"*💎 Gamble Man is active.*",
            parse_mode="Markdown"
        )

    except Exception as e:
        if "503" in str(e):
            print("⚠️ Proxy 503: Ping failed.")
            try:
                await msg.reply_text("🏓 Pong! (Lag detected)")
            except:
                pass
        else:
            print(f"❌ Ping Error: {e}")



# ============ LOGIN ============
async def login(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id

    if not await is_registered(user_id):
        await update.message.reply_text("❌ Send /start first!")
        return

    db = await get_db()

    try:
        today = datetime.now().date()

        # Current total wealth
        total_wealth = await db.fetchval("""
            SELECT u.balance + COALESCE(b.balance, 0)
            FROM users u
            LEFT JOIN bank b ON u.user_id = b.user_id
            WHERE u.user_id = $1
        """, user_id)

        if total_wealth is None:
            total_wealth = 0

        # Rank based on total wealth
        rank = await db.fetchval("""
            SELECT COUNT(*) + 1
            FROM (
                SELECT u.user_id,
                       u.balance + COALESCE(b.balance, 0) AS total_wealth
                FROM users u
                LEFT JOIN bank b ON u.user_id = b.user_id
            ) t
            WHERE t.total_wealth > $1
        """, total_wealth)

        # Only Top 10 need daily login
        if rank > 10:
            await update.message.reply_text(
                "*ℹ️ You are not in Top 10.*\n\n"
                "*✅ Daily login is not required for you.*",
                parse_mode="Markdown"
            )
            return

        # Already logged in today?
        last_login = await db.fetchval(
            "SELECT last_login FROM login_tracker WHERE user_id = $1",
            user_id
        )

        if last_login == today:
            await update.message.reply_text(
                "*⚠️ Already logged in today!*\n\n"
                f"*📅 {today.strftime('%d %b %Y')}*\n\n"
                "*💡 Come back tomorrow!*",
                parse_mode="Markdown"
            )
            return

        # Save today's login
        await db.execute("""
            INSERT INTO login_tracker (user_id, last_login)
            VALUES ($1, $2)
            ON CONFLICT (user_id)
            DO UPDATE SET last_login = EXCLUDED.last_login
        """, user_id, today)

        await update.message.reply_text(
            "*✅ Daily Login Successful!*\n\n"
            f"*📅 {today.strftime('%d %b %Y')}*\n"
            f"*🏆 Your Rank: #{rank}*\n"
            f"*🪙 Total Wealth: {total_wealth:,}*\n\n"
            "*🛡️ Today's penalty is avoided!*",
            parse_mode="Markdown"
        )

    finally:
        await close_db(db)

# ============ DAILY PENALTY ============
async def check_penalty():
    """
    Runs once every day.
    Only current Top 10 users are checked.
    Users who didn't login today receive a penalty.
    """

    db = await get_db()

    try:
        today = datetime.now().date()

        # Get CURRENT Top 10
        top_10 = await db.fetch("""
            SELECT
                u.user_id,
                u.balance AS wallet,
                COALESCE(b.balance, 0) AS bank,
                u.balance + COALESCE(b.balance, 0) AS total_wealth
            FROM users u
            LEFT JOIN bank b ON u.user_id = b.user_id
            ORDER BY total_wealth DESC
            LIMIT 10
        """)

        for user in top_10:

            user_id = user["user_id"]
            wallet = user["wallet"] or 0
            bank = user["bank"] or 0
            total = user["total_wealth"] or 0

            # Wealth below/equal 5000 = no penalty
            if total <= 5000:
                continue

            # Did user login today?
            last_login = await db.fetchval(
                "SELECT last_login FROM login_tracker WHERE user_id = $1",
                user_id
            )

            if last_login == today:
                continue

            # ============ PENALTY RATE ============
            if total <= 100_000:
                rate = 0.001       # 0.1%
            elif total <= 500_000:
                rate = 0.002       # 0.2%
            elif total <= 1_000_000:
                rate = 0.003       # 0.3%
            elif total <= 2_500_000:
                rate = 0.005       # 0.5%
            else:
                rate = 0.01        # 1%

            penalty = max(1, int(total * rate))

            # Never take more than total wealth
            penalty = min(penalty, total)

            # ============ TAKE FROM WALLET FIRST ============
            if wallet >= penalty:
                new_wallet = wallet - penalty
                new_bank = bank
            else:
                remaining = penalty - wallet

                new_wallet = 0
                new_bank = max(0, bank - remaining)

            new_total = new_wallet + new_bank

            # Update wallet
            await db.execute("""
                UPDATE users
                SET balance = $1
                WHERE user_id = $2
            """, new_wallet, user_id)

            # Update bank
            await db.execute("""
                INSERT INTO bank (user_id, balance)
                VALUES ($1, $2)
                ON CONFLICT (user_id)
                DO UPDATE SET balance = EXCLUDED.balance
            """, user_id, new_bank)

            # Save history
            await db.execute("""
                INSERT INTO penalty_history
                (user_id, amount, penalty_date, balance_after)
                VALUES ($1, $2, $3, $4)
            """, user_id, penalty, today, new_total)

            print(
                f"🪙 DAILY PENALTY | "
                f"User: {user_id} | "
                f"Penalty: {penalty:,} | "
                f"Remaining: {new_total:,}"
            )

    finally:
        await close_db(db)


# ============ DAILY PENALTY SCHEDULER ============
async def schedule_penalty():
    """
    Runs every day at 11:59 PM.
    """

    while True:

        now = datetime.now()

        next_run = now.replace(
            hour=23,
            minute=59,
            second=0,
            microsecond=0
        )

        if now >= next_run:
            next_run += timedelta(days=1)

        wait_seconds = (next_run - now).total_seconds()

        print(
            f"⏰ Next penalty check: "
            f"{next_run.strftime('%d %b %Y %H:%M:%S')}"
        )

        await asyncio.sleep(wait_seconds)

        try:
            await check_penalty()
            print("✅ Daily penalty check completed!")

        except Exception as e:
            print(f"❌ Penalty error: {e}")

# ============ LOGIN LOG (ADMIN) ==========
async def login_log(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("❌ Admin only!")
        return

    db = await get_db()
    today = datetime.now().date()

    # 🔥 CURRENT TOP 10 (TOTAL WEALTH)
    top_10 = await db.fetch("""
        SELECT u.user_id, u.name, u.balance + COALESCE(b.balance, 0) as total_wealth
        FROM users u
        LEFT JOIN bank b ON u.user_id = b.user_id
        ORDER BY total_wealth DESC
        LIMIT 10
    """)

    # 🔥 TODAY'S LOGIN
    logged_in = await db.fetch("SELECT user_id FROM login_tracker WHERE last_login = $1", today)
    logged_in_ids = [row['user_id'] for row in logged_in]

    msg = f"🌍 Global Top 10 — Coins 🪙\n"
    msg += f"━━━━━━━━━━━━━━━━━━━━━━\n"

    medals = ["👑", "🥈", "🥉", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]

    for i, u in enumerate(top_10):
        user_id = u['user_id']
        balance = u['total_wealth']
        name = u['name']

        if user_id in logged_in_ids:
            status = "✅"
        else:
            status = "❌"

        msg += f"{medals[i]} {name} : {balance:,} - {status}\n"

    # 🔥 USER RANK
    user_id = update.effective_user.id
    user_total = await db.fetchval("""
        SELECT u.balance + COALESCE(b.balance, 0)
        FROM users u
        LEFT JOIN bank b ON u.user_id = b.user_id
        WHERE u.user_id = $1
    """, user_id)

    rank = await db.fetchval("""
        SELECT COUNT(*) + 1 FROM (
            SELECT u.user_id, u.balance + COALESCE(b.balance, 0) as total
            FROM users u
            LEFT JOIN bank b ON u.user_id = b.user_id
        ) t WHERE total > $1
    """, user_total)

    msg += f"━━━━━━━━━━━━━━━━━━━━━━\n"
    msg += f"📌 Your Position: #{rank}\n"
    msg += f"🪙 Total wealth : {user_total:,}"

    await update.message.reply_text(msg)
    await close_db(db)


# ============ PENALTY HISTORY (ADMIN) ==========
async def penalty_history(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("❌ Admin only!")
        return

    db = await get_db()
    today = datetime.now().date()
    
    # 🔥 SIRF UNHE DIKHAO JINHONE AAJ LOGIN NAHI KIYA
    penalties = await db.fetch("""
        SELECT u.name, p.amount, p.penalty_date, p.balance_after
        FROM penalty_history p
        JOIN users u ON p.user_id = u.user_id
        WHERE p.user_id NOT IN (
            SELECT user_id FROM login_tracker WHERE last_login = $1
        )
        ORDER BY p.penalty_date DESC, p.amount DESC
        LIMIT 20
    """, today)
    
    if not penalties:
        await update.message.reply_text("✅ No pending penalties! All Top 10 users have logged in today.")
        await close_db(db)
        return
    
    msg = f"📊 PENALTY HISTORY (Pending - Not Logged In Today)\n"
    msg += f"━━━━━━━━━━━━━━━━━━━━━━\n"
    msg += f"📅 {today.strftime('%d %b %Y')}\n\n"
    
    for p in penalties:
        msg += f"👤 {p['name']}\n"
        msg += f"   🪙 -{p['amount']:,} (New Balance: {p['balance_after']:,})\n"
        msg += f"   📅 {p['penalty_date'].strftime('%d %b %Y')}\n\n"
    
    await update.message.reply_text(msg)
    await close_db(db)

# ============ PART 5 — OPTIONAL: PENALTY SETTINGS ============
# Is part se penalty ko easily control kar sakte ho.

# 🔧 PENALTY SETTINGS
PENALTY_ENABLED = True

# Minimum total wealth jiske neeche penalty nahi lagegi
MIN_WEALTH_FOR_PENALTY = 5_000

# Top kitne players ko daily penalty lagegi
PENALTY_TOP_PLAYERS = 10


# ============ GET PENALTY RATE ============
def get_penalty_rate(total_wealth):

    if total_wealth <= 100_000:
        return 0.001       # 0.1%

    elif total_wealth <= 500_000:
        return 0.002       # 0.2%

    elif total_wealth <= 1_000_000:
        return 0.003       # 0.3%

    elif total_wealth <= 2_500_000:
        return 0.005       # 0.5%

    else:
        return 0.01        # 1%


# ============ PENALTY PREVIEW ============
async def penalty_preview(update: Update, context: ContextTypes.DEFAULT_TYPE):

    user_id = update.effective_user.id

    if not await is_registered(user_id):
        await update.message.reply_text(
            "❌ Send /start first!"
        )
        return

    db = await get_db()

    total_wealth = await db.fetchval("""
        SELECT
            u.balance + COALESCE(b.balance, 0)
        FROM users u
        LEFT JOIN bank b
            ON u.user_id = b.user_id
        WHERE u.user_id = $1
    """, user_id)

    if total_wealth is None:
        total_wealth = 0

    if total_wealth <= MIN_WEALTH_FOR_PENALTY:

        await close_db(db)

        await update.message.reply_text(
            "🛡️ *PENALTY PREVIEW*\n\n"
            f"🪙 Your Wealth: *{total_wealth:,}*\n"
            "💸 Possible Penalty: *0*\n\n"
            "✅ Your wealth is below the penalty limit.",
            parse_mode="Markdown"
        )
        return

    rate = get_penalty_rate(total_wealth)
    penalty = max(1, int(total_wealth * rate))

    await close_db(db)

    await update.message.reply_text(
        "⚠️ *PENALTY PREVIEW*\n\n"
        f"🪙 Total Wealth: *{total_wealth:,}*\n"
        f"📉 Penalty Rate: *{rate * 100:.1f}%*\n"
        f"💸 Possible Penalty: *-{penalty:,}*\n"
        f"🪙 After Penalty: *{total_wealth - penalty:,}*\n\n"
        "💡 Use /login daily to avoid the penalty.",
        parse_mode="Markdown"
    )


# ============ ADMIN: PENALTY STATUS ============
async def penalty_status(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text(
            "❌ Admin only!"
        )
        return

    db = await get_db()

    today = datetime.now(IST).date()

    logged_count = await db.fetchval("""
        SELECT COUNT(*)
        FROM login_tracker
        WHERE last_login = $1
    """, today)

    penalty_count = await db.fetchval("""
        SELECT COUNT(*)
        FROM penalty_history
        WHERE penalty_date = $1
    """, today)

    penalty_total = await db.fetchval("""
        SELECT COALESCE(SUM(amount), 0)
        FROM penalty_history
        WHERE penalty_date = $1
    """, today)

    await close_db(db)

    await update.message.reply_text(
        "📊 *DAILY PENALTY STATUS*\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"📅 Date: *{today.strftime('%d %b %Y')}*\n"
        f"✅ Logged in: *{logged_count}*\n"
        f"💸 Penalized: *{penalty_count}*\n"
        f"🪙 Total Coins Removed: *{penalty_total:,}*\n\n"
        f"🔝 Penalty applies to Top *{PENALTY_TOP_PLAYERS}*\n"
        f"🪙 Minimum Wealth: *{MIN_WEALTH_FOR_PENALTY:,}*",
        parse_mode="Markdown"
    )

# ============ TRANSFER CRICKET STATS ============

stats_clipboard = {}

async def copystats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("❌ Admin only!")
        return
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("Usage: /copystats <user_id>")
        return
    src = int(context.args[0])
    db = None
    row = None
    try:
        db = await get_db()
        row = await db.fetchrow(
            "SELECT name, runs, wickets, wins, losses, highest_score, ducks FROM cricket_stats WHERE user_id = $1", src)
    except Exception as e:
        print(f"copystats error: {e}")
        await update.message.reply_text("❌ Database error, try again.")
        return
    finally:
        if db:
            await close_db(db)
    if not row:
        await update.message.reply_text(f"❌ No stats found for ID {src}")
        return
    data = dict(row)
    data["src"] = src
    stats_clipboard[update.effective_user.id] = data
    await update.message.reply_text(
        f"✅ STATS COPIED\n\n"
        f"👤 {data['name'] or 'Unknown'} ({src})\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🏏 Runs: {data['runs']}\n🎯 Wickets: {data['wickets']}\n⭐ Highest: {data['highest_score']}\n"
        f"✅ Wins: {data['wins']}\n❌ Losses: {data['losses']}\n🦆 Ducks: {data['ducks']}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"Now use /pastestats <target_id>"
    )

async def pastestats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("❌ Admin only!")
        return
    clip = stats_clipboard.get(update.effective_user.id)
    if not clip:
        await update.message.reply_text("❌ Nothing copied. Use /copystats <user_id> first.")
        return
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("Usage: /pastestats <target_user_id>")
        return
    target = int(context.args[0])
    if target == clip["src"]:
        await update.message.reply_text("❌ Source and target are the same ID.")
        return
    db = None
    try:
        db = await get_db()
        before = await db.fetchrow(
            "SELECT runs, wickets, wins, losses, highest_score, ducks FROM cricket_stats WHERE user_id = $1", target)
        await db.execute(
            """
            INSERT INTO cricket_stats (user_id, name, runs, wickets, wins, losses, highest_score, ducks)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
            ON CONFLICT (user_id) DO UPDATE SET
                runs = EXCLUDED.runs, wickets = EXCLUDED.wickets, wins = EXCLUDED.wins,
                losses = EXCLUDED.losses, highest_score = EXCLUDED.highest_score, ducks = EXCLUDED.ducks
            """,
            target, clip["name"], clip["runs"], clip["wickets"], clip["wins"], clip["losses"],
            clip["highest_score"], clip["ducks"])
    except Exception as e:
        print(f"pastestats error: {e}")
        await update.message.reply_text("❌ Database error, nothing changed.")
        return
    finally:
        if db:
            await close_db(db)
    old = (f"Runs {before['runs']}, Wkts {before['wickets']}, High {before['highest_score']}, "
           f"W {before['wins']}, L {before['losses']}, Ducks {before['ducks']}") if before else "no previous stats"
    await update.message.reply_text(
        f"✅ STATS PASTED\n\n"
        f"From: {clip['src']}  ➡️  To: {target}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🏏 Runs: {clip['runs']}\n🎯 Wickets: {clip['wickets']}\n⭐ Highest: {clip['highest_score']}\n"
        f"✅ Wins: {clip['wins']}\n❌ Losses: {clip['losses']}\n🦆 Ducks: {clip['ducks']}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"Previous target stats: {old}"
    )

# ============ LOCK BID (ADMIN) ============
# ============ LOCK BID (ADMIN) ============
async def lockbid(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("*❌ Admin only!*", parse_mode="Markdown")
        return

    args = context.args
    if len(args) < 2:
        await update.message.reply_text(
            "*❌ Usage:* `/lockbid <player_id> <time>`\n\n"
            "*Examples:*\n"
            "`/lockbid 1 9PM` → Bidding starts at 9:00 PM IST\n"
            "`/lockbid 1 3PM` → Bidding starts at 3:00 PM IST\n"
            "`/lockbid 1 10AM` → Bidding starts at 10:00 AM IST",
            parse_mode="Markdown"
        )
        return

    try:
        player_id = int(args[0])
    except:
        await update.message.reply_text("*❌ Invalid player ID!*", parse_mode="Markdown")
        return

    # 🔥 Parse time (e.g. 9PM, 3PM, 10AM)
    time_input = args[1].upper().strip()

    # Format time properly
    import re as _re
    match = _re.match(r'^(\d{1,2})(AM|PM)$', time_input)

    if not match:
        await update.message.reply_text(
            "*❌ Invalid time format!*\n\n"
            "*Use:* `9PM` / `3PM` / `10AM`\n"
            "*Example:* `/lockbid 1 9PM`",
            parse_mode="Markdown"
        )
        return

    hour = int(match.group(1))
    period = match.group(2)

    if hour < 1 or hour > 12:
        await update.message.reply_text(
            "*❌ Hour must be between 1 and 12!*",
            parse_mode="Markdown"
        )
        return

    # Format display string
    time_display = f"{hour}:00 {period} IST"

    db = await get_db()

    player = await db.fetchrow(
        "SELECT name, status, locked FROM auction_players WHERE id = $1",
        player_id
    )

    if not player:
        await update.message.reply_text("*❌ Player not found!*", parse_mode="Markdown")
        await close_db(db)
        return

    if player["status"] != "active":
        await update.message.reply_text(
            "*❌ Player is not active anymore!*",
            parse_mode="Markdown"
        )
        await close_db(db)
        return

    if player["locked"] == 1:
        await update.message.reply_text(
            "*⚠️ Player is already locked!*\n"
            f"*Current lock time:* {player.get('lock_time') or 'N/A'}",
            parse_mode="Markdown"
        )
        await close_db(db)
        return

    await db.execute(
        "UPDATE auction_players SET locked = 1, lock_time = $1 WHERE id = $2",
        time_display,
        player_id
    )

    await close_db(db)

    await update.message.reply_text(
        f"🔒 *BID LOCKED!*\n\n"
        f"🏏 *Player:* {player['name']}\n"
        f"🆔 *ID:* `{player_id}`\n\n"
        f"⏰ *Bidding will start at {time_display}*\n\n"
        f"*Use `/unlockbid {player_id}` to start bidding*",
        parse_mode="Markdown"
    )


# ============ UNLOCK BID (ADMIN) ============
async def unlockbid(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("*❌ Admin only!*", parse_mode="Markdown")
        return

    args = context.args
    if len(args) < 1:
        await update.message.reply_text(
            "*❌ Usage:* `/unlockbid <player_id>`\n\n"
            "*Example:* `/unlockbid 1`",
            parse_mode="Markdown"
        )
        return

    try:
        player_id = int(args[0])
    except:
        await update.message.reply_text("*❌ Invalid player ID!*", parse_mode="Markdown")
        return

    db = await get_db()

    player = await db.fetchrow(
        "SELECT name, status, locked, lock_time FROM auction_players WHERE id = $1",
        player_id
    )

    if not player:
        await update.message.reply_text("*❌ Player not found!*", parse_mode="Markdown")
        await close_db(db)
        return

    if player["status"] != "active":
        await update.message.reply_text(
            "*❌ Player is not active anymore!*",
            parse_mode="Markdown"
        )
        await close_db(db)
        return

    if player["locked"] == 0:
        await update.message.reply_text(
            "*⚠️ Player is already unlocked!*",
            parse_mode="Markdown"
        )
        await close_db(db)
        return

    await db.execute(
        "UPDATE auction_players SET locked = 0, lock_time = NULL WHERE id = $1",
        player_id
    )

    await close_db(db)

    await update.message.reply_text(
        f"🔓 *BID UNLOCKED!*\n\n"
        f"🏏 *Player:* {player['name']}\n"
        f"🆔 *ID:* `{player_id}`\n\n"
        f"*✅ Bidding is now open!*\n"
        f"*Users can bid using `/bid {player_id} <amount>`*",
        parse_mode="Markdown"
    )

# ============ UNICODE FONT CONVERTER ============
FONT_MAPS = {
    "1": {},  # Normal (no change)
    "2": {  # Bold
        'a':'𝗮','b':'𝗯','c':'𝗰','d':'𝗱','e':'𝗲','f':'𝗳','g':'𝗴','h':'𝗵','i':'𝗶','j':'𝗷',
        'k':'𝗸','l':'𝗹','m':'𝗺','n':'𝗻','o':'𝗼','p':'𝗽','q':'𝗾','r':'𝗿','s':'𝘀','t':'𝘁',
        'u':'𝘂','v':'𝘃','w':'𝘄','x':'𝘅','y':'𝘆','z':'𝘇',
        'A':'𝗔','B':'𝗕','C':'𝗖','D':'𝗗','E':'𝗘','F':'𝗙','G':'𝗚','H':'𝗛','I':'𝗜','J':'𝗝',
        'K':'𝗞','L':'𝗟','M':'𝗠','N':'𝗡','O':'𝗢','P':'𝗣','Q':'𝗤','R':'𝗥','S':'𝗦','T':'𝗧',
        'U':'𝗨','V':'𝗩','W':'𝗪','X':'𝗫','Y':'𝗬','Z':'𝗭',
        '0':'𝟬','1':'𝟭','2':'𝟮','3':'𝟯','4':'𝟰','5':'𝟱','6':'𝟲','7':'𝟳','8':'𝟴','9':'𝟵',
    },
    "3": {  # Italic
        'a':'𝑎','b':'𝑏','c':'𝑐','d':'𝑑','e':'𝑒','f':'𝑓','g':'𝑔','h':'ℎ','i':'𝑖','j':'𝑗',
        'k':'𝑘','l':'𝑙','m':'𝑚','n':'𝑛','o':'𝑜','p':'𝑝','q':'𝑞','r':'𝑟','s':'𝑠','t':'𝑡',
        'u':'𝑢','v':'𝑣','w':'𝑤','x':'𝑥','y':'𝑦','z':'𝑧',
        'A':'𝐴','B':'𝐵','C':'𝐶','D':'𝐷','E':'𝐸','F':'𝐹','G':'𝐺','H':'𝐻','I':'𝐼','J':'𝐽',
        'K':'𝐾','L':'𝐿','M':'𝑀','N':'𝑁','O':'𝑂','P':'𝑃','Q':'𝑄','R':'𝑅','S':'𝑆','T':'𝑇',
        'U':'𝑈','V':'𝑉','W':'𝑊','X':'𝑋','Y':'𝑌','Z':'𝑍',
    },
    "4": {  # Bold Italic
        'a':'𝒂','b':'𝒃','c':'𝒄','d':'𝒅','e':'𝒆','f':'𝒇','g':'𝒈','h':'𝒉','i':'𝒊','j':'𝒋',
        'k':'𝒌','l':'𝒍','m':'𝒎','n':'𝒏','o':'𝒐','p':'𝒑','q':'𝒒','r':'𝒓','s':'𝒔','t':'𝒕',
        'u':'𝒖','v':'𝒗','w':'𝒘','x':'𝒙','y':'𝒚','z':'𝒛',
        'A':'𝑨','B':'𝑩','C':'𝑪','D':'𝑫','E':'𝑬','F':'𝑭','G':'𝑮','H':'𝑯','I':'𝑰','J':'𝑱',
        'K':'𝑲','L':'𝑳','M':'𝑴','N':'𝑵','O':'𝑶','P':'𝑷','Q':'𝑸','R':'𝑹','S':'𝑺','T':'𝑻',
        'U':'𝑼','V':'𝑽','W':'𝑾','X':'𝑿','Y':'𝒀','Z':'𝒁',
    },
    "5": {  # Double-Struck
        'a':'𝕒','b':'𝕓','c':'𝕔','d':'𝕕','e':'𝕖','f':'𝕗','g':'𝕘','h':'𝕙','i':'𝕚','j':'𝕛',
        'k':'𝕜','l':'𝕝','m':'𝕞','n':'𝕟','o':'𝕠','p':'𝕡','q':'𝕢','r':'𝕣','s':'𝕤','t':'𝕥',
        'u':'𝕦','v':'𝕧','w':'𝕨','x':'𝕩','y':'𝕪','z':'𝕫',
        'A':'𝔸','B':'𝔹','C':'ℂ','D':'𝔻','E':'𝔼','F':'𝔽','G':'𝔾','H':'ℍ','I':'𝕀','J':'𝕁',
        'K':'𝕂','L':'𝕃','M':'𝕄','N':'ℕ','O':'𝕆','P':'ℙ','Q':'ℚ','R':'ℝ','S':'𝕊','T':'𝕋',
        'U':'𝕌','V':'𝕍','W':'𝕎','X':'𝕏','Y':'𝕐','Z':'ℤ',
        '0':'𝟘','1':'𝟙','2':'𝟚','3':'𝟛','4':'𝟜','5':'𝟝','6':'𝟞','7':'𝟟','8':'𝟠','9':'𝟡',
    },
    "6": {  # Monospace
        'a':'𝚊','b':'𝚋','c':'𝚌','d':'𝚍','e':'𝚎','f':'𝚏','g':'𝚐','h':'𝚑','i':'𝚒','j':'𝚓',
        'k':'𝚔','l':'𝚕','m':'𝚖','n':'𝚗','o':'𝚘','p':'𝚙','q':'𝚚','r':'𝚛','s':'𝚜','t':'𝚝',
        'u':'𝚞','v':'𝚟','w':'𝚠','x':'𝚡','y':'𝚢','z':'𝚣',
        'A':'𝙰','B':'𝙱','C':'𝙲','D':'𝙳','E':'𝙴','F':'𝙵','G':'𝙶','H':'𝙷','I':'𝙸','J':'𝙹',
        'K':'𝙺','L':'𝙻','M':'𝙼','N':'𝙽','O':'𝙾','P':'𝙿','Q':'𝚀','R':'𝚁','S':'𝚂','T':'𝚃',
        'U':'𝚄','V':'𝚅','W':'𝚆','X':'𝚇','Y':'𝚈','Z':'𝚉',
        '0':'𝟶','1':'𝟷','2':'𝟸','3':'𝟹','4':'𝟺','5':'𝟻','6':'𝟼','7':'𝟽','8':'𝟾','9':'𝟿',
    },
    "7": {  # Sans Bold
        'a':'𝗮','b':'𝗯','c':'𝗰','d':'𝗱','e':'𝗲','f':'𝗳','g':'𝗴','h':'𝗵','i':'𝗶','j':'𝗷',
        'k':'𝗸','l':'𝗹','m':'𝗺','n':'𝗻','o':'𝗼','p':'𝗽','q':'𝗾','r':'𝗿','s':'𝘀','t':'𝘁',
        'u':'𝘂','v':'𝘃','w':'𝘄','x':'𝘅','y':'𝘆','z':'𝘇',
        'A':'𝗔','B':'𝗕','C':'𝗖','D':'𝗗','E':'𝗘','F':'𝗙','G':'𝗚','H':'𝗛','I':'𝗜','J':'𝗝',
        'K':'𝗞','L':'𝗟','M':'𝗠','N':'𝗡','O':'𝗢','P':'𝗣','Q':'𝗤','R':'𝗥','S':'𝗦','T':'𝗧',
        'U':'𝗨','V':'𝗩','W':'𝗪','X':'𝗫','Y':'𝗬','Z':'𝗭',
        '0':'𝟬','1':'𝟭','2':'𝟮','3':'𝟯','4':'𝟰','5':'𝟱','6':'𝟲','7':'𝟳','8':'𝟴','9':'𝟵',
    },
    "8": {  # Sans Italic
        'a':'𝘢','b':'𝘣','c':'𝘤','d':'𝘥','e':'𝘦','f':'𝘧','g':'𝘨','h':'𝘩','i':'𝘪','j':'𝘫',
        'k':'𝘬','l':'𝘭','m':'𝘮','n':'𝘯','o':'𝘰','p':'𝘱','q':'𝘲','r':'𝘳','s':'𝘴','t':'𝘵',
        'u':'𝘶','v':'𝘷','w':'𝘸','x':'𝘹','y':'𝘺','z':'𝘻',
        'A':'𝘈','B':'𝘉','C':'𝘊','D':'𝘋','E':'𝘌','F':'𝘍','G':'𝘎','H':'𝘏','I':'𝘐','J':'𝘑',
        'K':'𝘒','L':'𝘓','M':'𝘔','N':'𝘕','O':'𝘖','P':'𝘗','Q':'𝘘','R':'𝘙','S':'𝘚','T':'𝘛',
        'U':'𝘜','V':'𝘝','W':'𝘞','X':'𝘟','Y':'𝘠','Z':'𝘡',
    },
    "9": {  # Sans Bold Italic
        'a':'𝙖','b':'𝙗','c':'𝙘','d':'𝙙','e':'𝙚','f':'𝙛','g':'𝙜','h':'𝙝','i':'𝙞','j':'𝙟',
        'k':'𝙠','l':'𝙡','m':'𝙢','n':'𝙣','o':'𝙤','p':'𝙥','q':'𝙦','r':'𝙧','s':'𝙨','t':'𝙩',
        'u':'𝙪','v':'𝙫','w':'𝙬','x':'𝙭','y':'𝙮','z':'𝙯',
        'A':'𝘼','B':'𝘽','C':'𝘾','D':'𝘿','E':'𝙀','F':'𝙁','G':'𝙂','H':'𝙃','I':'𝙄','J':'𝙅',
        'K':'𝙆','L':'𝙇','M':'𝙈','N':'𝙉','O':'𝙊','P':'𝙋','Q':'𝙌','R':'𝙍','S':'𝙎','T':'𝙏',
        'U':'𝙐','V':'𝙑','W':'𝙒','X':'𝙓','Y':'𝙔','Z':'𝙕',
    },
    "10": {  # Small Caps
        'a':'ᴀ','b':'ʙ','c':'ᴄ','d':'ᴅ','e':'ᴇ','f':'ꜰ','g':'ɢ','h':'ʜ','i':'ɪ','j':'ᴊ',
        'k':'ᴋ','l':'ʟ','m':'ᴍ','n':'ɴ','o':'ᴏ','p':'ᴘ','q':'ǫ','r':'ʀ','s':'ꜱ','t':'ᴛ',
        'u':'ᴜ','v':'ᴠ','w':'ᴡ','x':'x','y':'ʏ','z':'ᴢ',
        'A':'ᴀ','B':'ʙ','C':'ᴄ','D':'ᴅ','E':'ᴇ','F':'ꜰ','G':'ɢ','H':'ʜ','I':'ɪ','J':'ᴊ',
        'K':'ᴋ','L':'ʟ','M':'ᴍ','N':'ɴ','O':'ᴏ','P':'ᴘ','Q':'ǫ','R':'ʀ','S':'ꜱ','T':'ᴛ',
        'U':'ᴜ','V':'ᴠ','W':'ᴡ','X':'x','Y':'ʏ','Z':'ᴢ',
    },
    "11": {  # Fullwidth
        'a':'ａ','b':'ｂ','c':'ｃ','d':'ｄ','e':'ｅ','f':'ｆ','g':'ｇ','h':'ｈ','i':'ｉ','j':'ｊ',
        'k':'ｋ','l':'ｌ','m':'ｍ','n':'ｎ','o':'ｏ','p':'ｐ','q':'ｑ','r':'ｒ','s':'ｓ','t':'ｔ',
        'u':'ｕ','v':'ｖ','w':'ｗ','x':'ｘ','y':'ｙ','z':'ｚ',
        'A':'Ａ','B':'Ｂ','C':'Ｃ','D':'Ｄ','E':'Ｅ','F':'Ｆ','G':'Ｇ','H':'Ｈ','I':'Ｉ','J':'Ｊ',
        'K':'Ｋ','L':'Ｌ','M':'Ｍ','N':'Ｎ','O':'Ｏ','P':'Ｐ','Q':'Ｑ','R':'Ｒ','S':'Ｓ','T':'Ｔ',
        'U':'Ｕ','V':'Ｖ','W':'Ｗ','X':'Ｘ','Y':'Ｙ','Z':'Ｚ',
        '0':'０','1':'１','2':'２','3':'３','4':'４','5':'５','6':'６','7':'７','8':'８','9':'９',
    },
}

FONT_NAMES = {
    "1": "Normal",
    "2": "Bold",
    "3": "Italic",
    "4": "Bold Italic",
    "5": "Double",
    "6": "Mono",
    "7": "Sans Bold",
    "8": "Sans Italic",
    "9": "Sans Bold Italic",
    "10": "Small Caps",
    "11": "Fullwidth",
}

def apply_font(text, font_id):
    """Apply unicode font to English letters and numbers only"""
    font_map = FONT_MAPS.get(str(font_id), {})
    if not font_map:
        return text
    result = ""
    for char in text:
        result += font_map.get(char, char)
    return result

# ============ FONT MENU ============
async def font_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query

    try:
        await query.answer()
    except:
        pass

    user_id = update.effective_user.id
    data = query.data

    if data == "font_menu":
        db = await get_db()
        current = await db.fetchval("SELECT font FROM users WHERE user_id = $1", user_id)
        await close_db(db)
        current = current or "1"

        current_name = FONT_NAMES.get(current, "Normal")

        keyboard = [
            [InlineKeyboardButton("1 Normal", callback_data="font_set_1"),
             InlineKeyboardButton("2 Bold", callback_data="font_set_2"),
             InlineKeyboardButton("3 Italic", callback_data="font_set_3")],
            [InlineKeyboardButton("4 Bold Italic", callback_data="font_set_4"),
             InlineKeyboardButton("5 Double", callback_data="font_set_5"),
             InlineKeyboardButton("6 Mono", callback_data="font_set_6")],
            [InlineKeyboardButton("7 Sans Bold", callback_data="font_set_7"),
             InlineKeyboardButton("8 Sans Italic", callback_data="font_set_8")],
            [InlineKeyboardButton("9 Sans Bold Italic", callback_data="font_set_9")],
            [InlineKeyboardButton("10 Small Caps", callback_data="font_set_10"),
             InlineKeyboardButton("11 Fullwidth", callback_data="font_set_11")],
        ]

        await query.edit_message_reply_markup(reply_markup=InlineKeyboardMarkup(keyboard))
        return

    if data.startswith("font_set_"):
        font_id = data.split("_")[2]

        if font_id not in FONT_NAMES:
            return

        db = await get_db()
        await db.execute("UPDATE users SET font = $1 WHERE user_id = $2", font_id, user_id)
        await close_db(db)

        font_name = FONT_NAMES[font_id]

        # 🔥 Build preview profile with new font
        user = update.effective_user
        name = user.first_name if user.first_name else (user.username or "User")

        db = await get_db()
        data_row = await db.fetchrow(
            "SELECT balance, points, won, total, photo, bio FROM users WHERE user_id = $1",
            user_id
        )
        bank_bal = await db.fetchval("SELECT balance FROM bank WHERE user_id = $1", user_id) or 0
        await close_db(db)

        if data_row:
            wallet_bal, points, won, total, photo, bio = data_row
            total_wealth = wallet_bal + bank_bal

            if won > total:
                total = won

            if total > 0:
                win_rate = int((won / total) * 100)
                if win_rate > 100:
                    win_rate = 100
            else:
                win_rate = 0

            DEFAULT_BIO = "I Play With CL Bot!"
            bio_text = bio if bio else DEFAULT_BIO

            # Apply font
            profile_label = apply_font("PROFILE", font_id)
            name_label = apply_font("Name", font_id)
            bio_label = apply_font("Bio", font_id)
            wallet_label = apply_font("Wallet", font_id)
            bank_label = apply_font("Bank", font_id)
            total_label = apply_font("Total", font_id)
            points_label = apply_font("Points", font_id)
            bets_label = apply_font("Bets", font_id)
            winrate_label = apply_font("Win Rate", font_id)

            name_escaped = escape_markdown(name)

            profile_text = f"👤 *{profile_label}*\n\n"
            profile_text += f"*{name_label}:* {name_escaped}\n"
            profile_text += f"*{bio_label}:* {bio_text}\n\n"
            profile_text += f"🪙 *{wallet_label}:* {wallet_bal:,}\n"
            profile_text += f"🏦 *{bank_label}:* {bank_bal:,}\n"
            profile_text += f"💎 *{total_label}:* {total_wealth:,}\n\n"
            profile_text += f"🏆 *{points_label}:* {points}\n"
            profile_text += f"📊 *{bets_label}:* {won}/{total}\n"
            profile_text += f"📈 *{winrate_label}:* {win_rate}%"

            # ✅ Font change hone ka message + button
            keyboard = [
                [InlineKeyboardButton("🎨 Change Font", callback_data="font_menu")]
            ]

            profile_text += f"\n\n✅ Font changed to *{font_name}*"

            # Update the same message
            try:
                if photo:
                    # Agar profile mein photo hai toh caption update karo
                    await query.edit_message_caption(
                        caption=profile_text,
                        parse_mode="Markdown",
                        reply_markup=InlineKeyboardMarkup(keyboard)
                    )
                else:
                    # Sirf text hai
                    await query.edit_message_text(
                        text=profile_text,
                        parse_mode="Markdown",
                        reply_markup=InlineKeyboardMarkup(keyboard)
                    )
            except Exception as e:
                # Agar edit fail ho toh sirf answer dikha
                try:
                    await query.answer(f"✅ Font changed to {font_name}!", show_alert=False)
                except:
                    pass

        return


# ============ SELL PLAYER ============
async def sell(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    chat_id = update.message.chat.id
    chat_type = update.message.chat.type

    # 🔥 ONLY IN CL PLAYZONE GC
    CL_PLAYZONE_GC_ID = -1003011263365

    if chat_type not in ['group', 'supergroup'] or chat_id != CL_PLAYZONE_GC_ID:
        await update.message.reply_text(
            "*🚫 SELL ONLY IN CL PLAYZONE!*\n\n"
            "*Join here:*",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("👥 JOIN CL PLAYZONE", url="https://t.me/clbotplayzone")]
            ])
        )
        return

    if not await is_registered(user_id):
        await update.message.reply_text("*❌ Send /start first!*", parse_mode="Markdown")
        return

    args = context.args
    if len(args) < 1:
        await update.message.reply_text(
            "*❌ Usage:* `/sell <player_id>`\n\n"
            "*Example:* `/sell 1`",
            parse_mode="Markdown"
        )
        return

    try:
        player_id = int(args[0])
    except:
        await update.message.reply_text("*❌ Invalid player ID!*", parse_mode="Markdown")
        return

    db = await get_db()

    # Check ownership
    owned = await db.fetchrow(
        """
        SELECT up.player_id, up.purchased_price, p.name, p.current_bid
        FROM user_players up
        JOIN auction_players p ON up.player_id = p.id
        WHERE up.user_id = $1 AND up.player_id = $2
        """,
        user_id, player_id
    )

    if not owned:
        await update.message.reply_text(
            "*❌ Player not found in your team!*",
            parse_mode="Markdown"
        )
        await close_db(db)
        return

    # Check fav
    fav_id = await db.fetchval("SELECT fav_player FROM users WHERE user_id = $1", user_id)

    if fav_id == player_id:
        await update.message.reply_text(
            "*⚠️ Cannot sell fav player!*\n\n"
            "*💡 Use /unfav first, then sell.*",
            parse_mode="Markdown"
        )
        await close_db(db)
        return

    # Calculate
    bought_price = owned['purchased_price'] or owned['current_bid']
    sell_price = int(bought_price * 0.90)
    fee = bought_price - sell_price

    await close_db(db)

    # Confirmation
    keyboard = [
        [InlineKeyboardButton("✅ SELL", callback_data=f"sell_confirm_{player_id}"),
         InlineKeyboardButton("❌ CANCEL", callback_data=f"sell_cancel_{player_id}")]
    ]

    await update.message.reply_text(
        f"💰 *SELL PLAYER*\n\n"
        f"🏏 *Player:* {owned['name']}\n"
        f"💰 *Bought:* {bought_price:,}\n"
        f"💵 *You'll Get:* {sell_price:,} (90%)\n"
        f"📊 *Fee:* {fee:,}\n\n"
        f"⚠️ Player will be destroyed permanently!",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

# ============ SELL CALLBACK ============
async def sell_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    try:
        await query.answer()
    except:
        pass

    user_id = update.effective_user.id
    data = query.data

    if data.startswith("sell_cancel_"):
        await query.edit_message_text(
            "❌ *Sell cancelled.*",
            parse_mode="Markdown"
        )
        return

    if data.startswith("sell_confirm_"):
        player_id = int(data.split("_")[2])

        db = await get_db()

        # Re-check ownership
        owned = await db.fetchrow(
            """
            SELECT up.player_id, up.purchased_price, p.name, p.current_bid
            FROM user_players up
            JOIN auction_players p ON up.player_id = p.id
            WHERE up.user_id = $1 AND up.player_id = $2
            """,
            user_id, player_id
        )

        if not owned:
            await query.edit_message_text("*❌ Player not found!*", parse_mode="Markdown")
            await close_db(db)
            return

        bought_price = owned['purchased_price'] or owned['current_bid']
        sell_price = int(bought_price * 0.90)
        fee = bought_price - sell_price

        # Add balance
        await db.execute(
            "UPDATE users SET balance = balance + $1 WHERE user_id = $2",
            sell_price, user_id
        )

        # Delete from user_players
        await db.execute(
            "DELETE FROM user_players WHERE user_id = $1 AND player_id = $2",
            user_id, player_id
        )

        # Delete player (destroy)
        await db.execute("DELETE FROM auction_players WHERE id = $1", player_id)
        await db.execute("DELETE FROM bid_history WHERE player_id = $1", player_id)

        # Save history
        await db.execute(
            """
            INSERT INTO sell_history (user_id, player_id, player_name, bought_price, sold_price, fee, sold_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            """,
            user_id, player_id, owned['name'], bought_price, sell_price, fee,
            datetime.now(IST).replace(tzinfo=None)
        )

        new_balance = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
        await close_db(db)

        # User message
        await query.edit_message_text(
            f"✅ *PLAYER SOLD!*\n\n"
            f"🏏 *Player:* {owned['name']}\n"
            f"💰 *You Received:* {sell_price:,}\n"
            f"📊 *Fee:* {fee:,}\n"
            f"💳 *New Balance:* {new_balance:,}",
            parse_mode="Markdown"
        )

        # 🔥 Admin notification (silent)
        user = update.effective_user
        seller_name = user.first_name if user.first_name else (user.username or "User")
        seller_username = f"@{user.username}" if user.username else "No username"

        now_ist = datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST")

        for admin_id in ADMIN_IDS:
            try:
                await context.bot.send_message(
                    admin_id,
                    f"💰 *PLAYER SOLD!*\n\n"
                    f"🏏 *Player:* {owned['name']} (ID: {player_id})\n"
                    f"👤 *Seller:* {seller_name} ({seller_username})\n"
                    f"🆔 *ID:* `{user_id}`\n"
                    f"💰 *Sold For:* {sell_price:,}\n"
                    f"📊 *Fee:* {fee:,}\n"
                    f"💵 *New Balance:* {new_balance:,}\n"
                    f"📅 {now_ist}",
                    parse_mode="Markdown"
                )
            except:
                pass

        return

# ============ GIFT PLAYER ============
async def gift(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    chat_id = update.message.chat.id
    chat_type = update.message.chat.type

    CL_PLAYZONE_GC_ID = -1003011263365

    # 🔥 ONLY IN GC
    if chat_type not in ['group', 'supergroup'] or chat_id != CL_PLAYZONE_GC_ID:
        await update.message.reply_text(
            "*🚫 GIFT ONLY IN CL PLAYZONE!*\n\n"
            "*Join here:*",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("👥 JOIN CL PLAYZONE", url="https://t.me/clbotplayzone")]
            ])
        )
        return

    if not await is_registered(user_id):
        await update.message.reply_text("*❌ Send /start first!*", parse_mode="Markdown")
        return

    # 🔥 MUST REPLY
    if not update.message.reply_to_message:
        await update.message.reply_text(
            "*❌ Reply to the user you want to gift!*\n\n"
            "*Example:*\n"
            "1. Reply to @friend's message\n"
            "2. Send: `/gift 1`",
            parse_mode="Markdown"
        )
        return

    receiver = update.message.reply_to_message.from_user

    if receiver.id == user_id:
        await update.message.reply_text("*❌ Cannot gift to yourself!*", parse_mode="Markdown")
        return

    if receiver.is_bot:
        await update.message.reply_text("*❌ Cannot gift to a bot!*", parse_mode="Markdown")
        return

    # Check receiver registered
    if not await is_registered(receiver.id):
        await update.message.reply_text(
            f"*⚠️ {receiver.first_name} hasn't started the bot!*\n\n"
            f"*💡 Ask them to /start first.*",
            parse_mode="Markdown"
        )
        return

    args = context.args
    if len(args) < 1:
        await update.message.reply_text(
            "*❌ Usage:* `/gift <player_id>` (reply to user)",
            parse_mode="Markdown"
        )
        return

    try:
        player_id = int(args[0])
    except:
        await update.message.reply_text("*❌ Invalid player ID!*", parse_mode="Markdown")
        return

    db = await get_db()

    # Check ownership
    owned = await db.fetchrow(
        """
        SELECT up.player_id, up.purchased_price, p.name, p.current_bid
        FROM user_players up
        JOIN auction_players p ON up.player_id = p.id
        WHERE up.user_id = $1 AND up.player_id = $2
        """,
        user_id, player_id
    )

    if not owned:
        await update.message.reply_text(
            "*❌ Player not found in your team!*",
            parse_mode="Markdown"
        )
        await close_db(db)
        return

    # Check fav
    fav_id = await db.fetchval("SELECT fav_player FROM users WHERE user_id = $1", user_id)

    if fav_id == player_id:
        await update.message.reply_text(
            "*⚠️ Cannot gift fav player!*\n\n"
            "*💡 Use /unfav first, then gift.*",
            parse_mode="Markdown"
        )
        await close_db(db)
        return

    bought_price = owned['purchased_price'] or owned['current_bid']

    await close_db(db)

    # Confirmation
    keyboard = [
        [InlineKeyboardButton("✅ GIFT", callback_data=f"gift_confirm_{player_id}_{receiver.id}"),
         InlineKeyboardButton("❌ CANCEL", callback_data=f"gift_cancel_{player_id}")]
    ]

    await update.message.reply_text(
        f"🎁 *GIFT PLAYER*\n\n"
        f"🏏 *Player:* {owned['name']}\n"
        f"💰 *Value:* {bought_price:,}\n"
        f"📊 *Fee:* FREE\n"
        f"👤 *To:* {receiver.first_name}\n\n"
        f"⚠️ Player will be transferred permanently!\n\n"
        f"*Confirm?*",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

# ============ GIFT CALLBACK ============
async def gift_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    try:
        await query.answer()
    except:
        pass

    user_id = update.effective_user.id
    data = query.data

    if data.startswith("gift_cancel_"):
        await query.edit_message_text("❌ *Gift cancelled.*", parse_mode="Markdown")
        return

    if data.startswith("gift_confirm_"):
        parts = data.split("_")
        player_id = int(parts[2])
        receiver_id = int(parts[3])

        db = await get_db()

        # Re-check ownership
        owned = await db.fetchrow(
            """
            SELECT up.player_id, up.purchased_price, p.name, p.current_bid
            FROM user_players up
            JOIN auction_players p ON up.player_id = p.id
            WHERE up.user_id = $1 AND up.player_id = $2
            """,
            user_id, player_id
        )

        if not owned:
            await query.edit_message_text("*❌ Player not found!*", parse_mode="Markdown")
            await close_db(db)
            return

        # Transfer ownership
        await db.execute(
            "UPDATE user_players SET user_id = $1 WHERE user_id = $2 AND player_id = $3",
            receiver_id, user_id, player_id
        )

        # Save history
        await db.execute(
            """
            INSERT INTO gift_history (from_user, to_user, player_id, player_name, gifted_at)
            VALUES ($1, $2, $3, $4, $5)
            """,
            user_id, receiver_id, player_id, owned['name'],
            datetime.now(IST).replace(tzinfo=None)
        )

        # Get receiver name
        receiver_name = await db.fetchval("SELECT name FROM users WHERE user_id = $1", receiver_id)
        await close_db(db)

        # Sender message
        await query.edit_message_text(
            f"✅ *PLAYER GIFTED!*\n\n"
            f"🏏 *Player:* {owned['name']}\n"
            f"👤 *To:* {receiver_name}\n"
            f"📊 *Fee:* FREE",
            parse_mode="Markdown"
        )

        # Receiver DM
        try:
            await context.bot.send_message(
                receiver_id,
                f"🎁 *YOU RECEIVED A GIFT!*\n\n"
                f"🏏 *Player:* {owned['name']}\n"
                f"👤 *From:* {update.effective_user.first_name}\n\n"
                f"💡 Check /myteam",
                parse_mode="Markdown"
            )
        except:
            pass

        # 🔥 Admin notification
        sender = update.effective_user
        sender_name = sender.first_name if sender.first_name else (sender.username or "User")
        sender_username = f"@{sender.username}" if sender.username else "No username"

        now_ist = datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST")

        for admin_id in ADMIN_IDS:
            try:
                await context.bot.send_message(
                    admin_id,
                    f"🎁 *PLAYER GIFTED!*\n\n"
                    f"🏏 *Player:* {owned['name']} (ID: {player_id})\n"
                    f"👤 *From:* {sender_name} ({sender_username}) — `{user_id}`\n"
                    f"👤 *To:* {receiver_name} — `{receiver_id}`\n"
                    f"📊 *Fee:* FREE\n"
                    f"📅 {now_ist}",
                    parse_mode="Markdown"
                )
            except:
                pass

        return

# ============ EARN COMMAND ============
async def earn(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await is_registered(user_id):
        await update.message.reply_text('*❌ Send /start first!*', parse_mode="Markdown")
        return

    db = await get_db()
    balance = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
    await close_db(db)

    balance = balance or 0

    msg = (
        "💰 *EARN CREDITS*\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"

        "🏰 *TOWER CLIMB*\n"
        "Climb 6 floors · Win 5x\n"
        "`/tower 500`\n\n"

        "🃏 *HILO*\n"
        "Card game · Cashout anytime\n"
        "`/hilo 1000`\n\n"

        "💣 *MINES*\n"
        "Reveal safe tiles · Cashout anytime\n"
        "`/mines 1000 3`\n\n"

        "🎲 *DICE*\n"
        "Roll 1-6 · Win up to 2.5x\n"
        "`/dice 1000`\n\n"

        "🪙 *FLIP*\n"
        "Heads or Tails · 2x win\n"
        "`/flip heads 1000`\n\n"

        "⭕ *TIC TAC TOE*\n"
        "1v1 · Winner takes all\n"
        "`/ttt 5000`\n\n"

        "✊ *ROCK PAPER SCISSORS*\n"
        "1v1 · 2x win\n"
        "`/rps 5000`\n\n"

        "🏏 *CRICKET GAME*\n"
        "1v1 · Strategy + luck\n"
        "`/CLcricket 1000`\n\n"

        "━━━━━━━━━━━━━━━━━━━━\n\n"

        "🎁 *FREE DAILY:*\n"
        "`/claim` · `/spin` · `/login`\n\n"

        "━━━━━━━━━━━━━━━━━━━━\n\n"

        f"📊 *Balance:* {balance:,} 🪙"
    )

    keyboard = [
        [InlineKeyboardButton("🏰 Tower", callback_data="earn_tower"),
         InlineKeyboardButton("🃏 HiLo", callback_data="earn_hilo")],
        [InlineKeyboardButton("💣 Mines", callback_data="earn_mines"),
         InlineKeyboardButton("🎲 Dice", callback_data="earn_dice")],
        [InlineKeyboardButton("🪙 Flip", callback_data="earn_flip"),
         InlineKeyboardButton("⭕ TTT", callback_data="earn_ttt")],
        [InlineKeyboardButton("✊ RPS", callback_data="earn_rps"),
         InlineKeyboardButton("🏏 Cricket", callback_data="earn_cricket")],
        [InlineKeyboardButton("🎁 Daily Rewards", callback_data="earn_daily")],
        [InlineKeyboardButton("💳 Check Balance", callback_data="earn_balance")],
    ]

    await update.message.reply_text(
        msg,
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

# ============ EARN CALLBACK ============
async def earn_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    try:
        await query.answer()
    except:
        pass

    user_id = update.effective_user.id
    data = query.data

    # 🔥 OPEN EARN MENU
    if data == "earn_open":
        db = await get_db()
        balance = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
        await close_db(db)
        balance = balance or 0

        msg = (
            "💰 *EARN CREDITS*\n"
            "━━━━━━━━━━━━━━━━━━━━\n\n"

            "🏰 *TOWER CLIMB*\n"
            "Climb 6 floors · Win 5x\n"
            "`/tower 500`\n\n"

            "🃏 *HILO*\n"
            "Card game · Cashout anytime\n"
            "`/hilo 1000`\n\n"

            "💣 *MINES*\n"
            "Reveal safe tiles · Cashout anytime\n"
            "`/mines 1000 3`\n\n"

            "🎲 *DICE*\n"
            "Roll 1-6 · Win up to 2.5x\n"
            "`/dice 1000`\n\n"

            "🪙 *FLIP*\n"
            "Heads or Tails · 2x win\n"
            "`/flip heads 1000`\n\n"

            "⭕ *TIC TAC TOE*\n"
            "1v1 · Winner takes all\n"
            "`/ttt 5000`\n\n"

            "✊ *ROCK PAPER SCISSORS*\n"
            "1v1 · 2x win\n"
            "`/rps 5000`\n\n"

            "🏏 *CRICKET GAME*\n"
            "1v1 · Strategy + luck\n"
            "`/CLcricket 1000`\n\n"

            "━━━━━━━━━━━━━━━━━━━━\n\n"

            "🎁 *FREE DAILY:*\n"
            "`/claim` · `/spin` · `/login`\n\n"

            "━━━━━━━━━━━━━━━━━━━━\n\n"

            f"📊 *Balance:* {balance:,} 🪙"
        )

        keyboard = [
            [InlineKeyboardButton("🏰 Tower", callback_data="earn_tower"),
             InlineKeyboardButton("🃏 HiLo", callback_data="earn_hilo")],
            [InlineKeyboardButton("💣 Mines", callback_data="earn_mines"),
             InlineKeyboardButton("🎲 Dice", callback_data="earn_dice")],
            [InlineKeyboardButton("🪙 Flip", callback_data="earn_flip"),
             InlineKeyboardButton("⭕ TTT", callback_data="earn_ttt")],
            [InlineKeyboardButton("✊ RPS", callback_data="earn_rps"),
             InlineKeyboardButton("🏏 Cricket", callback_data="earn_cricket")],
            [InlineKeyboardButton("🎁 Daily Rewards", callback_data="earn_daily")],
            [InlineKeyboardButton("💳 Check Balance", callback_data="earn_balance")],
        ]

        await query.edit_message_text(
            msg,
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        return

    # 🏰 TOWER
    if data == "earn_tower":
        keyboard = [
            [InlineKeyboardButton("◀️ Back to Menu", callback_data="earn_open")]
        ]
        await query.edit_message_text(
            "🏰 *TOWER CLIMB*\n\n"
            "Climb 6 floors — Win 5x!\n"
            "💀 One wrong door = lose all\n"
            "💰 Cashout anytime\n\n"
            "🎮 *How to play:*\n"
            "`/tower <amount>`\n\n"
            "💰 Min: 100 | Max: 7,000\n\n"
            "💡 Example: `/tower 500`",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        return

    # 🃏 HILO
    if data == "earn_hilo":
        keyboard = [
            [InlineKeyboardButton("◀️ Back to Menu", callback_data="earn_open")]
        ]
        await query.edit_message_text(
            "🃏 *HILO CARD GAME*\n\n"
            "Guess higher or lower card!\n"
            "💰 Cashout anytime\n"
            "📈 Multiplier increases with each win\n\n"
            "🎮 *How to play:*\n"
            "`/hilo <amount>`\n\n"
            "💰 Min: 100 | Max: 10,000\n\n"
            "💡 Example: `/hilo 1000`",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        return

    # 💣 MINES
    if data == "earn_mines":
        keyboard = [
            [InlineKeyboardButton("◀️ Back to Menu", callback_data="earn_open")]
        ]
        await query.edit_message_text(
            "💣 *MINES GAME*\n\n"
            "Reveal safe tiles, avoid bombs!\n"
            "💰 Cashout anytime\n"
            "📈 Multiplier grows with each safe tile\n\n"
            "🎮 *How to play:*\n"
            "`/mines <amount> <bombs>`\n\n"
            "💰 Min: 100 | Max: 10,000\n"
            "💣 Bombs: 1-24\n\n"
            "💡 Example: `/mines 1000 3`",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        return

    # 🎲 DICE
    if data == "earn_dice":
        keyboard = [
            [InlineKeyboardButton("◀️ Back to Menu", callback_data="earn_open")]
        ]
        await query.edit_message_text(
            "🎲 *DICE GAME*\n\n"
            "Roll 1-6 — Win up to 2.5x!\n\n"
            "📊 *Multipliers:*\n"
            "1 → 0x\n"
            "2 → 0.25x\n"
            "3 → 0.5x\n"
            "4 → 1.25x\n"
            "5 → 1.5x\n"
            "6 → 2.5x\n\n"
            "🎮 *How to play:*\n"
            "`/dice <amount>`\n\n"
            "💰 Min: 100 | Max: 20,000\n\n"
            "💡 Example: `/dice 1000`",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        return

    # 🪙 FLIP
    if data == "earn_flip":
        keyboard = [
            [InlineKeyboardButton("◀️ Back to Menu", callback_data="earn_open")]
        ]
        await query.edit_message_text(
            "🪙 *COIN FLIP*\n\n"
            "Heads or Tails — 2x win!\n\n"
            "🎮 *How to play:*\n"
            "`/flip <heads/tails> <amount>`\n\n"
            "💰 Min: 100 | Max: 20,000\n\n"
            "💡 Example: `/flip heads 1000`",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        return

    # ⭕ TTT
    if data == "earn_ttt":
        keyboard = [
            [InlineKeyboardButton("◀️ Back to Menu", callback_data="earn_open")]
        ]
        await query.edit_message_text(
            "⭕ *TIC TAC TOE*\n\n"
            "1v1 — Winner takes all!\n"
            "🎯 3 in a row to win\n\n"
            "🎮 *How to play:*\n"
            "`/ttt <amount>`\n\n"
            "💰 Min: 100 | Any amount\n\n"
            "💡 Example: `/ttt 5000`",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        return

    # ✊ RPS
    if data == "earn_rps":
        keyboard = [
            [InlineKeyboardButton("◀️ Back to Menu", callback_data="earn_open")]
        ]
        await query.edit_message_text(
            "✊ *ROCK PAPER SCISSORS*\n\n"
            "1v1 — 2x win!\n\n"
            "🎮 *How to play:*\n"
            "`/rps <amount>`\n\n"
            "💰 Min: 100 | Any amount\n\n"
            "💡 Example: `/rps 5000`",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        return

    # 🏏 CRICKET
    if data == "earn_cricket":
        keyboard = [
            [InlineKeyboardButton("◀️ Back to Menu", callback_data="earn_open")]
        ]
        await query.edit_message_text(
            "🏏 *CRICKET GAME*\n\n"
            "1v1 — Strategy + Luck!\n"
            "🎯 Choose modes, bat, bowl\n"
            "🏆 Winner takes all\n\n"
            "🎮 *How to play:*\n"
            "`/CLcricket <amount>`\n\n"
            "💰 Min: 100 | Any amount\n\n"
            "💡 Example: `/CLcricket 1000`",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        return

    # 🎁 DAILY
    if data == "earn_daily":
        keyboard = [
            [InlineKeyboardButton("◀️ Back to Menu", callback_data="earn_open")]
        ]
        await query.edit_message_text(
            "🎁 *FREE DAILY REWARDS*\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n\n"

            "🎯 */claim*\n"
            "Daily reward — 500 credits\n"
            "1000 credits in CL Zone GC!\n\n"

            "🎡 */spin*\n"
            "Daily spin wheel — 1k-10k\n\n"

            "🎯 */login*\n"
            "Top 10 only — avoid penalty\n\n"

            "━━━━━━━━━━━━━━━━━━━━\n\n"
            "💡 Use these every day!",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        return

    # 💳 BALANCE
    if data == "earn_balance":
        db = await get_db()
        balance = await db.fetchval("SELECT balance FROM users WHERE user_id = $1", user_id)
        await close_db(db)
        balance = balance or 0

        keyboard = [
            [InlineKeyboardButton("◀️ Back to Menu", callback_data="earn_open")]
        ]

        await query.edit_message_text(
            f"💰 *YOUR BALANCE*\n\n"
            f"🪙 *{balance:,}* credits\n\n"
            f"💡 Play games to win more!",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        return

# ============ ROB COMMAND ============
async def rob(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    chat_id = update.message.chat.id
    chat_type = update.message.chat.type

    # 🔥 ANY GROUP ALLOWED (but not private)
    if chat_type not in ['group', 'supergroup']:
        await update.message.reply_text(
            "*❌ Rob only works in groups!*",
            parse_mode="Markdown"
        )
        return

    if not await is_registered(user_id):
        await update.message.reply_text("*❌ Send /start first!*", parse_mode="Markdown")
        return

    # 🔥 MUST REPLY
    if not update.message.reply_to_message:
        await update.message.reply_text(
            "*❌ Reply to the user you want to rob!*\n\n"
            "*Example:*\n"
            "1. Reply to @friend's message\n"
            "2. Send: `/rob`",
            parse_mode="Markdown"
        )
        return

    target = update.message.reply_to_message.from_user

    if target.id == user_id:
        await update.message.reply_text("*❌ Cannot rob yourself!*", parse_mode="Markdown")
        return

    if target.is_bot:
        await update.message.reply_text("*❌ Cannot rob a bot!*", parse_mode="Markdown")
        return

    if not await is_registered(target.id):
        await update.message.reply_text(
            f"*❌ {target.first_name} hasn't started the bot!*",
            parse_mode="Markdown"
        )
        return

    db = await get_db()

    # ============ CHECK TARGET PROTECTION ============
    protection = await db.fetchval(
        "SELECT protection_until FROM users WHERE user_id = $1",
        target.id
    )

    now_ist = datetime.now(IST).replace(tzinfo=None)

    if protection:
        if isinstance(protection, str):
            protection = datetime.fromisoformat(protection)
        if protection.tzinfo is not None:
            protection = protection.replace(tzinfo=None)

        if now_ist < protection:
            remaining = int((protection - now_ist).total_seconds())
            hours = remaining // 3600
            minutes = (remaining % 3600) // 60

            total_stolen = await db.fetchval(
                "SELECT COALESCE(SUM(amount), 0) FROM rob_history WHERE robber_id = $1 AND success = TRUE",
                update.effective_user.id
            )

            await update.message.reply_text(
                f"🛡️ *TARGET PROTECTED!*\n\n"
                f"👤 *Target:* {target.first_name}\n"
                f"🏴‍☠️ *Total Stolen (all time):* {total_stolen:,}\n"
                f"🛡️ *Protection:* Active ({hours}h {minutes}m left)\n\n"
                f"❌ *Cannot rob them!*",
                parse_mode="Markdown"
            )
            await close_db(db)
            return

    # ============ CHECK TARGET COOLDOWN (3h) ============
    last_robbed = await db.fetchval(
        "SELECT last_robbed_time FROM users WHERE user_id = $1",
        target.id
    )

    if last_robbed:
        if isinstance(last_robbed, str):
            last_robbed = datetime.fromisoformat(last_robbed)
        if last_robbed.tzinfo is not None:
            last_robbed = last_robbed.replace(tzinfo=None)

        diff = (now_ist - last_robbed).total_seconds()

        if diff < 10800:  # 3 hours
            remaining = int(10800 - diff)
            hours = remaining // 3600
            minutes = (remaining % 3600) // 60

            await update.message.reply_text(
                f"⏰ *TARGET ON COOLDOWN!*\n\n"
                f"👤 *Target:* {target.first_name}\n"
                f"🕐 *Last robbed:* {int(diff // 3600)}h {int((diff % 3600) // 60)}m ago\n"
                f"⏰ *Wait:* {hours}h {minutes}m\n\n"
                f"❌ *Cannot rob them!*",
                parse_mode="Markdown"
            )
            await close_db(db)
            return

    # ============ CHECK ROBBER COOLDOWN (1h) ============
    last_attempt = await db.fetchval(
        "SELECT last_rob_attempt FROM users WHERE user_id = $1",
        user_id
    )

    if last_attempt:
        if isinstance(last_attempt, str):
            last_attempt = datetime.fromisoformat(last_attempt)
        if last_attempt.tzinfo is not None:
            last_attempt = last_attempt.replace(tzinfo=None)

        diff = (now_ist - last_attempt).total_seconds()

        if diff < 3600:  # 1 hour
            remaining = int(3600 - diff)
            minutes = remaining // 60

            await update.message.reply_text(
                f"⏰ *YOU'RE ON COOLDOWN!*\n\n"
                f"🕐 *Last rob:* {int(diff // 60)}m ago\n"
                f"⏰ *Wait:* {minutes}m\n\n"
                f"💡 Come back later!",
                parse_mode="Markdown"
            )
            await close_db(db)
            return

    # ============ CHECK DAILY LIMIT (3 robs) ============
    today = now_ist.date()
    last_reset = await db.fetchval(
        "SELECT last_rob_reset FROM users WHERE user_id = $1",
        user_id
    )

    rob_count = await db.fetchval(
        "SELECT rob_count_today FROM users WHERE user_id = $1",
        user_id
    ) or 0

    if last_reset != today:
        await db.execute(
            "UPDATE users SET rob_count_today = 0, last_rob_reset = $1 WHERE user_id = $2",
            today, user_id
        )
        rob_count = 0

    if rob_count >= 3:
        await update.message.reply_text(
            f"⚠️ *DAILY LIMIT REACHED!*\n\n"
            f"🎯 *Robs Used:* 3/3\n"
            f"🕐 *Reset:* 12 AM\n\n"
            f"💡 Come back tomorrow!",
            parse_mode="Markdown"
        )
        await close_db(db)
        return

    # ============ CHECK TARGET BALANCE (WALLET + BANK) ============
    target_wallet = await db.fetchval(
        "SELECT balance FROM users WHERE user_id = $1",
        target.id
    ) or 0

    target_bank = await db.fetchval(
        "SELECT balance FROM bank WHERE user_id = $1",
        target.id
    ) or 0

    target_total = target_wallet + target_bank

    if target_total < 1000:
        await update.message.reply_text(
            f"❌ *{target.first_name} has insufficient balance to rob!*\n\n"
            f"💡 They need at least 1,000 credits (wallet + bank).",
            parse_mode="Markdown"
        )
        await close_db(db)
        return

    await close_db(db)

    # ============ CONFIRMATION ============
    # 🔥 FIX: target_id + owner_id dono callback data mein
    keyboard = [
        [InlineKeyboardButton("✅ ROB", callback_data=f"rob_confirm_{target.id}_{user_id}"),
         InlineKeyboardButton("❌ CANCEL", callback_data=f"rob_cancel_{target.id}_{user_id}")]
    ]

    await update.message.reply_text(
        f"🎯 *ROB {target.first_name}?*\n\n"
        f"⚠️ *50% Success / 50% Fail*\n"
        f"💰 *Success:* Random 1k-10k\n"
        f"💸 *Fail:* 1,000 fine\n\n"
        f"🎯 *Daily limit:* 3 robs\n"
        f"🕐 *Robber cooldown:* 1 hour\n"
        f"🕐 *Target cooldown:* 3 hours",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

# ============ ROB CALLBACK ============
async def rob_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    try:
        await query.answer()
    except:
        pass

    user_id = update.effective_user.id
    data = query.data

    # 🔥 Parse callback data
    parts = data.split("_")

    if data.startswith("rob_cancel_"):
        # parts = ["rob", "cancel", target_id, owner_id]
        try:
            owner_id = int(parts[3])
        except (IndexError, ValueError):
            await query.answer("❌ Invalid button!", show_alert=True)
            return

        # 🔥 Owner check
        if user_id != owner_id:
            await query.answer("❌ This button is not for you!", show_alert=True)
            return

        await query.edit_message_text("❌ *Rob cancelled.*", parse_mode="Markdown")
        return

    if data.startswith("rob_confirm_"):
        # parts = ["rob", "confirm", target_id, owner_id]
        try:
            target_id = int(parts[2])
            owner_id = int(parts[3])
        except (IndexError, ValueError):
            await query.answer("❌ Invalid button!", show_alert=True)
            return

        # 🔥 Owner check
        if user_id != owner_id:
            await query.answer("❌ This button is not for you!", show_alert=True)
            return

        db = await get_db()

        # Target name
        target_name = await db.fetchval(
            "SELECT name FROM users WHERE user_id = $1",
            target_id
        ) or "User"

        # Robber balance
        user_balance = await db.fetchval(
            "SELECT balance FROM users WHERE user_id = $1",
            user_id
        ) or 0

        # Target wallet + bank
        target_wallet = await db.fetchval(
            "SELECT balance FROM users WHERE user_id = $1",
            target_id
        ) or 0

        target_bank = await db.fetchval(
            "SELECT balance FROM bank WHERE user_id = $1",
            target_id
        ) or 0

        target_total = target_wallet + target_bank

        now_ist = datetime.now(IST).replace(tzinfo=None)

        # 🔥 RANDOM 50/50
        import random
        success = random.choice([True, False])

        # 🔥 ROBBER NAME
        robber_user = update.effective_user
        robber_display = robber_user.first_name if robber_user.first_name else (robber_user.username or "User")
        robber_display_escaped = escape_markdown(robber_display)

        if success:
            amount = random.randint(1000, 10000)

            # Cap to target total
            if amount > target_total:
                amount = target_total

            # 🔥 Deduct from wallet first, then bank
            remaining = amount

            if target_wallet >= remaining:
                await db.execute(
                    "UPDATE users SET balance = balance - $1 WHERE user_id = $2",
                    remaining, target_id
                )
            else:
                wallet_taken = target_wallet
                bank_taken = remaining - wallet_taken

                await db.execute(
                    "UPDATE users SET balance = 0 WHERE user_id = $1",
                    target_id
                )

                await db.execute(
                    "INSERT INTO bank (user_id, balance) VALUES ($1, 0) ON CONFLICT (user_id) DO NOTHING",
                    target_id
                )

                await db.execute(
                    "UPDATE bank SET balance = balance - $1 WHERE user_id = $2",
                    bank_taken, target_id
                )

            # 🔥 Add to robber
            await db.execute(
                "UPDATE users SET balance = balance + $1 WHERE user_id = $2",
                amount, user_id
            )

            new_user_bal = user_balance + amount

            # Save history
            await db.execute(
                """
                INSERT INTO rob_history (robber_id, target_id, amount, success, robbed_at)
                VALUES ($1, $2, $3, $4, $5)
                """,
                user_id, target_id, amount, True, now_ist
            )

            # Update target cooldown
            await db.execute(
                "UPDATE users SET last_robbed_time = $1 WHERE user_id = $2",
                now_ist, target_id
            )

            # Update robber stats
            await db.execute(
                """
                UPDATE users
                SET last_rob_attempt = $1,
                    rob_count_today = rob_count_today + 1,
                    last_rob_reset = $2
                WHERE user_id = $3
                """,
                now_ist, now_ist.date(), user_id
            )

            new_count = await db.fetchval(
                "SELECT rob_count_today FROM users WHERE user_id = $1",
                user_id
            )

            total_stolen = await db.fetchval(
                "SELECT COALESCE(SUM(amount), 0) FROM rob_history WHERE robber_id = $1 AND success = TRUE",
                user_id
            )

            await close_db(db)

            await query.edit_message_text(
                f"🎉 *ROB SUCCESSFUL!*\n\n"
                f"👤 *Target:* {target_name}\n"
                f"💰 *Stolen:* {amount:,}\n"
                f"🏴‍☠️ *Total Stolen (all time):* {total_stolen:,}\n"
                f"📊 *Your Balance:* {new_user_bal:,}\n\n"
                f"🎯 *Robs Left:* {3 - new_count}/3",
                parse_mode="Markdown"
            )

            # 🔥 Target ko DM with robber name
            try:
                await context.bot.send_message(
                    target_id,
                    f"🚨 *YOU WERE ROBBED!*\n\n"
                    f"👤 *Robber:* {robber_display_escaped}\n"
                    f"💰 *Lost:* {amount:,}\n\n"
                    f"💡 Buy /protection next time!",
                    parse_mode="Markdown"
                )
            except:
                pass

        else:
            fine = 1000

            if user_balance < fine:
                fine = user_balance

            await db.execute(
                "UPDATE users SET balance = balance - $1 WHERE user_id = $2",
                fine, user_id
            )

            new_user_bal = user_balance - fine

            await db.execute(
                """
                INSERT INTO rob_history (robber_id, target_id, amount, success, robbed_at)
                VALUES ($1, $2, $3, $4, $5)
                """,
                user_id, target_id, fine, False, now_ist
            )

            await db.execute(
                """
                UPDATE users
                SET last_rob_attempt = $1,
                    rob_count_today = rob_count_today + 1,
                    last_rob_reset = $2
                WHERE user_id = $3
                """,
                now_ist, now_ist.date(), user_id
            )

            new_count = await db.fetchval(
                "SELECT rob_count_today FROM users WHERE user_id = $1",
                user_id
            )

            total_stolen = await db.fetchval(
                "SELECT COALESCE(SUM(amount), 0) FROM rob_history WHERE robber_id = $1 AND success = TRUE",
                user_id
            )

            await close_db(db)

            await query.edit_message_text(
                f"❌ *ROB FAILED!*\n\n"
                f"👤 *Target:* {target_name}\n"
                f"💸 *Fine:* {fine:,}\n"
                f"🏴‍☠️ *Total Stolen (all time):* {total_stolen:,}\n"
                f"📊 *Your Balance:* {new_user_bal:,}\n\n"
                f"🎯 *Robs Left:* {3 - new_count}/3\n"
                f"🕐 *Robber cooldown:* 1 hour",
                parse_mode="Markdown"
            )

        return

# ============ PROTECTION COMMAND ============
# ============ PROTECTION COMMAND ============
async def protection(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    chat_id = update.message.chat.id
    chat_type = update.message.chat.type

    # 🔥 ANY GROUP ALLOWED
    if chat_type not in ['group', 'supergroup']:
        await update.message.reply_text(
            "*❌ Protection only works in groups!*",
            parse_mode="Markdown"
        )
        return

    if not await is_registered(user_id):
        await update.message.reply_text("*❌ Send /start first!*", parse_mode="Markdown")
        return

    db = await get_db()

    existing = await db.fetchval(
        "SELECT protection_until FROM users WHERE user_id = $1",
        user_id
    )

    now_ist = datetime.now(IST).replace(tzinfo=None)

    if existing:
        if isinstance(existing, str):
            existing = datetime.fromisoformat(existing)
        if existing.tzinfo is not None:
            existing = existing.replace(tzinfo=None)

        if now_ist < existing:
            remaining = int((existing - now_ist).total_seconds())
            hours = remaining // 3600
            minutes = (remaining % 3600) // 60

            await update.message.reply_text(
                f"🛡️ *PROTECTION ACTIVE!*\n\n"
                f"⏰ *Remaining:* {hours}h {minutes}m\n"
                f"📅 *Expires:* {existing.strftime('%d %b %Y, %I:%M %p')} IST\n\n"
                f"💡 You're already protected!",
                parse_mode="Markdown"
            )
            await close_db(db)
            return

    balance = await db.fetchval(
        "SELECT balance FROM users WHERE user_id = $1",
        user_id
    ) or 0

    await close_db(db)

    if balance < 5000:
        await update.message.reply_text(
            f"❌ *Insufficient balance!*\n\n"
            f"🪙 *Need:* 5,000\n"
            f"💳 *Have:* {balance:,}\n\n"
            f"💡 Earn credits first!",
            parse_mode="Markdown"
        )
        return

    # 🔥 Owner ID add kiya callback data mein
    keyboard = [
        [InlineKeyboardButton("✅ PAY 5,000", callback_data=f"protect_confirm_{user_id}"),
         InlineKeyboardButton("❌ CANCEL", callback_data=f"protect_cancel_{user_id}")]
    ]

    await update.message.reply_text(
        f"🛡️ *BUY PROTECTION*\n\n"
        f"💰 *Price:* 5,000\n"
        f"⏰ *Duration:* 24 hours\n"
        f"🛡️ *Protects from rob attempts*\n\n"
        f"⚠️ *Cannot be robbed for 24h!*",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

# ============ PROTECTION CALLBACK ============
async def protection_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    try:
        await query.answer()
    except:
        pass

    user_id = update.effective_user.id
    data = query.data

    # 🔥 Parse callback data: protect_cancel_<owner_id> / protect_confirm_<owner_id>
    parts = data.split("_")

    if data.startswith("protect_cancel_"):
        try:
            owner_id = int(parts[2])
        except (IndexError, ValueError):
            await query.answer("❌ Invalid button!", show_alert=True)
            return

        # 🔥 Owner check
        if user_id != owner_id:
            await query.answer("❌ This button is not for you!", show_alert=True)
            return

        await query.edit_message_text("❌ *Cancelled.*", parse_mode="Markdown")
        return

    if data.startswith("protect_confirm_"):
        try:
            owner_id = int(parts[2])
        except (IndexError, ValueError):
            await query.answer("❌ Invalid button!", show_alert=True)
            return

        # 🔥 Owner check
        if user_id != owner_id:
            await query.answer("❌ This button is not for you!", show_alert=True)
            return

        db = await get_db()

        balance = await db.fetchval(
            "SELECT balance FROM users WHERE user_id = $1",
            user_id
        ) or 0

        if balance < 5000:
            await query.edit_message_text(
                f"❌ *Insufficient balance!*\n\n"
                f"💳 *Have:* {balance:,}",
                parse_mode="Markdown"
            )
            await close_db(db)
            return

        now_ist = datetime.now(IST).replace(tzinfo=None)
        protection_until = now_ist + timedelta(hours=24)

        await db.execute(
            "UPDATE users SET balance = balance - 5000 WHERE user_id = $1",
            user_id
        )

        await db.execute(
            "UPDATE users SET protection_until = $1 WHERE user_id = $2",
            protection_until, user_id
        )

        new_bal = balance - 5000

        await close_db(db)

        await query.edit_message_text(
            f"✅ *PROTECTION ACTIVATED!*\n\n"
            f"🛡️ *Protection:* 24 hours\n"
            f"📅 *Expires:* {protection_until.strftime('%d %b %Y, %I:%M %p')} IST\n"
            f"💰 *Paid:* 5,000\n"
            f"📊 *Balance:* {new_bal:,}\n\n"
            f"💡 *No one can rob you for 24 hours!*",
            parse_mode="Markdown"
        )
        return

# ============ 7HINT GAME GLOBALS ============
import json as _gtc_json

try:
    with open("data/gtc_cricketers.json", "r", encoding="utf-8") as _f:
        GTC_CRICKETERS = _gtc_json.load(_f)
    print(f"✅ Loaded {len(GTC_CRICKETERS)} cricketers for /7hint")
except Exception as _e:
    GTC_CRICKETERS = []
    print(f"❌ 7hint cricketers load error: {_e}")

# Active games: { chat_id: { ... } }
gtc_games = {}

# Cooldown: { (chat_id, user_id): last_guess_time }
gtc_guess_cooldown = {}

GTC_HINT_CREDITS = [1000, 900, 800, 700, 600, 500, 400]
GTC_TOTAL_HINTS = 7
GTC_COOLDOWN_SECONDS = 5

# ============ 7HINT HELPERS ============
def gtc_normalize(text):
    """Normalize text for cricketer name matching"""
    text = str(text).lower().strip()
    text = _re.sub(r'[^a-z0-9\s]', '', text)
    text = _re.sub(r'\s+', ' ', text).strip()
    return text


def gtc_match_guess(guess_text, cricketer):
    """Check if guess matches cricketer name or aliases"""
    guess_norm = gtc_normalize(guess_text)
    if not guess_norm:
        return False

    guess_words = guess_norm.split()
    if len(guess_words) > 3:
        return False

    name_norm = gtc_normalize(cricketer["name"])
    name_words = name_norm.split()

    all_candidates = [name_norm] + [gtc_normalize(a) for a in cricketer.get("aliases", [])]

    for candidate in all_candidates:
        if not candidate:
            continue
        if guess_norm == candidate:
            return True
        if guess_norm.replace(" ", "") == candidate.replace(" ", ""):
            return True
        if len(guess_words) == 1 and guess_words[0] in candidate.split():
            return True

    if len(guess_words) == 1:
        if guess_words[0] in name_words:
            return True

    return False


def gtc_get_current_credits(lobby):
    """Get current credits based on hints shown"""
    hints_shown = lobby.get("hints_shown", 0)
    if hints_shown >= GTC_TOTAL_HINTS:
        return GTC_HINT_CREDITS[-1]
    return GTC_HINT_CREDITS[hints_shown]



def gtc_game_active_text(lobby):
    """Build current game status text"""
    hints_shown = lobby.get("hints_shown", 0)
    total = GTC_TOTAL_HINTS
    credits = gtc_get_current_credits(lobby)

    text = f"🏏 <b>GUESS THE CRICKETER — 7 HINTS</b>\n"
    text += f"━━━━━━━━━━━━━━━━━━━━\n\n"
    text += f"👑 <b>Host:</b> {imposter_tag(lobby['host_id'], lobby['host_name'])}\n"
    text += f"🎯 <b>Hints Shown:</b> {hints_shown}/{total}\n"
    text += f"💰 <b>Current Reward:</b> {credits:,} credits\n\n"

    if hints_shown > 0:
        text += "<b>Hints so far:</b>\n"
        for i, hint in enumerate(lobby["hints"][:hints_shown], 1):
            text += f"  {i}. {hint}\n"
        text += "\n"

    if hints_shown < total:
        text += f"📌 <b>Host:</b> /hint to reveal next hint\n"
    else:
        text += f"⚠️ <i>All hints revealed. Host: /end_7hint to end.</i>\n"

    text += f"💬 <b>Type your guess in chat!</b>"

    return text

# ============ 7HINT COMMANDS ============
async def gtc_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Start /7hint game"""
    msg = update.message
    if not msg:
        return

    chat_id = msg.chat.id
    chat_type = msg.chat.type
    user = update.effective_user

    if chat_type not in ["group", "supergroup"]:
        await msg.reply_text("❌ This game works only in groups!")
        return

    if not GTC_CRICKETERS:
        await msg.reply_text("❌ Cricketer database not loaded!")
        return

    if chat_id in gtc_games:
        await msg.reply_text("⚠️ Game already active in this chat! Use /end_7hint to stop.")
        return

    cricketer = _random.choice(GTC_CRICKETERS)

    gtc_games[chat_id] = {
        "host_id": user.id,
        "host_name": user.first_name,
        "cricketer": cricketer,
        "hints_shown": 0,
        "hints": cricketer["hints"],
        "start_time": datetime.now(IST),
        "active": True,
        "chat_id": chat_id,
    }

    await msg.reply_text(
        f"🏏 <b>GUESS THE CRICKETER — 7 HINTS</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👑 <b>Host:</b> {imposter_tag(user.id, user.first_name)}\n"
        f"🎯 <b>Answer:</b> Hidden\n"
        f"💰 <b>Rewards:</b> 1,000 → 400 credits\n"
        f"💡 <b>Hints:</b> Host will reveal one by one via /hint\n"
        f"💬 <b>Guess:</b> Type <code>/g &lt;name&gt;</code> in chat\n"
        f"   Example: <code>/g kohli</code> or <code>/g virat</code>\n"
        f"⏱️ <b>Guess Cooldown:</b> 5 seconds per user\n\n"
        f"📌 <b>Host:</b> Send /hint to reveal the first hint!",
        parse_mode="HTML"
    )

async def gtc_hint(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Reveal next hint — host only"""
    msg = update.message
    if not msg:
        return

    chat_id = msg.chat.id
    user = update.effective_user

    if chat_id not in gtc_games:
        return

    lobby = gtc_games[chat_id]

    if not lobby.get("active"):
        return

    if user.id != lobby["host_id"]:
        await msg.reply_text("❌ Only the host can reveal hints!")
        return

    if lobby["hints_shown"] >= GTC_TOTAL_HINTS:
        await msg.reply_text(
            f"⚠️ All 7 hints already revealed!\n\n"
            f"💰 Current reward: 400 credits\n"
            f"💬 Guess with <code>/g &lt;name&gt;</code>\n"
            f"📌 Host: /end_7hint to end the game.",
            parse_mode="HTML"
        )
        return

    lobby["hints_shown"] += 1
    hint_index = lobby["hints_shown"] - 1
    hint_text = lobby["hints"][hint_index]
    credits = GTC_HINT_CREDITS[hint_index]

    await msg.reply_text(
        f"🎯 <b>HINT #{lobby['hints_shown']}</b>\n"
        f"💰 <b>Reward:</b> {credits:,} credits\n\n"
        f"💡 <b>\"{hint_text}\"</b>\n\n"
        f"💬 Guess with <code>/g &lt;name&gt;</code> — Example: <code>/g kohli</code>",
        parse_mode="HTML"
    )

async def gtc_end(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """End the game — group admin, bot admin, or host"""
    msg = update.message
    if not msg:
        return

    chat_id = msg.chat.id
    user = update.effective_user

    if chat_id not in gtc_games:
        await msg.reply_text("❌ No active game!")
        return

    lobby = gtc_games[chat_id]

    is_bot_admin = user.id in ADMIN_IDS
    is_host = user.id == lobby["host_id"]

    is_group_admin = False
    try:
        member = await context.bot.get_chat_member(chat_id, user.id)
        if member.status in ["administrator", "creator"]:
            is_group_admin = True
    except:
        pass

    if not (is_bot_admin or is_host or is_group_admin):
        await msg.reply_text("❌ Only group admins, bot admins, or the host can end the game!")
        return

    cricketer_name = lobby["cricketer"]["name"]

    await msg.reply_text(
        f"🛑 <b>GAME ENDED!</b>\n\n"
        f"🎯 <b>Answer was:</b> {cricketer_name}\n"
        f"👑 <b>Ended by:</b> {imposter_tag(user.id, user.first_name)}",
        parse_mode="HTML"
    )

    gtc_games.pop(chat_id, None)

async def gtc_guess_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /g <guess> — any group member can guess"""
    msg = update.message
    if not msg:
        return

    chat_id = msg.chat.id
    chat_type = msg.chat.type
    user = msg.from_user

    if chat_type not in ["group", "supergroup"]:
        await msg.reply_text("❌ This game works only in groups!")
        return

    if chat_id not in gtc_games:
        await msg.reply_text("❌ No active /7hint game! Host: /7hint to start.")
        return

    lobby = gtc_games[chat_id]

    if not lobby.get("active"):
        return

    if lobby["hints_shown"] == 0:
        await msg.reply_text("⚠️ Wait for the host to reveal the first hint!")
        return

    args = context.args
    if not args:
        await msg.reply_text(
            "❌ Usage: <code>/g kohli</code>\n"
            "Example: <code>/g virat</code> or <code>/g kohli</code>",
            parse_mode="HTML"
        )
        return

    guess_text = " ".join(args).strip()

    if not guess_text:
        await msg.reply_text("❌ Please provide a name. Example: <code>/g kohli</code>", parse_mode="HTML")
        return

    cooldown_key = (chat_id, user.id)
    now = datetime.now(IST)
    last_guess = gtc_guess_cooldown.get(cooldown_key)

    if last_guess:
        diff = (now - last_guess).total_seconds()
        if diff < GTC_COOLDOWN_SECONDS:
            remaining = int(GTC_COOLDOWN_SECONDS - diff) + 1
            await msg.reply_text(f"⏱️ Wait {remaining}s before guessing again!")
            return

    gtc_guess_cooldown[cooldown_key] = now

    cricketer = lobby["cricketer"]

    if not gtc_match_guess(guess_text, cricketer):
        credits = gtc_get_current_credits(lobby)
        await msg.reply_text(
            f"❌ <b>Wrong guess!</b>\n\n"
            f"💬 Try again — current reward: <b>{credits:,}</b> credits",
            parse_mode="HTML"
        )
        return

    # ✅ CORRECT GUESS
    credits = gtc_get_current_credits(lobby)
    hints_used = lobby["hints_shown"]

    lobby["active"] = False
    gtc_games.pop(chat_id, None)

    try:
        db = await get_db()
        await db.execute(
            "UPDATE users SET balance = balance + $1 WHERE user_id = $2",
            credits, user.id
        )
        new_bal = await db.fetchval(
            "SELECT balance FROM users WHERE user_id = $1",
            user.id
        )
        await close_db(db)
    except Exception as e:
        print(f"❌ gtc credit error: {e}")
        new_bal = 0

    keys_to_remove = [k for k in gtc_guess_cooldown if k[0] == chat_id]
    for k in keys_to_remove:
        gtc_guess_cooldown.pop(k, None)

    await msg.reply_text(
        f"✅ <b>CORRECT!</b>\n\n"
        f"🏆 {imposter_tag(user.id, user.first_name)} guessed it!\n"
        f"🎯 <b>Answer:</b> {cricketer['name']}\n"
        f"📊 <b>Hints Used:</b> {hints_used}/7\n"
        f"💰 <b>Reward:</b> +{credits:,} credits\n"
        f"💳 <b>Balance:</b> {new_bal:,}",
        parse_mode="HTML"
    )
async def bl_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Ban a user — /bl <id> <duration> <reason> or /bl <duration> <reason> (reply)"""
    msg = update.message
    if not msg:
        return

    chat_id = msg.chat.id
    chat_type = msg.chat.type
    user = update.effective_user

    if chat_type not in ["group", "supergroup"]:
        await msg.reply_text("❌ This command works only in groups!")
        return

    is_bot_admin = user.id in ADMIN_IDS
    is_group_admin = False
    try:
        member = await context.bot.get_chat_member(chat_id, user.id)
        if member.status in ["administrator", "creator"]:
            is_group_admin = True
    except:
        pass

    if not (is_bot_admin or is_group_admin):
        await msg.reply_text("❌ Only admins can use this command!")
        return

    target_user = None
    args = context.args or []

    if msg.reply_to_message and msg.reply_to_message.from_user:
        target_user = msg.reply_to_message.from_user
    elif args:
        try:
            target_id = int(args[0])
        except (ValueError, IndexError):
            await msg.reply_text(
                "❌ Usage:\n"
                "<code>/bl &lt;user_id&gt; &lt;duration&gt; &lt;reason&gt;</code>\n"
                "<code>/bl &lt;duration&gt; &lt;reason&gt;</code> (reply)\n\n"
                "Duration examples: <code>2m</code>, <code>10h</code>, <code>1d</code>, <code>perm</code>",
                parse_mode="HTML"
            )
            return

        try:
            target_user = await context.bot.get_chat(target_id)
        except:
            await msg.reply_text(f"❌ User {target_id} not found!")
            return

        args = args[1:]

    if not target_user:
        await msg.reply_text("❌ Reply to a user or provide user ID!")
        return

    # 🔥 Only bot admins are protected — no group admin check
    if target_user.id in ADMIN_IDS:
        await msg.reply_text("❌ Cannot ban a bot admin!")
        return

    if target_user.id == user.id:
        await msg.reply_text("❌ Cannot ban yourself!")
        return

    if not args:
        await msg.reply_text(
            "❌ Duration required!\n"
            "Examples: <code>2m</code>, <code>10h</code>, <code>1d</code>, <code>perm</code>",
            parse_mode="HTML"
        )
        return

    duration_str = args[0]
    duration_seconds = parse_duration(duration_str)

    if duration_seconds is None:
        await msg.reply_text(
            "❌ Invalid duration!\n"
            "Examples: <code>2m</code>, <code>10h</code>, <code>1d</code>, <code>perm</code>\n"
            "Max: 365d",
            parse_mode="HTML"
        )
        return

    reason = " ".join(args[1:]).strip() if len(args) > 1 else "No reason provided"

    now_naive = datetime.now(IST).replace(tzinfo=None)

    if duration_seconds == "perm":
        expires_at = None
        duration_display = "Permanent"
    else:
        expires_at = now_naive + timedelta(seconds=duration_seconds)
        if duration_seconds >= 86400:
            duration_display = f"{duration_seconds // 86400} day(s)"
        elif duration_seconds >= 3600:
            duration_display = f"{duration_seconds // 3600} hour(s)"
        else:
            duration_display = f"{duration_seconds // 60} minute(s)"

    try:
        db = await get_db()
        await db.execute(
            """
            INSERT INTO banned_users (user_id, banned_by, reason, banned_at, expires_at, is_active)
            VALUES ($1, $2, $3, $4, $5, TRUE)
            ON CONFLICT (user_id) DO UPDATE SET
                banned_by = $2,
                reason = $3,
                banned_at = $4,
                expires_at = $5,
                is_active = TRUE
            """,
            target_user.id, user.id, reason, now_naive, expires_at
        )
        await close_db(db)
    except Exception as e:
        print(f"❌ bl_command DB error: {e}")
        await msg.reply_text("❌ Database error while banning!")
        return

    expiry_text = (
        expires_at.strftime('%d %b %Y, %I:%M %p') + " IST"
        if expires_at else "Permanent"
    )

    await msg.reply_text(
        f"🚫 <b>USER BANNED!</b>\n\n"
        f"👤 <b>User:</b> {imposter_tag(target_user.id, target_user.first_name)}\n"
        f"🆔 <b>ID:</b> <code>{target_user.id}</code>\n"
        f"⏱️ <b>Duration:</b> {duration_display}\n"
        f"📅 <b>Expires:</b> {expiry_text}\n"
        f"📝 <b>Reason:</b> {reason}\n"
        f"👑 <b>Banned by:</b> {imposter_tag(user.id, user.first_name)}",
        parse_mode="HTML"
    )

async def unbl_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Unban a user — /unbl <id> or /unbl (reply)"""
    msg = update.message
    if not msg:
        return

    chat_id = msg.chat.id
    chat_type = msg.chat.type
    user = update.effective_user

    if chat_type not in ["group", "supergroup"]:
        await msg.reply_text("❌ This command works only in groups!")
        return

    is_bot_admin = user.id in ADMIN_IDS
    is_group_admin = False
    try:
        member = await context.bot.get_chat_member(chat_id, user.id)
        if member.status in ["administrator", "creator"]:
            is_group_admin = True
    except:
        pass

    if not (is_bot_admin or is_group_admin):
        await msg.reply_text("❌ Only admins can use this command!")
        return

    target_id = None
    args = context.args or []

    if msg.reply_to_message and msg.reply_to_message.from_user:
        target_id = msg.reply_to_message.from_user.id
    elif args:
        try:
            target_id = int(args[0])
        except ValueError:
            await msg.reply_text(
                "❌ Usage:\n"
                "<code>/unbl &lt;user_id&gt;</code>\n"
                "<code>/unbl</code> (reply to user)",
                parse_mode="HTML"
            )
            return
    else:
        await msg.reply_text("❌ Reply to a user or provide user ID!")
        return

    try:
        db = await get_db()
        row = await db.fetchrow(
            "SELECT is_active FROM banned_users WHERE user_id = $1",
            target_id
        )

        if not row or not row["is_active"]:
            await close_db(db)
            await msg.reply_text(
                f"❌ User <code>{target_id}</code> is not banned!",
                parse_mode="HTML"
            )
            return

        await db.execute(
            "UPDATE banned_users SET is_active = FALSE WHERE user_id = $1",
            target_id
        )
        await close_db(db)
    except Exception as e:
        print(f"❌ unbl_command DB error: {e}")
        await msg.reply_text("❌ Database error!")
        return

    target_name = "User"
    try:
        target = await context.bot.get_chat(target_id)
        target_name = target.first_name
    except:
        pass

    await msg.reply_text(
        f"✅ <b>USER UNBANNED!</b>\n\n"
        f"👤 <b>User:</b> {imposter_tag(target_id, target_name)}\n"
        f"🆔 <b>ID:</b> <code>{target_id}</code>\n"
        f"👑 <b>Unbanned by:</b> {imposter_tag(user.id, user.first_name)}",
        parse_mode="HTML"
    )

async def sendhere_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Manual broadcast to a specific group — /sendhere <chat_id> (reply to any message)"""
    user_id = update.effective_user.id

    # 🔥 Sirf Bot Admins kar sakte hain
    if user_id not in ADMIN_IDS:
        await update.message.reply_text("❌ Admin only!")
        return

    args = context.args
    if len(args) < 1:
        await update.message.reply_text(
            "❌ <b>Usage:</b>\n"
            "<code>/sendhere &lt;group_id&gt;</code> (reply to a message)\n"
            "<code>/sendhere &lt;group_id&gt; &lt;text&gt;</code>\n\n"
            "<b>Note:</b> To broadcast media (Photo, Video, or Document), reply to the target message with this command.",
            parse_mode="HTML"
        )
        return

    # Target Group ID
    try:
        target_chat_id = int(args[0])
    except ValueError:
        await update.message.reply_text("❌ Invalid Group ID! ID must be a negative number (ex -1001234567890).")
        return

    try:
        # 🔥 Check if replying to a message
        if update.message.reply_to_message:
            # copy_message use karne se exact same photo/video/text jayega
            await context.bot.copy_message(
                chat_id=target_chat_id,
                from_chat_id=update.message.chat.id,
                message_id=update.message.reply_to_message.message_id
            )
        else:
            # Agar reply nahi hai, toh simple text bhejega
            if len(args) < 2:
                await update.message.reply_text("❌ Please reply to a message or provide text to send.")
                return
            
            message_text = " ".join(args[1:])
            await context.bot.send_message(
                chat_id=target_chat_id,
                text=message_text,
                disable_web_page_preview=False 
            )
            
        await update.message.reply_text(
            f"✅ <b>Message sent successfully!</b>\n\n"
            f"🎯 <b>To:</b> <code>{target_chat_id}</code>",
            parse_mode="HTML"
        )
        
    except Exception as e:
        await update.message.reply_text(
            f"❌ <b>Failed to send!</b>\n\n"
            f"Reason: <code>{e}</code>\n\n"
            f"💡 <i>Make sure that the group id is correct and the bot is a member of this group.</i>",
            parse_mode="HTML"
        )






async def gifid(update: Update, context: ContextTypes.DEFAULT_TYPE):
    m = update.message.reply_to_message
    if m and m.animation:
        await update.message.reply_text(f"<code>{m.animation.file_id}</code>", parse_mode="HTML")
    else:
        await update.message.reply_text("Reply to a GIF with /gifid")


# Manual Live Match State
live_matches = {}

# ============ NAYE LIVE MATCH COMMANDS ============

async def livematches_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    import html as _h
    rows = []
    for cid, b in list(live_matches.items()):
        if not b.get("active"): continue
        try: title = (await context.bot.get_chat(cid)).title or "Private group"
        except Exception: title = "Private group"
        bt = b.get("batting_team") or b.get("team1")
        balls = b.get("balls", 0); ov = b.get("overs", 0)
        t = f"🏟 <b>{_h.escape(str(title))}</b>\n   {_h.escape(str(b.get('team1')))} vs {_h.escape(str(b.get('team2')))}\n"
        t += f"   🏏 {_h.escape(str(bt))} <b>{b.get('runs', 0)}/{b.get('wkts', 0)}</b> ({balls // 6}.{balls % 6} / {ov} ov)"
        if b.get("innings") == 2 and b.get("target"):
            need = b["target"] - b.get("runs", 0); left = max(0, ov * 6 - balls)
            t += f"\n   🎯 Target {b['target']} · need {max(0, need)} from {left} balls"
        else:
            t += "\n   1st innings"
        rows.append(t)
    if not rows:
        await update.message.reply_text("No live matches right now.")
        return
    shown = rows[:10]
    msg = f"🔴 <b>LIVE MATCHES ({len(rows)})</b>\n\n" + "\n\n".join(f"{i}. {r}" for i, r in enumerate(shown, 1))
    if len(rows) > 10: msg += f"\n\n…and {len(rows) - 10} more"
    await update.message.reply_text(msg, parse_mode="HTML")

async def st_match(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.message.chat.id
    user_id = update.effective_user.id
    is_admin = False
    try:
        member = await context.bot.get_chat_member(chat_id, user_id)
        if member.status in ["administrator", "creator"] or user_id in ADMIN_IDS: is_admin = True
    except: pass
    if not is_admin:
        await update.message.reply_text("❌ Only group admins can start the match!")
        return
    args = context.args
    if len(args) < 4 or "vs" not in args:
        await update.message.reply_text("❌ Usage: `/stmatch <team1> vs <team2> <overs> <wickets>`\nExample: `/stmatch India vs England 5 10`", parse_mode="Markdown")
        return
    try:
        vs_idx = [i for i, x in enumerate(args) if x.lower() == "vs"][0]
        team1 = " ".join(args[:vs_idx])
        team2 = args[vs_idx+1]
        overs = int(args[vs_idx+2])
        wickets = int(args[vs_idx+3])
    except:
        await update.message.reply_text("❌ Invalid format.")
        return
    live_matches[chat_id] = {"team1": team1, "team2": team2, "overs": overs, "wickets": wickets, "batting_team": None, "bowling_team": None, "runs": 0, "wkts": 0, "balls": 0, "innings": 1, "batter": None, "bowler": None, "out_batters": [], "target": None, "last_batter": None, "pinned_msg_id": None, "active": False, "batter_id": None, "bowler_id": None}
    msg = await update.message.reply_text(f"🏏 <b>MATCH SETUP</b>\n\n📍 <b>{team1} vs {team2}</b>\n⏱️ <b>Overs:</b> {overs}\n🎯 <b>Wickets:</b> {wickets}\n\n❓ <b>Reply to this message with the batting team (e.g., {team1})</b>", parse_mode="HTML")
    live_matches[chat_id]["setup_msg_id"] = msg.message_id

async def setup_batting_team(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.text: return
    chat_id = update.message.chat.id
    if chat_id not in live_matches: return
    board = live_matches[chat_id]
    if not update.message.reply_to_message or update.message.reply_to_message.message_id != board.get("setup_msg_id"): return
    team_name = update.message.text.strip()
    if team_name.lower() == board["team1"].lower():
        board["batting_team"] = board["team1"]
        board["bowling_team"] = board["team2"]
    elif team_name.lower() == board["team2"].lower():
        board["batting_team"] = board["team2"]
        board["bowling_team"] = board["team1"]
    else:
        await update.message.reply_text(f"❌ Team must be {board['team1']} or {board['team2']}!")
        return
    board["active"] = True
    del board["setup_msg_id"]
    msg = await update.message.reply_text(f"✅ <b>MATCH STARTED!</b>\n\n🏏 <b>Batting:</b> {board['batting_team']}\n🧤 <b>Bowling:</b> {board['bowling_team']}\n📊 <b>Score:</b> 0/0 (0.0 Ov)\n\n<i>(Start playing CLcricket, bot will track automatically)</i>", parse_mode="HTML")
    try:
        await context.bot.pin_chat_message(chat_id, msg.message_id, disable_notification=True)
        board["pinned_msg_id"] = msg.message_id
    except: pass

async def change_innings(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.message.chat.id
    user_id = update.effective_user.id
    is_admin = False
    try:
        member = await context.bot.get_chat_member(chat_id, user_id)
        if member.status in ["administrator", "creator"] or user_id in ADMIN_IDS: is_admin = True
    except: pass
    if not is_admin:
        await update.message.reply_text("❌ Only group admins can use this!")
        return
    if chat_id not in live_matches:
        await update.message.reply_text("❌ No active match!")
        return
    board = live_matches[chat_id]
    if board["innings"] == 2:
        await update.message.reply_text("❌ Already in 2nd innings!")
        return
    keyboard = [[InlineKeyboardButton("✅ Confirm Innings Change", callback_data=f"confirm_inn_{user_id}")]]
    await update.message.reply_text(f"⚠️ <b>Are you sure you want to end 1st innings?</b>\nScore: {board['runs']}/{board['wkts']} ({board['balls']//6}.{board['balls']%6} Ov)", reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="HTML")

async def confirm_innings_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user_id = update.effective_user.id
    data = query.data
    admin_id = int(data.split("_")[2])
    if user_id != admin_id:
        await query.answer("❌ This button is not for you!", show_alert=True)
        return
    await query.answer("Innings Changed!")
    chat_id = query.message.chat.id
    board = live_matches.get(chat_id)
    if not board or not board.get("active"):
        await query.answer("❌ Match not found!", show_alert=True)
        return
    if board.get("innings") != 1:
        await query.answer("❌ Innings already changed!", show_alert=True)
        return
    old_batter_id = board.get("batter_id")
    old_bowler_id = board.get("bowler_id")
    new_batter_id = old_bowler_id
    new_bowler_id = old_batter_id
    if not new_batter_id or not new_bowler_id:
        await query.answer("❌ Player IDs missing. Cannot change innings!", show_alert=True)
        return
    board["target"] = board["runs"] + 1
    board["batting_team"], board["bowling_team"] = board["bowling_team"], board["batting_team"]
    board["runs"] = 0
    board["wkts"] = 0
    board["balls"] = 0
    board["innings"] = 2
    board["batter"] = None
    board["bowler"] = None
    board["batter_id"] = new_batter_id
    board["bowler_id"] = new_bowler_id
    for gid, g in list(cricket_games.items()):
        if g.chat_id == chat_id:
            g.innings = 2
            g.target = board["target"]
            g.current_batsman = new_batter_id
            g.current_bowler = new_bowler_id
            g.score = 0
            g.wickets = 0
            g.balls = 0
            g.innings2_balls = 0
            g.current_over_shots = []
            g.pending_bat_number = None
            g.waiting_for = "bat"
            break
    msg = await context.bot.send_message(chat_id, f"🔄 <b>INNINGS CHANGED!</b>\n\n🎯 <b>Target:</b> {board['target']} runs\n🏏 <b>Batting:</b> {board['batting_team']}\n📊 <b>Score:</b> 0/0 (0.0 Ov)", parse_mode="HTML")
    try:
        if board.get("pinned_msg_id"):
            await context.bot.unpin_chat_message(chat_id, board["pinned_msg_id"])
        await context.bot.pin_chat_message(chat_id, msg.message_id, disable_notification=True)
        board["pinned_msg_id"] = msg.message_id
    except Exception: pass

async def show_score(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.message.chat.id
    if chat_id not in live_matches or not live_matches[chat_id].get("active"):
        await update.message.reply_text("❌ No active match in this group!")
        return
    board = live_matches[chat_id]
    msg = f"🏏 <b>LIVE SCORE</b>\n\n📍 <b>Batting:</b> {board['batting_team']}\n📊 <b>Score:</b> {board['runs']}/{board['wkts']} ({board['balls']//6}.{board['balls']%6} Ov)\n🏃 <b>Batter:</b> {board['batter'] or 'Waiting...'}\n🧤 <b>Bowler:</b> {board['bowler'] or 'Waiting...'}\n"
    if board['target']: msg += f"\n🎯 <b>Target:</b> {board['target']}"
    await update.message.reply_text(msg, parse_mode="HTML")

def calc_win_prob(board):
    import math
    target = board['target']
    runs = board['runs']
    balls = board['balls']
    max_wkts = max(1, board.get('wickets', 1))
    wkts_left = max(0, max_wkts - board['wkts'])
    total_balls = board['overs'] * 6
    balls_left = max(0, total_balls - balls)
    need = target - runs

    if need <= 0:
        return 100.0
    if balls_left <= 0 or wkts_left <= 0:
        return 0.0

    base = (target - 1) / total_balls if total_balls else 3.0
    crr = runs / balls if balls > 0 else base
    trust = min(balls / 12, 1.0)
    rate = (crr * trust) + (base * (1 - trust))
    wk_factor = (wkts_left / max_wkts) ** 0.35
    projected = runs + balls_left * rate * wk_factor
    spread = max(5.0, (balls_left ** 0.5) * 2.5)
    z = (projected - target) / spread
    prob = 100 / (1 + math.exp(-z))
    return round(min(99.0, max(1.0, prob)), 1)


async def show_target(update: Update, context: ContextTypes.DEFAULT_TYPE):
    import html
    chat_id = update.message.chat.id
    if chat_id not in live_matches or not live_matches[chat_id].get("active"):
        await update.message.reply_text("❌ No active match!")
        return
    board = live_matches[chat_id]
    if not board.get('target'):
        await update.message.reply_text("🎯 Target not set yet (1st innings going on).")
        return

    target = board['target']
    runs = board['runs']
    balls = board['balls']
    max_wkts = board.get('wickets', 0)
    total_balls = board['overs'] * 6

    need = max(0, target - runs)
    balls_left = max(0, total_balls - balls)
    wkts_left = max(0, max_wkts - board['wkts'])
    rrr = (need * 6 / balls_left) if balls_left > 0 else 0.0
    crr = (runs * 6 / balls) if balls > 0 else 0.0
    ov_left = f"{balls_left // 6}.{balls_left % 6}"

    bat_prob = calc_win_prob(board)
    bowl_prob = round(100 - bat_prob, 1)

    bat_team = html.escape(str(board.get('batting_team') or 'Batting'))
    bowl_team = html.escape(str(board.get('bowling_team') or 'Bowling'))

    filled = int(round(bat_prob / 5))
    bar = "█" * filled + "░" * (20 - filled)

    if bat_prob >= 80:
        status = "CHASE UNDER CONTROL"
    elif bat_prob >= 60:
        status = "BATTING SIDE AHEAD"
    elif bat_prob >= 40:
        status = "FINELY BALANCED"
    elif bat_prob >= 20:
        status = "BOWLING SIDE AHEAD"
    else:
        status = "BOWLERS DOMINATING"

    text = (
        f"🎯 <b>CHASE TRACKER</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"<pre>"
        f"TARGET        : {target}\n"
        f"SCORE         : {runs}/{board['wkts']} ({balls // 6}.{balls % 6} Ov)\n"
        f"NEED          : {need} runs / {balls_left} balls\n"
        f"OVERS LEFT    : {ov_left}\n"
        f"WICKETS LEFT  : {wkts_left}/{max_wkts}\n"
        f"CURRENT RR    : {crr:.2f}\n"
        f"REQUIRED RR   : {rrr:.2f}"
        f"</pre>\n"
        f"📡 <b>LIVE WIN PROBABILITY</b>\n"
        f"<pre>"
        f"{bar}\n"
        f"{board.get('batting_team') or 'Batting'} : {bat_prob:.1f}%\n"
        f"{board.get('bowling_team') or 'Bowling'} : {bowl_prob:.1f}%\n"
        f"STATUS : {status}"
        f"</pre>\n"
        f"━━━━━━━━━━━━━━━━━━━━"
    )

    await update.message.reply_text(text, parse_mode="HTML")

async def end_score(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.message.chat.id
    user_id = update.effective_user.id
    is_admin = False
    try:
        member = await context.bot.get_chat_member(chat_id, user_id)
        if member.status in ["administrator", "creator"] or user_id in ADMIN_IDS: is_admin = True
    except: pass
    if not is_admin: return
    if chat_id in live_matches:
        del live_matches[chat_id]
        await update.message.reply_text("🛑 <b>MATCH ENDED & CLEARED!</b>", parse_mode="HTML")

async def match_penalty(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not msg: return
    chat_id = msg.chat.id
    user_id = msg.from_user.id
    is_admin = False
    try:
        member = await context.bot.get_chat_member(chat_id, user_id)
        if member.status in ["administrator", "creator"] or user_id in ADMIN_IDS: is_admin = True
    except: pass
    if not is_admin:
        await msg.reply_text("❌ Only admins can use this!")
        return
    if chat_id not in live_matches or not live_matches[chat_id].get("active"):
        await msg.reply_text("❌ No active match in this group!")
        return
    manual_board = live_matches[chat_id]
    args = context.args
    if not args:
        await msg.reply_text("❌ Usage: `/penalty <amount>`\nExample: `/penalty -2`", parse_mode="Markdown")
        return
    try: amount = int(args[0])
    except:
        await msg.reply_text("❌ Invalid amount!")
        return
    manual_board["runs"] += amount
    if manual_board["runs"] < 0: manual_board["runs"] = 0
    for gid, g in list(cricket_games.items()):
        if g.chat_id == chat_id:
            g.score += amount
            if g.score < 0: g.score = 0
    score_txt = f"⚖️ <b>PENALTY APPLIED</b> ({amount:+d} Runs)\n\n🏏 <b>Batting:</b> {manual_board['batting_team']}\n📊 <b>Score:</b> {manual_board['runs']}/{manual_board['wkts']} ({manual_board['balls']//6}.{manual_board['balls']%6} Ov)\n🏃 <b>Batter:</b> {manual_board['batter'] or 'Waiting...'}\n🧤 <b>Bowler:</b> {manual_board['bowler'] or 'Waiting...'}\n"
    if manual_board['target']: score_txt += f"🎯 <b>Target:</b> {manual_board['target']}"
    try:
        new_msg = await context.bot.send_message(chat_id, score_txt, parse_mode="HTML")
        if manual_board.get("pinned_msg_id"):
            try: await context.bot.unpin_chat_message(chat_id, manual_board["pinned_msg_id"])
            except: pass
        try:
            await context.bot.pin_chat_message(chat_id, new_msg.message_id, disable_notification=True)
            manual_board["pinned_msg_id"] = new_msg.message_id
        except: pass
    except: pass


# ============ GLOBAL ERROR HANDLER ============
async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    err = context.error
    err_str = str(err)

    if "Message is not modified" in err_str:
        return
    if "Query is too old" in err_str:
        return
    if "query id is invalid" in err_str:
        return

    print(f"❌ ERROR: {type(err).__name__}: {err}")



# ============ MAIN ==========

async def get_file_id_reply(update, context):
    m = update.message
    if not m or update.effective_chat.type != "private":
        return
    f = m.video or m.animation
    if not f:
        return
    kind = "VIDEO" if m.video else "GIF"
    await m.reply_text(f"{kind} file_id:\n\n{f.file_id}")

async def main():
    await init_db()

    # 🔥 START DAILY LOGIN + PENALTY SCHEDULER
    asyncio.create_task(schedule_penalty())
    print("✅ Daily login + penalty scheduler started!")

    app = Application.builder().token(TOKEN).build()

    # 🔥 ADD GLOBAL ERROR HANDLER
    app.add_error_handler(error_handler)

    # 🔥 START AUCTION AUTO-LOCK TASK
    asyncio.create_task(auction_auto_lock(app))
    print("✅ Auction auto-lock task started!")
   
   # 🔥 START IQ SCHEDULER (after app starts)


    # ============ USER COMMANDS ==========
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("refer", refer))
    app.add_handler(CommandHandler("help", help))
    app.add_handler(CommandHandler("profile", profile))
    app.add_handler(CallbackQueryHandler(font_callback, pattern="^font_"))
    app.add_handler(CommandHandler("setbio", setbio))
    app.add_handler(CommandHandler("rmbio", rmbio))
    app.add_handler(CommandHandler("setpfp", setpfp))
    app.add_handler(CommandHandler("rmpfp", rmpfp))
    app.add_handler(CommandHandler("claim", claim))
    app.add_handler(CommandHandler("spin", spin))
    app.add_handler(CommandHandler("dice", dice))
    app.add_handler(CommandHandler("flip", flip))
    app.add_handler(CommandHandler("matches", matches))
    app.add_handler(CommandHandler("bet", bet))
    app.add_handler(CommandHandler("mybets", mybets))
    app.add_handler(CommandHandler("cancel", cancel))
    app.add_handler(CommandHandler("allbets", allbets))
    app.add_handler(CommandHandler("leaderboard", leaderboard))
    app.add_handler(CommandHandler("top_fantasy", top_fantasy))
    app.add_handler(CommandHandler("history", history))
    app.add_handler(CommandHandler("tip", tip))
    app.add_handler(CommandHandler("fix_achievements", fix_achievements))
    app.add_handler(CommandHandler("achievements", achievements))
    app.add_handler(CommandHandler("numguess", numguess))
    app.add_handler(CommandHandler("ng", ng))
    app.add_handler(CommandHandler("ngstop", ngstop))
    app.add_handler(CommandHandler("tower", tower))
    app.add_handler(CallbackQueryHandler(tower_callback, pattern="^tower_"))
    app.add_handler(CommandHandler("fix_duplicates", fix_duplicates))
    app.add_handler(CommandHandler("ping", ping))
    app.add_handler(CommandHandler("copystats", copystats))
    app.add_handler(CommandHandler("pastestats", pastestats))
    # ============ PLAYER AUCTION ==========
    app.add_handler(CommandHandler("add_player", add_player))
    app.add_handler(CommandHandler("players", players))
    app.add_handler(CommandHandler("bid", bid))
    app.add_handler(CommandHandler("myteam", myteam))
    app.add_handler(CommandHandler("top", top))
    app.add_handler(CommandHandler("result_auction", result_auction))
    app.add_handler(CommandHandler("rmplayer", rmplayer))
    app.add_handler(CommandHandler("balance", balance))
    app.add_handler(CommandHandler("sendhere", sendhere_cmd))
    app.add_handler(CommandHandler("stmatch", st_match))
    app.add_handler(CommandHandler("livematches", livematches_cmd))
    app.add_handler(CommandHandler("score", show_score))
    app.add_handler(CommandHandler("target", show_target))
    app.add_handler(CommandHandler("changeinnings", change_innings))
    app.add_handler(CommandHandler("endscore", end_score))
    app.add_handler(CallbackQueryHandler(confirm_innings_callback, pattern="^confirm_inn_"))
    app.add_handler(CommandHandler("penalty", match_penalty))

    # ============ RPS GAME ==========
    app.add_handler(CommandHandler("rps", rps))
    app.add_handler(CallbackQueryHandler(rps_join_callback, pattern="^rps_join_"))
    app.add_handler(CallbackQueryHandler(rps_move_callback, pattern="^rps_move_"))
    app.add_handler(CallbackQueryHandler(rps_none_callback, pattern="^rps_none"))
    # ============ SELL / GIFT ============
    app.add_handler(CommandHandler("sell", sell))
    app.add_handler(CallbackQueryHandler(sell_callback, pattern="^sell_"))
    app.add_handler(CommandHandler("gift", gift))
    app.add_handler(CallbackQueryHandler(gift_callback, pattern="^gift_"))
    app.add_handler(CommandHandler("rob", rob))
    app.add_handler(CallbackQueryHandler(rob_callback, pattern="^rob_"))
    app.add_handler(CommandHandler("protection", protection))
    app.add_handler(CallbackQueryHandler(protection_callback, pattern="^protect_"))
   # 🔥 BAN MIDDLEWARE — covers ALL update types (messages + buttons + more)
    app.add_handler(
        TypeHandler(Update, ban_middleware),
        group=-1
    )

    # Ban commands
    app.add_handler(CommandHandler("bl", bl_command))
    app.add_handler(CommandHandler("unbl", unbl_command))
    print("✅ Ban commands registered")

    # ============ LOGIN / PENALTY ==========
    app.add_handler(CommandHandler("login", login))
    app.add_handler(CommandHandler("login_log", login_log))
    app.add_handler(CommandHandler("penalty_history", penalty_history))
    app.add_handler(CommandHandler("penalty", penalty_preview))
    app.add_handler(CommandHandler("penaltystatus", penalty_status))
    app.add_handler(CommandHandler("profile", profile))
    # ============ HILO GAME ==========
    app.add_handler(CommandHandler("hilo", hilo))
    app.add_handler(CallbackQueryHandler(hilo_callback, pattern="^hilo_"))
    # ============ LOTTERY ==========
    app.add_handler(CommandHandler("lottery", lottery))
    app.add_handler(CommandHandler("buy_ticket", buy_ticket))
    app.add_handler(CommandHandler("mytickets", mytickets_command))
    app.add_handler(CommandHandler("lottery_info", lottery_info_command))
    app.add_handler(CommandHandler("start_lottery", start_lottery))
    app.add_handler(CommandHandler("draw_winner", draw_winner))
    app.add_handler(CommandHandler("reset_lottery", reset_lottery))
    app.add_handler(CommandHandler("lottery_coupon", lottery_coupon))
    app.add_handler(CommandHandler("claim_coupon", claim_coupon))
    app.add_handler(CommandHandler("earn", earn))
    app.add_handler(CallbackQueryHandler(earn_callback, pattern="^earn_"))

    # ============ NUMPUZ ==========
    app.add_handler(CommandHandler("numpuz", numpuz))
    app.add_handler(CallbackQueryHandler(numpuz_callback, pattern="^numpuz_"))

    # ============ HALL OF FAME ==========
    app.add_handler(CommandHandler("hof", hof))
    app.add_handler(CommandHandler("addhof", addhof))
    app.add_handler(CommandHandler("rmhof", rmhof))
    app.add_handler(CommandHandler("edithof", edithof))
    app.add_handler(CommandHandler("lockbid", lockbid))
    app.add_handler(CommandHandler("unlockbid", unlockbid))
    # ============ 7HINT GAME ============
    app.add_handler(CommandHandler("7hint", gtc_start))
    app.add_handler(CommandHandler("hint", gtc_hint))
    app.add_handler(CommandHandler("end_7hint", gtc_end))

    # Guess handler — /g command
    app.add_handler(CommandHandler("g", gtc_guess_handler))

    # ============ BANK ==========
    app.add_handler(CommandHandler("bank", bank))
    app.add_handler(CommandHandler("deposit", deposit))
    app.add_handler(CommandHandler("withdraw", withdraw))
    app.add_handler(CommandHandler("claim_interest", claim_interest))

       # ============ ADMIN CRICKET ==========
    app.add_handler(CommandHandler("addmatch", addmatch))
    app.add_handler(CommandHandler("deletematch", deletematch))
    app.add_handler(CommandHandler("lockmatch", lockmatch))
    app.add_handler(CommandHandler("result", result))
    app.add_handler(CommandHandler("add", add))
    app.add_handler(CommandHandler("removew", removew))
    app.add_handler(CommandHandler("removeb", removeb))
    app.add_handler(CommandHandler("achieve", achieve))
    app.add_handler(CommandHandler("rmachieve", rmachieve))
    app.add_handler(CommandHandler("unlockmatch", unlockmatch))
    app.add_handler(CallbackQueryHandler(allbets_callback, pattern="^allbets_"))
    app.add_handler(CommandHandler("fav", fav))
    app.add_handler(CommandHandler("unfav", unfav))
    app.add_handler(CommandHandler("reset_auction", reset_auction))
    app.add_handler(CommandHandler("gifid", gifid))
    # ============ CLCRICKET ==========
    app.add_handler(CommandHandler("CLcricket", clcricket))
    app.add_handler(CallbackQueryHandler(cricket_mode_callback, pattern="^cricket_mode_"))
    app.add_handler(CallbackQueryHandler(cricket_join_callback, pattern="^cricket_join_"))
    app.add_handler(CallbackQueryHandler(cricket_toss_callback, pattern="^cricket_toss_"))
    app.add_handler(CallbackQueryHandler(cricket_choice_callback, pattern="^cricket_choice_"))
    app.add_handler(CallbackQueryHandler(cricket_bowl_callback, pattern="^cricket_bowl_"))
    app.add_handler(CallbackQueryHandler(cricket_bat_callback, pattern="^cricket_bat_"))
    app.add_handler(CommandHandler("settime", settime))
    app.add_handler(CommandHandler("setplayer", setplayer))
    app.add_handler(CommandHandler("oneover", oneover))
    # ============ MINES ==========
    app.add_handler(CommandHandler("mines", mines))
    app.add_handler(CallbackQueryHandler(mine_callback, pattern="^mine_"))
       # ============ CLAIM CODES ==========
    app.add_handler(CommandHandler("claimcode", claimcode))
    app.add_handler(CommandHandler("activecodes", activecodes))
    app.add_handler(CommandHandler("createcode", createcode))
    app.add_handler(CommandHandler("deletecode", deletecode))
    app.add_handler(CommandHandler("codestats", codestats))
    app.add_handler(CommandHandler("end_imposter", end_imposter))
    app.add_handler(CommandHandler("imposter", imposter))
    app.add_handler(CallbackQueryHandler(imposter_callback, pattern="^imp_(join|leave|start|cancel)$"))
    app.add_handler(CallbackQueryHandler(imposter_vote_callback, pattern="^imp_vote_\\d+$"))
    # Clue handler — private chat only, group=1
    app.add_handler(
        MessageHandler(
            filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND,
            imposter_clue_handler
    ),
        group=1
    )

# Fixer guess handler — group only, group=2 (alag group taaki conflict na ho)
    app.add_handler(
        MessageHandler(
            (filters.ChatType.GROUP | filters.ChatType.SUPERGROUP) & filters.TEXT & ~filters.COMMAND,
            imposter_fixer_guess_handler
    ),
        group=2
    )




    # ============ TIC TAC TOE ==========
    app.add_handler(CommandHandler("ttt", ttt))
    app.add_handler(CallbackQueryHandler(ttt_callback, pattern="^ttt_"))

    # ============ BROADCAST ==========
    app.add_handler(CommandHandler("broadcast", broadcast_cmd))
    app.add_handler(CommandHandler("broadcast_stats", broadcast_stats))
    app.add_handler(CommandHandler("rain", rain))

        # ============ STATS ==========
    app.add_handler(CommandHandler("stats", stats))
    app.add_handler(CommandHandler("mystats", mystats))
    from miniapp import make_app_command; app.add_handler(CommandHandler("app", make_app_command()))
    from ludo import make_ludo_command; app.add_handler(CommandHandler("ludo", make_ludo_command()))
    from uno import make_uno_command; app.add_handler(CommandHandler("uno", make_uno_command()))
    pass  # pvp removed
    from cm_cmds import register as _cm_register; _cm_register(app, get_db, close_db)
    app.add_handler(MessageHandler(filters.VIDEO | filters.ANIMATION, get_file_id_reply), group=9)
    from mycard import make_mycard
    app.add_handler(CommandHandler("generatecard", make_mycard(get_db, close_db)))
    app.add_handler(CallbackQueryHandler(stats_callback, pattern="^stats_"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, setup_batting_team), group=7)
    app.add_handler(MessageHandler(filters.ALL, track_all_activity), group=0)
    app.add_handler(MessageHandler(filters.ChatType.GROUP | filters.ChatType.SUPERGROUP, track_group))


    print("🤖 Bot is running...")
    
    await app.initialize()
    await app.start()
    await app.updater.start_polling(drop_pending_updates=True)

    try:
        await asyncio.Event().wait()
    finally:
        await app.updater.stop()
        await app.stop()
        await app.shutdown()


# ============ RUN ==========
if __name__ == "__main__":
    from miniapp import setup_miniapp
    setup_miniapp(flask_app, TOKEN, DATABASE_URL)
    threading.Thread(target=run_flask, daemon=True).start()
    asyncio.run(main())
