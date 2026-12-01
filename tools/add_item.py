#!/usr/bin/env python3
"""Добавление, дополнение и удаление записей интервью и публикаций: _data/media.yml, _data/publications.yml."""
import argparse
import datetime
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import archive_data as A  # noqa: E402
import make_latest as ML  # noqa: E402

DATA = {"media": "_data/media.yml", "publications": "_data/publications.yml"}
MARKS = A.MARK_CODES
SAVE_BASE = "https://web.archive.org"


def load(path):
    with open(path, encoding="utf-8") as f:
        d = yaml.safe_load(f)
    for s in d["sections"]:
        for e in s["entries"]:
            if "links" in e:
                e["links"] = [A.Flow(l) for l in e["links"]]
    return d


def url_key(u):
    p = urllib.parse.urlsplit(u)
    path = p.path.rstrip("/") or "/"
    return urllib.parse.urlunsplit((p.scheme.lower(), p.netloc.lower(), path, p.query, ""))


def all_urls(d):
    urls = set()
    for s in d["sections"]:
        for e in s["entries"]:
            if "url" in e:
                urls.add(e["url"])
                urls.add(url_key(e["url"]))
            for l in e.get("links", []):
                if "url" in l:
                    urls.add(l["url"])
                    urls.add(url_key(l["url"]))
    return urls


def find_entry(d, url):
    hits = [e for s in d["sections"] for e in s["entries"] if e.get("url") == url]
    if not hits:
        k = url_key(url)
        hits = [e for s in d["sections"] for e in s["entries"] if e.get("url") and url_key(e["url"]) == k]
    return hits[0] if len(hits) == 1 else None


def make_link(label, url):
    return A.Flow([("label", label), ("type", A.link_type(label, url)), ("url", url)])


def archive_today_link(url):
    """Ссылка «в один клик»: откроет archive.today и сразу запустит сохранение."""
    return "https://archive.ph/?run=1&url=" + urllib.parse.quote(url, safe="")


def save_wayback(url, base=SAVE_BASE, access=None, secret=None, wait=60, step=5, opener=None):
    """Сохраняет страницу в Wayback Machine и возвращает адрес снимка."""
    op = opener or urllib.request.build_opener()
    if access and secret:
        body = urllib.parse.urlencode({"url": url, "capture_all": "1"}).encode()
        req = urllib.request.Request(base + "/save", data=body, headers={
            "Accept": "application/json", "Authorization": "LOW %s:%s" % (access, secret)})
        job = json.load(op.open(req, timeout=60))
        if "job_id" not in job:
            raise RuntimeError("Wayback не принял задание: %r" % (job,))
        t0 = time.time()
        while time.time() - t0 < wait:
            req = urllib.request.Request(base + "/save/status/" + job["job_id"], headers={
                "Accept": "application/json", "Authorization": "LOW %s:%s" % (access, secret)})
            st = json.load(op.open(req, timeout=60))
            if st.get("status") == "success":
                return "https://web.archive.org/web/%s/%s" % (st["timestamp"], st.get("original_url", url))
            if st.get("status") == "error":
                raise RuntimeError("Wayback: %s" % (st.get("message") or st,))
            time.sleep(step)
        raise RuntimeError("Wayback: не дождался завершения за %d с" % wait)
    req = urllib.request.Request(base + "/save/" + url, headers={"User-Agent": "Mozilla/5.0 (steanlab-site-src)"})
    resp = op.open(req, timeout=wait)
    loc = resp.headers.get("Content-Location") or resp.headers.get("Location") or ""
    if not loc and resp.geturl() and resp.geturl() != req.full_url:
        loc = resp.geturl()
    if "/web/" not in loc:
        raise RuntimeError("Wayback не вернул адрес снимка (HTTP %s)" % resp.status)
    return loc if loc.startswith("http") else "https://web.archive.org" + loc


def self_check(d, src):
    """Собранный Markdown должен разбираться обратно в те же разделы и записи."""
    again = A.parse(A.render(d))

    def plain(x):
        return json.loads(json.dumps(x, ensure_ascii=False))

    if plain(again["sections"]) != plain(d["sections"]):
        raise SystemExit("самопроверка не пройдена: данные не переживают сборку Markdown и разбор обратно")


ADDED = "_data/added.yml"
ADDED_HEADER = ("# Когда запись была добавлена через форму issue: адрес материала → дата (ГГГГ-ММ-ДД). Пишет tools/add_item.py.\n"
                "# У записей, которых здесь нет, дата берётся из метки времени ссылки на веб-архив (≈ дата).\n")


def today_iso():
    return os.environ.get("ADDED_DATE") or datetime.datetime.now(datetime.timezone.utc).date().isoformat()


def mark_added(root, url):
    """Запоминает дату добавления записи (для блока «Последнее добавленное» на главной)."""
    path = os.path.join(root, ADDED)
    cur = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            cur = yaml.safe_load(f) or {}
    day = today_iso()
    cur[url] = day
    text = ADDED_HEADER + yaml.dump(cur, Dumper=yaml.SafeDumper, allow_unicode=True, sort_keys=False,
                                     width=10 ** 9, default_flow_style=False)
    A.write(path, text)


def unmark_added(root, url):
    """Убирает дату добавления удалённой записи из _data/added.yml."""
    path = os.path.join(root, ADDED)
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        cur = yaml.safe_load(f) or {}
    keys = [k for k in cur if k == url or url_key(k) == url_key(url)]
    if not keys:
        return
    for k in keys:
        del cur[k]
    text = ADDED_HEADER + yaml.dump(cur, Dumper=yaml.SafeDumper, allow_unicode=True, sort_keys=False,
                                     width=10 ** 9, default_flow_style=False)
    A.write(path, text)


def rename_added(root, old, new):
    """Переносит дату добавления на новый адрес записи в _data/added.yml."""
    path = os.path.join(root, ADDED)
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        cur = yaml.safe_load(f) or {}
    keys = [k for k in cur if k == old or url_key(k) == url_key(old)]
    if not keys:
        return
    day = cur[keys[0]]
    for k in keys:
        del cur[k]
    cur[new] = day
    text = ADDED_HEADER + yaml.dump(cur, Dumper=yaml.SafeDumper, allow_unicode=True, sort_keys=False,
                                     width=10 ** 9, default_flow_style=False)
    A.write(path, text)


def save_data(d, key, root, added_url=None):
    src = "_posts/2014-3-2-interview.md" if key == "media" else "_posts/2014-3-3-bibliography.md"
    self_check(d, src)
    A.write(os.path.join(root, DATA[key]), A.dump_yaml(d, src))
    if added_url:
        mark_added(root, added_url)
    ML.regenerate(root)


def new_section(d, title, level=1, after=None):
    """Создаёт пустой раздел и вставляет его после раздела `after` (None — в конец)."""
    if any(s["title"] == title for s in d["sections"]):
        raise SystemExit("раздел «%s» уже существует" % title)
    if level not in (1, 2, 3):
        raise SystemExit("уровень раздела: 1, 2 или 3")
    sec = {"title": title, "level": level, "entries": []}
    if after is None:
        d["sections"].append(sec)
    else:
        idx = [i for i, s in enumerate(d["sections"]) if s["title"] == after]
        if len(idx) != 1:
            raise SystemExit("не найден раздел «%s», после которого нужно вставить новый" % after)
        d["sections"].insert(idx[0] + 1, sec)
    return sec


def cmd_add(a, wayback=save_wayback):
    path = os.path.join(a.root, DATA[a.data])
    d = load(path)
    used = all_urls(d)
    if a.url in used or url_key(a.url) in used:
        raise SystemExit("этот адрес уже есть в данных: " + a.url)
    if getattr(a, "new_section", False):
        sec = new_section(d, a.section, getattr(a, "level", 1), getattr(a, "after", None))
        secs = [sec]
    else:
        secs = [s for s in d["sections"] if s["title"] == a.section]
    if len(secs) != 1:
        names = "\n  ".join(s["title"] for s in d["sections"])
        raise SystemExit("раздел «%s» найден %d раз. Разделы:\n  %s" % (a.section, len(secs), names))
    if a.mark and a.mark not in MARKS:
        raise SystemExit("метка может быть только %s" % ", ".join(MARKS))
    e = {}
    if a.mark:
        e["mark"] = a.mark
    e["title"], e["url"] = a.title, a.url
    links = []
    if a.archive:
        snap = wayback(a.url, access=os.environ.get("IA_ACCESS_KEY"), secret=os.environ.get("IA_SECRET_KEY"))
        links.append(make_link("WEBARCHIVE", snap))
        print("Wayback:", snap)
    for item in a.link or []:
        label, _, url = item.partition("=")
        if not url:
            raise SystemExit("--link ожидает ПОДПИСЬ=АДРЕС")
        links.append(make_link(label, url))
    if links:
        e["links"] = links
    secs[0]["entries"].append(e)
    if a.dry_run:
        self_check(d, "")
        print("(пробный запуск, файл не записан)")
    else:
        save_data(d, a.data, a.root, added_url=a.url)
        print("добавлено в", DATA[a.data], "→ раздел «%s»" % a.section)
    print("archive.today, один клик:", archive_today_link(a.url))
    print("потом: python3 tools/add_item.py attach --data %s --url %s --link ARCHIVE.IS=https://archive.is/КОД" % (a.data, a.url))


def cmd_attach(a):
    path = os.path.join(a.root, DATA[a.data])
    d = load(path)
    e = find_entry(d, a.url)
    if e is None:
        raise SystemExit("запись с адресом %s не найдена (или найдена не одна)" % a.url)
    used = all_urls(d)
    entry_urls = {l["url"] for l in e.get("links", []) if "url" in l}
    entry_keys = {url_key(u) for u in entry_urls}
    added = False
    for item in a.link:
        label, _, url = item.partition("=")
        if not url:
            raise SystemExit("--link ожидает ПОДПИСЬ=АДРЕС")
        if url in entry_urls or url_key(url) in entry_keys:
            continue
        if url in used or url_key(url) in used:
            raise SystemExit("адрес уже есть в данных: " + url)
        e.setdefault("links", []).append(make_link(label, url))
        entry_urls.add(url)
        entry_keys.add(url_key(url))
        added = True
    if not a.dry_run and added:
        save_data(d, a.data, a.root)
    print("ссылки добавлены" if not a.dry_run else "(пробный запуск)")


def cmd_edit(a):
    """Правит запись с адресом a.url: title, new_url, section (перенос в конец раздела), mark ('' убирает метку).
    Поля None не меняются. Возвращает список названий изменений (пустой, если менять нечего)."""
    path = os.path.join(a.root, DATA[a.data])
    d = load(path)
    e = find_entry(d, a.url)
    if e is None:
        raise SystemExit("запись с адресом %s не найдена (или найдена не одна)" % a.url)
    old_url = e["url"]
    changed = []
    if a.title and a.title != e.get("title"):
        e["title"] = a.title
        changed.append("название")
    if a.new_url and a.new_url != e["url"]:
        own = {e["url"], url_key(e["url"])}
        others = all_urls(d) - own
        if a.new_url in others or url_key(a.new_url) in others:
            raise SystemExit("этот адрес уже есть в данных: " + a.new_url)
        e["url"] = a.new_url
        changed.append("адрес")
    if a.mark is not None:
        cur = e.get("mark")
        if a.mark == "":
            if cur:
                e.pop("mark")
                changed.append("метка убрана")
        else:
            if a.mark not in MARKS:
                raise SystemExit("метка может быть только %s" % ", ".join(MARKS))
            if cur != a.mark:
                e["mark"] = a.mark
                e.pop("lead", None)
                changed.append("метка")
    if a.section:
        src = next(s for s in d["sections"] if any(x is e for x in s["entries"]))
        dst = [s for s in d["sections"] if s["title"] == a.section]
        if len(dst) != 1:
            raise SystemExit("раздел «%s» не найден (название нужно точно как на странице)" % a.section)
        if dst[0] is not src:
            src["entries"] = [x for x in src["entries"] if x is not e]
            dst[0]["entries"].append(e)
            changed.append("раздел")
    if changed and not a.dry_run:
        if e["url"] != old_url:
            rename_added(a.root, old_url, e["url"])
        save_data(d, a.data, a.root)
    return changed


def cmd_delete(a):
    """Удаляет запись с адресом a.url. Пустой раздел остаётся (его можно убрать вручную)."""
    path = os.path.join(a.root, DATA[a.data])
    d = load(path)
    e = find_entry(d, a.url)
    if e is None:
        raise SystemExit("запись с адресом %s не найдена (или найдена не одна)" % a.url)
    title = e.get("title") or a.url
    for s in d["sections"]:
        s["entries"] = [x for x in s["entries"] if x is not e]
    if not a.dry_run:
        unmark_added(a.root, e["url"])
        save_data(d, a.data, a.root)
    print("удалено:" if not a.dry_run else "(пробный запуск) было бы удалено:", title)
    return title


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("add", "attach", "delete"):
        s = sub.add_parser(name)
        s.add_argument("--data", choices=sorted(DATA), required=True)
        s.add_argument("--root", default=".")
        s.add_argument("--dry-run", action="store_true")
        s.add_argument("--url", required=True)
        s.add_argument("--link", action="append", help="ПОДПИСЬ=АДРЕС, можно несколько раз")
        if name == "add":
            s.add_argument("--section", required=True, help="название раздела (с --new-section — название нового)")
            s.add_argument("--new-section", action="store_true", help="создать раздел с этим названием")
            s.add_argument("--level", type=int, default=1, help="уровень заголовка нового раздела (1–3)")
            s.add_argument("--after", help="вставить новый раздел после раздела с этим названием (по умолчанию — в конец)")
            s.add_argument("--title", required=True)
            s.add_argument("--mark")
            s.add_argument("--archive", action="store_true", help="сохранить в Wayback Machine и добавить WEBARCHIVE")
    a = p.parse_args(argv)
    if a.cmd == "attach" and not a.link:
        p.error("для attach нужен хотя бы один --link")
    {"add": cmd_add, "attach": cmd_attach, "delete": cmd_delete}[a.cmd](a)


if __name__ == "__main__":
    main()
