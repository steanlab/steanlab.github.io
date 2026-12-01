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
