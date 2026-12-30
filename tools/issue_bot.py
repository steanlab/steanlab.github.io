#!/usr/bin/env python3
"""Добавление записей через форму issue на GitHub.

  issue_bot.py forms [--check] [--root .]   сгенерировать (или проверить) формы .github/ISSUE_TEMPLATE/*.yml
  issue_bot.py run --event FILE --out DIR   обработать событие GitHub Actions (issues.opened или issue_comment.created)

Формы:
  * Новое интервью или комментарий в СМИ (текстовое) -> _data/media.yml
  * Новое интервью или комментарий в СМИ (видео)     -> _data/media.yml (YouTube + Odysee)
  * Новая публикация                                 -> _data/publications.yml
  * Пакетное добавление                              -> _data/media.yml или _data/publications.yml
  * Новый проект                                     -> _data/projects.yml + _data/i18n.yml
  * Изменить или удалить проект                      -> _data/projects.yml + _data/i18n.yml
  * Изменить или удалить интервью/публикацию         -> _data/media.yml / _data/publications.yml
Комментарий `/delete` (или `/удалить`) в исходной задаче интервью или публикации тоже удаляет эту запись.
Картинку проекта можно просто перетащить в поле формы: бот сохранит её в images/projects/.
"""
import argparse
import copy
import html
import io
import json
import os
import re
import struct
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

# Поля формы «Пакетное добавление»
F_BATCH_KIND = "Куда добавлять"
F_BATCH_ITEMS = "Список ссылок (по одной на строку)"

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
# Поля формы «Изменить или удалить проект»
F_EDIT_PROJECT = "Какой проект"
F_EDIT_ACTION = "Действие"
ACT_EDIT = "Изменить (пустые поля остаются как есть)"
ACT_DELETE = "Удалить проект"
E_TITLE = "Новое название (необязательно)"
E_DESC = "Новое описание (необязательно)"
E_URL = "Новая ссылка или путь (необязательно, «-» убирает ссылку)"
E_IMG = "Новая картинка или логотип (необязательно, «-» убирает картинку)"
E_IMG_STYLE = "Стиль новой картинки"
E_ALT = "Новая подпись к картинке (необязательно)"
F_CONFIRM = "Подтверждение удаления"
CONFIRM_TEXT = "Да, удалить (отметка нужна только для действия «Удалить»)"
PROJECT_PLACEHOLDER = "— выберите проект —"
BUILD_NOTE = ("\n\nПосле отправки бот обработает задачу примерно за минуту, а сайт обновится ещё через 1–2 минуты. "
              "Результат придёт комментарием в этой задаче.")
# Поля формы «Изменить или удалить интервью/публикацию»
F_EE_KIND = "Что править"
KIND_MEDIA = "Интервью / комментарий в СМИ"
KIND_PUB = "Публикация"
F_EE_URL = "Адрес записи (как сейчас на сайте)"
F_EE_ACTION = "Что сделать с записью"
ACT_EE_EDIT = "Изменить (пустые поля остаются как есть)"
ACT_EE_DELETE = "Удалить запись"
F_EE_TITLE = "Новое название записи (необязательно)"
F_EE_NEWURL = "Новый адрес записи (необязательно)"
F_EE_SECTION = "Перенести в раздел (необязательно)"
F_EE_MARK = "Метка (только для публикаций)"
MARK_KEEP = "не менять"
MARK_REMOVE = "убрать метку"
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
    "batch": {
        "file": "new-batch.yml",
        "data": "media",
        "name": "Пакетное добавление",
        "prefix": "[Пакет] ",
        "label": "new-batch",
    },
    "projects": {
        "file": "new-project.yml",
        "data": "projects",
        "name": "Новый проект",
        "prefix": "[Проект] ",
        "label": "new-project",
    },
}
FORMS["entry_edit"] = {
    "file": "edit-entry.yml",
    "data": "media",
    "name": "Изменить или удалить интервью/публикацию",
    "prefix": "[Запись · правка] ",
    "label": "edit-entry",
}
FORMS["project_edit"] = {
    "file": "edit-project.yml",
    "data": "projects",
    "name": "Изменить или удалить проект",
    "prefix": "[Проект · правка] ",
    "label": "edit-project",
}
LEGACY_FORMS = (os.path.join(".github", "ISSUE_TEMPLATE", "new-interview.yml"),)

ODYSEE_URL = re.compile(r"https://odysee\.com/[^\s<>\"'\[\]{}|\\^`]+")
ODYSEE_FIELD_OK = re.compile(r"^https://odysee\.com/[^\s<>\"'\[\]{}|\\^`]+$")
ARCHIVE_URL = re.compile(
    r"https?://(?:www\.)?archive\.(?:is|ph|today|md|fo|li|vn)/"
    r"(?:[A-Za-z0-9]{3,12}(?![.\w/-])|\d{4}\.\d{2}\.\d{2}-\d{6}/[^\s<>\"'\[\]{}|\\^`]+)"
)
WEBARCHIVE_URL = re.compile(r"https?://web\.archive\.org/web/(?:\d{1,14}|[a-zA-Z0-9_]+)/https?://[^\s<>\"'\[\]{}|\\^`]+")
URL_OK = re.compile(r"^https?://[^\s<>\"'\[\]{}|\\^`]+$")
LINK_URL_OK = re.compile(r"^(https?://[^\s<>\"'\[\]{}|\\^`]+|/_posts/files/[^\s<>\"'\[\]{}|\\^`]+)$")
LABEL_OK = re.compile(r"^[A-Za-z0-9А-Яа-яЁёІіЎў .\-_()]{1,30}$")
RETRY_CMD = re.compile(r"^\s*/?(?:retry|rerun|повтор)\b", re.I)
DELETE_CMD = re.compile(r"^\s*/?(?:delete|remove|удалить)\b", re.I)
TRACKING_PARAMS = {"fbclid", "gclid", "yclid", "mc_cid", "mc_eid"}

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


def build_batch_form(root):
    cfg = FORMS["batch"]
    marks = load_marks(root)
    body = [
        {"type": "markdown", "attributes": {
            "value": "Поле **Add a title** выше менять не нужно — оставьте `%s` как есть, бот сам переименует задачу.\n\n"
                     "Вставьте по одной записи на строку. Поддерживаются форматы:\n"
                     "- `https://...` — раздел и заголовок определятся автоматически\n"
                     "- `https://... | https://archive.is/...` — с готовой ссылкой на archive.today (и/или `https://odysee.com/...`)\n"
                     "- `https://... | Название раздела` — указать существующий раздел явно (для YouTube без привязки или нового сайта)\n"
                     "- `https://... | Название раздела | Заголовок материала` — задать и раздел, и свой заголовок (`-` вместо раздела оставит автоопределение)\n\n"
                     "При ошибке в одной строке остальные всё равно добавятся; после исправления задачи ответьте `/retry`." % cfg["prefix"].strip() + BUILD_NOTE}},
        {"type": "dropdown", "id": "kind", "attributes": {
            "label": F_BATCH_KIND, "options": [KIND_MEDIA, KIND_PUB], "default": 0}},
        {"type": "textarea", "id": "items", "attributes": {
            "label": F_BATCH_ITEMS,
            "description": "По одной ссылке (или URL | параметры) на строку.",
            "placeholder": "https://..."},
         "validations": {"required": True}},
        {"type": "dropdown", "id": "wayback", "attributes": {
            "label": F_ARCHIVE, "options": [YES, NO], "default": 0}},
        {"type": "dropdown", "id": "mark", "attributes": {
            "label": F_EE_MARK, "options": mark_options(marks), "default": 0}},
    ]
    return {"name": cfg["name"], "description": "Добавить сразу несколько интервью или публикаций одним списком",
            "title": cfg["prefix"], "labels": [cfg["label"]], "body": body}


def build_project_form():
    cfg = FORMS["projects"]
    body = [
        {"type": "markdown", "attributes": {
            "value": "Поле **Add a title** выше менять не нужно — оставьте `[Проект]` как есть, бот сам переименует задачу.\n\n"
                     "Текстовые поля поддерживают два режима: **просто текст** (подставится на все 4 языка) "
                     "или **по строкам** `en=...`, `ru=...`, `be=...`, `pl=...`." + BUILD_NOTE}},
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
            "description": "Перетащите картинку прямо в это поле (бот сохранит её в images/projects/) или укажите путь /images/projects/файл.jpg (для логотипа слева можно https://...).",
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


def project_choices(projects, i18n):
    """[(подпись в выпадающем списке, индекс проекта)]: подпись — английское название."""
    en = (i18n.get("en") or {})
    out, seen = [], set()
    for i, p in enumerate(projects):
        t = " ".join(str(en.get(p.get("title_key")) or p.get("title_key") or "?").split())
        if len(t) > 100:
            t = t[:97] + "…"
        label = t if t not in seen else "%s (%s)" % (t, p.get("title_key"))
        seen.add(label)
        out.append((label, i))
    return out


def build_project_edit_form(root):
    cfg = FORMS["project_edit"]
    projects = yaml.safe_load(open(os.path.join(root, PROJECTS_FILE), encoding="utf-8")) or []
    i18n = yaml.safe_load(open(os.path.join(root, I18N_FILE), encoding="utf-8")) or {}
    labels = [PROJECT_PLACEHOLDER] + [l for l, _ in project_choices(projects, i18n)]
    body = [
        {"type": "markdown", "attributes": {
            "value": "Поле **Add a title** выше менять не нужно — оставьте `[Проект · правка]` как есть, бот сам переименует задачу.\n\n"
                     "**Пустое поле = оставить как есть.** Текст можно задать просто (на все 4 языка) или построчно "
                     "`en=...`, `ru=...`, `be=...`, `pl=...` (тогда изменятся только указанные языки). "
                     "Чтобы убрать ссылку или картинку, напишите в поле `-`. "
                     "Картинку можно перетащить прямо в поле. "
                     "Перенос между разделами не поддерживается (удалите проект и добавьте заново)." + BUILD_NOTE}},
        {"type": "dropdown", "id": "project", "attributes": {
            "label": F_EDIT_PROJECT, "options": labels, "default": 0},
         "validations": {"required": True}},
        {"type": "dropdown", "id": "action", "attributes": {
            "label": F_EDIT_ACTION, "options": [ACT_EDIT, ACT_DELETE], "default": 0}},
        {"type": "checkboxes", "id": "confirm", "attributes": {
            "label": F_CONFIRM, "options": [{"label": CONFIRM_TEXT}]}},
        {"type": "textarea", "id": "new_title", "attributes": {
            "label": E_TITLE, "description": "Одна строка или строками en=..., ru=..., be=..., pl=..."}},
        {"type": "textarea", "id": "new_desc", "attributes": {
            "label": E_DESC, "description": "Один абзац или строками en=..., ru=..., be=..., pl=.... Ссылки: [текст](https://...)."}},
        {"type": "input", "id": "new_url", "attributes": {
            "label": E_URL, "description": "https://..., /путь или local:путь. «-» убирает ссылку у заголовка."}},
        {"type": "input", "id": "new_img", "attributes": {
            "label": E_IMG, "description": "Перетащите картинку в это поле или укажите путь /images/projects/файл.jpg. «-» убирает картинку.",
            "placeholder": "/images/projects/..."}},
        {"type": "dropdown", "id": "new_img_style", "attributes": {
            "label": E_IMG_STYLE, "options": list(PROJ_IMG_STYLES), "default": 0}},
        {"type": "textarea", "id": "new_alt", "attributes": {
            "label": E_ALT, "description": "Подпись к скриншоту или фото для скринридеров."}},
        {"type": "dropdown", "id": "wayback", "attributes": {
            "label": F_ARCHIVE, "description": "Только если указана новая внешняя ссылка.", "options": [YES, NO], "default": 0}},
    ]
    return {"name": cfg["name"], "description": "Изменить или удалить проект на странице /projects/",
            "title": cfg["prefix"], "labels": [cfg["label"]], "body": body}


def build_entry_edit_form(root):
    cfg = FORMS["entry_edit"]
    marks = load_marks(root)
    body = [
        {"type": "markdown", "attributes": {
            "value": "Поле **Add a title** выше менять не нужно — оставьте `%s` как есть, бот сам переименует задачу.\n\n"
                     "Запись находится по адресу. **Пустое поле = оставить как есть.** "
                     "Название раздела для переноса пишите точно так, как на странице. "
                     "Ссылки на веб-архив при смене адреса не меняются." % cfg["prefix"].strip() + BUILD_NOTE}},
        {"type": "dropdown", "id": "kind", "attributes": {
            "label": F_EE_KIND, "options": [KIND_MEDIA, KIND_PUB], "default": 0}},
        {"type": "input", "id": "entry_url", "attributes": {
            "label": F_EE_URL, "description": "Основной адрес записи, как он указан на сайте.", "placeholder": "https://"},
         "validations": {"required": True}},
        {"type": "dropdown", "id": "action", "attributes": {
            "label": F_EE_ACTION, "options": [ACT_EE_EDIT, ACT_EE_DELETE], "default": 0}},
        {"type": "checkboxes", "id": "confirm", "attributes": {
            "label": F_CONFIRM, "options": [{"label": CONFIRM_TEXT}]}},
        {"type": "input", "id": "new_title", "attributes": {"label": F_EE_TITLE}},
        {"type": "input", "id": "new_url", "attributes": {"label": F_EE_NEWURL, "placeholder": "https://"}},
        {"type": "input", "id": "new_section", "attributes": {
            "label": F_EE_SECTION, "description": "Запись переедет в конец этого раздела."}},
        {"type": "dropdown", "id": "mark", "attributes": {
            "label": F_EE_MARK, "options": [MARK_KEEP, MARK_REMOVE] + mark_options(marks)[1:], "default": 0}},
    ]
    return {"name": cfg["name"], "description": "Исправить или удалить запись на страницах интервью и публикаций",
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
            "value": "Поле **Add a title** выше менять не нужно — оставьте `%s` как есть, бот сам переименует задачу." % cfg["prefix"].strip() + BUILD_NOTE}},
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
        if fk == "entry_edit":
            form = build_entry_edit_form(root)
        elif fk == "project_edit":
            form = build_project_edit_form(root)
        elif fk == "batch":
            form = build_batch_form(root)
        elif dk == "projects":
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


def strip_tracking(url):
    p = urllib.parse.urlsplit(url)
    if not p.query:
        return url
    qs = urllib.parse.parse_qsl(p.query, keep_blank_values=True)
    kept = [(k, v) for k, v in qs if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS]
    if len(kept) == len(qs):
        return url
    return urllib.parse.urlunsplit((p.scheme, p.netloc, p.path, urllib.parse.urlencode(kept), p.fragment))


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


def extract_webarchive_url(text):
    m = WEBARCHIVE_URL.search(text or "")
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


def infer_section_by_url(root, key, url, yt_meta=None, data=None):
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
    if data is None:
        with open(os.path.join(root, T.DATA[key]), encoding="utf-8") as f:
            data = yaml.safe_load(f)
    hits = set()
    for s in data["sections"]:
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
    if F_BATCH_ITEMS in f and F_BATCH_KIND in f:
        return "batch"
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
        lambda m: "<a href='%s'>%s</a>" % (m.group(2).replace("'", "%27"), html.escape(m.group(1), quote=False)),
        s,
    )


def parse_ml(raw, field_name, required=True, max_len=1500, html_links=False, fill_missing=True):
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
        if not fill_missing:
            return {k: conv(v) for k, v in out.items()}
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


ATTACH_URL = re.compile(r"https://(?:github\.com/user-attachments/assets|user-images\.githubusercontent\.com)/[A-Za-z0-9._/\-]+")
MAX_IMAGE_BYTES = 6 * 1024 * 1024


def download_attachment(url, opener=None, timeout=30):
    op = opener or urllib.request.build_opener()
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (steanlab-archive-bot/1.0)"})
    data = op.open(req, timeout=timeout).read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("картинка больше %d МБ, уменьшите её" % (MAX_IMAGE_BYTES // 1048576))
    return data


def image_info(data):
    """(расширение, (ширина, высота) или None) по содержимому PNG/JPEG/GIF/WebP; иначе (None, None)."""
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            return "png", struct.unpack(">II", data[16:24])
        if data[:6] in (b"GIF87a", b"GIF89a"):
            return "gif", struct.unpack("<HH", data[6:10])
        if data[:2] == b"\xff\xd8":
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                m = data[i + 1]
                if m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7:
                    i += 2
                    continue
                seg = struct.unpack(">H", data[i + 2:i + 4])[0]
                if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
                    h, w = struct.unpack(">HH", data[i + 5:i + 9])
                    return "jpg", (w, h)
                i += 2 + seg
            return "jpg", None
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            kind = data[12:16]
            if kind == b"VP8X":
                return "webp", (1 + int.from_bytes(data[24:27], "little"), 1 + int.from_bytes(data[27:30], "little"))
            if kind == b"VP8 ":
                w, h = struct.unpack("<HH", data[26:30])
                return "webp", (w & 0x3FFF, h & 0x3FFF)
            if kind == b"VP8L":
                b = int.from_bytes(data[21:25], "little")
                return "webp", ((b & 0x3FFF) + 1, ((b >> 14) & 0x3FFF) + 1)
            return "webp", None
    except (struct.error, IndexError):
        pass
    return None, None


def materialize_image(raw, root, hint):
    """Если в поле картинки вложение GitHub (перетащенный файл), сохраняет его в images/projects/ и возвращает путь."""
    m = ATTACH_URL.search(raw or "")
    if not m:
        return raw
    data = download_attachment(m.group(0))
    ext, _ = image_info(data)
    if not ext:
        raise ValueError("вложение не похоже на картинку PNG, JPEG, GIF или WebP")
    base = re.sub(r"[^a-z0-9]+", "-", (hint or "project").lower()).strip("-")[:40] or "project"
    folder = os.path.join(root, "images", "projects")
    os.makedirs(folder, exist_ok=True)
    name, n = "%s.%s" % (base, ext), 2
    while os.path.exists(os.path.join(folder, name)):
        name = "%s-%d.%s" % (base, n, ext)
        n += 1
    with open(os.path.join(folder, name), "wb") as fh:
        fh.write(data)
    return "/images/projects/" + name


def set_shot_size(entry, root):
    """Записывает реальные размеры скриншота (shot_w/shot_h), чтобы страница не прыгала при загрузке."""
    path = os.path.join(root, entry["shot"].lstrip("/"))
    try:
        with open(path, "rb") as fh:
            _, size = image_info(fh.read(65536))
    except OSError:
        size = None
    entry.pop("shot_w", None)
    entry.pop("shot_h", None)
    if size and tuple(size) != (512, 256):
        entry["shot_w"], entry["shot_h"] = int(size[0]), int(size[1])


SHOT_KEYS = ("image", "shot", "shot_alt_key", "shot_photo", "shot_smooth", "shot_w", "shot_h")


def write_projects(root, projects, i18n):
    proj_path = os.path.join(root, PROJECTS_FILE)
    i18n_path = os.path.join(root, I18N_FILE)
    proj_text = leading_comments(proj_path) + yaml.dump(projects, Dumper=yaml.SafeDumper, allow_unicode=True,
                                                        sort_keys=False, width=10 ** 9, default_flow_style=False)
    i18n_text = leading_comments(i18n_path) + yaml.dump(i18n, Dumper=yaml.SafeDumper, allow_unicode=True,
                                                        sort_keys=False, width=10 ** 9, default_flow_style=False)
    A.write(proj_path, proj_text)
    A.write(i18n_path, i18n_text)
    T.ML.regenerate(root)


def handle_project_edit(ev, root, wayback):
    r = Result()
    f = parse_body(ev["issue"].get("body"))
    try:
        projects = yaml.safe_load(open(os.path.join(root, PROJECTS_FILE), encoding="utf-8")) or []
        i18n = yaml.safe_load(open(os.path.join(root, I18N_FILE), encoding="utf-8")) or {}
        choices = dict(project_choices(projects, i18n))
        sel = f.get(F_EDIT_PROJECT, "")
        if sel == PROJECT_PLACEHOLDER:
            raise ValueError("в поле «%s» не выбран проект" % F_EDIT_PROJECT)
        if sel not in choices:
            raise ValueError("проект «%s» не найден в _data/projects.yml (список в форме мог устареть, создайте задачу заново)" % sel[:80])
        idx = choices[sel]
        entry = projects[idx]
        group = "hardware" if entry.get("group") == "hardware" else "main"
        en_title = (i18n.get("en") or {}).get(entry.get("title_key")) or sel
        action = f.get(F_EDIT_ACTION, ACT_EDIT)
        note = ""

        if action == ACT_DELETE:
            if "[x]" not in (f.get(F_CONFIRM) or "").lower():
                raise ValueError("для удаления отметьте галочку «%s»" % F_CONFIRM)
            projects.pop(idx)
            for key in (entry.get("title_key"), entry.get("text_key"), entry.get("shot_alt_key")):
                if key:
                    for l in LANG_ORDER:
                        (i18n.get(l) or {}).pop(key, None)
            verb = "удалён"
            commit = "Удалён проект: %s (_data/projects.yml)" % str(en_title)[:80]
            summary = "Проект «%s» удалён из `_data/projects.yml` и `_data/i18n.yml`. Файлы картинок в `images/projects/` остались." % en_title
        else:
            before = copy.deepcopy((entry, i18n))
            title_ml = parse_ml(f.get(E_TITLE), E_TITLE, required=False, max_len=240, fill_missing=False)
            desc_ml = parse_ml(f.get(E_DESC), E_DESC, required=False, max_len=1500, html_links=True, fill_missing=False)
            for key, ml in ((entry["title_key"], title_ml), (entry.get("text_key"), desc_ml)):
                if ml and key:
                    for l, v in ml.items():
                        i18n.setdefault(l, {})[key] = v

            raw_url = (f.get(E_URL) or "").strip()
            if raw_url == "-":
                for k in ("url", "external", "local"):
                    entry.pop(k, None)
            elif raw_url:
                info = validate_project_url(raw_url, root)
                for j, other in enumerate(projects):
                    u = other.get("url")
                    if j == idx or not u:
                        continue
                    if u == info["url"] or (u.startswith("http") and info["url"].startswith("http") and T.url_key(u) == T.url_key(info["url"])):
                        raise ValueError("проект с таким адресом уже существует: " + info["url"])
                for k in ("url", "external", "local"):
                    entry.pop(k, None)
                if info.get("external"):
                    entry["external"] = True
                if info.get("local"):
                    entry["local"] = True
                entry["url"] = info["url"]
                if info.get("external") and f.get(F_ARCHIVE, YES) == YES and entry.get("url") != (before[0].get("url")):
                    try:
                        note = "Wayback Machine (новая ссылка): %s" % wayback(
                            info["url"], access=os.environ.get("IA_ACCESS_KEY"), secret=os.environ.get("IA_SECRET_KEY"))
                    except Exception as e:
                        note = "Wayback Machine: сохранить внешнюю ссылку не удалось (%s)." % str(e)[:200]

            raw_img = (f.get(E_IMG) or "").strip()
            if raw_img and raw_img != "-":
                raw_img = materialize_image(raw_img, root, entry["title_key"].replace("proj_", "", 1).replace("_title", ""))
            alt_ml = parse_ml(f.get(E_ALT), E_ALT, required=False, max_len=300, fill_missing=False)
            old_alt_key = entry.get("shot_alt_key")
            if raw_img == "-":
                for k in SHOT_KEYS:
                    entry.pop(k, None)
                if old_alt_key:
                    for l in LANG_ORDER:
                        (i18n.get(l) or {}).pop(old_alt_key, None)
            elif raw_img:
                img = validate_project_img(raw_img, f.get(E_IMG_STYLE), group, root)
                for k in SHOT_KEYS:
                    entry.pop(k, None)
                if img["kind"] == "image":
                    entry["image"] = img["val"]
                    if old_alt_key:
                        for l in LANG_ORDER:
                            (i18n.get(l) or {}).pop(old_alt_key, None)
                else:
                    s_key = old_alt_key
                    if not s_key:
                        base = entry["title_key"]
                        base = base[len("proj_"):] if base.startswith("proj_") else base
                        base = base[:-len("_title")] if base.endswith("_title") else base
                        used = set().union(*(set(i18n.get(l) or {}) for l in LANG_ORDER))
                        s_key = "proj_%s_shot" % base
                        if s_key in used:
                            s_key = "proj_%s_shot" % slugify_project(base, used)
                    for l in LANG_ORDER:
                        cur = (i18n.get(l) or {}).get(s_key)
                        i18n.setdefault(l, {})[s_key] = (alt_ml or {}).get(l) or cur or (i18n.get(l) or {}).get(entry["title_key"], "")
                    if img["photo"]:
                        entry["shot_smooth"] = True
                    entry["shot"] = img["val"]
                    entry["shot_alt_key"] = s_key
                    set_shot_size(entry, root)
            elif alt_ml:
                if not entry.get("shot_alt_key"):
                    raise ValueError("у проекта нет скриншота или фото, подпись менять не к чему")
                for l, v in alt_ml.items():
                    i18n.setdefault(l, {})[entry["shot_alt_key"]] = v

            if copy.deepcopy((entry, i18n)) == before:
                r.comment = "Ничего не изменено: все поля пусты или совпадают с текущими значениями."
                r.close = True
                return r
            verb = "изменён"
            commit = "Изменён проект: %s (_data/projects.yml)" % str(en_title)[:80]
            summary = "Проект «%s» изменён в `_data/projects.yml` и `_data/i18n.yml`." % en_title
        write_projects(root, projects, i18n)
    except (ValueError, SystemExit) as e:
        r.comment = "Проект не изменён: %s\n\nИсправьте описание задачи и ответьте `/retry` (или создайте новую)." % (str(e).split("\n")[0])
        return r
    r.changed = True
    r.close = True
    r.issue_title = format_issue_title(FORMS["project_edit"]["prefix"], verb, str(en_title))
    r.commit = commit
    r.comment = "\n\n".join(x for x in (summary, note, "Задача закрыта.") if x)
    return r


def handle_project_issue(ev, root, wayback):
    r = Result()
    f = parse_body(ev["issue"].get("body"))
    try:
        group = PROJ_GROUPS.get(f.get(F_PROJ_GROUP, ""), "main")
        pos = PROJ_POS.get(f.get(F_PROJ_POS, ""), "end")
        title_ml = parse_ml(f.get(F_PROJ_TITLE), F_PROJ_TITLE, required=True, max_len=240)
        desc_ml = parse_ml(f.get(F_PROJ_DESC), F_PROJ_DESC, required=True, max_len=1500, html_links=True)
        url_info = validate_project_url(f.get(F_PROJ_URL), root)
        raw_img = materialize_image(f.get(F_PROJ_IMG), root, (f.get(F_PROJ_ID) or "").strip().lower() or slugify_project(title_ml["en"], set()))
        img_info = validate_project_img(raw_img, f.get(F_PROJ_IMG_STYLE), group, root)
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
        entry = {"title_key": t_key, "text_key": d_key, "added": T.today_iso()}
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
                    entry["shot_smooth"] = True
                entry["shot"] = img_info["val"]
                entry["shot_alt_key"] = s_key
                set_shot_size(entry, root)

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
        T.ML.regenerate(root)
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


# ------------------------------------------------------------ пакетное добавление
def parse_batch_line(line, ci_sections, root=None):
    """Разбирает строку вида `URL [| Раздел] [| Заголовок] [| archive.is] [| odysee] [| webarchive] [| LABEL=URL]`."""
    raw_parts = [p.strip() for p in line.split("|") if p.strip()]
    head_tokens = raw_parts[0].split()
    url = clean_matched_url(head_tokens[0])
    if not URL_OK.match(url) or len(url) > 2000 or not balanced(url, "(", ")"):
        raise ValueError("некорректный адрес: «%s»" % raw_parts[0][:80])
    url = strip_tracking(url)
    rest = head_tokens[1:] + raw_parts[1:]

    arch, odysee, wb, extra_links, text_parts = None, None, None, [], []
    for part in rest:
        if extract_archive_url(part) == clean_matched_url(part):
            arch = clean_matched_url(part)
        elif extract_odysee_url(part) == clean_matched_url(part):
            odysee = clean_matched_url(part)
        elif extract_webarchive_url(part) == clean_matched_url(part):
            wb = clean_matched_url(part)
        elif "=" in part and not URL_OK.match(part):
            label, _, lurl = part.partition("=")
            label, lurl = label.strip(), lurl.strip()
            if not LABEL_OK.match(label) or not LINK_URL_OK.match(lurl) or not balanced(lurl, "(", ")"):
                raise ValueError("дополнительная ссылка не разобрана: «%s»" % part[:80])
            if lurl.startswith("/_posts/files/"):
                if ".." in lurl.split("/") or (root is not None and not os.path.isfile(os.path.join(root, lurl.lstrip("/")))):
                    raise ValueError("файл «%s» не найден в _posts/files/" % lurl[:80])
            extra_links.append((label, lurl))
        else:
            text_parts.append(part)

    sec_override, title_override = None, None
    if len(text_parts) == 1:
        tp = text_parts[0]
        if tp != "-":
            if tp.casefold() in ci_sections:
                sec_override = ci_sections[tp.casefold()]
            else:
                raise ValueError("раздел «%s» не найден (для своего заголовка без смены раздела пишите `URL | - | Заголовок`)" % tp[:60])
    elif len(text_parts) == 2:
        sec_raw, title_override = text_parts[0], text_parts[1]
        if sec_raw != "-":
            if sec_raw.casefold() in ci_sections:
                sec_override = ci_sections[sec_raw.casefold()]
            else:
                raise ValueError("раздел «%s» не найден" % sec_raw[:60])
    elif len(text_parts) > 2:
        raise ValueError("слишком много текстовых полей через «|»")

    return {
        "url": url,
        "section": sec_override,
        "title": title_override,
        "arch": arch,
        "odysee": odysee,
        "wb": wb,
        "extra": extra_links,
    }


def attach_links_to_entry(e, used, pairs):
    """Прикрепляет новые (label, url) к существующей записи e, обновляя used. Возвращает список добавленных меток."""
    entry_urls = {l["url"] for l in e.get("links", []) if "url" in l}
    entry_keys = {T.url_key(u) for u in entry_urls}
    added = []
    for label, lurl in pairs:
        if lurl in entry_urls or T.url_key(lurl) in entry_keys or lurl in used or T.url_key(lurl) in used:
            continue
        e.setdefault("links", []).append(T.make_link(label, lurl))
        entry_urls.add(lurl)
        entry_keys.add(T.url_key(lurl))
        used.add(lurl)
        used.add(T.url_key(lurl))
        added.append(label)
    return added


def handle_batch_issue(ev, root, wayback, fetch_title=fetch_page_title):
    r = Result()
    f = parse_body(ev["issue"].get("body"))
    key = "publications" if (f.get(F_BATCH_KIND) or "").startswith(KIND_PUB) else "media"
    raw_lines = [l.strip() for l in (f.get(F_BATCH_ITEMS) or "").replace("\r\n", "\n").split("\n") if l.strip()]
    if not raw_lines:
        r.comment = "Список пуст: вставьте хотя бы одну ссылку."
        return r

    mark_raw = (f.get(F_EE_MARK) or NO_MARK).strip()
    mark = "" if mark_raw in ("", NO_MARK) else mark_raw.split(MARK_SEP)[0].strip()
    if mark and key != "publications":
        r.comment = "Пакет не обработан: метки бывают только у публикаций (оставьте «без метки»)."
        return r
    if mark and mark not in T.MARKS:
        r.comment = "Пакет не обработан: неизвестная метка «%s»." % mark
        return r

    want_wb = f.get(F_ARCHIVE, YES) == YES
    d = T.load(os.path.join(root, T.DATA[key]))
    titles = [s["title"] for s in d["sections"]]
    ci_sections = {s.casefold(): s for s in titles}
    sec_by_title = {s["title"]: s for s in d["sections"]}
    used = T.all_urls(d)

    added_rows, attached_rows, skipped_rows, failed_rows = [], [], [], []
    pending_ais, new_added_urls, new_yt_channels = [], [], []
    data_dirty = False

    for line in raw_lines:
        try:
            item = parse_batch_line(line, ci_sections, root=root)
            url = item["url"]
            link_pairs = []
            if item["wb"]:
                link_pairs.append(("WEBARCHIVE", item["wb"]))
            if item["arch"]:
                link_pairs.append(("ARCHIVE.IS", item["arch"]))
            if item["odysee"]:
                link_pairs.append(("ODYSEE", item["odysee"]))
            link_pairs.extend(item["extra"])

            if url in used or T.url_key(url) in used:
                e = T.find_entry(d, url)
                if e is not None and link_pairs:
                    attached = attach_links_to_entry(e, used, link_pairs)
                    if attached:
                        data_dirty = True
                        attached_rows.append("%s (%s)" % (e.get("title") or url, ", ".join(attached)))
                        continue
                skipped_rows.append(url)
                continue

            yt_meta = None
            if is_youtube(url) and fetch_title is fetch_page_title:
                try:
                    yt_meta = fetch_youtube_oembed(url)
                except Exception:
                    yt_meta = None

            section = item["section"] or infer_section_by_url(root, key, url, yt_meta=yt_meta, data=d)
            if not section:
                raise ValueError("не удалось определить раздел по URL — укажите его через `| Название раздела`")

            title = (item["title"] or "").strip()
            if not title:
                if yt_meta and yt_meta.get("title"):
                    title = yt_meta["title"]
                else:
                    try:
                        title = fetch_title(url) or ""
                    except Exception:
                        title = ""
            if not title:
                raise ValueError("не удалось прочитать заголовок — укажите его через `| Раздел | Заголовок`")
            if "\n" in title or len(title) > 400 or not balanced(title, "[", "]"):
                raise ValueError("некорректный заголовок (длинный или незакрытая «[»)")

            wb_note = ""
            if want_wb and not item["wb"]:
                try:
                    snap = wayback(url, access=os.environ.get("IA_ACCESS_KEY"), secret=os.environ.get("IA_SECRET_KEY"))
                    link_pairs.insert(0, ("WEBARCHIVE", snap))
                except Exception as e:
                    wb_note = " (без WEBARCHIVE: %s)" % str(e)[:100]

            e = {}
            if mark:
                e["mark"] = mark
            e["title"], e["url"] = title, url
            links = []
            for label, lurl in link_pairs:
                if lurl in used or T.url_key(lurl) in used:
                    raise ValueError("доп. ссылка уже есть в архиве: " + lurl)
                links.append(T.make_link(label, lurl))
            if links:
                e["links"] = links

            sec_by_title[section]["entries"].append(e)
            used.add(url)
            used.add(T.url_key(url))
            for _, lurl in link_pairs:
                used.add(lurl)
                used.add(T.url_key(lurl))

            data_dirty = True
            new_added_urls.append(url)
            if yt_meta:
                new_yt_channels.append((yt_meta, section))
            added_rows.append("%s → «%s»%s" % (section, title, wb_note))
            if not item["arch"]:
                pending_ais.append((title, url))
        except (ValueError, SystemExit) as e:
            failed_rows.append("`%s` — %s" % (line[:100], str(e).split("\n")[0]))

    if data_dirty:
        src = "_posts/2014-3-2-interview.md" if key == "media" else "_posts/2014-3-3-bibliography.md"
        T.self_check(d, src)
        A.write(os.path.join(root, T.DATA[key]), A.dump_yaml(d, src))
        for u in new_added_urls:
            T.mark_added(root, u)
        for yt_meta, sec in new_yt_channels:
            record_youtube_channel(root, key, yt_meta, sec)
        T.ML.regenerate(root)
        r.changed = True

    r.close = bool(r.changed and not failed_rows and not pending_ais)
    r.issue_title = format_issue_title(FORMS["batch"]["prefix"], "+%d" % len(added_rows), T.DATA[key])
    r.commit = "Пакетное добавление: +%d (%s)" % (len(added_rows), T.DATA[key])

    parts = ["Итог пакетной обработки (`%s`): добавлено **%d**, дополнено **%d**, уже было **%d**, ошибок **%d**." % (
        T.DATA[key], len(added_rows), len(attached_rows), len(skipped_rows), len(failed_rows))]
    if added_rows:
        parts.append("**Добавлено:**\n" + "\n".join("- " + x for x in added_rows))
    if attached_rows:
        parts.append("**Дополнено ссылками:**\n" + "\n".join("- " + x for x in attached_rows))
    if skipped_rows:
        parts.append("**Уже в архиве (пропущено):**\n" + "\n".join("- " + x for x in skipped_rows))
    if failed_rows:
        parts.append("**Ошибки (исправьте эти строки в описании задачи и ответьте `/retry`):**\n" + "\n".join("- " + x for x in failed_rows))
    if pending_ais:
        ais_lines = ["**archive.today (по клику):**"]
        for t, u in pending_ais:
            ais_lines.append("- [%s](%s) (`%s`)" % (t[:70], T.archive_today_link(u), u))
        ais_lines.append("\nЧтобы прикрепить ссылки позже, ответьте комментарием со строками вида `URL_статьи https://archive.is/...` (по одной на строку).")
        parts.append("\n".join(ais_lines))
    elif r.close:
        parts.append("Все записи сохранены с ARCHIVE.IS, задача закрыта.")
    r.comment = "\n\n".join(parts)
    return r


def handle_batch_comment(ev, root, f):
    """Прикрепляет ссылки archive.today / Odysee / Wayback из комментария к записям пакетной задачи."""
    r = Result()
    key = "publications" if (f.get(F_BATCH_KIND) or "").startswith(KIND_PUB) else "media"
    text = ev["comment"].get("body", "")
    lines = [l.strip() for l in text.replace("\r\n", "\n").split("\n") if l.strip()]
    d = T.load(os.path.join(root, T.DATA[key]))
    used = T.all_urls(d)

    attached_rows, failed_rows = [], []
    data_dirty = False
    for line in lines:
        m = re.match(r"^(https?://[^\s|]+)", line)
        if not m:
            continue
        url = strip_tracking(clean_matched_url(m.group(1)))
        rest = line[m.end():]
        arch = extract_archive_url(rest)
        od = extract_odysee_url(rest)
        wb = extract_webarchive_url(rest)
        pairs = []
        if wb:
            pairs.append(("WEBARCHIVE", wb))
        if arch:
            pairs.append(("ARCHIVE.IS", arch))
        if od:
            pairs.append(("ODYSEE", od))
        if not pairs:
            continue
        e = T.find_entry(d, url)
        if e is None:
            failed_rows.append("`%s` — запись не найдена в `%s`" % (url, T.DATA[key]))
            continue
        added = attach_links_to_entry(e, used, pairs)
        if added:
            data_dirty = True
            attached_rows.append("%s (%s)" % (e.get("title") or url, ", ".join(added)))

    if not data_dirty and not failed_rows:
        return r
    if data_dirty:
        src = "_posts/2014-3-2-interview.md" if key == "media" else "_posts/2014-3-3-bibliography.md"
        T.self_check(d, src)
        A.write(os.path.join(root, T.DATA[key]), A.dump_yaml(d, src))
        T.ML.regenerate(root)
        r.changed = True
        r.commit = "Добавлены ссылки из пакета (%s)" % T.DATA[key]
    parts = []
    if attached_rows:
        parts.append("**Прикреплены ссылки:**\n" + "\n".join("- " + x for x in attached_rows))
    if failed_rows:
        parts.append("**Не найдено:**\n" + "\n".join("- " + x for x in failed_rows))
    r.comment = "\n\n".join(parts)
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
    if F_BATCH_ITEMS in f and F_BATCH_KIND in f:
        return handle_batch_issue(ev, root, wayback, fetch_title=fetch_title)
    if F_EE_KIND in f and F_EE_URL in f:
        return handle_entry_edit(ev, root)
    if F_EDIT_PROJECT in f and F_EDIT_ACTION in f:
        return handle_project_edit(ev, root, wayback)
    if F_PROJ_DESC in f and F_PROJ_TITLE in f:
        return handle_project_issue(ev, root, wayback)
    if F_SECTION not in f or F_URL not in f:
        return r                                   # не наша форма
    labels = [l["name"] for l in issue.get("labels", [])]
    try:
        fk = find_form_key(root, f, labels, issue.get("title", ""))
        key = FORMS[fk]["data"]
        url = (f.get(F_URL) or "").strip()
        if URL_OK.match(url):
            url = strip_tracking(url)
            f = dict(f)
            f[F_URL] = url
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
                note = "Wayback Machine: сохранить не удалось (%s). Запись добавлена без ссылки WEBARCHIVE (можно добавить позже комментарием со ссылкой `https://web.archive.org/web/…`)." % str(e)[:200]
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


def handle_entry_edit(ev, root):
    r = Result()
    f = parse_body(ev["issue"].get("body"))
    try:
        key = "publications" if (f.get(F_EE_KIND) or "").startswith(KIND_PUB) else "media"
        url = (f.get(F_EE_URL) or "").strip()
        if not URL_OK.match(url) or len(url) > 2000 or not balanced(url, "(", ")"):
            raise ValueError("адрес записи некорректен")
        d = T.load(os.path.join(root, T.DATA[key]))
        e = T.find_entry(d, url)
        if e is None:
            raise ValueError("запись с адресом %s не найдена в %s (проверьте тип записи и адрес)" % (url, T.DATA[key]))
        title_before = str(e.get("title") or url)
        if (f.get(F_EE_ACTION) or ACT_EE_EDIT) == ACT_EE_DELETE:
            if "[x]" not in (f.get(F_CONFIRM) or "").lower():
                raise ValueError("для удаления отметьте галочку «%s»" % F_CONFIRM)
            a = types.SimpleNamespace(data=key, root=root, url=url, dry_run=False)
            with redirect_stdout(io.StringIO()):
                T.cmd_delete(a)
            verb, msg = "удалена", "Запись «%s» удалена из `%s`. Если раздел опустел, его можно убрать вручную." % (title_before, T.DATA[key])
            commit = "Удалено: %s (%s)" % (title_before[:80], T.DATA[key])
        else:
            new_title = " ".join((f.get(F_EE_TITLE) or "").split())
            if new_title and (len(new_title) > 400 or not balanced(new_title, "[", "]")):
                raise ValueError("название должно быть до 400 символов и с парными квадратными скобками")
            new_url = (f.get(F_EE_NEWURL) or "").strip()
            if new_url and (not URL_OK.match(new_url) or len(new_url) > 2000 or not balanced(new_url, "(", ")")):
                raise ValueError("новый адрес некорректен")
            mark_raw = (f.get(F_EE_MARK) or MARK_KEEP).strip()
            mark = None
            if mark_raw not in ("", MARK_KEEP):
                if key != "publications":
                    raise ValueError("метки бывают только у публикаций")
                mark = "" if mark_raw == MARK_REMOVE else mark_raw.split(MARK_SEP)[0].strip()
            a = types.SimpleNamespace(data=key, root=root, url=url, title=new_title or None, new_url=new_url or None,
                                      section=(f.get(F_EE_SECTION) or "").strip() or None, mark=mark, dry_run=False)
            with redirect_stdout(io.StringIO()):
                changed = T.cmd_edit(a)
            if not changed:
                r.comment = "Ничего не изменено: все поля пусты или совпадают с текущими значениями."
                r.close = True
                return r
            verb = "изменена"
            msg = "Запись «%s» изменена в `%s` (%s)." % (new_title or title_before, T.DATA[key], ", ".join(changed))
            commit = "Изменено: %s (%s)" % ((new_title or title_before)[:80], T.DATA[key])
    except (ValueError, SystemExit) as e:
        r.comment = "Запись не изменена: %s\n\nИсправьте описание задачи и ответьте `/retry` (или создайте новую)." % (str(e).split("\n")[0])
        return r
    r.changed = True
    r.close = True
    r.issue_title = format_issue_title(FORMS["entry_edit"]["prefix"], verb, new_title if (verb == "изменена" and new_title) else title_before)
    r.commit = commit
    r.comment = "%s\n\nЗадача закрыта." % msg
    return r


def handle_delete(ev, root, f):
    """Комментарий `/delete` в исходной задаче интервью или публикации: убирает запись с адресом из формы."""
    r = Result()
    issue = ev["issue"]
    if F_BATCH_ITEMS in f and F_BATCH_KIND in f:
        r.comment = "Записи из пакета удаляются по одной через форму «%s»." % FORMS["entry_edit"]["name"]
        return r
    if F_PROJ_TITLE in f or F_EDIT_PROJECT in f:
        r.comment = "Проекты удаляются через форму «%s»: выберите проект и действие «%s»." % (FORMS["project_edit"]["name"], ACT_DELETE)
        return r
    if F_SECTION not in f or F_URL not in f:
        return r
    labels = [l["name"] for l in issue.get("labels", [])]
    try:
        key = find_kind(root, f, labels, issue.get("title", ""))
        url = (f.get(F_URL) or "").strip()
        if not URL_OK.match(url) or len(url) > 2000 or not balanced(url, "(", ")"):
            raise ValueError("адрес материала в задаче некорректен")
        a = types.SimpleNamespace(data=key, root=root, url=url, dry_run=False)
        with redirect_stdout(io.StringIO()):
            title = T.cmd_delete(a)
    except (ValueError, SystemExit) as e:
        r.comment = "Запись не удалена: %s" % str(e).split("\n")[0]
        return r
    r.changed = True
    r.commit = "Удалено: %s (%s)" % (str(title)[:80], T.DATA[key])
    r.comment = "Запись «%s» удалена из `%s`. Если после этого раздел опустел, его можно убрать вручную." % (title, T.DATA[key])
    return r


def handle_comment(ev, root, wayback=T.save_wayback, fetch_title=fetch_page_title):
    r = Result()
    issue, comment = ev["issue"], ev["comment"]
    f = parse_body(issue.get("body"))
    text = comment.get("body", "")
    if RETRY_CMD.match(text):
        return handle_issue(ev, root, wayback, fetch_title=fetch_title)
    if DELETE_CMD.match(text):
        return handle_delete(ev, root, f)
    if F_BATCH_ITEMS in f and F_BATCH_KIND in f:
        return handle_batch_comment(ev, root, f)
    if F_SECTION not in f or F_URL not in f:
        return r
    arch = extract_archive_url(text)
    od = extract_odysee_url(text)
    wb = extract_webarchive_url(text)
    if not arch and not od and not wb:
        return r
    labels = [l["name"] for l in issue.get("labels", [])]
    try:
        key = find_kind(root, f, labels, issue.get("title", ""))
        url = (f.get(F_URL) or "").strip()
        if not URL_OK.match(url) or len(url) > 2000 or not balanced(url, "(", ")"):
            raise ValueError("адрес материала в задаче некорректен")
        new_links = []
        if wb:
            new_links.append("WEBARCHIVE=" + wb)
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
