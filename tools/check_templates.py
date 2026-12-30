#!/usr/bin/env python3
"""Проверка шаблонов Jekyll и форм Issue против данных."""
import os
import re
import sys

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import archive_data as A  # noqa: E402

TOKEN = re.compile(r"(\{%-?.*?-?%\}|\{\{-?.*?-?\}\})", re.S)


def tokenize(src):
    out = []
    for part in TOKEN.split(src):
        if not part:
            continue
        if part.startswith("{%") or part.startswith("{{"):
            kind = "tag" if part.startswith("{%") else "out"
            left = part[2] == "-"
            right = part[-3] == "-"
            body = part[2 + left:len(part) - 2 - right].strip()
            out.append([kind, body, left, right])
        else:
            out.append(["text", part, False, False])
    for i, t in enumerate(out):
        if t[0] == "text":
            continue
        if t[2] and i > 0 and out[i - 1][0] == "text":
            out[i - 1][1] = out[i - 1][1].rstrip()
        if t[3] and i + 1 < len(out) and out[i + 1][0] == "text":
            out[i + 1][1] = out[i + 1][1].lstrip()
    return [tuple(t[:2]) for t in out if not (t[0] == "text" and t[1] == "")]


def parse(tokens):
    pos = 0

    def block(stop):
        nonlocal pos
        nodes = []
        while pos < len(tokens):
            kind, body = tokens[pos]
            if kind == "text":
                nodes.append(("text", body)); pos += 1; continue
            if kind == "out":
                nodes.append(("out", body)); pos += 1; continue
            word = body.split(None, 1)[0]
            if word in stop:
                return nodes
            pos += 1
            if word == "assign":
                m = re.fullmatch(r"assign\s+(\w+)\s*=\s*(.*)", body, re.S)
                nodes.append(("assign", m.group(1), m.group(2).strip()))
            elif word == "capture":
                name = body.split()[1]
                inner = block({"endcapture"}); pos += 1
                nodes.append(("capture", name, inner))
            elif word == "comment":
                block({"endcomment"}); pos += 1
            elif word == "for":
                m = re.fullmatch(r"for\s+(\w+)\s+in\s+(.*)", body)
                inner = block({"endfor"}); pos += 1
                nodes.append(("for", m.group(1), m.group(2).strip(), inner))
            elif word in ("if", "unless"):
                branches = []
                cond = body.split(None, 1)[1]
                while True:
                    inner = block({"elsif", "else", "endif", "endunless"})
                    branches.append((cond, inner))
                    k, b = tokens[pos]; pos += 1
                    w = b.split(None, 1)[0]
                    if w == "elsif":
                        cond = b.split(None, 1)[1]
                    elif w == "else":
                        cond = None
                    else:
                        break
                nodes.append((word, branches))
            else:
                raise SystemExit("неподдерживаемый тег: " + body)
        return nodes

    return block(set())


def lookup(ctx, expr):
    expr = expr.strip()
    if expr in ("nil", "null"):
        return None
    if expr in ("true", "false"):
        return expr == "true"
    if len(expr) >= 2 and expr[0] == expr[-1] and expr[0] in "\"'":
        return expr[1:-1]
    if re.fullmatch(r"-?\d+", expr):
        return int(expr)
    parts = re.findall(r"[\w\-]+|\[[^\]]+\]", expr)
    if not parts or not re.fullmatch(r"[\w\-]+(\.[\w\-]+|\[[^\]]+\])*", expr):
        raise SystemExit("не разобрал выражение: " + expr)
    cur = ctx.get(parts[0])
    for p in parts[1:]:
        if cur is None:
            return None
        if p.startswith("["):
            p = lookup(ctx, p[1:-1])
        if isinstance(cur, dict):
            cur = cur.get(p)
        elif isinstance(cur, list) and p == "size":
            cur = len(cur)
        else:
            return None
    return cur


def truthy(v):
    return v is not None and v is not False


def cond_eval(ctx, c):
    if " or " in c:
        left, right = c.split(" or ", 1)
        return cond_eval(ctx, left) or cond_eval(ctx, right)
    if " and " in c:
        left, right = c.split(" and ", 1)
        return cond_eval(ctx, left) and cond_eval(ctx, right)
    m = re.fullmatch(r"(.+?)\s*(==|!=|>=|<=|>|<)\s*(.+)", c)
    if m:
        a, op, b = lookup(ctx, m.group(1)), m.group(2), lookup(ctx, m.group(3))
        if op == "==":
            return a == b
        if op == "!=":
            return a != b
        if a is None or b is None:
            return False
        return {">": a > b, "<": a < b, ">=": a >= b, "<=": a <= b}[op]
    return truthy(lookup(ctx, c))


def evaluate(ctx, expr):
    parts = [x.strip() for x in expr.split("|")]
    v = lookup(ctx, parts[0])
    for f in parts[1:]:
        name, _, arg = f.partition(":")
        name, arg = name.strip(), arg.strip()
        if name == "plus":
            v = (v or 0) + lookup(ctx, arg)
        elif name == "default":
            v = v if truthy(v) and v != "" else lookup(ctx, arg)
        elif name == "where":
            k_attr, _, v_expr = arg.partition(",")
            key_name = lookup(ctx, k_attr.strip())
            want_val = lookup(ctx, v_expr.strip())
            v = [x for x in (v or []) if isinstance(x, dict) and x.get(key_name) == want_val]
        elif name == "first":
            v = v[0] if isinstance(v, list) and v else None
    return v


def run(nodes, ctx):
    out = []
    for n in nodes:
        k = n[0]
        if k == "text":
            out.append(n[1])
        elif k == "out":
            v = evaluate(ctx, n[1])
            out.append("" if v is None else str(v))
        elif k == "assign":
            ctx[n[1]] = evaluate(ctx, n[2])
        elif k == "capture":
            ctx[n[1]] = run(n[2], ctx)
        elif k == "for":
            src_expr, lim = n[2], None
            m = re.fullmatch(r"(.*?)\s+limit:\s*(\d+)", src_expr)
            if m:
                src_expr, lim = m.group(1), int(m.group(2))
            items = lookup(ctx, src_expr) or []
            seq = items[:lim] if lim is not None else items
            for i, item in enumerate(seq):
                ctx["forloop"] = {"index": i + 1, "index0": i, "first": i == 0, "last": i == len(seq) - 1}
                ctx[n[1]] = item
                out.append(run(n[3], ctx))
        elif k == "if":
            for cond, body in n[1]:
                if cond is None or cond_eval(ctx, cond):
                    out.append(run(body, ctx)); break
        elif k == "unless":
            cond, body = n[1][0]
            if not cond_eval(ctx, cond):
                out.append(run(body, ctx))
    return "".join(out) if all(isinstance(x, str) for x in out) else "".join(
        x if isinstance(x, str) else str(x) for x in out)


def render_layout(path, ctx):
    src = open(path, encoding="utf-8").read()
    src = re.sub(r"\A---\n.*?\n---\n", "", src, flags=re.S)
    head = src.split("<article", 1)[0]
    tree = parse(tokenize(head))
    c = dict(ctx)
    run(tree, c)
    return c["md"]


def render_body(path, ctx):
    """Исполняет весь файл шаблона (без front matter) и возвращает текст."""
    src = open(path, encoding="utf-8").read()
    src = re.sub(r"\A---\n.*?\n---\n", "", src, flags=re.S)
    inc_dir = os.path.join(os.path.dirname(os.path.dirname(path)), "_includes")
    src = re.sub(r"\{%-?\s*include\s+([\w./-]+)\s*-?%\}",
                 lambda m: open(os.path.join(inc_dir, m.group(1)), encoding="utf-8").read(), src)
    return run(parse(tokenize(src)), dict(ctx))


def check_home(root, i18n):
    """Числа на главной должны совпасть с подсчётом из данных на Python для каждого языка."""
    media = yaml.safe_load(open(os.path.join(root, "_data", "media.yml"), encoding="utf-8"))
    facts = yaml.safe_load(open(os.path.join(root, "_data", "facts.yml"), encoding="utf-8"))
    recs = [e for s in media["sections"] for e in s["entries"] if "url" in e]
    copies = sum(1 for e in recs for l in e.get("links", []) if l.get("type") in ("web_archive", "archive_is"))
    ok = True
    for lang in ("en", "ru", "be", "pl"):
        latest = yaml.safe_load(open(os.path.join(root, "_data", "latest.yml"), encoding="utf-8"))
        ctx = {"site": {"data": {"media": media, "facts": facts, "i18n": i18n, "latest": latest},
                        "footer-links": {"email": "x@example.org"}},
               "page": {"lang": lang}, "content": ""}
        out = render_body(os.path.join(root, "_layouts", "home.html"), ctx)
        got = re.findall(r'<div class="stat-n">(.*?)</div><div class="stat-l">(.*?)</div>', out)
        want = [(str(len(recs)), i18n[lang]["stat_records"]), (str(copies), i18n[lang]["stat_copies"]),
                (str(facts["patents"]), i18n[lang]["stat_patents"]), (str(facts["texts"]), i18n[lang]["stat_texts"])]
        same = got == want
        urls = re.findall(r'<h3><a href="(.*?)">', out)
        same &= urls == [r["url"] for r in latest[:4]]
        same &= "{{" not in out and "{%" not in out and 'href="mailto:x@example.org"' in out
        print("главная       %-3s %s  %s" % (lang, "совпало" if same else "РАСХОЖДЕНИЕ", [g[0] for g in got]))
        ok &= same
    return ok


def check_media(root, i18n):
    """Страница СМИ: карточки в порядке _data/media_cards.yml, все адреса и ссылки на месте, подписи на языке страницы."""
    cards = yaml.safe_load(open(os.path.join(root, "_data", "media_cards.yml"), encoding="utf-8"))
    media = yaml.safe_load(open(os.path.join(root, "_data", "media.yml"), encoding="utf-8"))
    src_urls = sorted(e["url"] for s in media["sections"] for e in s["entries"] if "url" in e)
    ok = sorted(c["url"] for c in cards["cards"]) == src_urls and cards["total"] == len(src_urls)
    print("media_cards   все %d адресов из media.yml на месте: %s" % (len(src_urls), "да" if ok else "НЕТ"))
    for lang in ("en", "ru", "be", "pl"):
        ctx = {"site": {"data": {"media_cards": cards, "i18n": i18n}}, "page": {"lang": lang, "title": "T"}}
        out = render_body(os.path.join(root, "_layouts", "media.html"), ctx)
        body = out.split("<script>", 1)[0]
        rows = re.findall(r'<article class="row" ', body)
        urls = re.findall(r'<h2><a href="(.*?)">', body)
        t = i18n[lang]
        chips_audio = body.count('<span class="chip">%s</span>' % t["badge_audio"])
        src_labels = body.count(">%s</a>" % t["l_src"])
        same = (len(rows) == cards["total"] and urls == [c["url"] for c in cards["cards"]]
                and chips_audio == sum(c["audio"] for c in cards["cards"]) and src_labels == cards["total"]
                and "{{" not in body and "{%" not in body)
        n_links = len(re.findall(r'<div class="links">.*?</div>', body, re.S))
        total_links = sum(len(re.findall(r"<a ", m)) for m in re.findall(r'<div class="links">.*?</div>', body, re.S))
        want_links = sum(1 + sum(1 for l in c["links"] if l["kind"] != "audio") for c in cards["cards"])
        players = len(re.findall(r'<audio controls preload="none" src="', body))
        same &= players == sum(1 for c in cards["cards"] for l in c["links"] if l["kind"] == "audio")
        same &= total_links == want_links and n_links == cards["total"]
        print("media         %-3s %s  (%d карточек, %d ссылок)" % (lang, "совпало" if same else "РАСХОЖДЕНИЕ", len(rows), total_links))
        ok &= same
    return ok


def check_publications(root, i18n):
    """Страница публикаций: все записи, тексты и маркеры из publications.yml на месте и в том же порядке."""
    d = yaml.safe_load(open(os.path.join(root, "_data", "publications.yml"), encoding="utf-8"))
    marks = yaml.safe_load(open(os.path.join(root, "_data", "marks.yml"), encoding="utf-8"))
    ents = [e for s in d["sections"] for e in s["entries"]]
    want_urls = [e["url"] for e in ents if "title" in e]
    want_marks = [e["mark"] for e in ents if "title" in e and "mark" in e]
    want_texts = [e["text"] for e in ents if "text" in e] + [e["bullet"] for e in ents if "bullet" in e]
    want_links = sum(1 for e in ents for l in e.get("links", []) if "url" in l)
    ok = True
    for lang in ("en", "ru", "be", "pl"):
        ctx = {"site": {"data": {"publications": d, "marks": marks, "i18n": i18n}}, "page": {"lang": lang, "title": "T"}}
        out = render_body(os.path.join(root, "_layouts", "publications.html"), ctx)
        body = out.split("<script>", 1)[0]
        urls = re.findall(r'<a class="pub-title" href="(.*?)">', body)
        got_marks = re.findall(r'<span class="mark" title="[^"]*">(.*?)</span>', body)
        got_texts = re.findall(r'<div class="pub-text(?: pub-bullet)?">(.*?)</div>', body, re.S)
        got_links = len(re.findall(r'class="pub-link"', body))
        nsec = len(re.findall(r'<section class="pub-sec" id="s\d+">', body))
        ids_ok = re.findall(r'id="s(\d+)"', body) == [str(i + 1) for i in range(len(d["sections"]))]
        same = (urls == want_urls and got_marks == want_marks and sorted(got_texts) == sorted(want_texts)
                and got_links == want_links and nsec == len(d["sections"]) and ids_ok
                and "{{" not in body and "{%" not in body)
        print("publications  %-3s %s  (%d записей, %d текстов, %d разделов)" % (
            lang, "совпало" if same else "РАСХОЖДЕНИЕ", len(urls), len(got_texts), nsec))
        ok &= same
    return ok


def check_projects(root, i18n):
    """Страница проектов: ключи i18n, локальные картинки и шаблон projects.html."""
    projects = yaml.safe_load(open(os.path.join(root, "_data", "projects.yml"), encoding="utf-8")) or []
    cfg = yaml.safe_load(open(os.path.join(root, "_config.yml"), encoding="utf-8")) or {}
    langs_cfg = cfg.get("languages", [])
    ok = isinstance(projects, list) and len(projects) > 0
    for p in projects:
        for kfield in ("title_key", "text_key", "shot_alt_key"):
            k = p.get(kfield)
            if k:
                for lang in ("en", "ru", "be", "pl"):
                    if not i18n[lang].get(k):
                        print("projects      нет ключа i18n.%s.%s" % (lang, k))
                        ok = False
        for imgfield in ("shot", "image"):
            iv = p.get(imgfield, "")
            if iv.startswith("/") and not os.path.isfile(os.path.join(root, iv.lstrip("/"))):
                print("projects      нет файла %s" % iv)
                ok = False
    for lang in ("en", "ru", "be", "pl"):
        ctx = {"site": {"data": {"projects": projects, "i18n": i18n}, "languages": langs_cfg, "baseurl": ""},
               "page": {"lang": lang, "title": "P"}, "content": ""}
        out = render_body(os.path.join(root, "_layouts", "projects.html"), ctx)
        items = len(re.findall(r'<li class="project', out))
        same = items == len(projects) and i18n[lang]["proj_hw_heading"] in out and "{{" not in out and "{%" not in out
        print("projects      %-3s %s  (%d проектов)" % (lang, "совпало" if same else "РАСХОЖДЕНИЕ", items))
        ok &= same
    return ok


def check_static(root, i18n):
    """Статические проверки шаблонов: опечатки `%%`, переменные во внутренних слоях, ключи i18n, latest.yml."""
    ok = True
    files = []
    for d in ("_layouts", "_includes"):
        for f in sorted(os.listdir(os.path.join(root, d))):
            files.append(os.path.join(d, f))
    for f in ("about.md", "projects.md", "bibliography.md", "interview.md", "press.md"):
        files.append(f)
    for lang in ("ru", "be", "pl"):
        for f in sorted(os.listdir(os.path.join(root, lang))):
            files.append(os.path.join(lang, f))
    bad = []
    used = set()
    for f in files:
        src = open(os.path.join(root, f), encoding="utf-8").read()
        if "{%%" in src or "%%}" in src:
            bad.append(f + ": найдено «%%»")
        for tag in re.findall(r"\{\{.*?\}\}|\{%.*?%\}", src, re.S):
            for k in re.findall(r"(?<![\w.])t\.([a-z_0-9]+)", tag):
                used.add(k)
    for f in files:
        src = open(os.path.join(root, f), encoding="utf-8").read()
        for inc in re.findall(r"\{%-?\s*include\s+([\w./-]+)", src):
            if not os.path.exists(os.path.join(root, "_includes", inc)) and inc not in (
                    "svg-icons.html", "analytics.html", "disqus.html"):
                bad.append("%s: нет файла _includes/%s" % (f, inc))
    print("шаблоны: «%%» не найдено" if not bad else "шаблоны: ОШИБКИ " + "; ".join(bad))
    ok &= not bad
    layers_ok = True
    for f in sorted(os.listdir(os.path.join(root, "_layouts"))):
        src = open(os.path.join(root, "_layouts", f), encoding="utf-8").read()
        body = re.sub(r"\{%-?\s*assign .*?-?%\}", "", src, flags=re.S)
        tags = " ".join(re.findall(r"\{\{.*?\}\}|\{%.*?%\}", body, re.S))
        for var, pat in (("t", r"(?<![\w.])t\."), ("home", r"(?<![\w.])home\b"), ("lang", r"(?<![\w.])lang\b")):
            if re.search(pat, tags) and ("assign %s =" % var) not in src:
                print("слой %-14s использует «%s», но не задаёт его" % (f, var))
                layers_ok = False
    print("слои: переменные t/home заданы везде, где используются" if layers_ok else "слои: ЕСТЬ ПРОБЛЕМЫ")
    ok &= layers_ok
    missing = sorted((l, k) for l in ("en", "ru", "be", "pl") for k in used if k not in i18n[l])
    print("i18n: все ключи из шаблонов есть в en/ru/be/pl" if not missing else "i18n: НЕТ КЛЮЧЕЙ %s" % missing)
    ok &= not missing
    parity = [l for l in ("ru", "be", "pl") if set(i18n[l]) != set(i18n["en"])]
    print("i18n: наборы ключей одинаковы" if not parity else "i18n: РАЗНЫЕ НАБОРЫ %s" % parity)
    ok &= not parity
    import make_latest as ML
    bad_gen = ML.stale(root)
    cur = not bad_gen
    print("производные данные: " + ("актуальны" if cur else "УСТАРЕЛИ (%s; python3 tools/make_latest.py)" % ", ".join(bad_gen)))
    ok &= cur
    return ok


def check_forms(root):
    import issue_bot as IB
    forms_ok = True
    for rel, text in IB.all_forms(root).items():
        path = os.path.join(root, rel)
        cur = open(path, encoding="utf-8").read() if os.path.exists(path) else None
        if cur != text:
            print("форма %-42s УСТАРЕЛА (запустите Actions -> Run workflow или issue_bot.py forms)" % rel)
            forms_ok = False
    if forms_ok:
        print("формы: .github/ISSUE_TEMPLATE/*.yml актуальны")
    return forms_ok


def main():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    i18n = yaml.safe_load(open(os.path.join(root, "_data", "i18n.yml"), encoding="utf-8"))
    ok = True
    ok &= check_static(root, i18n)
    marks = yaml.safe_load(open(os.path.join(root, "_data", "marks.yml"), encoding="utf-8"))
    same_marks = tuple(m["code"] for m in marks) == A.MARK_CODES
    print("метки: _data/marks.yml и MARK_CODES %s" % ("совпадают" if same_marks else "РАСХОДЯТСЯ"))
    ok &= same_marks
    ok &= check_home(root, i18n)
    ok &= check_media(root, i18n)
    ok &= check_publications(root, i18n)
    ok &= check_projects(root, i18n)
    ok &= check_forms(root)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()