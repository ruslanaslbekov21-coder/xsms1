"""
Чат-менеджер для Telegram-групп (в стиле Iris).
Модерация (варн/мут/бан/кик), приветствие и правила, триггеры, запрет ссылок и ботов,
карма, статистика активности. Команды работают с префиксами «!», «.», «/» и по имени бота.

Запуск: BOT_TOKEN=... python bot.py
"""
import asyncio
import html
import logging
import os
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone

from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart
from aiogram.types import (ChatPermissions, InlineKeyboardButton as IB, InlineKeyboardMarkup,
                           Message)

BOT_TOKEN = os.getenv("BOT_TOKEN", "ВАШ_ТОКЕН")
DB_PATH = os.getenv("DB_PATH", "chatmgr.db")
CALL_NAME = os.getenv("CALL_NAME", "бот").lower()  # обращение: «бот варн» вместо «!варн»
PREFIXES = ("!", ".", "/")
GROUPS = {"group", "supergroup"}
DEFAULT_WARN_DAYS = 30
logging.basicConfig(level=logging.INFO)
dp = Dispatcher()

# ───────────────────────── База данных ─────────────────────────
db = sqlite3.connect(DB_PATH)
db.executescript("""
CREATE TABLE IF NOT EXISTS chats(
    chat_id INTEGER PRIMARY KEY, welcome TEXT, rules TEXT,
    links INTEGER DEFAULT 1, bots INTEGER DEFAULT 1, warn_limit INTEGER DEFAULT 3);
CREATE TABLE IF NOT EXISTS warns(
    id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, user_id INTEGER,
    reason TEXT, expires REAL, created REAL);
CREATE TABLE IF NOT EXISTS triggers(
    chat_id INTEGER, word TEXT, reply TEXT, PRIMARY KEY(chat_id, word));
CREATE TABLE IF NOT EXISTS stats(
    chat_id INTEGER, user_id INTEGER, name TEXT, msgs INTEGER DEFAULT 0,
    karma INTEGER DEFAULT 0, PRIMARY KEY(chat_id, user_id));
""")
db.commit()
SETTINGS = {"welcome", "rules", "links", "bots", "warn_limit"}


def chat_get(cid: int, key: str):
    assert key in SETTINGS
    db.execute("INSERT OR IGNORE INTO chats(chat_id) VALUES(?)", (cid,))
    return db.execute(f"SELECT {key} FROM chats WHERE chat_id=?", (cid,)).fetchone()[0]


def chat_set(cid: int, key: str, value):
    assert key in SETTINGS
    db.execute("INSERT OR IGNORE INTO chats(chat_id) VALUES(?)", (cid,))
    db.execute(f"UPDATE chats SET {key}=? WHERE chat_id=?", (value, cid))
    db.commit()


# ───────────────────────── Вспомогательное ─────────────────────────
def mention(uid: int, name: str) -> str:
    return f'<a href="tg://user?id={uid}">{html.escape(name or str(uid))}</a>'


async def is_admin(bot: Bot, chat_id: int, uid: int) -> bool:
    try:
        member = await bot.get_chat_member(chat_id, uid)
    except Exception:
        return False
    return member.status in ("creator", "administrator")


async def sender_is_admin(m: Message) -> bool:
    if m.sender_chat and m.sender_chat.id == m.chat.id:
        return True  # анонимный админ
    return bool(m.from_user) and await is_admin(m.bot, m.chat.id, m.from_user.id)


DURATION = re.compile(r"^(\d+)\s*(м|мин|m|min|ч|h|д|d|н|w)?$", re.I)
UNITS = {"": 60, "м": 60, "мин": 60, "m": 60, "min": 60, "ч": 3600, "h": 3600,
         "д": 86400, "d": 86400, "н": 604800, "w": 604800}


def parse_duration(token: str) -> timedelta | None:
    mt = DURATION.match(token.strip())
    if not mt:
        return None
    secs = int(mt.group(1)) * UNITS[(mt.group(2) or "").lower()]
    if not 30 <= secs <= 366 * 86400:
        return None
    return timedelta(seconds=secs)


def human(delta: timedelta | None) -> str:
    if delta is None:
        return "навсегда"
    s = int(delta.total_seconds())
    for size, label in ((86400, "д"), (3600, "ч"), (60, "мин")):
        if s >= size:
            return f"{s // size} {label}"
    return f"{s} сек"


async def resolve_target(m: Message, args: str):
    """Цель команды: автор ответа (reply) или числовой ID первым словом."""
    tokens = args.split()
    r = m.reply_to_message
    if r and r.from_user:
        return r.from_user.id, r.from_user.full_name, tokens
    if tokens and tokens[0].isdigit() and len(tokens[0]) >= 6:
        return int(tokens[0]), tokens[0], tokens[1:]
    return None


async def guard(m: Message, uid: int) -> bool:
    """Нельзя наказывать админов и самого бота."""
    me = await m.bot.me()
    if uid == me.id:
        await m.answer("Себя я наказывать не буду 🙂")
        return False
    if await is_admin(m.bot, m.chat.id, uid):
        await m.answer("Нельзя применить к администратору.")
        return False
    return True


def until(delta: timedelta | None):
    return datetime.now(timezone.utc) + delta if delta else None


# ───────────────────────── Команды модерации ─────────────────────────
async def need_admin(m: Message) -> bool:
    if await sender_is_admin(m):
        return True
    await m.answer("⛔ Команда доступна только администраторам.")
    return False


async def cmd_warn(m: Message, args: str):
    if not await need_admin(m):
        return
    tgt = await resolve_target(m, args)
    if not tgt:
        return await m.answer("Ответьте командой на сообщение нарушителя: <code>!варн [срок] [причина]</code>")
    uid, name, rest = tgt
    if not await guard(m, uid):
        return
    delta = timedelta(days=DEFAULT_WARN_DAYS)
    if rest and (d := parse_duration(rest[0])):
        delta, rest = d, rest[1:]
    reason = " ".join(rest) or "без причины"
    cid = m.chat.id
    now = time.time()
    db.execute("INSERT INTO warns(chat_id,user_id,reason,expires,created) VALUES(?,?,?,?,?)",
               (cid, uid, reason, now + delta.total_seconds(), now))
    db.commit()
    count = db.execute("SELECT COUNT(*) FROM warns WHERE chat_id=? AND user_id=? AND expires>?",
                       (cid, uid, now)).fetchone()[0]
    limit = chat_get(cid, "warn_limit")
    text = (f"⚠️ {mention(uid, name)} получает предупреждение {count}/{limit}\n"
            f"Причина: {html.escape(reason)}\nСрок: {human(delta)}")
    if count >= limit:
        try:
            await m.bot.restrict_chat_member(cid, uid, permissions=ChatPermissions(can_send_messages=False),
                                             until_date=until(timedelta(days=1)))
            db.execute("DELETE FROM warns WHERE chat_id=? AND user_id=?", (cid, uid))
            db.commit()
            text += "\n\n🔇 Лимит предупреждений исчерпан: мут на 1 день, варны сброшены."
        except Exception as e:
            text += f"\n\n❗ Не удалось выдать мут: {html.escape(str(e))}"
    await m.answer(text)


async def cmd_unwarn(m: Message, args: str):
    if not await need_admin(m):
        return
    tgt = await resolve_target(m, args)
    if not tgt:
        return await m.answer("Ответьте на сообщение пользователя: <code>!снять варн</code>")
    uid, name, rest = tgt
    cid = m.chat.id
    if rest and rest[0].lower() in ("все", "all"):
        db.execute("DELETE FROM warns WHERE chat_id=? AND user_id=?", (cid, uid))
    else:
        db.execute("DELETE FROM warns WHERE id=(SELECT id FROM warns WHERE chat_id=? AND user_id=? "
                   "AND expires>? ORDER BY id DESC LIMIT 1)", (cid, uid, time.time()))
    db.commit()
    await m.answer(f"✅ Предупреждение снято у {mention(uid, name)}")


async def cmd_warns(m: Message, args: str):
    tgt = await resolve_target(m, args)
    uid, name = (tgt[0], tgt[1]) if tgt else (m.from_user.id, m.from_user.full_name)
    rows = db.execute("SELECT reason, expires FROM warns WHERE chat_id=? AND user_id=? AND expires>? "
                      "ORDER BY id", (m.chat.id, uid, time.time())).fetchall()
    if not rows:
        return await m.answer(f"✅ У {mention(uid, name)} нет активных предупреждений.")
    lines = [f"{i}. {html.escape(r)} — до {datetime.fromtimestamp(e).strftime('%d.%m.%Y')}"
             for i, (r, e) in enumerate(rows, 1)]
    await m.answer(f"⚠️ Предупреждения {mention(uid, name)}:\n" + "\n".join(lines))


async def cmd_mute(m: Message, args: str):
    if not await need_admin(m):
        return
    tgt = await resolve_target(m, args)
    if not tgt:
        return await m.answer("Ответьте на сообщение: <code>!мут 30м [причина]</code>")
    uid, name, rest = tgt
    if not await guard(m, uid):
        return
    delta: timedelta | None = timedelta(hours=1)
    if rest and rest[0].lower() in ("навсегда", "forever"):
        delta, rest = None, rest[1:]
    elif rest and (d := parse_duration(rest[0])):
        delta, rest = d, rest[1:]
    reason = " ".join(rest)
    try:
        await m.bot.restrict_chat_member(m.chat.id, uid, permissions=ChatPermissions(can_send_messages=False),
                                         until_date=until(delta))
    except Exception as e:
        return await m.answer(f"❗ Не удалось: {html.escape(str(e))}")
    await m.answer(f"🔇 {mention(uid, name)} в муте: {human(delta)}"
                   + (f"\nПричина: {html.escape(reason)}" if reason else ""))


async def cmd_unmute(m: Message, args: str):
    if not await need_admin(m):
        return
    tgt = await resolve_target(m, args)
    if not tgt:
        return await m.answer("Ответьте на сообщение: <code>!размут</code>")
    uid, name, _ = tgt
    try:
        chat = await m.bot.get_chat(m.chat.id)
        perms = chat.permissions or ChatPermissions(
            can_send_messages=True, can_send_audios=True, can_send_documents=True,
            can_send_photos=True, can_send_videos=True, can_send_video_notes=True,
            can_send_voice_notes=True, can_send_polls=True, can_send_other_messages=True,
            can_add_web_page_previews=True)
        await m.bot.restrict_chat_member(m.chat.id, uid, permissions=perms)
    except Exception as e:
        return await m.answer(f"❗ Не удалось: {html.escape(str(e))}")
    await m.answer(f"🔊 Мут снят с {mention(uid, name)}")


async def cmd_ban(m: Message, args: str):
    if not await need_admin(m):
        return
    tgt = await resolve_target(m, args)
    if not tgt:
        return await m.answer("Ответьте на сообщение: <code>!бан [причина]</code>")
    uid, name, rest = tgt
    if not await guard(m, uid):
        return
    try:
        await m.bot.ban_chat_member(m.chat.id, uid)
    except Exception as e:
        return await m.answer(f"❗ Не удалось: {html.escape(str(e))}")
    reason = " ".join(rest)
    await m.answer(f"🚫 {mention(uid, name)} заблокирован"
                   + (f"\nПричина: {html.escape(reason)}" if reason else ""))


async def cmd_unban(m: Message, args: str):
    if not await need_admin(m):
        return
    tgt = await resolve_target(m, args)
    if not tgt:
        return await m.answer("Ответьте на сообщение или укажите ID: <code>!разбан 123456789</code>")
    uid, name, _ = tgt
    try:
        await m.bot.unban_chat_member(m.chat.id, uid, only_if_banned=True)
    except Exception as e:
        return await m.answer(f"❗ Не удалось: {html.escape(str(e))}")
    await m.answer(f"✅ {mention(uid, name)} разблокирован")


async def cmd_kick(m: Message, args: str):
    if not await need_admin(m):
        return
    tgt = await resolve_target(m, args)
    if not tgt:
        return await m.answer("Ответьте на сообщение: <code>!кик</code>")
    uid, name, _ = tgt
    if not await guard(m, uid):
        return
    try:
        await m.bot.ban_chat_member(m.chat.id, uid)
        await m.bot.unban_chat_member(m.chat.id, uid, only_if_banned=True)
    except Exception as e:
        return await m.answer(f"❗ Не удалось: {html.escape(str(e))}")
    await m.answer(f"👢 {mention(uid, name)} исключён из чата")


# ───────────────────────── Правила, приветствие, настройки ─────────────────────────
async def cmd_rules(m: Message, args: str):
    if args:
        if not await need_admin(m):
            return
        chat_set(m.chat.id, "rules", args)
        return await m.answer("✅ Правила сохранены.")
    rules = chat_get(m.chat.id, "rules")
    await m.answer(f"📜 <b>Правила чата</b>\n\n{html.escape(rules)}" if rules
                   else "Правила пока не заданы. Админ может задать: <code>!правила текст</code>")


async def cmd_welcome(m: Message, args: str):
    if not await need_admin(m):
        return
    if not args:
        cur = chat_get(m.chat.id, "welcome")
        return await m.answer(f"Текущее приветствие:\n\n{html.escape(cur)}\n\nОтключить: <code>!приветствие выкл</code>"
                              if cur else "Приветствие не задано. Пример: <code>!приветствие Привет, {name}! Прочитайте правила.</code>")
    if args.lower() in ("выкл", "off", "удалить"):
        chat_set(m.chat.id, "welcome", None)
        return await m.answer("✅ Приветствие отключено.")
    chat_set(m.chat.id, "welcome", args)
    await m.answer("✅ Приветствие сохранено. В тексте можно использовать {name} и {chat}.")


async def cmd_warn_limit(m: Message, args: str):
    if not await need_admin(m):
        return
    if not args.strip().isdigit() or not 1 <= int(args) <= 20:
        return await m.answer("Укажите число от 1 до 20: <code>!лимит варнов 3</code>")
    chat_set(m.chat.id, "warn_limit", int(args))
    await m.answer(f"✅ Лимит предупреждений: {int(args)}")


def toggle(key: str, value: int, text: str):
    async def handler(m: Message, args: str):
        if not await need_admin(m):
            return
        chat_set(m.chat.id, key, value)
        await m.answer(text)
    return handler


# ───────────────────────── Триггеры ─────────────────────────
async def cmd_trigger(m: Message, args: str):
    if not await need_admin(m):
        return
    sep = "=" if "=" in args.split("\n", 1)[0] else "\n"
    word, _, reply = args.partition(sep)
    word, reply = word.strip().lower(), reply.strip()
    if not word or not reply:
        return await m.answer("Формат: <code>!триггер слово = ответ</code>")
    db.execute("INSERT OR REPLACE INTO triggers(chat_id,word,reply) VALUES(?,?,?)", (m.chat.id, word, reply))
    db.commit()
    await m.answer(f"✅ Триггер «{html.escape(word)}» сохранён.")


async def cmd_triggers(m: Message, args: str):
    rows = db.execute("SELECT word FROM triggers WHERE chat_id=? ORDER BY word", (m.chat.id,)).fetchall()
    await m.answer("🧩 Триггеры: " + ", ".join(html.escape(r[0]) for r in rows) if rows
                   else "Триггеров нет. Добавить: <code>!триггер слово = ответ</code>")


async def cmd_del_trigger(m: Message, args: str):
    if not await need_admin(m):
        return
    cur = db.execute("DELETE FROM triggers WHERE chat_id=? AND word=?", (m.chat.id, args.strip().lower()))
    db.commit()
    await m.answer("✅ Триггер удалён." if cur.rowcount else "Такого триггера нет.")


# ───────────────────────── Профиль, топ, помощь ─────────────────────────
async def cmd_info(m: Message, args: str):
    tgt = await resolve_target(m, args)
    uid, name = (tgt[0], tgt[1]) if tgt else (m.from_user.id, m.from_user.full_name)
    row = db.execute("SELECT msgs, karma FROM stats WHERE chat_id=? AND user_id=?",
                     (m.chat.id, uid)).fetchone() or (0, 0)
    warns = db.execute("SELECT COUNT(*) FROM warns WHERE chat_id=? AND user_id=? AND expires>?",
                       (m.chat.id, uid, time.time())).fetchone()[0]
    role = "👑 админ" if await is_admin(m.bot, m.chat.id, uid) else "участник"
    await m.answer(f"👤 {mention(uid, name)}\n🆔 <code>{uid}</code>\nСтатус: {role}\n"
                   f"💬 Сообщений: {row[0]}\n⭐ Карма: {row[1]}\n⚠️ Предупреждений: {warns}")


async def cmd_top(m: Message, args: str):
    by_karma = args.strip().lower() in ("карма", "кармы")
    col = "karma" if by_karma else "msgs"
    rows = db.execute(f"SELECT user_id, name, {col} FROM stats WHERE chat_id=? AND {col}>0 "
                      f"ORDER BY {col} DESC LIMIT 10", (m.chat.id,)).fetchall()
    if not rows:
        return await m.answer("Пока нет данных.")
    medals = ["🥇", "🥈", "🥉"] + ["▫️"] * 7
    body = "\n".join(f"{medals[i]} {mention(u, n)} — {v}" for i, (u, n, v) in enumerate(rows))
    await m.answer(f"{'⭐ Топ по карме' if by_karma else '💬 Топ активных'}\n\n{body}")


async def cmd_karma(m: Message, args: str):
    tgt = await resolve_target(m, args)
    uid, name = (tgt[0], tgt[1]) if tgt else (m.from_user.id, m.from_user.full_name)
    row = db.execute("SELECT karma FROM stats WHERE chat_id=? AND user_id=?", (m.chat.id, uid)).fetchone()
    await m.answer(f"⭐ Карма {mention(uid, name)}: {row[0] if row else 0}")


HELP = """🤖 <b>Команды</b> (префиксы: ! . / или «{call} …»)

<b>Модерация</b> (для админов, ответом на сообщение)
• <code>!варн [срок] [причина]</code> · <code>!снять варн [все]</code> · <code>!варны</code>
• <code>!мут [30м|2ч|1д|навсегда] [причина]</code> · <code>!размут</code>
• <code>!бан</code> · <code>!разбан [ID]</code> · <code>!кик</code>
• <code>!лимит варнов 3</code>

<b>Настройки чата</b>
• <code>!правила [текст]</code> — показать / задать
• <code>!приветствие текст</code> ({{name}}, {{chat}}) · <code>!приветствие выкл</code>
• <code>-Ссылки</code> / <code>+Ссылки</code> — запретить / разрешить ссылки
• <code>-Боты</code> / <code>+Боты</code> — запретить / разрешить добавлять ботов
• <code>!триггер слово = ответ</code> · <code>!триггеры</code> · <code>!удалить триггер слово</code>

<b>Для всех</b>
• <code>!инфо</code> · <code>!карма</code> · <code>!топ</code> · <code>!топ карма</code> · <code>!правила</code>
• Ответьте «+» или «спасибо» на сообщение, чтобы повысить карму."""


async def cmd_help(m: Message, args: str):
    await m.answer(HELP.format(call=CALL_NAME))


COMMANDS = {
    "варн": cmd_warn, "снять варн": cmd_unwarn, "разварн": cmd_unwarn, "варны": cmd_warns,
    "мут": cmd_mute, "размут": cmd_unmute, "бан": cmd_ban, "разбан": cmd_unban, "кик": cmd_kick,
    "правила": cmd_rules, "приветствие": cmd_welcome, "лимит варнов": cmd_warn_limit,
    "+ссылки": toggle("links", 1, "✅ Ссылки разрешены."),
    "-ссылки": toggle("links", 0, "🚫 Ссылки запрещены: сообщения от участников со ссылками удаляются."),
    "+боты": toggle("bots", 1, "✅ Добавлять ботов разрешено."),
    "-боты": toggle("bots", 0, "🚫 Добавление ботов запрещено (кроме администраторов)."),
    "триггер": cmd_trigger, "триггеры": cmd_triggers, "удалить триггер": cmd_del_trigger,
    "инфо": cmd_info, "карма": cmd_karma, "топ": cmd_top, "помощь": cmd_help, "команды": cmd_help,
}
ORDERED = sorted(COMMANDS, key=len, reverse=True)


def parse_command(text: str) -> str | None:
    """Возвращает тело команды без префикса или None, если это не команда."""
    s = text.strip()
    if not s:
        return None
    if s[0] in PREFIXES:
        body = s[1:].strip()
    elif s.lower().startswith(CALL_NAME + " "):
        body = s[len(CALL_NAME):].strip()
    elif s[0] in "+-" and len(s) > 1 and s[1].isalpha():
        body = s
    else:
        return None
    first, _, rest = body.partition(" ")
    first = re.sub(r"@\w+$", "", first)  # «/варн@my_bot»
    return (first + " " + rest).strip() if rest else first


# ───────────────────────── Обработка сообщений группы ─────────────────────────
LINK_RE = re.compile(r"(https?://|www\.|t\.me/|telegram\.me/)", re.I)
KARMA_WORDS = {"+", "+1", "спасибо", "спс", "благодарю"}
_karma_last: dict[tuple, float] = {}


def has_link(m: Message) -> bool:
    for ent in (m.entities or []) + (m.caption_entities or []):
        if ent.type in ("url", "text_link"):
            return True
    return bool(LINK_RE.search(m.text or m.caption or ""))


def count_message(m: Message):
    u = m.from_user
    db.execute("INSERT INTO stats(chat_id,user_id,name,msgs) VALUES(?,?,?,1) "
               "ON CONFLICT(chat_id,user_id) DO UPDATE SET msgs=msgs+1, name=excluded.name",
               (m.chat.id, u.id, u.full_name))
    db.commit()


async def give_karma(m: Message):
    r, giver = m.reply_to_message, m.from_user
    if not r or not r.from_user or r.from_user.is_bot or r.from_user.id == giver.id:
        return
    key = (m.chat.id, giver.id, r.from_user.id)
    if time.time() - _karma_last.get(key, 0) < 60:
        return
    _karma_last[key] = time.time()
    db.execute("INSERT INTO stats(chat_id,user_id,name,karma) VALUES(?,?,?,1) "
               "ON CONFLICT(chat_id,user_id) DO UPDATE SET karma=karma+1",
               (m.chat.id, r.from_user.id, r.from_user.full_name))
    db.commit()
    k = db.execute("SELECT karma FROM stats WHERE chat_id=? AND user_id=?",
                   (m.chat.id, r.from_user.id)).fetchone()[0]
    await m.answer(f"👍 {mention(giver.id, giver.full_name)} повысил(а) карму "
                   f"{mention(r.from_user.id, r.from_user.full_name)}: {k}")


@dp.message(CommandStart(), F.chat.type == "private")
async def start_private(m: Message):
    me = await m.bot.me()
    url = (f"https://t.me/{me.username}?startgroup=true&admin=delete_messages+restrict_members"
           "+invite_users+pin_messages")
    await m.answer("👋 Я чат-менеджер: модерация, варны, правила, приветствие, триггеры, "
                   "запрет ссылок, карма и топ активности.\n\n"
                   "Добавьте меня в группу и выдайте права администратора (удаление сообщений и "
                   "блокировка участников). Список команд — <code>!помощь</code>.",
                   reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                       [IB(text="➕ Добавить в чат", url=url)]]))


@dp.message(F.new_chat_members, F.chat.type.in_(GROUPS))
async def on_new_members(m: Message):
    me = await m.bot.me()
    adder_admin = bool(m.from_user) and await is_admin(m.bot, m.chat.id, m.from_user.id)
    for u in m.new_chat_members:
        if u.id == me.id:
            await m.answer("👋 Всем привет! Чтобы я работал, сделайте меня администратором "
                           "(удаление сообщений, блокировка участников). Команды: <code>!помощь</code>")
        elif u.is_bot:
            if not chat_get(m.chat.id, "bots") and not adder_admin:
                try:
                    await m.bot.ban_chat_member(m.chat.id, u.id)
                    await m.bot.unban_chat_member(m.chat.id, u.id, only_if_banned=True)
                except Exception as e:
                    logging.warning("не удалось удалить бота: %r", e)
        else:
            text = chat_get(m.chat.id, "welcome")
            if text:
                await m.answer(html.escape(text).replace("{name}", mention(u.id, u.full_name))
                               .replace("{chat}", html.escape(m.chat.title or "")))


@dp.message(F.chat.type.in_(GROUPS))
async def on_group_message(m: Message):
    if not m.from_user or m.from_user.is_bot:
        return
    count_message(m)
    text = m.text or m.caption or ""

    body = parse_command(text) if m.text else None
    if body:
        low = body.lower()
        for name in ORDERED:
            if low == name or low.startswith(name + " ") or low.startswith(name + "\n"):
                return await COMMANDS[name](m, body[len(name):].strip())

    # запрет ссылок
    if not chat_get(m.chat.id, "links") and has_link(m) and not await sender_is_admin(m):
        try:
            await m.delete()
        except Exception as e:
            logging.warning("не удалось удалить сообщение со ссылкой: %r", e)
        return

    # триггеры
    if m.text:
        row = db.execute("SELECT reply FROM triggers WHERE chat_id=? AND word=?",
                         (m.chat.id, text.strip().lower())).fetchone()
        if row:
            return await m.answer(html.escape(row[0]))

    # карма
    if m.reply_to_message and text.strip().lower() in KARMA_WORDS:
        await give_karma(m)


# ───────────────────────── Запуск ─────────────────────────
async def start_health_server():
    """Для Render Web Service: открываем порт PORT и отвечаем «ok»."""
    port = os.getenv("PORT")
    if not port:
        return None
    app = web.Application()
    app.router.add_get("/", lambda r: web.Response(text="ok"))
    app.router.add_get("/health", lambda r: web.Response(text="ok"))
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(port)).start()
    return runner


async def main():
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    await bot.delete_webhook(drop_pending_updates=False)
    health = await start_health_server()
    try:
        await dp.start_polling(bot)
    finally:
        if health:
            await health.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
