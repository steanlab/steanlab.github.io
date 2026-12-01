#!/usr/bin/env python3
"""Собирает ленты последних добавлений (руками не править), по одной паре на язык сайта:
  feed.xml (формат Atom), feed.json  английская (корень сайта)
  ru/feed.xml, ru/feed.json        русская
  be/feed.xml, be/feed.json        белорусская
  pl/feed.xml, pl/feed.json        польская
В ленту попадают записи СМИ и публикации с точной датой добавления (_data/added.yml, их добавляет бот)
и проекты с полем `added` в _data/projects.yml (его ставит бот). Записи с приблизительной датой по ссылке на
веб-архив в ленту не входят: иначе подписчик увидит старые материалы как новые.
Названия СМИ и публикаций одинаковы во всех языках, названия и описания проектов берутся из _data/i18n.yml.
Файлы пересобираются вместе с _data/latest.yml (его вызывает tools/add_item.py и бот: python3 tools/make_latest.py).
"""
import datetime
import json
import os
import re
from xml.sax.saxutils import escape, quoteattr

import yaml

import make_latest as ML

LIMIT = 30
FEED_TITLE = {
    "en": "Latest additions",
    "ru": "Последние добавления",
    "be": "Апошнія даданні",
    "pl": "Ostatnio dodane",
}
FEED_SUBTITLE = {
    "en": "New interviews, publications and projects on the site",
    "ru": "Новые интервью, публикации и проекты на сайте",
    "be": "Новыя інтэрв'ю, публікацыі і праекты на сайце",
    "pl": "Nowe wywiady, publikacje i projekty na stronie",
}
KIND_LABEL = {
    "media": {"en": "Media", "ru": "СМИ", "be": "СМІ", "pl": "Media"},
    "publications": {"en": "Publication", "ru": "Публикация", "be": "Публікацыя", "pl": "Publikacja"},
    "projects": {"en": "Project", "ru": "Проект", "be": "Праект", "pl": "Projekt"},
}
TAG_RE = re.compile(r"<[^>]+>")


def read_config(root):
    with open(os.path.join(root, "_config.yml"), encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    return cfg["url"].rstrip("/"), cfg.get("baseurl") or "", cfg["languages"]


def plain(text):
    return re.sub(r"\s+", " ", TAG_RE.sub("", str(text or ""))).strip()


def collect(root):
    """[(дата, порядок, вид, ключ, данные)] по убыванию даты: общий список для всех языков."""
    media, pubs = ML.load(root, "_data/media.yml"), ML.load(root, "_data/publications.yml")
    added = ML.read_added(root)
    rows = []
    order = 0
    for kind, data in (("media", media), ("publications", pubs)):
        for sec in data["sections"]:
            for e in sec["entries"]:
                order += 1
                if "url" not in e or "title" not in e:
                    continue
                day = added.get(e["url"])
                if day:
                    rows.append((str(day), order, kind, e["url"], {"title": e["title"], "url": e["url"], "section": sec["title"]}))
    projects = ML.load(root, "_data/projects.yml") or []
    for p in projects:
        order += 1
        if p.get("added"):
            rows.append((str(p["added"]), order, "projects", p["title_key"], p))
    rows.sort(key=lambda r: (r[0], r[1]), reverse=True)
    return rows[:LIMIT]


def abs_url(site, baseurl, home, url):
    if url.startswith(("http://", "https://")):
        return url
    if url.startswith("local:"):
        url = url[len("local:"):]
    return site + baseurl + (url if url.startswith("/") else home + url)


def items_for(root, lang, home, site, baseurl):
    i18n = ML.load(root, "_data/i18n.yml")
    t = i18n[lang]
    out = []
    for day, _, kind, key, data in collect(root):
        if kind == "projects":
            title = t.get(data["title_key"]) or i18n["en"].get(data["title_key"], key)
            summary = plain(t.get(data.get("text_key")) or "")
            url = data.get("url")
            link = abs_url(site, baseurl, home, url) if url else site + baseurl + home + "projects/"
            uid = "tag:%s,%s:projects/%s" % (site.split("//")[-1], day, key)
            section = KIND_LABEL["projects"][lang]
        else:
            title, link, uid = data["title"], data["url"], data["url"]
            summary = plain(data["section"])
            section = KIND_LABEL[kind][lang]
        out.append({"id": uid, "title": plain(title), "url": link, "date": day, "summary": summary, "tag": section})
    return out


def atom(feed, items):
    upd = (items[0]["date"] if items else "1970-01-01") + "T00:00:00Z"
    x = ['<?xml version="1.0" encoding="utf-8"?>',
         '<feed xmlns="http://www.w3.org/2005/Atom" xml:lang=%s>' % quoteattr(feed["lang"]),
         "  <id>%s</id>" % escape(feed["feed_url"]),
         "  <title>%s</title>" % escape(feed["title"]),
         "  <subtitle>%s</subtitle>" % escape(feed["subtitle"]),
         "  <updated>%s</updated>" % upd,
         '  <link rel="self" type="application/atom+xml" href=%s/>' % quoteattr(feed["feed_url"]),
         '  <link rel="alternate" type="text/html" href=%s/>' % quoteattr(feed["home_url"]),
         "  <author><name>%s</name><uri>%s</uri></author>" % (escape(feed["author"]), escape(feed["home_url"]))]
    for it in items:
        x += ["  <entry>",
              "    <id>%s</id>" % escape(it["id"]),
              "    <title>%s</title>" % escape(it["title"]),
              '    <link rel="alternate" href=%s/>' % quoteattr(it["url"]),
              "    <updated>%sT00:00:00Z</updated>" % it["date"],
              "    <published>%sT00:00:00Z</published>" % it["date"],
              '    <category term=%s/>' % quoteattr(it["tag"])]
        if it["summary"]:
            x.append("    <summary>%s</summary>" % escape(it["summary"]))
        x.append("  </entry>")
    x.append("</feed>")
    return "\n".join(x) + "\n"


def jsonfeed(feed, items):
    doc = {
        "version": "https://jsonfeed.org/version/1.1",
        "title": feed["title"],
        "description": feed["subtitle"],
        "home_page_url": feed["home_url"],
        "feed_url": feed["json_url"],
        "language": feed["lang"],
        "authors": [{"name": feed["author"], "url": feed["home_url"]}],
        "items": [],
    }
    for it in items:
        row = {"id": it["id"], "url": it["url"], "title": it["title"],
               "date_published": it["date"] + "T00:00:00Z", "tags": [it["tag"]]}
        if it["summary"]:
            row["summary"] = it["summary"]
        doc["items"].append(row)
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def outputs(root):
    site, baseurl, languages = read_config(root)
    i18n = ML.load(root, "_data/i18n.yml")
    res = {}
    for l in languages:
        lang, home = l["code"], l["home"]
        prefix = home.strip("/")
        base = site + baseurl + home
        feed = {
            "lang": lang,
            "title": "%s: %s" % (i18n[lang]["name"], FEED_TITLE[lang]),
            "subtitle": FEED_SUBTITLE[lang],
            "author": i18n[lang]["name"],
            "home_url": base,
            "feed_url": base + "feed.xml",
            "json_url": base + "feed.json",
        }
        items = items_for(root, lang, home, site, baseurl)
        res[(prefix + "/" if prefix else "") + "feed.xml"] = atom(feed, items)
        res[(prefix + "/" if prefix else "") + "feed.json"] = jsonfeed(feed, items)
    return res
