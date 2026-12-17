"""
core.py — часть 1 из 2: настройки, тексты (RU/KY), база данных, поставщик номеров.
Поставщик: Greedy SMS (протокол handler_api, как у SMS-Activate).
"""
import functools
import json
import os
import sqlite3
import time

import aiohttp

# ───────────────────────── Настройки ─────────────────────────
BOT_TOKEN = os.getenv("BOT_TOKEN", "ВАШ_ТОКЕН")
ADMIN_ID = int(os.getenv("ADMIN_ID", "9121832289"))
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "@XsmsKG")
CHANNEL = os.getenv("CHANNEL", "@XsmsKGZ")  # обязательная подписка; пусто = выключено
PROVIDER_API_KEY = os.getenv("PROVIDER_API_KEY", "01a28169-3012-710c-aa46-292303d85049")  # ключ Greedy SMS
PROVIDER_URL = os.getenv("PROVIDER_URL", "https://api.greedy-sms.com/stubs/handler_api.php")
STAR_RATE = float(os.getenv("STAR_RATE", "1.5"))  # единиц баланса за 1 Telegram Star
CURRENCY = "₽"          # цены у поставщика в рублях; можно поменять подпись на "сом"
MARKUP = 1.5            # наценка к цене поставщика (меняется из /admin)
PER_PAGE = 6            # стран на странице
SVC_PER_PAGE = 8        # сервисов на странице
CODE_TIMEOUT = 20 * 60  # сек. ожидания кода до авто-возврата денег
POLL_INTERVAL = 7       # сек. между проверками SMS
LINE = "━━━━━━━━━━━━━━"

# ───────────────────────── Тексты ─────────────────────────
# HTML-разметка. Подстановки: {cur} {line} {admin} добавляются автоматически.
T = {
    "ru": {
        "buy": "📞 Купить", "rent": "📅 Аренда", "profile": "👤 Профиль", "info": "ℹ️ Информация",
        "welcome": "👋 <b>Добро пожаловать!</b>\n{line}\n"
                   "Виртуальные номера для приёма SMS-кодов: быстро, без регистрации.\n\n"
                   "📞 <b>Купить</b> — номер под нужный сервис\n"
                   "👤 <b>Профиль</b> — баланс и пополнение\n\nВыберите раздел в меню 👇",
        "choose_lang": "🌐 Выберите язык / Тилди тандаңыз:",
        "pick_service": "📞 <b>Выберите сервис</b>\n{line}\n💰 Баланс: <b>{bal} {cur}</b>\n"
                        "Страница {page}/{pages}",
        "search_btn": "🔎 Поиск",
        "search_ask": "🔎 Напишите название сервиса, например: telegram",
        "search_none": "Ничего не найдено. Попробуйте другое название.",
        "search_results": "🔎 Результаты по запросу «{q}»:",
        "pick_country": "🌍 <b>{service}</b>\n{line}\nВыберите страну · цены в {cur}\n"
                        "Страница {page}/{pages}",
        "no_countries": "Для этого сервиса сейчас нет свободных номеров.",
        "by_name": "Название", "by_pop": "Популярность", "by_price": "Цена",
        "pcs": "шт.", "back": "◂ Назад",
        "confirm": "🧾 <b>Подтверждение</b>\n{line}\n💬 Сервис: <b>{service}</b>\n"
                   "🌍 Страна: <b>{country}</b>\n💰 Цена: <b>{price} {cur}</b>\n"
                   "💳 Ваш баланс: <b>{bal} {cur}</b>\n\n"
                   "Если SMS не придёт, деньги вернутся на баланс автоматически.",
        "buy_btn": "✅ Купить за {price} {cur}",
        "unavailable": "Недоступно",
        "no_funds": "Недостаточно средств. Нужно {price} {cur}, на балансе {bal} {cur}. "
                    "Пополните баланс в профиле.",
        "prov_err": "Не удалось получить номер, деньги не списаны.",
        "no_numbers": "Номера закончились, деньги не списаны. Попробуйте другую страну.",
        "wait_sms": "✅ <b>Номер выдан</b>\n{line}\n📱 <code>{number}</code>\n"
                    "💬 {service} · {country}\n💰 {price} {cur}\n\n"
                    "⏳ Ожидаем SMS-код…\nКод придёт сюда сообщением.",
        "cancel": "❌ Отменить", "cancel_early": "Отмена пока недоступна, попробуйте чуть позже.",
        "code": "📩 <b>Код получен</b>\n{line}\n📱 <code>{number}</code>\n🔑 Код: <code>{code}</code>",
        "timeout": "⌛ Код не пришёл, деньги возвращены на баланс.",
        "cancelled": "↩️ Заказ отменён, деньги возвращены.",
        "rent_soon": "📅 <b>Аренда номеров</b>\n{line}\nРаздел скоро появится. "
                     "Следите за новостями в канале.",
        "profile_text": "👤 <b>Профиль</b>\n{line}\n🆔 ID: <code>{id}</code>\n"
                        "💰 Баланс: <b>{bal:.2f} {cur}</b>\n📦 Заказов: <b>{n}</b>",
        "topup": "💳 Пополнить",
        "choose_method": "💳 <b>Пополнение баланса</b>\n{line}\nВыберите способ:",
        "stars_btn": "⭐ Telegram Stars", "admin_btn": "👨‍💼 Через админа",
        "ask_stars": "⭐ <b>Сколько Stars оплатить?</b>\n{line}\n"
                     "Выберите кнопкой или отправьте число.\n1 ⭐ = <b>{rate} {cur}</b>",
        "bad_stars": "Введите целое число Stars, например 100",
        "inv_title": "Пополнение баланса", "inv_desc": "Зачисление {amount} {cur} на баланс",
        "approved": "✅ Баланс пополнен на <b>{amount} {cur}</b>",
        "admin_text": "👨‍💼 Для пополнения напишите администратору: {admin}\n"
                      "Укажите ваш ID: <code>{id}</code>",
        "info_text": "ℹ️ <b>Информация</b>\n{line}\n"
                     "• <b>Купить</b> — выберите сервис и страну, получите номер и SMS-код.\n"
                     "• Если код не пришёл, деньги вернутся автоматически.\n"
                     "• Пополнение — Telegram Stars или через админа.\n\n"
                     "💬 Поддержка: {admin}",
        "maintenance": "🛠 Сервис временно в настройке. Попробуйте позже.",
        "sub_text": "📢 Для работы с ботом подпишитесь на наш канал, затем нажмите «Проверить».",
        "sub_btn": "📢 Подписаться", "sub_check": "✅ Проверить",
        "sub_fail": "Вы ещё не подписаны на канал.",
    },
    "ky": {
        "buy": "📞 Сатып алуу", "rent": "📅 Ижара", "profile": "👤 Профиль", "info": "ℹ️ Маалымат",
        "welcome": "👋 <b>Кош келиңиз!</b>\n{line}\n"
                   "SMS-коддорду кабыл алуу үчүн виртуалдык номерлер: тез, каттоосуз.\n\n"
                   "📞 <b>Сатып алуу</b> — керектүү сервис үчүн номер\n"
                   "👤 <b>Профиль</b> — баланс жана толуктоо\n\n"
                   "Төмөндөгү менюдан бөлүмдү тандаңыз 👇",
        "choose_lang": "🌐 Выберите язык / Тилди тандаңыз:",
        "pick_service": "📞 <b>Сервисти тандаңыз</b>\n{line}\n💰 Баланс: <b>{bal} {cur}</b>\n"
                        "Бет {page}/{pages}",
        "search_btn": "🔎 Издөө",
        "search_ask": "🔎 Сервистин атын жазыңыз, мисалы: telegram",
        "search_none": "Эч нерсе табылган жок. Башка ат менен аракет кылыңыз.",
        "search_results": "🔎 «{q}» боюнча жыйынтыктар:",
        "pick_country": "🌍 <b>{service}</b>\n{line}\nӨлкөнү тандаңыз · баалар {cur}\n"
                        "Бет {page}/{pages}",
        "no_countries": "Бул сервис үчүн азыр бош номерлер жок.",
        "by_name": "Аталышы", "by_pop": "Популярдуулугу", "by_price": "Баасы",
        "pcs": "дана", "back": "◂ Артка",
        "confirm": "🧾 <b>Ырастоо</b>\n{line}\n💬 Сервис: <b>{service}</b>\n"
                   "🌍 Өлкө: <b>{country}</b>\n💰 Баасы: <b>{price} {cur}</b>\n"
                   "💳 Балансыңыз: <b>{bal} {cur}</b>\n\n"
                   "SMS келбесе, акча балансыңызга автоматтык түрдө кайтарылат.",
        "buy_btn": "✅ {price} {cur} төлөп алуу",
        "unavailable": "Жеткиликсиз",
        "no_funds": "Каражат жетишсиз. {price} {cur} керек, балансыңызда {bal} {cur}. "
                    "Профилден балансты толуктаңыз.",
        "prov_err": "Номер алуу мүмкүн болгон жок, акча алынган жок.",
        "no_numbers": "Номерлер түгөндү, акча алынган жок. Башка өлкөнү тандаңыз.",
        "wait_sms": "✅ <b>Номер берилди</b>\n{line}\n📱 <code>{number}</code>\n"
                    "💬 {service} · {country}\n💰 {price} {cur}\n\n"
                    "⏳ SMS-код күтүлүүдө…\nКод ушул жерге билдирүү менен келет.",
        "cancel": "❌ Жокко чыгаруу",
        "cancel_early": "Жокко чыгаруу азырынча мүмкүн эмес, бир аздан кийин аракет кылыңыз.",
        "code": "📩 <b>Код алынды</b>\n{line}\n📱 <code>{number}</code>\n🔑 Код: <code>{code}</code>",
        "timeout": "⌛ Код келген жок, акча балансыңызга кайтарылды.",
        "cancelled": "↩️ Буйрутма жокко чыгарылды, акча кайтарылды.",
        "rent_soon": "📅 <b>Номер ижарасы</b>\n{line}\nБөлүм жакында ачылат. "
                     "Жаңылыктарды каналдан күтүңүз.",
        "profile_text": "👤 <b>Профиль</b>\n{line}\n🆔 ID: <code>{id}</code>\n"
                        "💰 Баланс: <b>{bal:.2f} {cur}</b>\n📦 Буйрутмалар: <b>{n}</b>",
        "topup": "💳 Толуктоо",
        "choose_method": "💳 <b>Балансты толуктоо</b>\n{line}\nЫкманы тандаңыз:",
        "stars_btn": "⭐ Telegram Stars", "admin_btn": "👨‍💼 Администратор аркылуу",
        "ask_stars": "⭐ <b>Канча Stars төлөйсүз?</b>\n{line}\n"
                     "Баскычты тандаңыз же санды жөнөтүңүз.\n1 ⭐ = <b>{rate} {cur}</b>",
        "bad_stars": "Stars санын бүтүн сан менен киргизиңиз, мисалы 100",
        "inv_title": "Балансты толуктоо", "inv_desc": "Эсепке {amount} {cur} түшөт",
        "approved": "✅ Балансыңыз <b>{amount} {cur}</b> га толукталды",
        "admin_text": "👨‍💼 Толуктоо үчүн администраторго жазыңыз: {admin}\n"
                      "ID'ңизди көрсөтүңүз: <code>{id}</code>",
        "info_text": "ℹ️ <b>Маалымат</b>\n{line}\n"
                     "• <b>Сатып алуу</b> — сервис менен өлкөнү тандап, номер жана SMS-код алыңыз.\n"
                     "• Код келбесе, акча автоматтык түрдө кайтарылат.\n"
                     "• Толуктоо — Telegram Stars же администратор аркылуу.\n\n"
                     "💬 Колдоо: {admin}",
        "maintenance": "🛠 Кызмат убактылуу жөндөлүүдө. Кийинчерээк аракет кылыңыз.",
        "sub_text": "📢 Ботту колдонуу үчүн каналыбызга жазылып, «Текшерүү» баскычын басыңыз.",
        "sub_btn": "📢 Жазылуу", "sub_check": "✅ Текшерүү",
        "sub_fail": "Сиз каналга азырынча жазыла элексиз.",
    },
}

# ───────────────────────── БД ─────────────────────────
db = sqlite3.connect(os.getenv("DB_PATH", "bot.db"))
db.execute("CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, balance REAL DEFAULT 0, "
           "lang TEXT DEFAULT 'ru')")
db.execute("""CREATE TABLE IF NOT EXISTS orders(
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, mode TEXT,
    country TEXT, service TEXT, number TEXT, provider_id TEXT,
    price REAL, status TEXT)""")
db.execute("""CREATE TABLE IF NOT EXISTS payments(
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, stars INTEGER,
    amount REAL, charge_id TEXT UNIQUE, refunded INTEGER DEFAULT 0)""")
db.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT)")
for _ddl in ("ALTER TABLE users ADD COLUMN lang TEXT DEFAULT 'ru'",
             "ALTER TABLE orders ADD COLUMN created REAL",
             "ALTER TABLE orders ADD COLUMN msg_id INTEGER"):
    try:
        db.execute(_ddl)
    except sqlite3.OperationalError:
        pass  # колонка уже есть
db.commit()


def ensure_user(uid: int):
    db.execute("INSERT OR IGNORE INTO users(id) VALUES(?)", (uid,))
    db.commit()


def lang(uid: int) -> str:
    ensure_user(uid)
    return db.execute("SELECT lang FROM users WHERE id=?", (uid,)).fetchone()[0] or "ru"


def t(uid: int, key: str, **kw) -> str:
    params = dict(cur=CURRENCY, line=LINE, admin=ADMIN_USERNAME)
    params.update(kw)
    return T[lang(uid)][key].format(**params)


def all_langs(key: str) -> set[str]:
    return {T[l][key] for l in T}


def balance(uid: int) -> float:
    ensure_user(uid)
    return db.execute("SELECT balance FROM users WHERE id=?", (uid,)).fetchone()[0]


def charge(uid: int, amount: float) -> bool:
    """Атомарно списывает деньги; False, если не хватает."""
    cur = db.execute("UPDATE users SET balance=balance-? WHERE id=? AND balance>=?",
                     (amount, uid, amount))
    db.commit()
    return cur.rowcount == 1


def add_balance(uid: int, amount: float):
    ensure_user(uid)
    db.execute("UPDATE users SET balance=balance+? WHERE id=?", (amount, uid))
    db.commit()


# ─────────────────────── Поставщик номеров ───────────────────────
class ProviderError(Exception):
    """Ошибка поставщика. code — ответ API: NO_NUMBERS, NO_BALANCE, BAD_KEY и т.д."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class Provider:
    """Интерфейс поставщика. Базовый класс = «не подключён» (бот показывает «в настройке»)."""

    def __init__(self, api_key: str = ""):
        self.api_key = api_key

    async def services(self) -> list[dict]:           # [{code, name}]
        raise NotImplementedError

    async def service_name(self, code: str) -> str:
        return code

    async def countries(self, svc: str) -> list[dict]:  # [{code, name, flag, price, count}]
        raise NotImplementedError

    async def buy(self, svc: str, cc: str) -> dict:    # {"id", "number"}
        raise NotImplementedError

    async def get_code(self, order_id: str) -> str | None:
        raise NotImplementedError

    async def finish(self, order_id: str):
        raise NotImplementedError

    async def cancel(self, order_id: str):
        raise NotImplementedError

    async def balance(self) -> float:
        raise NotImplementedError

    async def close(self):
        """Закрыть соединения при остановке бота."""


POPULAR_NAMES = {"tg": "Telegram", "wa": "WhatsApp", "go": "Google", "vk": "VK",
                 "ig": "Instagram", "fb": "Facebook", "tw": "Twitter", "ds": "Discord",
                 "am": "Amazon", "ya": "Yandex", "ub": "Uber", "ok": "OK.ru",
                 "vi": "Viber", "mm": "Microsoft", "ot": "Any other"}
POPULAR_ORDER = list(POPULAR_NAMES)

_FLAG_FIX = {"usa": "US", "england": "GB", "south korea": "KR", "north korea": "KP",
             "czech": "CZ", "vietnam": "VN", "laos": "LA", "syria": "SY", "bolivia": "BO",
             "venezuela": "VE", "tanzania": "TZ", "moldova": "MD", "russia": "RU",
             "iran": "IR", "palestine": "PS", "macedonia": "MK", "brunei": "BN",
             "cote d'ivoire": "CI", "ivory coast": "CI", "dr congo": "CD", "congo": "CG",
             "kyrgyzstan": "KG", "hong kong": "HK", "taiwan": "TW", "turkey": "TR"}


@functools.lru_cache(maxsize=512)
def flag_emoji(eng: str) -> str:
    """Флаг по английскому названию страны; 🌍, если не нашли."""
    key = (eng or "").strip().lower()
    if not key:
        return "🌍"
    iso = _FLAG_FIX.get(key)
    if not iso:
        try:
            import pycountry
            try:
                iso = pycountry.countries.lookup(eng).alpha_2
            except LookupError:
                iso = pycountry.countries.search_fuzzy(eng)[0].alpha_2
        except Exception:
            iso = None
    if not iso or len(iso) != 2:
        return "🌍"
    return "".join(chr(0x1F1E6 + ord(c) - 65) for c in iso.upper())


class GreedyProvider(Provider):
    """Greedy SMS: GET {PROVIDER_URL}?api_key=..&action=..  (протокол как у SMS-Activate)."""

    def __init__(self, api_key: str, url: str = PROVIDER_URL):
        super().__init__(api_key)
        self.url = url
        self._session: aiohttp.ClientSession | None = None
        self._cache: dict[str, tuple[float, object]] = {}

    async def _call(self, action: str, **params) -> str:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20))
        q = {"api_key": self.api_key, "action": action, **params}
        async with self._session.get(self.url, params=q) as r:
            return (await r.text()).strip()

    async def _json(self, action: str, **params):
        text = await self._call(action, **params)
        try:
            return json.loads(text)
        except ValueError:
            raise ProviderError(text.split(":")[0][:40] or "EMPTY_RESPONSE")

    async def _cached(self, key: str, ttl: int, loader):
        hit = self._cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        value = await loader()
        self._cache[key] = (time.time(), value)
        return value

    # ---- справочники ----
    async def services(self) -> list[dict]:
        return await self._cached("services", 3600, self._load_services)

    async def _load_services(self) -> list[dict]:
        items: list[dict] = []
        try:
            data = await self._json("getServicesList")
            raw = data.get("services") if isinstance(data, dict) and "services" in data else data
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if k == "status":
                        continue
                    name = v.get("name") if isinstance(v, dict) else str(v)
                    items.append({"code": str(k), "name": name or str(k)})
            elif isinstance(raw, list):
                for x in raw:
                    if isinstance(x, dict) and x.get("code"):
                        items.append({"code": str(x["code"]), "name": x.get("name") or str(x["code"])})
        except Exception as e:
            print(f"[provider] getServicesList: {e!r}")
        if not items:
            items = [{"code": c, "name": n} for c, n in POPULAR_NAMES.items()]
        rank = {c: i for i, c in enumerate(POPULAR_ORDER)}
        items.sort(key=lambda x: (rank.get(x["code"], 999), x["name"].lower()))
        return items

    async def service_name(self, code: str) -> str:
        try:
            for s in await self.services():
                if s["code"] == code:
                    return s["name"]
        except Exception:
            pass
        return POPULAR_NAMES.get(code, code)

    async def _country_names(self) -> dict[str, tuple[str, str]]:
        async def load():
            try:
                data = await self._json("getCountries")
            except Exception as e:
                print(f"[provider] getCountries: {e!r}")
                return {}
            if isinstance(data, dict) and "countries" in data:
                data = data["countries"]
            if isinstance(data, dict):
                items = list(data.values())
            elif isinstance(data, list):
                items = data
            else:
                items = []
            out = {}
            for v in items:
                if not isinstance(v, dict) or v.get("id") is None:
                    continue
                title = v.get("title") if isinstance(v.get("title"), dict) else {}
                eng = v.get("eng") or title.get("eng") or ""
                rus = v.get("rus") or title.get("rus") or eng or f"#{v['id']}"
                out[str(v["id"])] = (rus, eng)
            return out
        return await self._cached("country_names", 3600, load)

    # ---- цены и остатки ----
    async def countries(self, svc: str) -> list[dict]:
        names = await self._country_names()
        prices = await self._cached(f"prices:{svc}", 45,
                                    lambda: self._json("getPrices", service=svc))
        out = []
        for cid, per_service in (prices or {}).items():
            info = per_service.get(svc) if isinstance(per_service, dict) else None
            if not isinstance(info, dict):
                continue
            try:
                cost = float(info.get("cost"))
                count = int(info.get("count") or 0)
            except (TypeError, ValueError):
                continue
            if count <= 0 or cost <= 0:
                continue
            rus, eng = names.get(str(cid), (f"#{cid}", ""))
            out.append(dict(code=str(cid), name=rus, flag=flag_emoji(eng), price=cost, count=count))
        return out

    # ---- заказ ----
    async def buy(self, svc: str, cc: str) -> dict:
        text = await self._call("getNumber", service=svc, country=cc)
        if text.startswith("ACCESS_NUMBER"):
            parts = text.split(":")
            if len(parts) >= 3 and parts[1] and parts[2]:
                return {"id": parts[1], "number": "+" + parts[2].lstrip("+")}
        raise ProviderError(text.split(":")[0][:40] or "EMPTY_RESPONSE")

    async def get_code(self, order_id: str) -> str | None:
        text = await self._call("getStatus", id=order_id)
        if text.startswith("STATUS_OK"):
            return text.split(":", 1)[1].strip() if ":" in text else None
        if text.startswith("STATUS_CANCEL"):
            raise ProviderError("STATUS_CANCEL")
        return None

    async def finish(self, order_id: str):
        await self._call("setStatus", id=order_id, status=6)

    async def cancel(self, order_id: str):
        text = await self._call("setStatus", id=order_id, status=8)
        if text and not text.startswith("ACCESS_CANCEL"):
            raise ProviderError(text.split(":")[0][:40])

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()

    async def balance(self) -> float:
        text = await self._call("getBalance")
        if text.startswith("ACCESS_BALANCE"):
            return float(text.split(":")[1])
        raise ProviderError(text.split(":")[0][:40] or "EMPTY_RESPONSE")


# Реальный поставщик подключается, если задан PROVIDER_API_KEY
provider: Provider = GreedyProvider(PROVIDER_API_KEY) if PROVIDER_API_KEY else Provider()


def is_configured() -> bool:
    """True, когда подключён реальный поставщик номеров."""
    return type(provider) is not Provider


_r = db.execute("SELECT value FROM settings WHERE key='markup'").fetchone()
if _r:
    MARKUP = float(_r[0])  # наценка, сохранённая из админ-панели


def price_of(p: float) -> float:
    return round(p * MARKUP, 2)
      
