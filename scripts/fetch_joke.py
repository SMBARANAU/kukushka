#!/usr/bin/env python3
"""Кукушка: находит анекдот в интернете для каждого часа и кладёт его в данные сайта.

Запускается из GitHub Actions четыре раза в час. За один запуск закрывает все пустые
часовые слоты — от последнего опубликованного до трёх часов вперёд, — так что
пропущенный запуск не оставляет дыр: следующий их дозаполнит. В обычном режиме это
один новый анекдот в час.

Только стандартная библиотека Python, никаких зависимостей.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import html
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.request
from email.utils import format_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = Path(os.environ.get("KUKUSHKA_SITE", ROOT / "site"))
DATA = SITE / "data"
DAYS = DATA / "days"

MSK = dt.timezone(dt.timedelta(hours=3))
HOUR = dt.timedelta(hours=1)
LATEST_COUNT = 50      # сколько последних листков отдаём сайту одним файлом
CATCHUP_SLOTS = 30     # на сколько часов назад дозаполняем пропуски
LOOKAHEAD_HOURS = 3    # запас вперёд: GitHub может задержать или пропустить запуск,
                       # а сайт открывает листок только когда наступит его час
FEED_COUNT = 30
REQUEST_PAUSE = 1.0    # секунды между запросами к чужим сайтам

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/126.0 Safari/537.36")


# ---------------------------------------------------------------- сеть

def http_get(url: str, timeout: int = 25) -> tuple[str, str]:
    """Возвращает (текст страницы, итоговый адрес после редиректов)."""
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.5",
    })
    for attempt in (1, 2, 3):      # соединение иногда рвётся — пробуем до трёх раз
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read(3_000_000)
                declared = resp.headers.get_content_charset()
                final = resp.geturl()
            break
        except urllib.error.HTTPError:
            raise                  # сайт ответил отказом — повтор не поможет
        except (urllib.error.URLError, OSError):
            if attempt == 3:
                raise
            time.sleep(2 * attempt)
    guesses = [declared] if declared else []
    m = re.search(rb"(?:charset|encoding)=[\"']?([\w-]+)", raw[:4000], re.I)
    if m:
        guesses.append(m.group(1).decode("ascii", "ignore"))
    guesses += ["utf-8", "cp1251"]
    for enc in guesses:
        try:
            return raw.decode(enc), final
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", "replace"), final


# ---------------------------------------------------------------- текст

_BR = re.compile(r"<\s*br\s*/?\s*>|</p\s*>\s*<p[^>]*>", re.I)
_TAG = re.compile(r"<[^>]+>")


def clean(fragment: str) -> str:
    """HTML-фрагмент -> аккуратный текст: строки диалога, длинные тире, без мусора."""
    text = _BR.sub("\n", fragment)
    text = _TAG.sub("", text)
    text = html.unescape(text)
    text = text.replace("\xa0", " ").replace("​", "").replace("\r", "")
    text = re.sub(r"\[/?[a-z]{1,10}\]", "", text)          # остатки разметки вида [indent]
    lines = []
    for line in text.split("\n"):
        line = re.sub(r"[ \t]+", " ", line).strip()
        if not line:
            continue
        line = re.sub(r"^[-–—]\s*", "— ", line)          # реплика диалога
        line = re.sub(r"\s[-–]\s", " — ", line)           # тире внутри фразы
        line = re.sub(r":-\s*(?=[А-ЯЁа-яё])", ": — ", line)
        line = re.sub(r"(?<=[0-9A-Za-zА-ЯЁа-яё])—(?=[A-Za-zА-ЯЁа-яё])", "-", line)  # «такой—то»
        line = re.sub(r"\s+([,.!?;])", r"\1", line)        # пробел перед знаком
        line = re.sub(r"\.{4,}", "...", line)
        line = _WORD.sub(_fix_lookalikes, line)
        # строка оборвана посреди фразы и продолжается со строчной буквы или цифры —
        # это перенос из вёрстки, а не новая реплика
        if (lines and re.match(r"[0-9a-zа-яё]", line)
                and re.search(r"[0-9a-zа-яё,]$", lines[-1], re.I)):
            lines[-1] += " " + line
        else:
            lines.append(line)
    if lines and re.search(r"[0-9a-zа-яё]$", lines[-1], re.I):
        lines[-1] += "."
    return "\n".join(lines)


# В старых текстах русские буквы часто набраны похожими латинскими («Hу», «коpабль»).
_LOOKALIKES = str.maketrans("AaBCcEeHKMOoPpTXxy", "АаВСсЕеНКМОоРрТХху")
_WORD = re.compile(r"[A-Za-zА-ЯЁа-яё]+")


def _fix_lookalikes(match: re.Match) -> str:
    word = match.group(0)
    latin = [ch for ch in word if ch.isascii()]
    if latin and len(latin) < len(word) and all(ch in "AaBCcEeHKMOoPpTXxy" for ch in latin):
        return word.translate(_LOOKALIKES)
    return word


def fingerprint(text: str) -> str:
    """Отпечаток для поиска повторов: только буквы и цифры, без регистра."""
    core = re.sub(r"[^0-9a-zа-я]", "", text.lower().replace("ё", "е"))
    return hashlib.sha1(core.encode("utf-8")).hexdigest()[:16]


# Сайт открыт всем, поэтому берём только безобидный юмор: без мата, пошлости,
# политики, национальных и религиозных тем. Фильтр намеренно строгий — лучше
# пропустить хороший анекдот, чем показать сомнительный.
_MASKED = re.compile(r"[а-я][@#*$][а-я@#*$]|(?<![а-я0-9])[@#*$][а-я]{2}")
_STOP = re.compile(
    r"(?<![а-я])(?:"
    # мат и грубости
    r"ху[йеяюи]|хер|пизд|пезд|еб[аеиоулнтыс]|бля|муда|муди|мудо|сук[аиу]|сучк|сучар"
    r"|говн|дерьм|жоп|срат|срал|сру[тн]|ссат|ссы[тш]|дроч|шлюх|пидор|пидар"
    r"|педик|педер|гомик|ге[йяеи](?![а-я])|геев|лесби|трах|минет|отсос|сперм|член"
    r"|вагин|пенис|оргазм|мастурб|эрекц|импотен|презерват|секс|гандон|залуп"
    r"|манд[аеу](?![а-я])|целк|сиськ|сись|титьк|онани|порн|анальн|интим|голый|голая"
    r"|голую|голые|раздев|раздет|разделась|разделся|любовни|бордел|проститу"
    r"|стриптиз|виагр|неудовлетвор|в постел|девствен|хрен|охрен|нафея|бабы|баба"
    r"|срет|срем|срешь|насра|обосра|засра|высра|пука|перд|портит воздух|задниц|глист"
    r"|обдела|любовны|утех|беремен"
    # политика и война
    r"|путин|медведев|лукашенк|зеленск|навальн|президент|депутат|госдум|правительств"
    r"|министр|губернатор|чиновник|единорос|оппозиц|митинг|омон|фсб|кгб|кремл|выборы"
    r"|выборах|санкци|спецопераци|мобилизац|войн|фронт|украин|хохл|хохол|бандер"
    r"|москал|кацап|нато|байден|трамп|обам|сталин|ленин|брежнев|гитлер|фашис|нацис"
    r"|террор|политик|власт|госуда|росси|беларус|белорус|америк|сша|рубл[ья] пада"
    r"|собянин|мишустин|шойгу|лавров|песков|володин|матвиенко|жириновск|зюганов"
    r"|кадыров|пригожин|макрон|меркель|эрдоган|администрац|мэр(?![а-я])|мэра|мэру"
    r"|мэром|мэри[яию]|глав[аыеу] района|гимн(?!аз|аст)|бюджет|взятк|коррупц|арест"
    r"|тюрьм|тюрем|зек(?![а-я])|зеки|зеков|зэк|судь[яиюе]|суд(?![а-я])|суде(?![а-я])"
    r"|подсудим|обвиняем|приговор|казн|палач|полиц|закон(?!ч)"
    # национальные и религиозные темы
    r"|жид(?![кч])|хач(?![а-я])|хачик|чурк|чурок|негр(?![оа]м)|нигер|ниггер|чукч|евре"
    r"|рабинович|абрам|изя(?![а-я])|цыган|грузин|армян|кавказ|таджик|узбек"
    r"|гастарбайт|чечен|азербайдж|молдаван|эстон|аллах|мусульман|ислам|коран|иисус"
    r"|христ|библи[яиюе](?![а-я])|библейск|раввин|синагог|мечеть|мечети|поп |батюшк"
    # тяжёлые темы
    r"|наркот|наркоман|героин|кокаин|суицид|самоуб|повеси|изнасил|насилов|педофил"
    r"|инвалид|даун|аутист|онколог|холокост|концлагер|геноцид|расстрел|труп|морг"
    r"|убил|убий|убива|зарез|застрел|задуш|расчлен|маньяк|умер|умир|смерт|скончал"
    r"|осталось жить|покойн|похорон|кладбищ|гроб|жертвопринош|электрическ[а-я]* стул"
    r"|психушк|психбольн|дурдом|сумасшедш"
    r")"
    r"|(?:за|у|вы|на|по|про|съ|разъ|отъ|подъ|объ|до|пере)еб"
)


def acceptable(text: str) -> bool:
    n = len(text)
    if n < 30 or n > 650 or text.count("\n") > 11:
        return False
    low = text.lower().replace("ё", "е")
    if "http" in low or "www." in low:
        return False
    cyr = sum("а" <= ch <= "я" for ch in low)
    if cyr < n * 0.55:
        return False
    return not (_MASKED.search(low) or _STOP.search(low))


# ---------------------------------------------------------------- источники
# Каждый источник — функция без аргументов, которая один раз ходит на сайт и
# возвращает список (текст, ссылка). Ошибки сети ловит вызывающий код.

def src_anekdotme():
    page, _ = http_get("https://anekdotme.ru/random")
    out = []
    for m in re.finditer(
            r'<a class="number" href="(https://anekdotme\.ru/anekdot/get_\d+)">'
            r'.*?<div class="anekdot_text">(.*?)</div>', page, re.S):
        out.append((clean(m.group(2)), m.group(1)))
    return out


_NEKDO_SKIP = {"vulgar", "censure", "policy", "prezidenty", "deputaty", "gosduma",
               "vlast", "national", "religion", "narkomani", "prostitutki",
               "rossiya", "amerika", "novosti", "army"}


def src_nekdo():
    page, _ = http_get("https://nekdo.ru/random/")
    cats = {}
    for m in re.finditer(r'id="like_(\d+)".*?<div class="cat">(.*?)</div>', page, re.S):
        cats[m.group(1)] = set(re.findall(r'href="/([a-z]+)/"', m.group(2)))
    out = []
    for m in re.finditer(r'<div class="text" id="(\d+)">(.*?)</div>', page, re.S):
        if cats.get(m.group(1), set()) & _NEKDO_SKIP:
            continue
        out.append((clean(m.group(2)), "https://nekdo.ru/"))
    return out


_ANEKDOTY_SKIP = re.compile(
    r"poshl|cherniy|evre|armyan|gruzin|gastarb|geev|gitler|invalid|manyak|boga|ad$"
    r"|chukch|negr|politik|putin|seks|nacional|religi|smert|narko|voyn|armi")


def src_anekdoty():
    page, _ = http_get("https://anekdoty.ru/")
    topics = [u for u in set(re.findall(r'href="(https://anekdoty\.ru/pro-[a-z0-9\-]+/)"', page))
              if not _ANEKDOTY_SKIP.search(u)]
    pages = [page]
    if topics:                                   # случайная тема — чтобы не ходить по кругу
        time.sleep(REQUEST_PAUSE)
        try:
            pages.append(http_get(random.choice(topics))[0])
        except (urllib.error.URLError, OSError):
            pass
    out = []
    for p in pages:
        for m in re.finditer(
                r'<li id="\d+" class="[^"]*"><div class="holder"><div class="holder-body">'
                r'<p>(.*?)</p></div>', p, re.S):
            out.append((clean(m.group(1)), "https://anekdoty.ru/"))
    return out


def parse_rss(xml: str, fallback_link: str, host: str):
    out = []
    for item in re.findall(r"<item\b.*?</item>", xml, re.S):
        d = re.search(r"<description>\s*(.*?)\s*</description>", item, re.S)
        if not d:
            continue
        body = d.group(1)
        cdata = re.fullmatch(r"<!\[CDATA\[(.*?)\]\]>", body, re.S)
        body = cdata.group(1) if cdata else html.unescape(body)
        link = re.search(r"<link>\s*(https?://[^\s<]+)\s*</link>", item)
        url = link.group(1) if link and host in link.group(1) else fallback_link
        out.append((clean(body), url))
    return out


def src_anekdotru():
    xml, _ = http_get("https://www.anekdot.ru/rss/export_j.xml")
    return parse_rss(xml, "https://www.anekdot.ru/", "anekdot.ru")


def src_baneks():
    page, final = http_get("https://baneks.ru/random")
    m = re.search(r"<article>\s*<h2>[^<]*</h2>\s*<p>(.*?)</p>\s*</article>", page, re.S)
    url = final if re.fullmatch(r"https://baneks\.ru/\d+", final) else "https://baneks.ru/"
    return [(clean(m.group(1)), url)] if m else []


# (название для подписи, функция, сколько раз за запуск можно сходить на сайт)
SOURCES = [
    ("anekdot.ru", src_anekdotru, 1),
    ("nekdo.ru", src_nekdo, 5),
    ("anekdotme.ru", src_anekdotme, 5),
    ("anekdoty.ru", src_anekdoty, 4),
    ("baneks.ru", src_baneks, 6),
]


class Finder:
    """Достаёт из источников по одному подходящему анекдоту, не повторяясь."""

    def __init__(self, seen: set[str]):
        self.seen = seen
        self.buffers = {name: [] for name, _, _ in SOURCES}
        self.budget = {name: limit for name, _, limit in SOURCES}
        self.log: list[str] = []

    def _refill(self, name, func):
        if self.budget[name] <= 0:
            return
        self.budget[name] -= 1
        try:
            found = func()
        except (urllib.error.URLError, OSError, ValueError) as err:
            self.log.append(f"{name}: недоступен ({err.__class__.__name__}: {err})")
            self.budget[name] = 0          # в этом запуске больше не пробуем
            return
        finally:
            time.sleep(REQUEST_PAUSE)
        good = [(t, u) for t, u in found if acceptable(t) and fingerprint(t) not in self.seen]
        self.log.append(f"{name}: получено {len(found)}, подходит {len(good)}")
        random.shuffle(good)
        self.buffers[name].extend(good)

    def next(self, turn: int):
        """turn сдвигает порядок обхода, чтобы источники чередовались час от часа."""
        order = SOURCES[turn % len(SOURCES):] + SOURCES[:turn % len(SOURCES)]
        for name, func, _ in order:
            buf = self.buffers[name]
            if not buf:
                self._refill(name, func)
            while buf:
                text, url = buf.pop()
                fp = fingerprint(text)
                if fp in self.seen:
                    continue
                self.seen.add(fp)
                return {"text": text, "source": name, "url": url}
        return None


# ---------------------------------------------------------------- данные

def iso(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: str) -> dt.datetime:
    return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)


def load_days() -> dict[str, list[dict]]:
    days = {}
    for path in sorted(DAYS.glob("*.json")):
        doc = json.loads(path.read_text("utf-8"))
        days[doc["date"]] = doc["jokes"]
    return days


def write_json(path: Path, doc) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", "utf-8")


def site_url() -> str:
    explicit = os.environ.get("KUKUSHKA_URL")
    if explicit:
        return explicit.rstrip("/") + "/"
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" in repo:
        owner, name = repo.split("/", 1)
        return f"https://{owner.lower()}.github.io/{name}/"
    return "http://localhost/"


def write_feed(jokes: list[dict], now: dt.datetime) -> None:
    base = site_url()
    items = []
    for j in jokes[:FEED_COUNT]:
        slot = parse_iso(j["slot"])
        title = slot.astimezone(MSK).strftime("Листок на %H:00, %d.%m.%Y")
        body = html.escape(j["text"]).replace("\n", "<br>")
        items.append(
            "<item>"
            f"<title>{html.escape(title)}</title>"
            f"<link>{base}#{j['id']}</link>"
            f"<guid isPermaLink=\"false\">kukushka-{j['id']}</guid>"
            f"<pubDate>{format_datetime(slot)}</pubDate>"
            f"<description><![CDATA[{body}]]></description>"
            "</item>")
    xml = ('<?xml version="1.0" encoding="utf-8"?>\n<rss version="2.0"><channel>'
           "<title>Кукушка — анекдот каждый час</title>"
           f"<link>{base}</link>"
           "<description>Отрывной календарь анекдотов: новый листок каждый час.</description>"
           "<language>ru</language>"
           f"<lastBuildDate>{format_datetime(now)}</lastBuildDate>"
           + "".join(items) + "</channel></rss>\n")
    (SITE / "feed.xml").write_text(xml, "utf-8")


def main() -> int:
    now = dt.datetime.now(dt.timezone.utc)
    upcoming = now.replace(minute=0, second=0, microsecond=0) + HOUR * LOOKAHEAD_HOURS
    days = load_days()
    everything = [j for jokes in days.values() for j in jokes]
    have = {j["slot"] for j in everything}

    if everything:
        start = max(parse_iso(min(have)), upcoming - HOUR * (CATCHUP_SLOTS - 1))
    else:   # самый первый запуск: наполняем сегодняшний день с полуночи по Москве
        start = now.astimezone(MSK).replace(hour=0, minute=0, second=0, microsecond=0)
        start = start.astimezone(dt.timezone.utc)

    wanted = []
    slot = start
    while slot <= upcoming:
        if iso(slot) not in have:
            wanted.append(slot)
        slot += HOUR

    # Перепроверка: если фильтр стал строже, недавние листки, которые его больше
    # не проходят, заменяются новыми (листок остаётся на месте, пока замены нет).
    window = upcoming - HOUR * (CATCHUP_SLOTS - 1)
    stale = [j for j in everything
             if parse_iso(j["slot"]) >= window and not acceptable(j["text"])]

    added, replaced = [], []
    if wanted or stale:
        finder = Finder({fingerprint(j["text"]) for j in everything})
        for slot in wanted:
            local = slot.astimezone(MSK)
            joke = finder.next(turn=int(slot.timestamp() // 3600))
            if joke is None:
                print(f"! {local:%d.%m %H:00} мск — анекдот не найден")
                continue
            joke = {"id": local.strftime("%Y%m%d%H"), "slot": iso(slot), **joke, "found": iso(now)}
            days.setdefault(local.strftime("%Y-%m-%d"), []).append(joke)
            added.append(joke)
            print(f"+ {local:%d.%m %H:00} мск — {joke['source']} ({len(joke['text'])} зн.)")
        for old in stale:
            slot = parse_iso(old["slot"])
            fresh = finder.next(turn=int(slot.timestamp() // 3600))
            if fresh is None:
                print(f"! {slot.astimezone(MSK):%d.%m %H:00} мск — замена не найдена")
                continue
            old.update(fresh, found=iso(now))
            replaced.append(old)
            print(f"~ {slot.astimezone(MSK):%d.%m %H:00} мск — заменён, {old['source']}")
        for line in finder.log:
            print("  ", line)

    touched = added + replaced
    for date in {parse_iso(j["slot"]).astimezone(MSK).strftime("%Y-%m-%d") for j in touched}:
        days[date].sort(key=lambda j: j["slot"])
        write_json(DAYS / f"{date}.json", {"date": date, "jokes": days[date]})

    everything = sorted((j for jokes in days.values() for j in jokes),
                        key=lambda j: j["slot"], reverse=True)
    if touched or not (DATA / "latest.json").exists():
        write_json(DATA / "latest.json", {
            "updated": iso(now),
            "total": len(everything),
            "since": min(days) if days else None,
            "days": {date: len(days[date]) for date in sorted(days)},
            "jokes": everything[:LATEST_COUNT],
        })
    if touched:
        write_feed([j for j in everything if parse_iso(j["slot"]) <= now], now)

    hours = ", ".join(parse_iso(j["slot"]).astimezone(MSK).strftime("%H:00") for j in added[-6:])
    parts = ([f"Листки на {hours} мск"] if added else []) + \
            ([f"Заменено листков после перепроверки: {len(replaced)}"] if replaced else [])
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(f"changed={'true' if touched else 'false'}\nmessage={'. '.join(parts)}\n")

    print(f"Нужно было листков: {len(wanted)}, добавлено: {len(added)}, "
          f"заменено: {len(replaced)}, всего: {len(everything)}")
    if wanted and not added:
        print("Ни один источник не дал подходящего анекдота — следующий запуск попробует снова.")
    # Тревога (упавший запуск) — только когда запас кончился: нет листка на ближайший час.
    next_hour = iso(now.replace(minute=0, second=0, microsecond=0) + HOUR)
    if next_hour not in {j["slot"] for j in everything}:
        print("Запас исчерпан: листка на ближайший час нет.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
