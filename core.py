"""
core.py — часть 1 из 2: настройки, тексты (RU/KY), база данных, поставщик номеров.
Здесь же правится курс Stars, наценка, валюта и подключается API поставщика.
"""
import os
import random
import sqlite3

BOT_TOKEN = os.getenv("BOT_TOKEN", "ВАШ_ТОКЕН")
ADMIN_ID = int(os.getenv("ADMIN_ID", "9121832289"))
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "@XsmsKG")  # для пополнения через админа
CHANNEL = os.getenv("CHANNEL", "@XsmsKGZ")  # обязательная подписка; пусто = выключено
PROVIDER_API_KEY = os.getenv("PROVIDER_API_KEY", "01a27df7-47cd-7109-ba9e-10b838d67fa4")  # ключ поставщика номеров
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
