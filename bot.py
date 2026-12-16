
import os
import random
import sqlite3

BOT_TOKEN = os.getenv("BOT_TOKEN", "ВАШ_ТОКЕН")
ADMIN_ID = int(os.getenv("ADMIN_ID", "9121832289"))
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "@XsmsKG")  # для пополнения через админа
CHANNEL = os.getenv("CHANNEL", "@XsmsKGZ")  # обязательная подписка; пусто = выключено
PROVIDER_API_KEY = os.getenv("PROVIDER_API_KEY", "")  # ключ поставщика номеров
# Сколько единиц баланса (CURRENCY) даётся за 1 Telegram Star. Подберите под свою цену.
STAR_RATE = float(os.getenv("STAR_RATE", "1.5"))
CURRENCY = "₽"          # можно поменять на "сом"
MARKUP = 1.5            # наценка к цене поставщика
PER_PAGE = 5
CODE_TIMEOUT = 20 * 60  # сек. ожидания кода до авто-возврата денег

# ───────────────────────── Тексты ─────────────────────────
T = {
    "ru": {
        "buy": "📞 Купить", "rent": "📅 Аренда", "profile": "👤 Профиль", "info": "ℹ️ Информация",
        "welcome": "Добро пожаловать! Выберите раздел в меню ниже.",
        "choose_lang": "Выберите язык / Тилди тандаңыз:",
        "countries": "Выберите страну:", "countries_rent": "Аренда номера. Выберите страну:",
        "services": "Выберите сервис:", "terms": "Выберите срок аренды:",
        "by_name": "Название", "by_pop": "Популярность", "by_price": "Цена",
        "pcs": "шт.", "back": "◂ Назад",
        "unavailable": "Недоступно",
        "no_funds": "Недостаточно средств. Нужно {price} {cur}. Пополните баланс в профиле.",
        "prov_err": "Ошибка поставщика, деньги возвращены.",
        "wait_sms": "Номер: `{number}`\nОжидаем SMS-код…", "cancel": "❌ Отменить",
        "rented": "Номер арендован: `{number}`\nСрок: {term}", "check_sms": "📩 Проверить SMS",
        "code": "✅ Код для {number}: `{code}`",
        "timeout": "Код не пришёл, деньги возвращены.",
        "cancelled": "Заказ отменён, деньги возвращены.",
        "last_code": "Последний код: {code}", "no_sms": "SMS пока нет",
        "profile_text": "👤 ID: `{id}`\n💰 Баланс: {bal:.2f} {cur}\n📦 Заказов: {n}",
        "topup": "💳 Пополнить",
        "choose_method": "Выберите способ пополнения:",
        "stars_btn": "⭐ Telegram Stars", "admin_btn": "👨‍💼 Через админа",
        "ask_stars": "Сколько Stars оплатить? Выберите или введите число.\n1 ⭐ = {rate} {cur}",
        "bad_stars": "Введите целое число Stars, например 100",
        "inv_title": "Пополнение баланса", "inv_desc": "Зачисление {amount} {cur} на баланс",
        "approved": "Баланс пополнен на {amount} {cur} ✅",
        "admin_text": "Для пополнения напишите администратору: {admin}\nУкажите ваш ID: {id}",
        "sub_text": "Для работы с ботом подпишитесь на наш канал, затем нажмите «Проверить».",
        "sub_btn": "📢 Подписаться", "sub_check": "✅ Проверить",
        "sub_fail": "Вы ещё не подписаны на канал.",
        "info_text": "Виртуальные номера для получения SMS.\n"
                     "• Купить — разовая активация, деньги вернутся, если код не пришёл.\n"
                     "• Аренда — номер на выбранный срок.\nПоддержка: @your_support",
    },
    "ky": {
        "buy": "📞 Сатып алуу", "rent": "📅 Ижара", "profile": "👤 Профиль", "info": "ℹ️ Маалымат",
        "welcome": "Кош келиңиз! Төмөндөгү менюдан бөлүмдү тандаңыз.",
        "choose_lang": "Выберите язык / Тилди тандаңыз:",
        "countries": "Өлкөнү тандаңыз:", "countries_rent": "Номер ижарасы. Өлкөнү тандаңыз:",
        "services": "Сервисти тандаңыз:", "terms": "Ижара мөөнөтүн тандаңыз:",
        "by_name": "Аталышы", "by_pop": "Популярдуулугу", "by_price": "Баасы",
        "pcs": "дана", "back": "◂ Артка",
        "unavailable": "Жеткиликсиз",
        "no_funds": "Каражат жетишсиз. {price} {cur} керек. Профилден балансты толуктаңыз.",
        "prov_err": "Жеткирүүчүдө ката кетти, акча кайтарылды.",
        "wait_sms": "Номер: `{number}`\nSMS-код күтүлүүдө…", "cancel": "❌ Жокко чыгаруу",
        "rented": "Номер ижарага алынды: `{number}`\nМөөнөтү: {term}", "check_sms": "📩 SMS текшерүү",
        "code": "✅ {number} үчүн код: `{code}`",
        "timeout": "Код келген жок, акча кайтарылды.",
        "cancelled": "Буйрутма жокко чыгарылды, акча кайтарылды.",
        "last_code": "Акыркы код: {code}", "no_sms": "SMS азырынча жок",
        "profile_text": "👤 ID: `{id}`\n💰 Баланс: {bal:.2f} {cur}\n📦 Буйрутмалар: {n}",
        "topup": "💳 Толуктоо",
        "choose_method": "Толуктоо ыкмасын тандаңыз:",
        "stars_btn": "⭐ Telegram Stars", "admin_btn": "👨‍💼 Администратор аркылуу",
        "ask_stars": "Канча Stars төлөйсүз? Тандаңыз же санды киргизиңиз.\n1 ⭐ = {rate} {cur}",
        "bad_stars": "Stars санын бүтүн сан менен киргизиңиз, мисалы 100",
        "inv_title": "Балансты толуктоо", "inv_desc": "Эсепке {amount} {cur} түшөт",
        "approved": "Балансыңыз {amount} {cur} га толукталды ✅",
        "admin_text": "Толуктоо үчүн администраторго жазыңыз: {admin}\nID'ңизди көрсөтүңүз: {id}",
        "sub_text": "Ботту колдонуу үчүн каналыбызга жазылып, «Текшерүү» баскычын басыңыз.",
        "sub_btn": "📢 Жазылуу", "sub_check": "✅ Текшерүү",
        "sub_fail": "Сиз каналга азырынча жазыла элексиз.",
        "info_text": "SMS алуу үчүн виртуалдык номерлер.\n"
                     "• Сатып алуу — бир жолку активация, код келбесе акча кайтарылат.\n"
                     "• Ижара — тандалган мөөнөткө номер.\nКолдоо: @your_support",
    },
}

# ───────────────────────── БД ─────────────────────────
db = sqlite3.connect(os.getenv("DB_PATH", "bot.db"))
db.execute("CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, balance REAL DEFAULT 0, "
           "lang TEXT DEFAULT 'ru')")
try:
    db.execute("ALTER TABLE users ADD COLUMN lang TEXT DEFAULT 'ru'")
except sqlite3.OperationalError:
    pass
db.execute("""CREATE TABLE IF NOT EXISTS orders(
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, mode TEXT,
    country TEXT, service TEXT, number TEXT, provider_id TEXT,
    price REAL, status TEXT)""")
db.execute("""CREATE TABLE IF NOT EXISTS payments(
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, stars INTEGER,
    amount REAL, charge_id TEXT UNIQUE, refunded INTEGER DEFAULT 0)""")
db.commit()


def ensure_user(uid: int):
    db.execute("INSERT OR IGNORE INTO users(id) VALUES(?)", (uid,))
    db.commit()


def lang(uid: int) -> str:
    ensure_user(uid)
    return db.execute("SELECT lang FROM users WHERE id=?", (uid,)).fetchone()[0] or "ru"


def t(uid: int, key: str, **kw) -> str:
    return T[lang(uid)][key].format(cur=CURRENCY, **kw)


def all_langs(key: str) -> set[str]:
    return {T[l][key] for l in T}


def balance(uid: int) -> float:
    ensure_user(uid)
    return db.execute("SELECT balance FROM users WHERE id=?", (uid,)).fetchone()[0]


def charge(uid: int, amount: float) -> bool:
    cur = db.execute("UPDATE users SET balance=balance-? WHERE id=? AND balance>=?",
                     (amount, uid, amount))
    db.commit()
    return cur.rowcount == 1


def add_balance(uid: int, amount: float):
    ensure_user(uid)
    db.execute("UPDATE users SET balance=balance+? WHERE id=?", (amount, uid))
    db.commit()


# ─────────────── Поставщик номеров (подключите свой API) ───────────────
class Provider:
    """Замените методы на запросы к API поставщика. Ключ: PROVIDER_API_KEY."""

    def __init__(self, api_key: str):
        self.api_key = api_key

    async def countries(self, mode: str) -> list[dict]:
        raise NotImplementedError

    async def services(self, mode: str, cc: str) -> list[dict]:
        raise NotImplementedError

    async def buy(self, mode: str, cc: str, svc: str) -> dict:
        raise NotImplementedError  # -> {"id": "...", "number": "+996..."}

    async def get_code(self, order_id: str) -> str | None:
        raise NotImplementedError

    async def cancel(self, order_id: str):
        raise NotImplementedError


class MockProvider(Provider):
    """Тестовый поставщик, чтобы бот работал сразу."""
    C = [("kz", "🇰🇿", "Казахстан", 84.1, 11531), ("ir", "🇮🇷", "Иран", 32.3, 50763),
         ("gr", "🇬🇷", "Греция", 69.2, 381653), ("ph", "🇵🇭", "Филиппины", 12.8, 33327),
         ("md", "🇲🇩", "Молдова", 40.4, 704305), ("jp", "🇯🇵", "Япония", 23.4, 186945),
         ("eg", "🇪🇬", "Египет", 14.4, 3323)]
    S = [("tg", "Telegram", 1.0), ("wa", "WhatsApp", 1.2), ("go", "Google", 0.8),
         ("vk", "VK", 0.6)]
    RENT = {"4h": ("4 саат / 4 часа", 1.0), "1d": ("1 күн / 1 день", 2.5),
            "7d": ("7 күн / 7 дней", 10.0)}

    def __init__(self, api_key=""):
        super().__init__(api_key)
        self._t: dict[str, int] = {}

    async def countries(self, mode):
        return [dict(code=c, name=n, flag=f, price=p, count=k) for c, f, n, p, k in self.C]

    async def services(self, mode, cc):
        base = next(x[3] for x in self.C if x[0] == cc)
        if mode == "rent":
            return [dict(code=k, name=v[0], price=base * v[1], count=100)
                    for k, v in self.RENT.items()]
        return [dict(code=c, name=n, price=base * m, count=random.randint(50, 5000))
                for c, n, m in self.S]

    async def buy(self, mode, cc, svc):
        oid = str(random.randint(10**6, 10**7))
        self._t[oid] = 0
        return {"id": oid, "number": f"+{random.randint(10**10, 10**11 - 1)}"}

    async def get_code(self, order_id):
        self._t[order_id] = self._t.get(order_id, 0) + 1
        return str(random.randint(10000, 99999)) if self._t[order_id] > 2 else None

    async def cancel(self, order_id):
        pass


provider: Provider = MockProvider(PROVIDER_API_KEY)  # ← замените на свой класс


db.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT)")
_r = db.execute("SELECT value FROM settings WHERE key='markup'").fetchone()
if _r:
    MARKUP = float(_r[0])  # наценка, сохранённая из панели


def price_of(p: float) -> float:
    return round(p * MARKUP, 2)
  """
bot.py — часть 2 из 2: меню, покупка/аренда, пополнение, админ-панель, подписка.
Запуск: python bot.py   (настройки, тексты и БД лежат в core.py)
"""
import asyncio

from aiogram import BaseMiddleware, Bot, Dispatcher, F
from aiogram.exceptions import (TelegramBadRequest, TelegramForbiddenError,
                                TelegramRetryAfter)
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (CallbackQuery, InlineKeyboardButton as IB,
                           InlineKeyboardMarkup, KeyboardButton, LabeledPrice,
                           Message, PreCheckoutQuery, ReplyKeyboardMarkup)

import core
from core import (
    ADMIN_ID, ADMIN_USERNAME, BOT_TOKEN, CHANNEL, CODE_TIMEOUT,
    CURRENCY, PER_PAGE, STAR_RATE, T, add_balance,
    all_langs, balance, charge, db, ensure_user,
    price_of, provider, t,
)

# ───────────────────────── Интерфейс ─────────────────────────
dp = Dispatcher()


def main_kb(uid: int) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(resize_keyboard=True, keyboard=[
        [KeyboardButton(text=t(uid, "buy")), KeyboardButton(text=t(uid, "rent"))],
        [KeyboardButton(text=t(uid, "profile")), KeyboardButton(text=t(uid, "info"))],
    ])




LANG_KB = InlineKeyboardMarkup(inline_keyboard=[[
    IB(text="🇷🇺 Русский", callback_data="lang:ru"),
    IB(text="🇰🇬 Кыргызча", callback_data="lang:ky")]])


@dp.message(CommandStart())
@dp.message(Command("lang"))
async def start(m: Message, state: FSMContext):
    await state.clear()
    ensure_user(m.from_user.id)
    await m.answer(T["ru"]["choose_lang"], reply_markup=LANG_KB)


@dp.callback_query(F.data.startswith("lang:"))
async def set_lang(c: CallbackQuery):
    ensure_user(c.from_user.id)
    db.execute("UPDATE users SET lang=? WHERE id=?", (c.data.split(":")[1], c.from_user.id))
    db.commit()
    await c.message.delete()
    await c.message.answer(t(c.from_user.id, "welcome"), reply_markup=main_kb(c.from_user.id))
    await c.answer()


# ---- список стран с сортировкой и пагинацией ----
async def show_countries(target, uid: int, mode: str, sort: str, page: int):
    items = await provider.countries(mode)
    key = {"n": lambda x: x["name"], "p": lambda x: x["price"],
           "c": lambda x: -x["count"]}[sort]
    items.sort(key=key)
    pages = max(1, -(-len(items) // PER_PAGE))
    page = max(0, min(page, pages - 1))
    chunk = items[page * PER_PAGE:(page + 1) * PER_PAGE]

    pcs = t(uid, "pcs")
    rows = [[IB(text=f'{i["flag"]} {i["name"]} · {price_of(i["price"])} {CURRENCY} · '
                     f'{i["count"]} {pcs}',
                callback_data=f'k:{mode}:{i["code"]}')] for i in chunk]
    rows.append([IB(text=t(uid, "by_name"), callback_data=f"c:{mode}:n:0"),
                 IB(text=t(uid, "by_pop"), callback_data=f"c:{mode}:c:0"),
                 IB(text=t(uid, "by_price"), callback_data=f"c:{mode}:p:0")])
    rows.append([IB(text="«", callback_data=f"c:{mode}:{sort}:0"),
                 IB(text="‹", callback_data=f"c:{mode}:{sort}:{page - 1}"),
                 IB(text=f"{page + 1} / {pages}", callback_data="noop"),
                 IB(text="›", callback_data=f"c:{mode}:{sort}:{page + 1}"),
                 IB(text="»", callback_data=f"c:{mode}:{sort}:{pages - 1}")])
    kb = InlineKeyboardMarkup(inline_keyboard=rows)
    text = t(uid, "countries" if mode == "buy" else "countries_rent")
    if isinstance(target, Message):
        await target.answer(text, reply_markup=kb)
    else:
        await target.message.edit_text(text, reply_markup=kb)


@dp.message(F.text.in_(all_langs("buy")))
async def buy_menu(m: Message, state: FSMContext):
    await state.clear()
    await show_countries(m, m.from_user.id, "buy", "n", 0)


@dp.message(F.text.in_(all_langs("rent")))
async def rent_menu(m: Message, state: FSMContext):
    await state.clear()
    await show_countries(m, m.from_user.id, "rent", "n", 0)


@dp.callback_query(F.data.startswith("c:"))
async def cb_page(c: CallbackQuery):
    _, mode, sort, page = c.data.split(":")
    await show_countries(c, c.from_user.id, mode, sort, int(page))
    await c.answer()


@dp.callback_query(F.data == "noop")
async def cb_noop(c: CallbackQuery):
    await c.answer()


# ---- выбор сервиса / срока ----
@dp.callback_query(F.data.startswith("k:"))
async def cb_country(c: CallbackQuery):
    uid = c.from_user.id
    _, mode, cc = c.data.split(":")
    items = await provider.services(mode, cc)
    pcs = t(uid, "pcs")
    rows = [[IB(text=f'{i["name"]} · {price_of(i["price"])} {CURRENCY} · {i["count"]} {pcs}',
                callback_data=f'b:{mode}:{cc}:{i["code"]}')] for i in items]
    rows.append([IB(text=t(uid, "back"), callback_data=f"c:{mode}:n:0")])
    await c.message.edit_text(t(uid, "services" if mode == "buy" else "terms"),
                              reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await c.answer()


# ---- покупка ----
@dp.callback_query(F.data.startswith("b:"))
async def cb_buy(c: CallbackQuery):
    _, mode, cc, svc = c.data.split(":")
    uid = c.from_user.id
    info = next((i for i in await provider.services(mode, cc) if i["code"] == svc), None)
    if not info:
        return await c.answer(t(uid, "unavailable"), show_alert=True)
    price = price_of(info["price"])
    if not charge(uid, price):
        return await c.answer(t(uid, "no_funds", price=price), show_alert=True)
    try:
        res = await provider.buy(mode, cc, svc)
    except Exception:
        add_balance(uid, price)
        return await c.answer(t(uid, "prov_err"), show_alert=True)

    cur = db.execute(
        "INSERT INTO orders(user_id,mode,country,service,number,provider_id,price,status) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (uid, mode, cc, svc, res["number"], res["id"], price, "wait"))
    db.commit()
    oid = cur.lastrowid

    if mode == "buy":
        await c.message.edit_text(
            t(uid, "wait_sms", number=res["number"]), parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                IB(text=t(uid, "cancel"), callback_data=f"x:{oid}")]]))
        asyncio.create_task(wait_code(c.bot, uid, oid))
    else:
        await c.message.edit_text(
            t(uid, "rented", number=res["number"], term=info["name"]), parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                IB(text=t(uid, "check_sms"), callback_data=f"r:{oid}")]]))
    await c.answer()


async def wait_code(bot: Bot, uid: int, oid: int):
    pid, number = db.execute("SELECT provider_id, number FROM orders WHERE id=?",
                             (oid,)).fetchone()
    waited = 0
    while waited < CODE_TIMEOUT:
        await asyncio.sleep(5)
        waited += 5
        status = db.execute("SELECT status FROM orders WHERE id=?", (oid,)).fetchone()[0]
        if status != "wait":  # отменён вручную
            return
        code = await provider.get_code(pid)
        if code:
            db.execute("UPDATE orders SET status='done' WHERE id=?", (oid,))
            db.commit()
            return await bot.send_message(uid, t(uid, "code", number=number, code=code),
                                          parse_mode="Markdown")
    await refund(oid, bot, uid, "timeout")


async def refund(oid: int, bot: Bot, uid: int, key: str):
    row = db.execute("SELECT provider_id, price FROM orders WHERE id=? AND status='wait'",
                     (oid,)).fetchone()
    if not row:
        return
    db.execute("UPDATE orders SET status='cancel' WHERE id=?", (oid,))
    db.commit()
    await provider.cancel(row[0])
    add_balance(uid, row[1])
    await bot.send_message(uid, t(uid, key))


@dp.callback_query(F.data.startswith("x:"))
async def cb_cancel(c: CallbackQuery):
    oid = int(c.data.split(":")[1])
    owner = db.execute("SELECT user_id FROM orders WHERE id=?", (oid,)).fetchone()
    if owner and owner[0] == c.from_user.id:
        await refund(oid, c.bot, c.from_user.id, "cancelled")
    await c.answer()


@dp.callback_query(F.data.startswith("r:"))
async def cb_rent_check(c: CallbackQuery):
    uid = c.from_user.id
    pid = db.execute("SELECT provider_id FROM orders WHERE id=? AND user_id=?",
                     (int(c.data.split(":")[1]), uid)).fetchone()
    code = await provider.get_code(pid[0]) if pid else None
    await c.answer(t(uid, "last_code", code=code) if code else t(uid, "no_sms"),
                   show_alert=True)


# ---- профиль / инфо ----
@dp.message(F.text.in_(all_langs("profile")))
async def profile(m: Message, state: FSMContext):
    await state.clear()
    uid = m.from_user.id
    n = db.execute("SELECT COUNT(*) FROM orders WHERE user_id=?", (uid,)).fetchone()[0]
    await m.answer(t(uid, "profile_text", id=uid, bal=balance(uid), n=n),
                   parse_mode="Markdown",
                   reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                       IB(text=t(uid, "topup"), callback_data="topup")]]))


@dp.message(F.text.in_(all_langs("info")))
async def info(m: Message, state: FSMContext):
    await state.clear()
    await m.answer(t(m.from_user.id, "info_text"))


# ---- пополнение: Telegram Stars или через админа ----
class Topup(StatesGroup):
    stars = State()


STAR_PRESETS = (50, 100, 250, 500)


@dp.callback_query(F.data == "topup")
async def cb_topup(c: CallbackQuery):
    uid = c.from_user.id
    await c.message.answer(t(uid, "choose_method"), reply_markup=InlineKeyboardMarkup(
        inline_keyboard=[[IB(text=t(uid, "stars_btn"), callback_data="tu:stars")],
                         [IB(text=t(uid, "admin_btn"), callback_data="tu:admin")]]))
    await c.answer()


@dp.callback_query(F.data == "tu:stars")
async def cb_stars(c: CallbackQuery, state: FSMContext):
    await state.set_state(Topup.stars)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [IB(text=f"⭐ {n}", callback_data=f"ts:{n}") for n in STAR_PRESETS]])
    await c.message.answer(t(c.from_user.id, "ask_stars", rate=STAR_RATE), reply_markup=kb)
    await c.answer()


async def send_invoice(bot: Bot, uid: int, stars: int):
    amount = round(stars * STAR_RATE, 2)
    await bot.send_invoice(
        chat_id=uid, title=t(uid, "inv_title"),
        description=t(uid, "inv_desc", amount=amount),
        payload=f"topup:{uid}:{stars}", currency="XTR", provider_token="",
        prices=[LabeledPrice(label=t(uid, "inv_title"), amount=stars)])


@dp.callback_query(F.data.startswith("ts:"))
async def cb_preset(c: CallbackQuery, state: FSMContext):
    await state.clear()
    await send_invoice(c.bot, c.from_user.id, int(c.data.split(":")[1]))
    await c.answer()


@dp.message(Topup.stars, F.text)
async def got_stars(m: Message, state: FSMContext):
    try:
        stars = int(m.text.strip())
        assert 1 <= stars <= 10000
    except (ValueError, AssertionError):
        return await m.answer(t(m.from_user.id, "bad_stars"))
    await state.clear()
    await send_invoice(m.bot, m.from_user.id, stars)


@dp.callback_query(F.data == "tu:admin")
async def cb_admin_topup(c: CallbackQuery):
    uid = c.from_user.id
    await c.message.answer(t(uid, "admin_text", admin=ADMIN_USERNAME, id=uid))
    await c.answer()


@dp.pre_checkout_query()
async def pre_checkout(q: PreCheckoutQuery):
    await q.answer(ok=True)


@dp.message(F.successful_payment)
async def stars_paid(m: Message):
    p = m.successful_payment
    uid = m.from_user.id
    if db.execute("SELECT 1 FROM payments WHERE charge_id=?",
                  (p.telegram_payment_charge_id,)).fetchone():
        return  # уже зачислено
    amount = round(p.total_amount * STAR_RATE, 2)
    db.execute("INSERT INTO payments(user_id, stars, amount, charge_id) VALUES(?,?,?,?)",
               (uid, p.total_amount, amount, p.telegram_payment_charge_id))
    db.commit()
    add_balance(uid, amount)
    await m.answer(t(uid, "approved", amount=amount))


@dp.message(Command("paysupport"))
async def paysupport(m: Message):
    await m.answer(t(m.from_user.id, "admin_text", admin=ADMIN_USERNAME, id=m.from_user.id))


@dp.message(Command("refundstars"))
async def refundstars(m: Message):
    """Админ: /refundstars <charge_id> — вернуть Stars и снять сумму с баланса."""
    if m.from_user.id != ADMIN_ID:
        return
    parts = m.text.split()
    row = None
    if len(parts) == 2:
        row = db.execute("SELECT user_id, amount FROM payments WHERE charge_id=? AND refunded=0",
                         (parts[1],)).fetchone()
    if not row:
        return await m.answer("Формат: /refundstars <charge_id> (платёж не найден или уже возвращён)")
    await m.bot.refund_star_payment(user_id=row[0], telegram_payment_charge_id=parts[1])
    db.execute("UPDATE payments SET refunded=1 WHERE charge_id=?", (parts[1],))
    db.execute("UPDATE users SET balance=MAX(0, balance-?) WHERE id=?", (row[1], row[0]))
    db.commit()
    await m.answer("Возврат выполнен")


@dp.message(Command("addbalance"))
async def addbalance(m: Message):
    if m.from_user.id != ADMIN_ID:
        return
    try:
        _, uid, amount = m.text.split()
        add_balance(int(uid), float(amount))
        await m.answer("Готово")
    except ValueError:
        await m.answer("Формат: /addbalance <user_id> <сумма>")


# ───────────────────────── Админ-панель (/admin) ─────────────────────────
ADM = F.from_user.id == ADMIN_ID
LINE = "━━━━━━━━━━━━━━"


class Adm(StatesGroup):
    broadcast = State()
    balance = State()
    find = State()
    markup = State()


def q1(sql: str, *args):
    return db.execute(sql, args).fetchone()[0] or 0


def panel_text() -> str:
    return f"🛠 Админ-панель\n{LINE}\nВыберите действие:"


def panel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [IB(text="📊 Статистика", callback_data="adm:stats"),
         IB(text="📢 Рассылка", callback_data="adm:bc")],
        [IB(text="💰 Баланс", callback_data="adm:bal"),
         IB(text="🔎 Пользователь", callback_data="adm:find")],
        [IB(text="⚙️ Наценка", callback_data="adm:mk")],
    ])


BACK = InlineKeyboardMarkup(inline_keyboard=[[IB(text="◂ В панель", callback_data="adm:home")]])


async def safe_edit(c: CallbackQuery, text: str, kb: InlineKeyboardMarkup):
    try:
        await c.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        pass  # «сообщение не изменено» при повторном нажатии


@dp.message(Command("admin"), ADM)
async def admin_cmd(m: Message, state: FSMContext):
    await state.clear()
    await m.answer(panel_text(), reply_markup=panel_kb())


@dp.callback_query(F.data == "adm:home", ADM)
async def adm_home(c: CallbackQuery, state: FSMContext):
    await state.clear()
    await safe_edit(c, panel_text(), panel_kb())
    await c.answer()


# ---- статистика ----
@dp.callback_query(F.data == "adm:stats", ADM)
async def adm_stats(c: CallbackQuery):
    revenue = q1("SELECT SUM(price) FROM orders WHERE status='done' "
                 "OR (mode='rent' AND status!='cancel')")
    text = (
        f"📊 Статистика\n{LINE}\n"
        f"👥 Пользователей: {q1('SELECT COUNT(*) FROM users')}\n"
        f"💰 Сумма на балансах: {q1('SELECT SUM(balance) FROM users'):.2f} {CURRENCY}\n\n"
        f"📞 Покупок выполнено: {q1('SELECT COUNT(*) FROM orders WHERE status=?', 'done')}\n"
        f"⏳ Ждут код: {q1('SELECT COUNT(*) FROM orders WHERE mode=? AND status=?', 'buy', 'wait')}\n"
        f"↩️ Отменено: {q1('SELECT COUNT(*) FROM orders WHERE status=?', 'cancel')}\n"
        f"📅 Аренд: {q1('SELECT COUNT(*) FROM orders WHERE mode=?', 'rent')}\n"
        f"💵 Оборот: {revenue:.2f} {CURRENCY}\n\n"
        f"⭐ Получено Stars: {q1('SELECT SUM(stars) FROM payments WHERE refunded=0')}\n"
        f"⚙️ Наценка: ×{core.MARKUP}"
    )
    await safe_edit(c, text, BACK)
    await c.answer()


# ---- рассылка ----
@dp.callback_query(F.data == "adm:bc", ADM)
async def adm_bc(c: CallbackQuery, state: FSMContext):
    await state.set_state(Adm.broadcast)
    await safe_edit(c, f"📢 Рассылка\n{LINE}\nПришлите сообщение для рассылки: "
                       "текст, фото или видео с подписью.", BACK)
    await c.answer()


@dp.message(Adm.broadcast, ADM)
async def adm_bc_preview(m: Message, state: FSMContext):
    await state.update_data(mid=m.message_id)
    await state.set_state(None)  # данные остаются до подтверждения
    n = q1("SELECT COUNT(*) FROM users")
    await m.answer(
        f"📢 Отправить это сообщение {n} пользователям?",
        reply_to_message_id=m.message_id,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            IB(text="✅ Отправить всем", callback_data="adm:bcgo"),
            IB(text="✖️ Отмена", callback_data="adm:home")]]))


@dp.callback_query(F.data == "adm:bcgo", ADM)
async def adm_bc_go(c: CallbackQuery, state: FSMContext):
    mid = (await state.get_data()).get("mid")
    await state.clear()
    if not mid:
        return await c.answer("Сообщение не найдено, начните заново", show_alert=True)
    await safe_edit(c, "⏳ Рассылка идёт…", BACK)
    asyncio.create_task(run_broadcast(c.bot, c.message.chat.id, mid, c.message))
    await c.answer()


async def run_broadcast(bot: Bot, src_chat: int, mid: int, status: Message):
    ids = [r[0] for r in db.execute("SELECT id FROM users")]
    ok = blocked = failed = 0
    for uid in ids:
        for attempt in range(2):
            try:
                await bot.copy_message(uid, src_chat, mid)
                ok += 1
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after)
                continue  # одна повторная попытка
            except TelegramForbiddenError:
                blocked += 1
            except Exception:
                failed += 1
            break
        await asyncio.sleep(0.05)  # ~20 сообщений/сек, в пределах лимитов Telegram
    await status.edit_text(
        f"📢 Рассылка завершена\n{LINE}\n✅ Доставлено: {ok}\n"
        f"🚫 Заблокировали бота: {blocked}\n⚠️ Ошибок: {failed}", reply_markup=BACK)


# ---- баланс пользователя ----
@dp.callback_query(F.data == "adm:bal", ADM)
async def adm_bal(c: CallbackQuery, state: FSMContext):
    await state.set_state(Adm.balance)
    await safe_edit(c, f"💰 Баланс\n{LINE}\nОтправьте: ID сумма\nНапример: 123456789 200\n"
                       "Отрицательная сумма списывает.", BACK)
    await c.answer()


@dp.message(Adm.balance, ADM, F.text)
async def adm_bal_do(m: Message, state: FSMContext):
    try:
        uid_s, amt_s = m.text.split()
        uid, amt = int(uid_s), round(float(amt_s.replace(",", ".")), 2)
    except ValueError:
        return await m.answer("Формат: ID сумма, например 123456789 200", reply_markup=BACK)
    if not db.execute("SELECT 1 FROM users WHERE id=?", (uid,)).fetchone():
        return await m.answer("Пользователь не найден (он должен был запустить бота).",
                              reply_markup=BACK)
    add_balance(uid, amt)
    await state.clear()
    if amt > 0:
        try:
            await m.bot.send_message(uid, t(uid, "approved", amount=amt))
        except Exception:
            pass
    await m.answer(f"✅ Готово. Новый баланс {uid}: {balance(uid):.2f} {CURRENCY}",
                   reply_markup=BACK)


# ---- поиск пользователя ----
@dp.callback_query(F.data == "adm:find", ADM)
async def adm_find(c: CallbackQuery, state: FSMContext):
    await state.set_state(Adm.find)
    await safe_edit(c, f"🔎 Пользователь\n{LINE}\nОтправьте Telegram ID:", BACK)
    await c.answer()


@dp.message(Adm.find, ADM, F.text)
async def adm_find_do(m: Message, state: FSMContext):
    try:
        uid = int(m.text.strip())
    except ValueError:
        return await m.answer("Нужен числовой ID", reply_markup=BACK)
    row = db.execute("SELECT balance, lang FROM users WHERE id=?", (uid,)).fetchone()
    if not row:
        return await m.answer("Не найден", reply_markup=BACK)
    await state.clear()
    n = q1("SEL
  
