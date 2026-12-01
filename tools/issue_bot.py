#!/usr/bin/env python3
"""Добавление записей через форму issue на GitHub.

  issue_bot.py forms [--check] [--root .]   сгенерировать (или проверить) формы .github/ISSUE_TEMPLATE/*.yml
  issue_bot.py run --event FILE --out DIR   обработать событие GitHub Actions (issues.opened или issue_comment.created)

Формы:
  * Новое интервью или комментарий в СМИ (текстовое) -> _data/media.yml
  * Новое интервью или комментарий в СМИ (видео)     -> _data/media.yml (YouTube + Odysee)
  * Новая публикация                                 -> _data/publications.yml
  * Новый проект                                     -> _data/projects.yml + _data/i18n.yml
"""
import argparse
import html
import io
import json
import os
import re
import sys
import types
import urllib.parse
import urllib.request
from contextlib import redirect_stdout

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import add_item as T  # noqa: E402
import archive_data as A  # noqa: E402

F_SECTION = "Раздел"
F_NEWSEC = "Название нового раздела"
F_LEVEL = "Уровень нового раздела"
F_AFTER = "Вставить новый раздел после"
AUTO_SECTION = "🤖 Авто по URL (или новый раздел в поле ниже)"
NEW_SECTION = "➕ Новый раздел (название — в поле ниже)"
LEVELS = {"основной (заголовок 1-го уровня)": 1, "подраздел (2-го уровня)": 2}
AFTER_FROM_END = {"media": 0, "publications": 0}
F_TITLE = "Название материала"
F_URL = "Адрес материала (URL)"
F_MARK = "Метка (как в текущем списке)"
F_LINKS = "Дополнительные ссылки"
F_ARCHIVE = "Сохранить в Wayback Machine"
F_ARCHIVE_IS = "Ссылка на archive.today (необязательно)"
F_ODYSEE = "Резервная копия на Odysee (URL)"
YES, NO = "Да", "Нет"
NO_MARK = "без метки"
MARK_SEP = " — "
NO_RESPONSE = "_No response_"

# Поля формы «Новый проект»
F_PROJ_GROUP = "Раздел страницы проектов"
F_PROJ_POS = "Позиция в разделе"
F_PROJ_TITLE = "Название проекта"
F_PROJ_DESC = "Описание проекта"
F_PROJ_URL = "Ссылка или путь на сайте (необязательно)"
F_PROJ_IMG = "Картинка или логотип (необязательно)"
F_PROJ_IMG_STYLE = "Стиль картинки"
F_PROJ_ALT = "Подпись к картинке (для скринридеров, необязательно)"
F_PROJ_ID = "ID проекта (необязательно)"
PROJ_GROUPS = {
    "Основной список": "main",
    "Электроника и открытый код": "hardware",
}
PROJ_POS = {"В конец списка": "end", "В начало списка": "start"}
PROJ_IMG_STYLES = {
    "Фото / сглаженный скриншот (как БелАЭС, badge154)": "photo",
    "Пиксель-арт (как Flipper Zero)": "pixel",
    "Логотип слева (только для основного списка, как LAB-66 / REBIS)": "logo",
}
PROJECTS_FILE = "_data/projects.yml"
I18N_FILE = "_data/i18n.yml"
LANG_ORDER = ("en", "ru", "be", "pl")
ML_LINE = re.compile(r"^(en|ru|be|pl)\s*=\s*(.+)$", re.I)
PROJ_ID_OK = re.compile(r"^[a-z0-9][a-z0-9_-]{0,48}$")

FORMS = {
    "media_text": {
        "file": "new-interview-text.yml",
        "data": "media",
        "name": "Новое интервью или комментарий в СМИ (текстовое)",
        "prefix": "[Интервью · текст] ",
        "label": "new-interview",
    },
    "media_video": {
        "file": "new-interview-video.yml",
        "data": "media",
        "name": "Новое интервью или комментарий в СМИ (видео)",
        "prefix": "[Интервью · видео] ",
        "label": "new-interview",
    },
    "publications": {
        "file": "new-publication.yml",
        "data": "publications",
        "name": "Новая публикация",
        "prefix": "[Публикация] ",
        "label": "new-publication",
    },
    "projects": {
        "file": "new-project.yml",
        "data": "projects",
        "name": "Новый проект",
        "prefix": "[Проект] ",
        "label": "new-project",
    },
}
LEGACY_FORMS = (os.path.join(".github", "ISSUE_TEMPLATE", "new-interview.yml"),)

ODYSEE_URL = re.compile(r"https://odysee\.com/[^\s<>\"'\[\]{}|\\^`]+")
ODYSEE_FIELD_OK = re.compile(r"^https://odysee\.com/[^\s<>\"'\[\]{}|\\^`]+$")
ARCHIVE_URL = re.compile(
    r"https?://(?:www\.)?archive\.(?:is|ph|today|md|fo|li|vn)/"
    r"(?:[A-Za-z0-9]{3,12}(?![.\w/-])|\d{4}\.\d{2}\.\d{2}-\d{6}/[^\s<>\"'\[\]{}|\\^`]+)"
)
URL_OK = re.compile(r"^https?://[^\s<>\"'\[\]{}|\\^`]+$")
LINK_URL_OK = re.compile(r"^(https?://[^\s<>\"'\[\]{}|\\^`]+|/_posts/files/[^\s<>\"'\[\]{}|\\^`]+)$")
LABEL_OK = re.compile(r"^[A-Za-z0-9А-Яа-яЁёІіЎў .\-_()]{1,30}$")
RETRY_CMD = re.compile(r"^\s*/?(?:retry|rerun|повтор)\b", re.I)

CHANNELS_FILE = "_data/channels.yml"
CHANNELS_HEADER = "# Соответствие YouTube-каналов разделам (заполняется автоматически tools/issue_bot.py).\n"

SHARED_HOSTS = {
    "youtube.com", "m.youtube.com", "youtu.be",
    "t.me", "telegram.me",
    "medium.com", "substack.com", "patreon.com", "reddit.com", "pikabu.ru", "habr.com",
    "odysee.com", "vimeo.com", "dailymotion.com", "twitch.tv",
    "archive.org", "web.archive.org", "archive.is", "archive.ph", "archive.today",
    "facebook.com", "m.facebook.com", "fb.watch", "instagram.com", "twitter.com", "x.com", "tiktok.com",
    "vk.com", "ok.ru",
    "soundcloud.com", "podcasts.apple.com", "open.spotify.com", "spotify.com",
    "podcasts.google.com", "music.yandex.ru", "castbox.fm", "anchor.fm", "podcasters.spotify.com",
    "github.com",
}

TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo", "ж": "zh", "з": "z",
    "и": "i", "й": "y", "і": "i", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p",
    "р": "r", "с": "s", "т": "t", "у": "u", "ў": "u", "ф": "f", "х": "h", "ц": "ts", "ч": "ch",
    "ш": "sh", "щ": "sch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    "ą": "a", "ć": "c", "ę": "e", "ł": "l", "ń": "n", "ó": "o", "ś": "s", "ź": "z", "ż": "z",
}


# ------------------------------------------------------------------ формы
def section_titles(root, key):
    with open(os.path.join(root, T.DATA[key]), encoding="utf-8") as f:
        d = yaml.safe_load(f)
    titles = [s["title"] for s in d["sections"]]
    if len(set(titles)) != len(titles):
        raise SystemExit("в %s есть одинаковые названия разделов: форма их не примет" % T.DATA[key])
    return titles


def load_marks(root):
    with open(os.path.join(root, "_data", "marks.yml"), encoding="utf-8") as f:
        marks = yaml.safe_load(f)
    if tuple(m["code"] for m in marks) != A.MARK_CODES:
        raise SystemExit("_data/marks.yml и MARK_CODES в tools/archive_data.py расходятся")
    return marks


def mark_options(marks):
    return [NO_MARK] + ["%s%s%s" % (m["code"], MARK_SEP, m["name"]) for m in marks]


def build_project_form():
    cfg = FORMS["projects"]
    body = [
        {"type": "markdown", "attributes": {
            "value": "Поле **Add a title** выше менять не нужно — оставьте `[Проект]` как есть, бот сам переименует задачу.\n\n"
                     "Текстовые поля поддерживают два режима: **просто текст** (подставится на все 4 языка) "
                     "или **по строкам** `en=...`, `ru=...`, `be=...`, `pl=...`."}},
        {"type": "dropdown", "id": "group", "attributes": {
            "label": F_PROJ_GROUP,
            "options": list(PROJ_GROUPS), "default": 0}},
        {"type": "dropdown", "id": "position", "attributes": {
            "label": F_PROJ_POS, "options": list(PROJ_POS), "default": 0}},
        {"type": "textarea", "id": "project_title", "attributes": {
            "label": F_PROJ_TITLE,
            "description": "Одна строка или строками en=..., ru=..., be=..., pl=...",
            "placeholder": "ThinkPad X220 — restoration and mods"},
         "validations": {"required": True}},
        {"type": "textarea", "id": "project_desc", "attributes": {
            "label": F_PROJ_DESC,
            "description": "Краткое описание (один абзац или строками en=..., ru=..., be=..., pl=...). Ссылки: [текст](https://...) или <a href='...'>текст</a>."},
         "validations": {"required": True}},
        {"type": "input", "id": "project_url", "attributes": {
            "label": F_PROJ_URL,
            "description": "Внешний адрес (https://...), путь от корня (/stat/...) или local:путь (с префиксом языка). Можно оставить пустым.",
            "placeholder": "https://... или /stat/..."}},
        {"type": "input", "id": "project_img", "attributes": {
            "label": F_PROJ_IMG,
            "description": "Сначала загрузите файл в images/projects/ и укажите путь /images/projects/файл.jpg (для логотипа слева можно https://...).",
            "placeholder": "/images/projects/..."}},
        {"type": "dropdown", "id": "project_img_style", "attributes": {
            "label": F_PROJ_IMG_STYLE,
            "options": list(PROJ_IMG_STYLES), "default": 0}},
        {"type": "textarea", "id": "project_alt", "attributes": {
            "label": F_PROJ_ALT,
            "description": "Только если указан скриншот/фото; если пусто — возьмёт название проекта."}},
        {"type": "input", "id": "project_id", "attributes": {
            "label": F_PROJ_ID,
            "description": "Латинский slug без пробелов для ключей i18n (например x220). Если пусто — сгенерируется сам."}},
        {"type": "dropdown", "id": "wayback", "attributes": {
            "label": F_ARCHIVE, "options": [YES, NO], "default": 0}},
    ]
    return {"name": cfg["name"], "description": "Добавить проект на страницу /projects/",
            "title": cfg["prefix"], "labels": [cfg["label"]], "body": body}


def build_form(form_key, titles, marks):
    if form_key == "projects":
        return build_project_form()
    cfg = FORMS[form_key]
    data_key = cfg["data"]
    if form_key == "media_video":
        sec_desc = "Оставьте «Авто по URL» для запомненных YouTube-каналов, выберите раздел из списка или заполните поле ниже."
        url_desc = "Ссылка на видео (YouTube, Vimeo, Odysee и др.)."
        url_ph = "https://www.youtube.com/watch?v=..."
        links_desc = "По одной на строку: ПОДПИСЬ=АДРЕС, например AUDIO=/_posts/files/файл.mp3 или RU=https://… (необязательно)"
    elif form_key == "media_text":
        sec_desc = "Оставьте «Авто по URL» для известных СМИ, выберите раздел из списка или заполните поле ниже."
        url_desc = "Ссылка на статью или текстовое интервью."
        url_ph = "https://"
        links_desc = "По одной на строку: ПОДПИСЬ=АДРЕС, например RU=https://… или AUDIO=/_posts/files/файл.mp3 (необязательно)"
    else:
        sec_desc = "Оставьте «Авто по URL» для известных площадок, выберите раздел из списка или заполните поле ниже."
        url_desc = "Ссылка на публикацию."
        url_ph = "https://"
        links_desc = "По одной на строку: ПОДПИСЬ=АДРЕС, например RU=https://… или AUDIO=/_posts/files/файл.mp3 (необязательно)"

    body = [
        {"type": "markdown", "attributes": {
            "value": "Поле **Add a title** выше менять не нужно — оставьте `%s` как есть, бот сам переименует задачу." % cfg["prefix"].strip()}},
        {"type": "dropdown", "id": "section", "attributes": {
            "label": F_SECTION,
            "description": sec_desc,
            "options": [AUTO_SECTION, NEW_SECTION] + titles,
            "default": 0}},
        {"type": "input", "id": "new_section", "attributes": {
            "label": F_NEWSEC,
            "description": "Заполните, только если площадки/рубрики ещё нет в списке (выпадающий список выше можно не переключать)."}},
        {"type": "input", "id": "material_title", "attributes": {
            "label": F_TITLE,
            "description": "На языке оригинала, как в источнике. Если оставить пустым — бот попробует прочитать заголовок со страницы."}},
        {"type": "input", "id": "url", "attributes": {
            "label": F_URL, "description": url_desc, "placeholder": url_ph},
         "validations": {"required": True}},
    ]
    if data_key == "publications":
        body.append({"type": "dropdown", "id": "mark", "attributes": {
            "label": F_MARK, "description": "Где опубликован текст; на странице метка стоит перед названием.",
            "options": mark_options(marks), "default": 0}})
    if form_key == "media_video":
        body.append({"type": "input", "id": "odysee", "attributes": {
            "label": F_ODYSEE,
            "description": "Свой ролик на Odysee как резервная ссылка, если видео пропадёт с YouTube (необязательно).",
            "placeholder": "https://odysee.com/…"}})
    body += [
        {"type": "input", "id": "archive_is", "attributes": {
            "label": F_ARCHIVE_IS,
            "description": "Если уже сохранили страницу в archive.today — вставьте короткую ссылку, задача закроется сразу.",
            "placeholder": "https://archive.is/…"}},
        {"type": "textarea", "id": "links", "attributes": {
            "label": F_LINKS, "description": links_desc}},
        {"type": "dropdown", "id": "wayback", "attributes": {
            "label": F_ARCHIVE, "options": [YES, NO], "default": 0}},
    ]
    default_after = max(0, len(titles) - 1 - AFTER_FROM_END[data_key])
    body.append({"type": "markdown", "attributes": {
        "value": "**Параметры нового раздела** (заполняются при необходимости, по умолчанию встанет в конец)."}})
    if data_key == "publications":
        body.append({"type": "dropdown", "id": "level", "attributes": {
            "label": F_LEVEL, "options": list(LEVELS), "default": 1}})
    body.append({"type": "dropdown", "id": "after", "attributes": {
        "label": F_AFTER, "description": "Новый раздел встанет сразу после выбранного.",
        "options": titles, "default": default_after}})
    return {"name": cfg["name"], "description": "Добавить запись на страницу",
            "title": cfg["prefix"], "labels": [cfg["label"]], "body": body}


def dump_form(form):
    return yaml.safe_dump(form, allow_unicode=True, sort_keys=False, width=10 ** 9)


def all_forms(root):
    out = {}
    marks = load_marks(root)
    cache = {}
    for fk, cfg in FORMS.items():
        dk = cfg["data"]
        if dk == "projects":
            form = build_project_form()
        else:
            if dk not in cache:
                cache[dk] = section_titles(root, dk)
            form = build_form(fk, cache[dk], marks)
        out[os.path.join(".github", "ISSUE_TEMPLATE", cfg["file"])] = dump_form(form)
    out[os.path.join(".github", "ISSUE_TEMPLATE", "config.yml")] = "blank_issues_enabled: false\n"
    return out


def cmd_forms(a):
    bad = False
    for rel, text in all_forms(a.root).items():
        path = os.path.join(a.root, rel)
        if a.check:
            cur = open(path, encoding="utf-8").read() if os.path.exists(path) else None
            print("%-48s %s" % (rel, "актуальна" if cur == text else "УСТАРЕЛА (перегенерируйте: forms)"))
            bad |= cur != text
        else:
            A.write(path, text)
            print("записано", rel)
    for rel in LEGACY_FORMS:
        path = os.path.join(a.root, rel)
        if os.path.exists(path):
            if a.check:
                print("%-48s УСТАРЕЛА (лишний файл, перегенерируйте: forms)" % rel)
                bad = True
            else:
                os.remove(path)
                print("удалено", rel)
    sys.exit(1 if bad else 0)


# ------------------------------------------------------------ разбор задачи
def parse_body(body):
    """Тело задачи из формы GitHub: блоки «### Поле» + значение. -> dict поле → текст ('' если не заполнено)."""
    fields, cur, buf = {}, None, []
    for line in (body or "").replace("\r\n", "\n").split("\n"):
        if line.startswith("### "):
            if cur is not None:
                fields[cur] = "\n".join(buf).strip()
            cur, buf = line[4:].strip(), []
        elif cur is not None:
            buf.append(line)
    if cur is not None:
        fields[cur] = "\n".join(buf).strip()
    return {k: ("" if v == NO_RESPONSE else v) for k, v in fields.items()}


def balanced(s, a, b):
    n = 0
    for ch in s:
        n += (ch == a) - (ch == b)
        if n < 0:
            return False
    return n == 0


def clean_matched_url(u):
    u = u.rstrip(".,;:!?")
    while u.endswith(")") and u.count(")") > u.count("("):
        u = u[:-1].rstrip(".,;:!?")
    return u


def extract_archive_url(text):
    for m in ARCHIVE_URL.finditer(text or ""):
        u = clean_matched_url(m.group(0))
        if "run=1" not in u and balanced(u, "(", ")"):
            return u
    return None


def extract_odysee_url(text):
    m = ODYSEE_URL.search(text or "")
    if not m:
        return None
    u = clean_matched_url(m.group(0))
    return u if balanced(u, "(", ")") else None


def norm_host(url):
    h = urllib.parse.urlsplit(url).netloc.lower().split(":")[0]
    return h[4:] if h.startswith("www.") else h


def is_youtube(url):
    return norm_host(url) in ("youtube.com", "m.youtube.com", "youtu.be")


def norm_channel(url):
    return (url or "").strip().rstrip("/").lower()


def load_channels(root):
    path = os.path.join(root, CHANNELS_FILE)
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def record_youtube_channel(root, key, yt_meta, section):
    ch = norm_channel((yt_meta or {}).get("author_url"))
    if not ch:
        return
    data = load_channels(root)
    by_key = dict(data.get(key) or {})
    cur = by_key.get(ch)
    secs = list(cur) if isinstance(cur, list) else ([cur] if cur else [])
    if section not in secs:
        secs.append(section)
    by_key[ch] = secs[0] if len(secs) == 1 else secs
    data[key] = by_key
    text = CHANNELS_HEADER + yaml.dump(data, Dumper=yaml.SafeDumper, allow_unicode=True,
                                       sort_keys=True, width=10 ** 9, default_flow_style=False)
    A.write(os.path.join(root, CHANNELS_FILE), text)


def fetch_youtube_oembed(url, opener=None, timeout=10):
    op = opener or urllib.request.build_opener()
    req = urllib.request.Request(
        "https://www.youtube.com/oembed?url=%s&format=json" % urllib.parse.quote(url, safe=""),
        headers={"User-Agent": "Mozilla/5.0 (steanlab-site-src)"})
    data = json.load(op.open(req, timeout=timeout))
    t = re.sub(r"\s+", " ", (data.get("title") or "")).strip()[:400]
    return {"title": t or None, "author_url": data.get("author_url") or "", "author_name": data.get("author_name") or ""}


def infer_section_by_url(root, key, url, yt_meta=None):
    if is_youtube(url):
        ch = norm_channel((yt_meta or {}).get("author_url"))
        if not ch:
            return None
        val = (load_channels(root).get(key) or {}).get(ch)
        if isinstance(val, str):
            return val
        if isinstance(val, list) and len(val) == 1:
            return val[0]
        return None
    host = norm_host(url)
    if not host or host in SHARED_HOSTS:
        return None
    with open(os.path.join(root, T.DATA[key]), encoding="utf-8") as f:
        d = yaml.safe_load(f)
    hits = set()
    for s in d["sections"]:
        for e in s["entries"]:
            u = e.get("url")
            if u and norm_host(u) == host:
                hits.add(s["title"])
    return next(iter(hits)) if len(hits) == 1 else None


def fetch_page_title(url, opener=None, timeout=10):
    if is_youtube(url):
        return (fetch_youtube_oembed(url, opener=opener, timeout=timeout) or {}).get("title")
    op = opener or urllib.request.build_opener()
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (compatible; steanlab-archive-bot/1.0)",
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
    })
    resp = op.open(req, timeout=timeout)
    raw = resp.read(262144)
    ctype = resp.headers.get("Content-Type", "")
    m = re.search(r'charset=["\']?([\w\-]+)', ctype, re.I)
    enc = m.group(1) if m else "utf-8"
    try:
        text = raw.decode(enc, errors="replace")
    except LookupError:
        text = raw.decode("utf-8", errors="replace")
    for pat in (
        r'<meta[^>]+(?:property|name)\s*=\s*["\'](?:og:title|twitter:title)["\'][^>]+content\s*=\s*["\'](.*?)["\']',
        r'<meta[^>]+content\s*=\s*["\'](.*?)["\'][^>]+(?:property|name)\s*=\s*["\'](?:og:title|twitter:title)["\']',
        r"<title[^>]*>(.*?)</title>",
    ):
        mm = re.search(pat, text, re.I | re.S)
        if mm:
            t = re.sub(r"\s+", " ", html.unescape(mm.group(1))).strip()
            if t:
                return t[:400]
    return None


def validate_section_title(t):
    t = " ".join((t or "").split())
    if not t or len(t) > 200:
        raise ValueError("название нового раздела должно быть одной строкой до 200 символов")
    if t.startswith("#") or not balanced(t, "[", "]"):
        raise ValueError("название раздела не должно начинаться с «#» и содержать незакрытые скобки")
    return t


def validate(f, root=None):
    title, url = (f.get(F_TITLE) or "").strip(), (f.get(F_URL) or "").strip()
    if not title or "\n" in title or len(title) > 400:
        raise ValueError("название должно быть одной строкой до 400 символов")
    if not balanced(title, "[", "]"):
        raise ValueError("в названии не закрыта квадратная скобка")
    if not URL_OK.match(url) or len(url) > 2000 or not balanced(url, "(", ")"):
        raise ValueError("адрес должен начинаться с http:// или https://, без пробелов и с парными скобками")
    links = []
    for line in f.get(F_LINKS, "").split("\n"):
        line = line.strip()
        if not line:
            continue
        label, _, lurl = line.partition("=")
        label, lurl = label.strip(), lurl.strip()
        if not LABEL_OK.match(label) or not LINK_URL_OK.match(lurl) or not balanced(lurl, "(", ")"):
            raise ValueError("дополнительная ссылка не разобрана: «%s» (нужно ПОДПИСЬ=АДРЕС)" % line[:80])
        if lurl.startswith("/_posts/files/"):
            if ".." in lurl.split("/"):
                raise ValueError("некорректный путь к файлу: «%s»" % lurl[:80])
            if root is not None and not os.path.isfile(os.path.join(root, lurl.lstrip("/"))):
                raise ValueError("файл «%s» не найден в _posts/files/ — загрузите его без пробелов в имени и ответьте `/retry`" % lurl)
        links.append("%s=%s" % (label, lurl))
    odysee = f.get(F_ODYSEE, "").strip()
    if odysee:
        if not ODYSEE_FIELD_OK.match(odysee) or len(odysee) > 2000 or not balanced(odysee, "(", ")"):
            raise ValueError("ссылка на Odysee должна начинаться с https://odysee.com/ и не содержать пробелов")
        links.append("ODYSEE=" + odysee)
    arch_is = f.get(F_ARCHIVE_IS, "").strip()
    if arch_is:
        parsed_arch = extract_archive_url(arch_is)
        if not parsed_arch or parsed_arch != arch_is:
            raise ValueError("ссылка на archive.today должна вести на готовый снимок (например https://archive.is/AbCdE)")
        links.append("ARCHIVE.IS=" + parsed_arch)
    return title, url, links


def find_form_key(root, f, labels, issue_title=""):
    if F_PROJ_DESC in f and F_PROJ_TITLE in f:
        return "projects"
    if F_ODYSEE in f:
        return "media_video"
    if F_MARK in f or F_LEVEL in f:
        return "publications"
    for fk, cfg in FORMS.items():
        if (issue_title or "").startswith(cfg["prefix"].rstrip()):
            return fk
    for fk, cfg in FORMS.items():
        if cfg["label"] in labels:
            return fk
    if F_SECTION in f and F_URL in f:
        sec = f.get(F_SECTION, "")
        after = f.get(F_AFTER, "")
        for dk, fk in (("publications", "publications"), ("media", "media_text")):
            titles = section_titles(root, dk)
            if sec in titles or after in titles:
                return fk
        return "media_text"
    raise ValueError("не удалось определить тип формы (раздел «%s»)" % f.get(F_SECTION, ""))


def find_kind(root, f, labels, issue_title=""):
    return FORMS[find_form_key(root, f, labels, issue_title)]["data"]


def resolve_section(root, key, f, url, yt_meta=None):
    raw_sec = f.get(F_SECTION, "").strip()
    raw_new = " ".join(f.get(F_NEWSEC, "").split())
    titles = section_titles(root, key)
    ci = {s.casefold(): s for s in titles}
    if raw_new:
        if raw_new.casefold() in ci:
            raise ValueError("раздел «%s» уже существует (очистите поле «Новый раздел» и выберите его из списка)" % ci[raw_new.casefold()])
        section = validate_section_title(raw_new)
        level = LEVELS.get(f.get(F_LEVEL, ""), 1) if key == "publications" else 1
        after = f.get(F_AFTER) or None
        return True, section, level, after
    if raw_sec == NEW_SECTION:
        raise ValueError("выбран пункт «Новый раздел», но не заполнено поле «%s»" % F_NEWSEC)
    if raw_sec in ("", AUTO_SECTION):
        guessed = infer_section_by_url(root, key, url, yt_meta=yt_meta)
        if not guessed:
            raise ValueError("не удалось автоматически определить раздел по адресу «%s» — выберите раздел или укажите новый" % url)
        return False, guessed, 1, None
    return False, raw_sec, 1, None


# ------------------------------------------------------------------ проекты
def leading_comments(path):
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.startswith("#"):
                out.append(line)
            else:
                break
    return "".join(out)


def md_links_to_html(s):
    return re.sub(
        r"\[([^\[\]]+)\]\(((?:https?://|/)[^\s()]+)\)",
        lambda m: "<a href='%s'>%s</a>" % (m.group(2).replace("'", "%27"), m.group(1)),
        s,
    )


def parse_ml(raw, field_name, required=True, max_len=1500, html_links=False):
    text = (raw or "").strip()
    if not text:
        if required:
            raise ValueError("поле «%s» не заполнено" % field_name)
        return None
    conv = md_links_to_html if html_links else (lambda s: s)
    lines = [l.strip() for l in text.replace("\r\n", "\n").split("\n") if l.strip()]
    if lines and all(ML_LINE.match(l) for l in lines):
        out = {}
        for l in lines:
            m = ML_LINE.match(l)
            lang = m.group(1).lower()
            val = " ".join(m.group(2).split())
            if len(val) > max_len:
                raise ValueError("значение в поле «%s» (%s) слишком длинное" % (field_name, lang))
            out[lang] = val
        base = out.get("en") or next(iter(out.values()))
        return {k: conv(out.get(k, base)) for k in LANG_ORDER}
    val = conv(" ".join(text.split()))
    if len(val) > max_len:
        raise ValueError("значение в поле «%s» слишком длинное" % field_name)
    return {k: val for k in LANG_ORDER}


def slugify_project(text, used_keys):
    s = "".join(TRANSLIT.get(ch, ch) for ch in (text or "").lower())
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")[:28].strip("_") or "item"
    cand, n = s, 2
    while ("proj_%s_title" % cand) in used_keys or ("proj_%s_text" % cand) in used_keys or ("proj_%s_shot" % cand) in used_keys:
        cand = "%s_%d" % (s[:24], n)
        n += 1
    return cand


def check_local_path(root, p):
    clean = p.split("#", 1)[0].split("?", 1)[0]
    rel = clean.lstrip("/")
    if not rel or ".." in rel.split("/") or re.search(r"\s", clean):
        raise ValueError("некорректный внутренний путь сайта: «%s»" % p[:80])
    base = rel.rstrip("/")
    candidates = [
        os.path.join(root, base),
        os.path.join(root, base + ".md"),
        os.path.join(root, base + ".html"),
        os.path.join(root, base, "index.html"),
        os.path.join(root, base, "index.md"),
    ]
    if not any(os.path.exists(c) for c in candidates):
        raise ValueError("путь «%s» не найден в репозитории" % p)


def validate_project_url(raw, root):
    t = (raw or "").strip()
    if not t:
        return None
    if t.startswith(("http://", "https://")):
        if not URL_OK.match(t) or len(t) > 2000 or not balanced(t, "(", ")"):
            raise ValueError("некорректная внешняя ссылка проекта: «%s»" % t[:80])
        return {"url": t, "external": True}
    if t.startswith("local:"):
        sub = t[6:].strip().lstrip("/")
        if not sub:
            raise ValueError("после `local:` должен идти путь, например `local:about/#publications`")
        check_local_path(root, "/" + sub)
        return {"url": sub, "local": True}
    if t.startswith("/"):
        check_local_path(root, t)
        return {"url": t}
    raise ValueError("адрес проекта должен начинаться с `https://`, с `/` или с `local:`")


def validate_project_img(raw_img, style_label, group, root):
    img = (raw_img or "").strip()
    if not img:
        return None
    style = PROJ_IMG_STYLES.get(style_label or "", "photo")
    if img.startswith("/"):
        if ".." in img.split("/") or re.search(r"\s", img):
            raise ValueError("некорректный путь к картинке: «%s»" % img[:80])
        if not os.path.isfile(os.path.join(root, img.lstrip("/"))):
            raise ValueError("картинка «%s» не найдена в репозитории — сначала загрузите её (например, в images/projects/) и ответьте `/retry`" % img)
    elif img.startswith(("http://", "https://")):
        if not URL_OK.match(img) or len(img) > 2000 or not balanced(img, "(", ")"):
            raise ValueError("некорректный URL картинки: «%s»" % img[:80])
        if style != "logo":
            raise ValueError("внешний URL картинки поддерживается только для стиля «Логотип слева»; скриншот нужно загрузить в images/projects/")
    else:
        raise ValueError("путь к картинке должен начинаться с `/` (например `/images/projects/pic.jpg`) или `https://`")

    if style == "logo":
        if group == "hardware":
            raise ValueError("в разделе «Электроника и открытый код» поддерживается только скриншот/фото, а не логотип слева")
        return {"kind": "image", "val": img}
    return {"kind": "shot", "val": img, "photo": style == "photo"}


def handle_project_issue(ev, root, wayback):
    r = Result()
    f = parse_body(ev["issue"].get("body"))
    try:
        group = PROJ_GROUPS.get(f.get(F_PROJ_GROUP, ""), "main")
        pos = PROJ_POS.get(f.get(F_PROJ_POS, ""), "end")
        title_ml = parse_ml(f.get(F_PROJ_TITLE), F_PROJ_TITLE, required=True, max_len=240)
        desc_ml = parse_ml(f.get(F_PROJ_DESC), F_PROJ_DESC, required=True, max_len=1500, html_links=True)
        url_info = validate_project_url(f.get(F_PROJ_URL), root)
        img_info = validate_project_img(f.get(F_PROJ_IMG), f.get(F_PROJ_IMG_STYLE), group, root)
        alt_ml = parse_ml(f.get(F_PROJ_ALT), F_PROJ_ALT, required=False, max_len=300) if (img_info and img_info["kind"] == "shot") else None

        proj_path = os.path.join(root, PROJECTS_FILE)
        i18n_path = os.path.join(root, I18N_FILE)
        projects = yaml.safe_load(open(proj_path, encoding="utf-8")) or []
        i18n = yaml.safe_load(open(i18n_path, encoding="utf-8")) or {}
        used_keys = set().union(*(set(i18n.get(l) or {}) for l in LANG_ORDER))

        raw_id = (f.get(F_PROJ_ID) or "").strip().lower()
        if raw_id:
            if not PROJ_ID_OK.match(raw_id):
                raise ValueError("ID проекта должен состоять из латиницы, цифр, «-» или «_»")
            if any(("proj_%s_%s" % (raw_id, sfx)) in used_keys for sfx in ("title", "text", "shot")):
                raise ValueError("ключи `proj_%s_*` уже заняты в _data/i18n.yml" % raw_id)
            slug = raw_id
        else:
            slug = slugify_project(title_ml["en"], used_keys)

        if url_info:
            new_u = url_info["url"]
            for p in projects:
                u = p.get("url")
                if not u:
                    continue
                if u == new_u or (u.startswith("http") and new_u.startswith("http") and T.url_key(u) == T.url_key(new_u)):
                    raise ValueError("проект с таким адресом уже существует: " + new_u)

        t_key = "proj_%s_title" % slug
        d_key = "proj_%s_text" % slug
        entry = {"title_key": t_key, "text_key": d_key}
        if group == "hardware":
            entry["group"] = "hardware"
        if url_info:
            if url_info.get("external"):
                entry["external"] = True
            if url_info.get("local"):
                entry["local"] = True
            entry["url"] = url_info["url"]

        for l in LANG_ORDER:
            i18n.setdefault(l, {})[t_key] = title_ml[l]
            i18n[l][d_key] = desc_ml[l]

        if img_info:
            if img_info["kind"] == "image":
                entry["image"] = img_info["val"]
            else:
                s_key = "proj_%s_shot" % slug
                alt = alt_ml or title_ml
                for l in LANG_ORDER:
                    i18n[l][s_key] = alt[l]
                if img_info["photo"]:
                    entry["shot_photo" if group == "hardware" else "shot_smooth"] = True
                entry["shot"] = img_info["val"]
                entry["shot_alt_key"] = s_key

        hw_idx = next((i for i, x in enumerate(projects) if x.get("group") == "hardware"), len(projects))
        if group == "main":
            projects.insert(0 if pos == "start" else hw_idx, entry)
        else:
            if pos == "start":
                projects.insert(hw_idx, entry)
            else:
                projects.append(entry)

        note = ""
        if url_info and url_info.get("external") and f.get(F_ARCHIVE, YES) == YES:
            try:
                snap = wayback(url_info["url"], access=os.environ.get("IA_ACCESS_KEY"), secret=os.environ.get("IA_SECRET_KEY"))
                note = "Wayback Machine (ссылка проекта): %s" % snap
            except Exception as e:
                note = "Wayback Machine: сохранить внешнюю ссылку не удалось (%s)." % str(e)[:200]

        proj_text = leading_comments(proj_path) + yaml.dump(projects, Dumper=yaml.SafeDumper, allow_unicode=True,
                                                            sort_keys=False, width=10 ** 9, default_flow_style=False)
        i18n_text = leading_comments(i18n_path) + yaml.dump(i18n, Dumper=yaml.SafeDumper, allow_unicode=True,
                                                            sort_keys=False, width=10 ** 9, default_flow_style=False)
        A.write(proj_path, proj_text)
        A.write(i18n_path, i18n_text)
    except (ValueError, SystemExit) as e:
        r.comment = "Проект не добавлен: %s\n\nИсправьте описание задачи и ответьте `/retry` (или создайте новую)." % (str(e).split("\n")[0])
        return r

    r.changed = True
    r.close = True
    r.issue_title = format_issue_title(FORMS["projects"]["prefix"], "hardware" if group == "hardware" else "основной", title_ml["en"])
    r.commit = "Добавлен проект: %s (_data/projects.yml)" % title_ml["en"][:80]
    lines = ["Проект `%s` (`%s`) добавлен в `_data/projects.yml` и `_data/i18n.yml`." % (slug, title_ml["en"])]
    if note:
        lines.append(note)
    lines.append("Задача закрыта.")
    r.comment = "\n\n".join(lines)
    return r


# ------------------------------------------------------------------ события
class Result:
    def __init__(self):
        self.changed = False
        self.close = False
        self.forms_changed = False
        self.comment = ""
        self.commit = ""
        self.issue_title = ""


def format_issue_title(prefix, section, title):
    raw = "%s%s — %s" % (prefix, section, title)
    return raw if len(raw) <= 250 else raw[:249] + "…"


def handle_issue(ev, root, wayback, fetch_title=fetch_page_title):
    r = Result()
    issue = ev["issue"]
    f = parse_body(issue.get("body"))
    if F_PROJ_DESC in f and F_PROJ_TITLE in f:
        return handle_project_issue(ev, root, wayback)
    if F_SECTION not in f or F_URL not in f:
        return r                                   # не наша форма
    labels = [l["name"] for l in issue.get("labels", [])]
    try:
        fk = find_form_key(root, f, labels, issue.get("title", ""))
        key = FORMS[fk]["data"]
        url = (f.get(F_URL) or "").strip()
        yt_meta = None
        if URL_OK.match(url) and is_youtube(url) and fetch_title is fetch_page_title:
            try:
                yt_meta = fetch_youtube_oembed(url)
            except Exception:
                yt_meta = None
        if not f.get(F_TITLE, "").strip() and URL_OK.match(url):
            if yt_meta and yt_meta.get("title"):
                auto_title = yt_meta["title"]
            else:
                try:
                    auto_title = fetch_title(url)
                except Exception:
                    auto_title = None
            if not auto_title:
                raise ValueError("не удалось автоматически получить заголовок страницы — укажите «%s» в описании и ответьте `/retry`" % F_TITLE)
            f = dict(f)
            f[F_TITLE] = auto_title
        title, url, links = validate(f, root=root)
        mark = f.get(F_MARK, "")
        mark = "" if mark in ("", NO_MARK) else mark.split(MARK_SEP)[0].strip()
        is_new, section, level, after = resolve_section(root, key, f, url, yt_meta=yt_meta)
        has_arch_is = any(x.startswith("ARCHIVE.IS=") for x in links)
        has_odysee = any(x.startswith("ODYSEE=") for x in links)
        extra = list(links)
        note = ""
        if f.get(F_ARCHIVE, YES) == YES:
            try:
                snap = wayback(url, access=os.environ.get("IA_ACCESS_KEY"), secret=os.environ.get("IA_SECRET_KEY"))
                extra.insert(0, "WEBARCHIVE=" + snap)
                note = "Wayback Machine: %s" % snap
            except Exception as e:                  # запись не теряем, даже если архив не сохранился
                note = "Wayback Machine: сохранить не удалось (%s). Запись добавлена без ссылки WEBARCHIVE." % str(e)[:200]
        a = types.SimpleNamespace(data=key, root=root, section=section, title=title, url=url,
                                  mark=mark or None, archive=False, link=extra, dry_run=False,
                                  new_section=is_new, level=level, after=after)
        buf = io.StringIO()
        with redirect_stdout(buf):
            T.cmd_add(a, wayback=wayback)
        if yt_meta:
            record_youtube_channel(root, key, yt_meta, section)
    except (ValueError, SystemExit) as e:
        r.comment = "Запись не добавлена: %s\n\nИсправьте описание задачи и ответьте `/retry` (или создайте новую)." % (str(e).split("\n")[0])
        return r
    r.changed = True
    r.close = has_arch_is
    r.forms_changed = is_new
    r.issue_title = format_issue_title(FORMS[fk]["prefix"], section, title)
    r.commit = "Добавлено: %s (%s)" % (title[:80], T.DATA[key])
    lines = [
        "Запись добавлена в `%s`, %s «%s» (`%s`)." % (T.DATA[key], "новый раздел" if is_new else "раздел", section, title),
        note,
    ]
    if has_arch_is:
        lines += ["", "Ссылка ARCHIVE.IS уже указана, задача закрыта."]
    else:
        lines += [
            "",
            "archive.today (официального API нет, нужен один клик): [сохранить страницу](%s)." % T.archive_today_link(url),
            "Когда снимок будет готов, ответьте в этой задаче комментарием с адресом (например `https://archive.is/AbCdE`) — "
            "ссылка ARCHIVE.IS добавится к записи, а задача закроется.",
        ]
        if fk == "media_video" and not has_odysee:
            lines.append("Резервную копию на Odysee можно добавить позже: ответьте комментарием с адресом `https://odysee.com/…`.")
    r.comment = "\n".join(lines).strip()
    return r


def handle_comment(ev, root, wayback=T.save_wayback, fetch_title=fetch_page_title):
    r = Result()
    issue, comment = ev["issue"], ev["comment"]
    f = parse_body(issue.get("body"))
    text = comment.get("body", "")
    if RETRY_CMD.match(text):
        return handle_issue(ev, root, wayback, fetch_title=fetch_title)
    if F_SECTION not in f or F_URL not in f:
        return r
    arch = extract_archive_url(text)
    od = extract_odysee_url(text)
    if not arch and not od:
        return r
    labels = [l["name"] for l in issue.get("labels", [])]
    try:
        key = find_kind(root, f, labels, issue.get("title", ""))
        url = (f.get(F_URL) or "").strip()
        if not URL_OK.match(url) or len(url) > 2000 or not balanced(url, "(", ")"):
            raise ValueError("адрес материала в задаче некорректен")
        new_links = []
        if arch:
            new_links.append("ARCHIVE.IS=" + arch)
        if od:
            new_links.append("ODYSEE=" + od)
        a = types.SimpleNamespace(data=key, root=root, url=url, link=new_links, dry_run=False)
        with redirect_stdout(io.StringIO()):
            T.cmd_attach(a)
    except (ValueError, SystemExit) as e:
        r.comment = "Ссылка не добавлена: %s" % str(e).split("\n")[0]
        return r
    r.changed = True
    r.close = bool(arch)
    added_names = [x.split("=", 1)[0] for x in new_links]
    r.commit = "Добавлена ссылка %s (%s)" % ("+".join(added_names), T.DATA[key])
    r.comment = "Ссылка %s добавлена к записи.%s" % (" и ".join(added_names), " Задача закрыта." if r.close else "")
    return r


def cmd_run(a, wayback=T.save_wayback, fetch_title=fetch_page_title):
    ev = json.load(open(a.event, encoding="utf-8"))
    owner = os.environ.get("REPO_OWNER", "")
    sender = (ev.get("sender") or {}).get("login", "")
    author = (ev.get("comment") or ev.get("issue") or {}).get("user", {}).get("login", "")
    if not owner or sender != owner or author != owner:
        print("событие не от владельца репозитория, пропуск")
        r = Result()
    elif "comment" in ev:
        r = handle_comment(ev, a.root, wayback=wayback, fetch_title=fetch_title)
    elif ev.get("action") == "opened" and "issue" in ev:
        r = handle_issue(ev, a.root, wayback, fetch_title=fetch_title)
    else:
        r = Result()
    os.makedirs(a.out, exist_ok=True)
    A.write(os.path.join(a.out, "comment.md"), r.comment + ("\n" if r.comment else ""))
    A.write(os.path.join(a.out, "commit.txt"), r.commit + "\n")
    A.write(os.path.join(a.out, "issue_title.txt"), r.issue_title + ("\n" if r.issue_title else ""))
    lines = "changed=%s\nclose=%s\nforms_changed=%s\nhas_comment=%s\nhas_issue_title=%s\n" % (
        str(r.changed).lower(), str(r.close).lower(), str(r.forms_changed).lower(),
        str(bool(r.comment)).lower(), str(bool(r.issue_title)).lower())
    gh = os.environ.get("GITHUB_OUTPUT")
    if gh:
        with open(gh, "a", encoding="utf-8") as fh:
            fh.write(lines)
    print(lines, end="")
    return r


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("forms")
    f.add_argument("--root", default=".")
    f.add_argument("--check", action="store_true")
    r = sub.add_parser("run")
    r.add_argument("--event", required=True)
    r.add_argument("--root", default=".")
    r.add_argument("--out", required=True)
    a = p.parse_args(argv)
    cmd_forms(a) if a.cmd == "forms" else cmd_run(a)


if __name__ == "__main__":
    main()
