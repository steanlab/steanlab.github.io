#!/usr/bin/env python3
"""Автотесты для tools/issue_bot.py на временной копии репозитория (ничего не меняют в репе)."""
import json
import os
import shutil
import sys
import tempfile
import types
import unittest

import yaml

TOOLS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)

import check_templates as CT  # noqa: E402
import issue_bot as IB  # noqa: E402


def fake_wb(url, access=None, secret=None, wait=60):
    return "https://web.archive.org/web/20261201000000/" + url


def mk_issue_ev(title, body, labels=(), actor="steanlab"):
    return {
        "action": "opened",
        "sender": {"login": actor},
        "issue": {
            "number": 1,
            "title": title,
            "body": body,
            "user": {"login": actor},
            "labels": [{"name": l} for l in labels],
        },
    }


def mk_comment_ev(issue_ev, comment_body, actor="steanlab"):
    return {
        "action": "created",
        "sender": {"login": actor},
        "issue": issue_ev["issue"],
        "comment": {"body": comment_body, "user": {"login": actor}},
    }


def struct_pack_ihdr(w, h):
    import struct
    return struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", w, h) + b"\x08\x02\x00\x00\x00"


class TestIssueBot(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = os.path.join(self._td.name, "repo")
        shutil.copytree(ROOT, self.tmp, ignore=shutil.ignore_patterns(".git"))

    def tearDown(self):
        self._td.cleanup()

    def test_text_interview_new_section_no_prefix_no_labels(self):
        last_sec = IB.section_titles(self.tmp, "media")[-1]
        body = "\n".join([
            "### Раздел\n\n" + IB.NEW_SECTION,
            "### Название нового раздела\n\nLe Test Media",
            "### Название материала\n\nTest French Article’s Title",
            "### Адрес материала (URL)\n\nhttps://example-test-media.org/article-1/",
            "### Ссылка на archive.today (необязательно)\n\nhttps://archive.is/WJ1e0",
            "### Дополнительные ссылки\n\n_No response_",
            "### Сохранить в Wayback Machine\n\nДа",
            "### Вставить новый раздел после\n\n" + last_sec,
        ])
        ev = mk_issue_ev("Свой заголовок без префикса", body, labels=[])
        r = IB.handle_issue(ev, self.tmp, fake_wb)
        self.assertTrue(r.changed, r.comment)
        self.assertTrue(r.close)
        self.assertTrue(r.forms_changed)
        self.assertIn("Le Test Media", IB.section_titles(self.tmp, "media"))

    def test_auto_section_by_domain_and_auto_title(self):
        body = "\n".join([
            "### Раздел\n\n" + IB.AUTO_SECTION,
            "### Название нового раздела\n\n_No response_",
            "### Название материала\n\n_No response_",
            "### Адрес материала (URL)\n\nhttps://nashaniva.com/999999",
            "### Ссылка на archive.today (необязательно)\n\n_No response_",
            "### Дополнительные ссылки\n\n_No response_",
            "### Сохранить в Wayback Machine\n\nНет",
        ])
        ev = mk_issue_ev("[Интервью · текст] ", body, labels=[])
        r = IB.handle_issue(ev, self.tmp, fake_wb, fetch_title=lambda u: "Auto Fetched Title")
        self.assertTrue(r.changed, r.comment)
        self.assertIn("Наша Ніва", r.comment)
        self.assertIn("Auto Fetched Title", r.issue_title)

    def test_video_youtube_learning_and_auto_pick(self):
        orig_oembed = IB.fetch_youtube_oembed
        IB.fetch_youtube_oembed = lambda u, **kw: {
            "title": "YT Episode Title",
            "author_url": "https://www.youtube.com/@UniqueTestChannelXYZ",
            "author_name": "UniqueTestChannel",
        }
        try:
            body1 = "\n".join([
                "### Раздел\n\nБелсат",
                "### Название нового раздела\n\n_No response_",
                "### Название материала\n\n_No response_",
                "### Адрес материала (URL)\n\nhttps://www.youtube.com/watch?v=testvid0001",
                "### Резервная копия на Odysee (URL)\n\n_No response_",
                "### Ссылка на archive.today (необязательно)\n\n_No response_",
                "### Дополнительные ссылки\n\n_No response_",
                "### Сохранить в Wayback Machine\n\nНет",
            ])
            r1 = IB.handle_issue(mk_issue_ev("Custom", body1), self.tmp, fake_wb)
            self.assertTrue(r1.changed, r1.comment)

            body2 = body1.replace("### Раздел\n\nБелсат", "### Раздел\n\n" + IB.AUTO_SECTION)
            body2 = body2.replace("testvid0001", "testvid0002")
            r2 = IB.handle_issue(mk_issue_ev("Custom 2", body2), self.tmp, fake_wb)
            self.assertTrue(r2.changed, r2.comment)
            self.assertIn("Белсат", r2.comment)
        finally:
            IB.fetch_youtube_oembed = orig_oembed

    def test_comment_both_long_archive_and_odysee(self):
        body = "\n".join([
            "### Раздел\n\nБелсат",
            "### Название нового раздела\n\n_No response_",
            "### Название материала\n\nVideo Test",
            "### Адрес материала (URL)\n\nhttps://www.youtube.com/watch?v=testvid0003",
            "### Резервная копия на Odysee (URL)\n\n_No response_",
            "### Ссылка на archive.today (необязательно)\n\n_No response_",
            "### Дополнительные ссылки\n\n_No response_",
            "### Сохранить в Wayback Machine\n\nНет",
        ])
        ev = mk_issue_ev("", body)
        r1 = IB.handle_issue(ev, self.tmp, fake_wb)
        self.assertTrue(r1.changed, r1.comment)
        self.assertFalse(r1.close)

        cev = mk_comment_ev(ev, "Ссылки: https://archive.today/2026.12.01-120000/https://example.org и https://odysee.com/@ch/v1.")
        r2 = IB.handle_comment(cev, self.tmp, wayback=fake_wb)
        self.assertTrue(r2.changed, r2.comment)
        self.assertTrue(r2.close)
        self.assertIn("ARCHIVE.IS", r2.comment)
        self.assertIn("ODYSEE", r2.comment)

    def test_missing_local_file_and_retry(self):
        bad_body = "\n".join([
            "### Раздел\n\nБелсат",
            "### Название нового раздела\n\n_No response_",
            "### Название материала\n\nAudio Test",
            "### Адрес материала (URL)\n\nhttps://belsat.eu/test-audio-999",
            "### Дополнительные ссылки\n\nAUDIO=/_posts/files/no_such_file_999.mp3",
            "### Сохранить в Wayback Machine\n\nНет",
        ])
        ev = mk_issue_ev("", bad_body)
        r1 = IB.handle_issue(ev, self.tmp, fake_wb)
        self.assertFalse(r1.changed)
        self.assertIn("не найден", r1.comment)

        existing = next(
            (f for f in os.listdir(os.path.join(self.tmp, "_posts", "files")) if " " not in f),
            None,
        )
        if existing:
            ev["issue"]["body"] = bad_body.replace("no_such_file_999.mp3", existing)
            r2 = IB.handle_comment(mk_comment_ev(ev, "/retry"), self.tmp, wayback=fake_wb)
            self.assertTrue(r2.changed, r2.comment)

    def test_publication_with_mark(self):
        sec = IB.section_titles(self.tmp, "publications")[2]
        body = "\n".join([
            "### Раздел\n\n" + sec,
            "### Название нового раздела\n\n_No response_",
            "### Название материала\n\nSubstack Note",
            "### Адрес материала (URL)\n\nhttps://lab66.substack.com/p/test-999",
            "### Метка (как в текущем списке)\n\nST — Substack",
            "### Ссылка на archive.today (необязательно)\n\n_No response_",
            "### Дополнительные ссылки\n\n_No response_",
            "### Сохранить в Wayback Machine\n\nНет",
            "### Уровень нового раздела\n\nподраздел (2-го уровня)",
        ])
        r = IB.handle_issue(mk_issue_ev("Title without prefix", body, labels=[]), self.tmp, fake_wb)
        self.assertTrue(r.changed, r.comment)
        pubs = yaml.safe_load(open(os.path.join(self.tmp, "_data", "publications.yml"), encoding="utf-8"))
        added = [e for s in pubs["sections"] for e in s["entries"] if e.get("url") == "https://lab66.substack.com/p/test-999"]
        self.assertEqual(len(added), 1)
        self.assertEqual(added[0].get("mark"), "ST")

    def test_project_add_and_check(self):
        body = "\n".join([
            "### Раздел страницы проектов\n\nОсновной список",
            "### Позиция в разделе\n\nВ конец списка",
            "### Название проекта\n\nТестовый проект Alpha",
            "### Описание проекта\n\nОписание с [GitHub](https://github.com/steanlab/test-alpha) внутри.",
            "### Ссылка или путь на сайте (необязательно)\n\nhttps://steanlab.github.io/test-alpha/",
            "### Картинка или логотип (необязательно)\n\n/images/projects/belaes-wind.jpg",
            "### Стиль картинки\n\nФото / сглаженный скриншот (как БелАЭС, badge154)",
            "### Подпись к картинке (для скринридеров, необязательно)\n\n_No response_",
            "### ID проекта (необязательно)\n\n_No response_",
            "### Сохранить в Wayback Machine\n\nНет",
        ])
        r = IB.handle_issue(mk_issue_ev("Проект без префикса", body, labels=[]), self.tmp, fake_wb)
        self.assertTrue(r.changed, r.comment)
        i18n = yaml.safe_load(open(os.path.join(self.tmp, "_data", "i18n.yml"), encoding="utf-8"))
        self.assertTrue(CT.check_projects(self.tmp, i18n))
        self.assertIn("<a href='https://github.com/steanlab/test-alpha'>GitHub</a>", i18n["ru"]["proj_testovyy_proekt_alpha_text"])

    def _proj_label(self, title_key):
        projects = yaml.safe_load(open(os.path.join(self.tmp, "_data", "projects.yml"), encoding="utf-8"))
        i18n = yaml.safe_load(open(os.path.join(self.tmp, "_data", "i18n.yml"), encoding="utf-8"))
        for label, i in IB.project_choices(projects, i18n):
            if projects[i]["title_key"] == title_key:
                return label
        raise AssertionError(title_key)

    def _load_proj(self):
        projects = yaml.safe_load(open(os.path.join(self.tmp, "_data", "projects.yml"), encoding="utf-8"))
        i18n = yaml.safe_load(open(os.path.join(self.tmp, "_data", "i18n.yml"), encoding="utf-8"))
        return projects, i18n

    def _edit_body(self, label, action=IB.ACT_EDIT, confirm=False, **kw):
        fields = {IB.E_TITLE: "", IB.E_DESC: "", IB.E_URL: "", IB.E_IMG: "", IB.E_ALT: "", IB.E_IMG_STYLE: list(IB.PROJ_IMG_STYLES)[0], IB.F_ARCHIVE: "Нет"}
        fields.update(kw)
        parts = ["### %s\n\n%s" % (IB.F_EDIT_PROJECT, label), "### %s\n\n%s" % (IB.F_EDIT_ACTION, action),
                 "### %s\n\n- [%s] %s" % (IB.F_CONFIRM, "X" if confirm else " ", IB.CONFIRM_TEXT)]
        parts += ["### %s\n\n%s" % (k, v or "_No response_") for k, v in fields.items()]
        return "\n".join(parts)

    def test_edit_project_partial_languages_and_url(self):
        label = self._proj_label("proj_malina_title")
        body = self._edit_body(label, **{IB.E_TITLE: "ru=Малина: новое название", IB.E_URL: "-"})
        r = IB.handle_issue(mk_issue_ev("[Проект · правка] ", body), self.tmp, fake_wb)
        self.assertTrue(r.changed, r.comment)
        self.assertTrue(r.close)
        projects, i18n = self._load_proj()
        p = next(x for x in projects if x["title_key"] == "proj_malina_title")
        self.assertNotIn("url", p)
        self.assertEqual(i18n["ru"]["proj_malina_title"], "Малина: новое название")
        self.assertNotEqual(i18n["en"]["proj_malina_title"], "Малина: новое название")
        self.assertTrue(CT.check_projects(self.tmp, i18n))

    def test_edit_project_new_photo_and_nothing_changed(self):
        label = self._proj_label("proj_malina_title")
        r0 = IB.handle_issue(mk_issue_ev("[Проект · правка] ", self._edit_body(label)), self.tmp, fake_wb)
        self.assertFalse(r0.changed)
        self.assertIn("Ничего не изменено", r0.comment)
        body = self._edit_body(label, **{IB.E_IMG: "/images/projects/belaes-wind.jpg", IB.E_ALT: "Тестовая подпись"})
        r = IB.handle_issue(mk_issue_ev("[Проект · правка] ", body), self.tmp, fake_wb)
        self.assertTrue(r.changed, r.comment)
        projects, i18n = self._load_proj()
        p = next(x for x in projects if x["title_key"] == "proj_malina_title")
        self.assertEqual(p["shot"], "/images/projects/belaes-wind.jpg")
        self.assertTrue(p["shot_smooth"])
        self.assertEqual(i18n["pl"][p["shot_alt_key"]], "Тестовая подпись")
        self.assertTrue(CT.check_projects(self.tmp, i18n))
        # убрать картинку: ключ подписи тоже исчезает
        r2 = IB.handle_issue(mk_issue_ev("[Проект · правка] ", self._edit_body(label, **{IB.E_IMG: "-"})), self.tmp, fake_wb)
        self.assertTrue(r2.changed, r2.comment)
        projects, i18n = self._load_proj()
        p = next(x for x in projects if x["title_key"] == "proj_malina_title")
        self.assertNotIn("shot", p)
        self.assertNotIn("proj_malina_shot", i18n["en"])
        self.assertTrue(CT.check_projects(self.tmp, i18n))

    def test_edit_project_bad_image_reports_error(self):
        label = self._proj_label("proj_malina_title")
        body = self._edit_body(label, **{IB.E_IMG: "/images/projects/net-takogo.jpg"})
        r = IB.handle_issue(mk_issue_ev("[Проект · правка] ", body), self.tmp, fake_wb)
        self.assertFalse(r.changed)
        self.assertIn("Проект не изменён", r.comment)

    def test_delete_project_removes_all_keys(self):
        label = self._proj_label("proj_repr_title")
        r = IB.handle_issue(mk_issue_ev("[Проект · правка] ", self._edit_body(label, action=IB.ACT_DELETE, confirm=True)), self.tmp, fake_wb)
        self.assertTrue(r.changed, r.comment)
        projects, i18n = self._load_proj()
        self.assertFalse(any(x["title_key"] == "proj_repr_title" for x in projects))
        for l in IB.LANG_ORDER:
            self.assertNotIn("proj_repr_title", i18n[l])
            self.assertNotIn("proj_repr_text", i18n[l])
        self.assertTrue(CT.check_projects(self.tmp, i18n))

    def test_edit_form_lists_all_projects(self):
        form = IB.build_project_edit_form(self.tmp)
        projects, _ = self._load_proj()
        opts = next(b for b in form["body"] if b.get("id") == "project")["attributes"]["options"]
        self.assertEqual(opts[0], IB.PROJECT_PLACEHOLDER)
        self.assertEqual(len(opts) - 1, len(projects))
        self.assertEqual(len(set(opts)), len(opts))

    def test_delete_media_entry_by_comment(self):
        import add_item as T
        d = T.load(os.path.join(self.tmp, "_data", "media.yml"))
        sec = next(s for s in d["sections"] if s["entries"] and s["entries"][0].get("url"))
        e = sec["entries"][0]
        n_before = sum(len(s["entries"]) for s in d["sections"])
        body = "### Раздел\n\n%s\n### Адрес материала (URL)\n\n%s" % (sec["title"], e["url"])
        iev = mk_issue_ev("[Интервью · текст] x", body, labels=["new-interview"])
        r = IB.handle_comment(mk_comment_ev(iev, "/delete"), self.tmp, wayback=fake_wb)
        self.assertTrue(r.changed, r.comment)
        d2 = T.load(os.path.join(self.tmp, "_data", "media.yml"))
        self.assertEqual(sum(len(s["entries"]) for s in d2["sections"]), n_before - 1)
        self.assertIsNone(T.find_entry(d2, e["url"]))
        import make_latest as ML
        self.assertTrue(ML.is_current(self.tmp))

    def test_delete_on_project_issue_points_to_form(self):
        iev = mk_issue_ev("[Проект] x", "### Название проекта\n\nX\n### Описание проекта\n\nY")
        r = IB.handle_comment(mk_comment_ev(iev, "/удалить"), self.tmp, wayback=fake_wb)
        self.assertFalse(r.changed)
        self.assertIn("форму", r.comment)

    def test_delete_project_needs_confirmation_and_placeholder(self):
        label = self._proj_label("proj_repr_title")
        r = IB.handle_issue(mk_issue_ev("[Проект · правка] ", self._edit_body(label, action=IB.ACT_DELETE)), self.tmp, fake_wb)
        self.assertFalse(r.changed)
        self.assertIn("галочку", r.comment)
        r = IB.handle_issue(mk_issue_ev("[Проект · правка] ", self._edit_body(IB.PROJECT_PLACEHOLDER, confirm=True)), self.tmp, fake_wb)
        self.assertFalse(r.changed)
        self.assertIn("не выбран проект", r.comment)
        projects, _ = self._load_proj()
        self.assertTrue(any(x["title_key"] == "proj_repr_title" for x in projects))

    def _entry_body(self, kind, url, action=IB.ACT_EE_EDIT, confirm=False, **kw):
        fields = {IB.F_EE_TITLE: "", IB.F_EE_NEWURL: "", IB.F_EE_SECTION: "", IB.F_EE_MARK: IB.MARK_KEEP}
        fields.update(kw)
        parts = ["### %s\n\n%s" % (IB.F_EE_KIND, kind), "### %s\n\n%s" % (IB.F_EE_URL, url),
                 "### %s\n\n%s" % (IB.F_EE_ACTION, action),
                 "### %s\n\n- [%s] %s" % (IB.F_CONFIRM, "X" if confirm else " ", IB.CONFIRM_TEXT)]
        parts += ["### %s\n\n%s" % (k, v or "_No response_") for k, v in fields.items()]
        return "\n".join(parts)

    def test_edit_entry_title_section_url(self):
        import add_item as T
        import make_latest as ML
        path = os.path.join(self.tmp, "_data", "media.yml")
        d = T.load(path)
        secs = [s for s in d["sections"] if s["entries"]]
        src, dst = secs[0], secs[-1]
        e = src["entries"][0]
        url = e["url"]
        body = self._entry_body(IB.KIND_MEDIA, url, **{
            IB.F_EE_TITLE: "Новое тестовое название",
            IB.F_EE_SECTION: dst["title"],
            IB.F_EE_NEWURL: "https://example-test-media.org/renamed/"})
        r = IB.handle_issue(mk_issue_ev("[Запись · правка] ", body), self.tmp, fake_wb)
        self.assertTrue(r.changed, r.comment)
        d2 = T.load(path)
        e2 = T.find_entry(d2, "https://example-test-media.org/renamed/")
        self.assertEqual(e2["title"], "Новое тестовое название")
        self.assertIs(d2["sections"][[s["title"] for s in d2["sections"]].index(dst["title"])]["entries"][-1]["url"], e2["url"])
        self.assertIsNone(T.find_entry(d2, url))
        self.assertTrue(ML.is_current(self.tmp))
        r0 = IB.handle_issue(mk_issue_ev("[Запись · правка] ", self._entry_body(IB.KIND_MEDIA, "https://example-test-media.org/renamed/")), self.tmp, fake_wb)
        self.assertFalse(r0.changed)
        self.assertIn("Ничего не изменено", r0.comment)

    def test_edit_publication_mark_and_delete_confirmation(self):
        import add_item as T
        path = os.path.join(self.tmp, "_data", "publications.yml")
        d = T.load(path)
        e = next(x for s in d["sections"] for x in s["entries"] if x.get("url") and not x.get("mark"))
        mark_opt = IB.mark_options(IB.load_marks(self.tmp))[1]
        r = IB.handle_issue(mk_issue_ev("[Запись · правка] ", self._entry_body(IB.KIND_PUB, e["url"], **{IB.F_EE_MARK: mark_opt})), self.tmp, fake_wb)
        self.assertTrue(r.changed, r.comment)
        self.assertEqual(T.find_entry(T.load(path), e["url"])["mark"], mark_opt.split(IB.MARK_SEP)[0])
        r = IB.handle_issue(mk_issue_ev("[Запись · правка] ", self._entry_body(IB.KIND_PUB, e["url"], action=IB.ACT_EE_DELETE)), self.tmp, fake_wb)
        self.assertFalse(r.changed)
        self.assertIn("галочку", r.comment)
        r = IB.handle_issue(mk_issue_ev("[Запись · правка] ", self._entry_body(IB.KIND_PUB, e["url"], action=IB.ACT_EE_DELETE, confirm=True)), self.tmp, fake_wb)
        self.assertTrue(r.changed, r.comment)
        self.assertIsNone(T.find_entry(T.load(path), e["url"]))

    def test_entry_not_found_and_media_mark_rejected(self):
        r = IB.handle_issue(mk_issue_ev("[Запись · правка] ", self._entry_body(IB.KIND_MEDIA, "https://nope.example/none")), self.tmp, fake_wb)
        self.assertFalse(r.changed)
        self.assertIn("не найдена", r.comment)

    def test_image_info_formats(self):
        import zlib
        png = b"\x89PNG\r\n\x1a\n" + struct_pack_ihdr(300, 200)
        self.assertEqual(IB.image_info(png), ("png", (300, 200)))
        self.assertEqual(IB.image_info(b"GIF89a" + b"\x10\x00\x20\x00"), ("gif", (16, 32)))
        jpg = b"\xff\xd8" + b"\xff\xe0\x00\x04\x00\x00" + b"\xff\xc0\x00\x0b\x08\x00\x64\x00\xc8\x01\x01\x11\x00"
        self.assertEqual(IB.image_info(jpg), ("jpg", (200, 100)))
        self.assertEqual(IB.image_info(b"not an image"), (None, None))

    def test_project_image_from_attachment(self):
        png = b"\x89PNG\r\n\x1a\n" + struct_pack_ihdr(640, 320) + b"\x00" * 50
        calls = []

        def fake_dl(url, opener=None, timeout=30):
            calls.append(url)
            return png
        old = IB.download_attachment
        IB.download_attachment = fake_dl
        try:
            label = self._proj_label("proj_malina_title")
            att = "![shot](https://github.com/user-attachments/assets/123e4567-e89b-12d3-a456-426614174000)"
            r = IB.handle_issue(mk_issue_ev("[Проект · правка] ", self._edit_body(label, **{IB.E_IMG: att})), self.tmp, fake_wb)
        finally:
            IB.download_attachment = old
        self.assertTrue(r.changed, r.comment)
        self.assertEqual(len(calls), 1)
        projects, i18n = self._load_proj()
        p = next(x for x in projects if x["title_key"] == "proj_malina_title")
        self.assertTrue(p["shot"].startswith("/images/projects/malina") and p["shot"].endswith(".png"))
        self.assertTrue(os.path.isfile(os.path.join(self.tmp, p["shot"].lstrip("/"))))
        self.assertEqual((p["shot_w"], p["shot_h"]), (640, 320))
        self.assertTrue(CT.check_projects(self.tmp, i18n))

    def test_feeds_include_new_project_and_skip_old(self):
        import xml.dom.minidom
        import make_feeds as MF
        before = MF.outputs(self.tmp)
        self.assertEqual(set(before), {"feed.xml", "feed.json", "ru/feed.xml", "ru/feed.json",
                                       "be/feed.xml", "be/feed.json", "pl/feed.xml", "pl/feed.json"})
        for rel, text in before.items():
            if rel.endswith(".xml"):
                xml.dom.minidom.parseString(text.encode("utf-8"))
            else:
                json.loads(text)
        self.assertEqual(len(json.loads(before["feed.json"])["items"]), len(json.loads(before["ru/feed.json"])["items"]))
        body = "\n".join([
            "### Раздел страницы проектов\n\nОсновной список",
            "### Позиция в разделе\n\nВ конец списка",
            "### Название проекта\n\nru=Лента-проект\nen=Feed project\npl=Projekt do kanału\nbe=Праект для стужкі",
            "### Описание проекта\n\nОписание с [GitHub](https://github.com/steanlab/x) внутри.",
            "### Ссылка или путь на сайте (необязательно)\n\nhttps://steanlab.github.io/feed-test/",
            "### Картинка или логотип (необязательно)\n\n_No response_",
            "### Стиль картинки\n\nФото / сглаженный скриншот (как БелАЭС, badge154)",
            "### Подпись к картинке (для скринридеров, необязательно)\n\n_No response_",
            "### ID проекта (необязательно)\n\n_No response_",
            "### Сохранить в Wayback Machine\n\nНет",
        ])
        r = IB.handle_issue(mk_issue_ev("[Проект] x", body, labels=[]), self.tmp, fake_wb)
        self.assertTrue(r.changed, r.comment)
        after = MF.outputs(self.tmp)
        for rel in before:
            self.assertEqual(after[rel], open(os.path.join(self.tmp, rel), encoding="utf-8").read())
        pl = json.loads(after["pl/feed.json"])
        self.assertEqual(pl["items"][0]["title"], "Projekt do kanału")
        self.assertEqual(pl["items"][0]["url"], "https://steanlab.github.io/feed-test/")
        self.assertEqual(json.loads(after["ru/feed.json"])["items"][0]["tags"], ["Проект"])
        self.assertEqual(len(json.loads(after["feed.json"])["items"]), len(json.loads(before["feed.json"])["items"]) + 1)

    def test_ignores_stranger(self):
        ev = mk_issue_ev("[Интервью · текст] x", "### Раздел\n\nБелсат\n### Адрес материала (URL)\n\nhttps://belsat.eu/1", actor="stranger")
        with tempfile.TemporaryDirectory() as out_dir:
            ev_path = os.path.join(out_dir, "ev.json")
            with open(ev_path, "w", encoding="utf-8") as fh:
                json.dump(ev, fh)
            old_owner = os.environ.get("REPO_OWNER")
            os.environ["REPO_OWNER"] = "steanlab"
            try:
                r = IB.cmd_run(types.SimpleNamespace(event=ev_path, root=self.tmp, out=out_dir), wayback=fake_wb)
            finally:
                if old_owner is None:
                    os.environ.pop("REPO_OWNER", None)
                else:
                    os.environ["REPO_OWNER"] = old_owner
            self.assertFalse(r.changed)
            self.assertEqual(r.comment, "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
