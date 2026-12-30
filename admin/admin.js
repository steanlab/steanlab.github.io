(function () {
  "use strict";

  var OWNER = "steanlab";
  var REPO = "steanlab.github.io";
  var BRANCH = "main";
  var SESSION_KEY = "steanlab_admin_pat";
  var LANGS = ["en", "ru", "be", "pl"];
  var KNOWN_MIRRORS = { CONIFER: 1, GHOSTARCHIVE: 1, "TELEGRA.PH": 1, MEDIUM: 1, TXT: 1, SCREENSHOT: 1, ODYSEE: 1 };
  var LANG_CODES = { RU: 1, BE: 1, BY: 1, EN: 1, UA: 1, PL: 1 };
  var TRACKING_PARAMS = { fbclid: 1, gclid: 1, yclid: 1, mc_cid: 1, mc_eid: 1 };
  var MEDIA_HEADER = "# Данные страницы, перенесённые из _posts/2014-3-2-interview.md скриптом tools/archive_data.py.\n# Порядок разделов и записей, заголовки, подписи ссылок и тексты сохранены как в источнике.\n# Описание структуры и найденные дефекты: REPORT.md\n";
  var PUB_HEADER = "# Данные страницы, перенесённые из _posts/2014-3-3-bibliography.md скриптом tools/archive_data.py.\n# Порядок разделов и записей, заголовки, подписи ссылок и тексты сохранены как в источнике.\n# Описание структуры и найденные дефекты: REPORT.md\n";
  var ADDED_HEADER = "# Когда запись была добавлена через форму issue: адрес материала → дата (ГГГГ-ММ-ДД). Пишет tools/add_item.py.\n# У записей, которых здесь нет, дата берётся из метки времени ссылки на веб-архив (≈ дата).\n";

  var state = {
    token: "",
    tab: "media",
    q: "",
    secFilter: "",
    selected: null,
    isNew: false,
    newSecOpen: false,
    busy: false,
    status: null,
    pendingUpload: null,
    data: null
  };

  var root = document.getElementById("app");

  function el(tag, attrs, children) {
    var node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        var v = attrs[k];
        if (v === null || v === undefined || v === false) return;
        if (k === "className") node.className = v;
        else if (k === "value") node.value = v;
        else if (k === "checked") node.checked = !!v;
        else if (k === "disabled") node.disabled = !!v;
        else if (k.indexOf("on") === 0 && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
        else node.setAttribute(k, v === true ? "" : String(v));
      });
    }
    if (children !== undefined && children !== null) {
      (Array.isArray(children) ? children : [children]).forEach(function (c) {
        if (c === null || c === undefined || c === false) return;
        node.appendChild(typeof c === "string" || typeof c === "number" ? document.createTextNode(String(c)) : c);
      });
    }
    return node;
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function norm(s) {
    return String(s || "").toLowerCase().replace(/\u0451/g, "\u0435");
  }

  function balanced(s, a, b) {
    var n = 0;
    for (var i = 0; i < s.length; i++) {
      if (s[i] === a) n++;
      else if (s[i] === b) n--;
      if (n < 0) return false;
    }
    return n === 0;
  }

  function urlKey(u) {
    try {
      var p = new URL(u);
      var path = p.pathname.replace(/\/+$/, "") || "/";
      return p.protocol.toLowerCase() + "//" + p.host.toLowerCase() + path + p.search;
    } catch (e) {
      return String(u || "");
    }
  }

  function stripTracking(raw) {
    try {
      var u = new URL(raw);
      var del = [];
      u.searchParams.forEach(function (_, k) {
        var kl = k.toLowerCase();
        if (kl.indexOf("utm_") === 0 || TRACKING_PARAMS[kl]) del.push(k);
      });
      del.forEach(function (k) { u.searchParams.delete(k); });
      return u.toString();
    } catch (e) {
      return raw;
    }
  }

  function inferLinkType(label, url) {
    var k = String(label || "").replace(/[\s_()]+/g, "").toUpperCase();
    if (String(url || "").toLowerCase().slice(-4) === ".mp3" || k === "AUDIO" || k === "ПАДКАСТ") return "audio";
    if (k.indexOf("WEBARCHIVE") === 0 || k.indexOf("WEARCHIVE") === 0) return "web_archive";
    if (k.indexOf("ARCHIVE.IS") === 0 || k.indexOf("ARCIVE.IS") === 0) return "archive_is";
    if (LANG_CODES[k]) return "language_version";
    if (KNOWN_MIRRORS[k]) return "mirror";
    return "other";
  }

  function todayIso() {
    return new Date().toISOString().slice(0, 10);
  }

  function b64ToUtf8(b64) {
    var bin = atob(b64.replace(/\s+/g, ""));
    var bytes = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return new TextDecoder("utf-8").decode(bytes);
  }

  function utf8ToB64(str) {
    var bytes = new TextEncoder().encode(str);
    var bin = "";
    for (var i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
    return btoa(bin);
  }

  function leadingComments(text) {
    var lines = String(text || "").replace(/\r\n/g, "\n").split("\n");
    var out = [];
    for (var i = 0; i < lines.length; i++) {
      if (lines[i].indexOf("#") === 0) out.push(lines[i]);
      else break;
    }
    return out.length ? out.join("\n") + "\n" : "";
  }

  function dumpYaml(header, obj) {
    return header + jsyaml.dump(obj, { lineWidth: -1, noRefs: true, quotingType: "'" });
  }

  function api(path, opts) {
    opts = opts || {};
    var headers = Object.assign({
      Accept: "application/vnd.github+json",
      Authorization: "Bearer " + state.token
    }, opts.headers || {});
    return fetch("https://api.github.com/repos/" + OWNER + "/" + REPO + path, {
      method: opts.method || "GET",
      headers: headers,
      body: opts.body ? JSON.stringify(opts.body) : undefined,
      cache: "no-store"
    }).then(function (resp) {
      return resp.text().then(function (txt) {
        var json = null;
        try { json = txt ? JSON.parse(txt) : null; } catch (e) {}
        if (!resp.ok) {
          var msg = (json && json.message) ? json.message : ("HTTP " + resp.status);
          throw new Error(msg);
        }
        return json;
      });
    });
  }

  function loadFile(path, fallbackHeader) {
    return api("/contents/" + path + "?ref=" + encodeURIComponent(BRANCH)).then(function (res) {
      var raw = b64ToUtf8(res.content);
      return {
        path: path,
        header: leadingComments(raw) || fallbackHeader || "",
        data: jsyaml.load(raw)
      };
    });
  }

  function loadAll() {
    state.busy = true;
    state.status = { ok: true, text: "Загрузка данных из GitHub…" };
    render();
    return Promise.all([
      loadFile("_data/media.yml", MEDIA_HEADER),
      loadFile("_data/publications.yml", PUB_HEADER),
      loadFile("_data/projects.yml", ""),
      loadFile("_data/i18n.yml", ""),
      loadFile("_data/added.yml", ADDED_HEADER),
      loadFile("_data/marks.yml", "")
    ]).then(function (res) {
      state.data = {
        media: res[0],
        publications: res[1],
        projects: res[2],
        i18n: res[3],
        added: res[4],
        marks: res[5]
      };
      state.busy = false;
      state.selected = null;
      state.isNew = false;
      state.pendingUpload = null;
      state.status = { ok: true, text: "Данные загружены с ветки " + BRANCH + "." };
      render();
    }).catch(function (err) {
      state.busy = false;
      state.status = { ok: false, text: "Ошибка загрузки: " + err.message };
      render();
    });
  }

  function commitFiles(changes, message) {
    state.busy = true;
    state.status = { ok: true, text: "Сохранение в GitHub…" };
    render();
    var headSha;
    return api("/git/ref/heads/" + encodeURIComponent(BRANCH)).then(function (ref) {
      headSha = ref.object.sha;
      return api("/git/commits/" + headSha);
    }).then(function (commit) {
      var baseTree = commit.tree.sha;
      return Promise.all(changes.map(function (ch) {
        var b64 = ch.contentBase64 !== undefined ? ch.contentBase64 : utf8ToB64(ch.contentUtf8);
        return api("/git/blobs", {
          method: "POST",
          body: { content: b64, encoding: "base64" }
        }).then(function (blob) {
          return { path: ch.path, mode: "100644", type: "blob", sha: blob.sha };
        });
      })).then(function (treeItems) {
        return api("/git/trees", {
          method: "POST",
          body: { base_tree: baseTree, tree: treeItems }
        });
      });
    }).then(function (newTree) {
      return api("/git/commits", {
        method: "POST",
        body: { message: message, tree: newTree.sha, parents: [headSha] }
      });
    }).then(function (newCommit) {
      return api("/git/refs/heads/" + encodeURIComponent(BRANCH), {
        method: "PATCH",
        body: { sha: newCommit.sha, force: false }
      });
    }).then(function () {
      state.busy = false;
      state.pendingUpload = null;
      state.status = { ok: true, text: "Сохранено! check.yml обновит кэш и запустит сборку сайта через ~1–2 минуты." };
      render();
    }).catch(function (err) {
      state.busy = false;
      state.status = { ok: false, text: "Не удалось сохранить: " + err.message + " (обновите данные из GitHub и повторите)" };
      render();
    });
  }

  function allArchiveUrls(doc) {
    var set = {};
    (doc.sections || []).forEach(function (s) {
      (s.entries || []).forEach(function (e) {
        if (e.url) { set[e.url] = true; set[urlKey(e.url)] = true; }
        (e.links || []).forEach(function (l) {
          if (l.url) { set[l.url] = true; set[urlKey(l.url)] = true; }
        });
      });
    });
    return set;
  }

  function cloneJson(x) {
    return JSON.parse(JSON.stringify(x));
  }

  function renderAuth() {
    var input = el("input", { type: "password", placeholder: "github_pat_..." });
    var form = el("div", { className: "auth-box" }, [
      el("h2", null, "Админка steanlab.github.io"),
      el("p", { className: "note" }, "Введите Fine-Grained PAT (права только Contents: Read and write на этот репозиторий). Токен хранится в sessionStorage и удаляется при закрытии вкладки."),
      el("div", { className: "field" }, [
        el("label", null, "GitHub Token"),
        input
      ]),
      el("div", { className: "row-actions" }, [
        el("button", {
          className: "primary",
          onClick: function () {
            var val = input.value.trim();
            if (!val) return;
            state.token = val;
            try { sessionStorage.setItem(SESSION_KEY, val); } catch (e) {}
            loadAll();
          }
        }, "Войти и загрузить данные")
      ])
    ]);
    root.appendChild(form);
  }

  function renderArchiveTab(kind) {
    var fileObj = state.data[kind];
    var doc = fileObj.data;
    var marks = (state.data.marks.data || []);
    var sections = doc.sections || [];
    var rows = [];
    sections.forEach(function (s, si) {
      (s.entries || []).forEach(function (e, ei) {
        if (!e.title || !e.url) return;
        rows.push({ si: si, ei: ei, sec: s.title, e: e, hay: norm(e.title + " " + s.title + " " + e.url) });
      });
    });

    var words = norm(state.q).split(/\s+/).filter(Boolean);
    var filtered = rows.filter(function (r) {
      if (state.secFilter && r.sec !== state.secFilter) return false;
      return !words.length || words.every(function (w) { return r.hay.indexOf(w) !== -1; });
    });

    var secOpts = [el("option", { value: "" }, "Все разделы (" + sections.length + ")")].concat(
      sections.map(function (s) { return el("option", { value: s.title }, s.title); })
    );
    var secSel = el("select", {
      value: state.secFilter,
      onChange: function (ev) { state.secFilter = ev.target.value; render(); }
    }, secOpts);
    secSel.value = state.secFilter;

    var qInp = el("input", {
      type: "search",
      placeholder: "Поиск по заголовку, изданию или URL…",
      value: state.q,
      onInput: function (ev) {
        state.q = ev.target.value;
        var pos = ev.target.selectionStart;
        render();
        var nextQ = document.getElementById("archive-q");
        if (nextQ) { nextQ.focus(); nextQ.setSelectionRange(pos, pos); }
      },
      id: "archive-q"
    });

    var listUl = el("ul", { className: "list" }, filtered.slice(0, 200).map(function (r) {
      var active = !state.isNew && state.selected && state.selected.si === r.si && state.selected.ei === r.ei;
      return el("li", null, el("button", {
        className: "list-btn" + (active ? " active" : ""),
        onClick: function () {
          state.isNew = false;
          state.selected = { si: r.si, ei: r.ei, draft: cloneJson(r.e), secIdx: r.si };
          render();
        }
      }, [
        (r.e.mark ? "[" + r.e.mark + "] " : "") + r.e.title,
        el("span", { className: "list-meta" }, r.sec)
      ]));
    }));

    var newSecBox = null;
    if (state.newSecOpen) {
      var nsTitle = el("input", { type: "text", placeholder: "Название нового раздела" });
      var nsLevel = el("select", null, [
        el("option", { value: "1" }, "Основной (уровень 1)"),
        el("option", { value: "2" }, "Подраздел (уровень 2)")
      ]);
      if (kind === "publications") nsLevel.value = "2";
      var nsAfter = el("select", null, [el("option", { value: "-1" }, "В самое начало")].concat(
        sections.map(function (s, idx) { return el("option", { value: String(idx) }, "После: " + s.title); })
      ));
      nsAfter.value = String(sections.length - 1);

      newSecBox = el("div", { className: "subbox" }, [
        el("div", { className: "field" }, [el("label", null, "Новый раздел"), nsTitle]),
        kind === "publications" ? el("div", { className: "field" }, [el("label", null, "Уровень"), nsLevel]) : null,
        el("div", { className: "field" }, [el("label", null, "Позиция"), nsAfter]),
        el("div", { className: "row-actions" }, [
          el("button", {
            className: "primary",
            disabled: state.busy,
            onClick: function () {
              var t = nsTitle.value.trim().replace(/\s+/g, " ");
              if (!t || t[0] === "#" || !balanced(t, "[", "]")) {
                state.status = { ok: false, text: "Некорректное название раздела." }; render(); return;
              }
              if (sections.some(function (s) { return s.title.toLowerCase() === t.toLowerCase(); })) {
                state.status = { ok: false, text: "Раздел «" + t + "» уже существует." }; render(); return;
              }
              var pos = parseInt(nsAfter.value, 10) + 1;
              var lvl = kind === "publications" ? parseInt(nsLevel.value, 10) : 1;
              var nextDoc = cloneJson(doc);
              nextDoc.sections.splice(pos, 0, { title: t, level: lvl, entries: [] });
              commitFiles([{ path: fileObj.path, contentUtf8: dumpYaml(fileObj.header, nextDoc) }], "Новый раздел: " + t)
                .then(function () { fileObj.data = nextDoc; state.newSecOpen = false; state.secFilter = t; render(); });
            }
          }, "Создать раздел"),
          el("button", { onClick: function () { state.newSecOpen = false; render(); } }, "Отмена")
        ])
      ]);
    }

    var left = el("div", { className: "panel" }, [
      el("div", { className: "row-actions field" }, [
        el("button", {
          className: "primary",
          onClick: function () {
            var defSec = Math.max(0, sections.findIndex(function (s) { return s.title === state.secFilter; }));
            state.isNew = true;
            state.selected = { secIdx: defSec, draft: { title: "", url: "", links: [] } };
            render();
          }
        }, "+ Новая запись"),
        el("button", { onClick: function () { state.newSecOpen = !state.newSecOpen; render(); } }, "+ Раздел")
      ]),
      newSecBox,
      el("div", { className: "field" }, qInp),
      el("div", { className: "field" }, secSel),
      el("div", { className: "note" }, "Показано: " + Math.min(filtered.length, 200) + " из " + filtered.length + " (всего " + rows.length + ")"),
      listUl
    ]);

    var right;
    if (!state.selected) {
      right = el("div", { className: "panel" }, el("p", { className: "note" }, "Выберите запись слева для редактирования или нажмите «+ Новая запись»."));
    } else {
      var sel = state.selected;
      var draft = sel.draft;
      var titleInp = el("input", {
        type: "text", value: draft.title || "",
        onInput: function (e) { draft.title = e.target.value; }
      });
      var urlInp = el("input", {
        type: "url", value: draft.url || "", placeholder: "https://",
        onInput: function (e) { draft.url = e.target.value; }
      });
      var targetSecSel = el("select", {
        onChange: function (e) { sel.secIdx = parseInt(e.target.value, 10); }
      }, sections.map(function (s, idx) { return el("option", { value: String(idx) }, s.title); }));
      targetSecSel.value = String(sel.secIdx);

      var markSel = null;
      if (kind === "publications") {
        markSel = el("select", {
          onChange: function (e) {
            if (e.target.value) draft.mark = e.target.value;
            else delete draft.mark;
          }
        }, [el("option", { value: "" }, "без метки")].concat(marks.map(function (m) {
          return el("option", { value: m.code }, m.code + " — " + m.name);
        })));
        markSel.value = draft.mark || "";
      }

      var links = draft.links || [];
      var linksBox = el("div", { className: "field" }, [
        el("label", null, "Дополнительные ссылки")
      ].concat(links.map(function (l, li) {
        if (!l.url && l.text !== undefined) {
          return el("div", { className: "link-row" }, [
            el("span", { className: "note" }, "Текст: " + l.text),
            el("span"),
            el("button", {
              className: "danger",
              onClick: function () { links.splice(li, 1); render(); }
            }, "×")
          ]);
        }
        return el("div", { className: "link-row" }, [
          el("input", {
            type: "text", value: l.label || "", placeholder: "WEBARCHIVE / ARCHIVE.IS / RU",
            onInput: function (e) { l.label = e.target.value; }
          }),
          el("input", {
            type: "url", value: l.url || "", placeholder: "https://",
            onInput: function (e) { l.url = e.target.value; }
          }),
          el("button", {
            className: "danger",
            onClick: function () { links.splice(li, 1); render(); }
          }, "×")
        ]);
      })).concat([
        el("div", { className: "row-actions" }, [
          el("button", { onClick: function () { draft.links = draft.links || []; draft.links.push({ label: "WEBARCHIVE", url: "" }); render(); } }, "+ WEBARCHIVE"),
          el("button", { onClick: function () { draft.links = draft.links || []; draft.links.push({ label: "ARCHIVE.IS", url: "" }); render(); } }, "+ ARCHIVE.IS"),
          el("button", { onClick: function () { draft.links = draft.links || []; draft.links.push({ label: "ODYSEE", url: "" }); render(); } }, "+ ODYSEE"),
          el("button", { onClick: function () { draft.links = draft.links || []; draft.links.push({ label: "RU", url: "" }); render(); } }, "+ Версия/др."),
          el("button", {
            onClick: function () {
              var u = stripTracking(draft.url.trim());
              if (u) window.open("https://archive.ph/?run=1&url=" + encodeURIComponent(u), "_blank", "noopener");
            }
          }, "Открыть archive.today")
        ])
      ]));

      right = el("div", { className: "panel" }, [
        el("h3", null, state.isNew ? "Новая запись" : "Редактирование записи"),
        el("div", { className: "field" }, [el("label", null, "Раздел"), targetSecSel]),
        el("div", { className: "field" }, [el("label", null, "Название"), titleInp]),
        el("div", { className: "field" }, [el("label", null, "Основной адрес (URL)"), urlInp]),
        markSel ? el("div", { className: "field" }, [el("label", null, "Метка"), markSel]) : null,
        linksBox,
        el("div", { className: "row-actions" }, [
          el("button", {
            className: "primary",
            disabled: state.busy,
            onClick: function () {
              var title = (draft.title || "").trim().replace(/\s+/g, " ");
              var url = stripTracking((draft.url || "").trim());
              if (!title || title.length > 400 || !balanced(title, "[", "]")) {
                state.status = { ok: false, text: "Проверьте название (не пустое, до 400 символов, парные [])." }; render(); return;
              }
              if (!/^https?:\/\/\S+$/.test(url) || !balanced(url, "(", ")")) {
                state.status = { ok: false, text: "Некорректный основной URL." }; render(); return;
              }

              var nextDoc = cloneJson(doc);
              var origEntry = !state.isNew ? nextDoc.sections[sel.si].entries[sel.ei] : null;
              var ownUrls = {};
              if (origEntry) {
                if (origEntry.url) { ownUrls[origEntry.url] = true; ownUrls[urlKey(origEntry.url)] = true; }
                (origEntry.links || []).forEach(function (l) { if (l.url) { ownUrls[l.url] = true; ownUrls[urlKey(l.url)] = true; } });
              }
              var used = allArchiveUrls(nextDoc);
              if (!ownUrls[url] && !ownUrls[urlKey(url)] && (used[url] || used[urlKey(url)])) {
                state.status = { ok: false, text: "Такой URL уже есть в архиве." }; render(); return;
              }

              var cleanLinks = [];
              for (var i = 0; i < (draft.links || []).length; i++) {
                var l = draft.links[i];
                if (!l.url && l.text !== undefined) { cleanLinks.push({ text: l.text }); continue; }
                var lbl = (l.label || "").trim();
                var lu = (l.url || "").trim();
                if (!lbl && !lu) continue;
                if (!lbl || !/^(https?:\/\/\S+|\/_posts\/files\/\S+)$/.test(lu)) {
                  state.status = { ok: false, text: "Некорректная доп. ссылка: " + lbl + " " + lu }; render(); return;
                }
                cleanLinks.push({ label: lbl, type: inferLinkType(lbl, lu), url: lu });
              }

              var newEntry = {};
              if (draft.mark) newEntry.mark = draft.mark;
              else if (draft.lead) newEntry.lead = draft.lead;
              newEntry.title = title;
              newEntry.url = url;
              if (draft.plain) newEntry.plain = true;
              if (cleanLinks.length) newEntry.links = cleanLinks;

              if (state.isNew) {
                nextDoc.sections[sel.secIdx].entries.push(newEntry);
              } else if (sel.secIdx === sel.si) {
                nextDoc.sections[sel.si].entries[sel.ei] = newEntry;
              } else {
                nextDoc.sections[sel.si].entries.splice(sel.ei, 1);
                nextDoc.sections[sel.secIdx].entries.push(newEntry);
              }

              var nextAdded = cloneJson(state.data.added.data || {});
              var addedChanged = false;
              if (state.isNew) {
                nextAdded[url] = todayIso();
                addedChanged = true;
              } else if (origEntry && origEntry.url !== url) {
                var oldKey = Object.keys(nextAdded).find(function (k) { return k === origEntry.url || urlKey(k) === urlKey(origEntry.url); });
                if (oldKey) {
                  var dval = nextAdded[oldKey];
                  delete nextAdded[oldKey];
                  nextAdded[url] = dval;
                  addedChanged = true;
                }
              }

              var changes = [{ path: fileObj.path, contentUtf8: dumpYaml(fileObj.header, nextDoc) }];
              if (addedChanged) changes.push({ path: state.data.added.path, contentUtf8: dumpYaml(state.data.added.header, nextAdded) });

              var msg = (state.isNew ? "Добавлено: " : "Изменено: ") + title.slice(0, 70);
              commitFiles(changes, msg).then(function () {
                if (state.status.ok) {
                  fileObj.data = nextDoc;
                  if (addedChanged) state.data.added.data = nextAdded;
                  state.selected = null;
                  state.isNew = false;
                  render();
                }
              });
            }
          }, "Сохранить в GitHub"),
          !state.isNew ? el("button", {
            className: "danger",
            disabled: state.busy,
            onClick: function () {
              if (!window.confirm("Удалить запись «" + draft.title + "»?")) return;
              var nextDoc = cloneJson(doc);
              var removed = nextDoc.sections[sel.si].entries.splice(sel.ei, 1)[0];
              var nextAdded = cloneJson(state.data.added.data || {});
              var addedChanged = false;
              Object.keys(nextAdded).forEach(function (k) {
                if (k === removed.url || urlKey(k) === urlKey(removed.url)) { delete nextAdded[k]; addedChanged = true; }
              });
              var changes = [{ path: fileObj.path, contentUtf8: dumpYaml(fileObj.header, nextDoc) }];
              if (addedChanged) changes.push({ path: state.data.added.path, contentUtf8: dumpYaml(state.data.added.header, nextAdded) });
              commitFiles(changes, "Удалено: " + String(removed.title || removed.url).slice(0, 70)).then(function () {
                if (state.status.ok) {
                  fileObj.data = nextDoc;
                  if (addedChanged) state.data.added.data = nextAdded;
                  state.selected = null;
                  render();
                }
              });
            }
          }, "Удалить") : null
        ])
      ]);
    }
    return el("div", { className: "grid" }, [left, right]);
  }

  function slugifyProject(text, usedKeys) {
    var tr = {
      а: "a", б: "b", в: "v", г: "g", д: "d", е: "e", ё: "yo", ж: "zh", з: "z", и: "i", й: "y", і: "i",
      к: "k", л: "l", м: "m", н: "n", о: "o", п: "p", р: "r", с: "s", т: "t", у: "u", ў: "u", ф: "f",
      х: "h", ц: "ts", ч: "ch", ш: "sh", щ: "sch", ъ: "", ы: "y", ь: "", э: "e", ю: "yu", я: "ya"
    };
    var s = String(text || "").toLowerCase().split("").map(function (c) { return tr[c] !== undefined ? tr[c] : c; }).join("");
    s = s.replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 28).replace(/^_+|_+$/g, "") || "item";
    var cand = s, n = 2;
    while (usedKeys["proj_" + cand + "_title"] || usedKeys["proj_" + cand + "_text"] || usedKeys["proj_" + cand + "_shot"]) {
      cand = s.slice(0, 24) + "_" + n; n++;
    }
    return cand;
  }

  function renderProjectsTab() {
    var projFile = state.data.projects;
    var i18nFile = state.data.i18n;
    var projects = projFile.data || [];
    var i18n = i18nFile.data || {};
    var qWords = norm(state.q).split(/\s+/).filter(Boolean);

    var filtered = projects.map(function (p, idx) {
      var enT = (i18n.en && i18n.en[p.title_key]) || p.title_key;
      return { p: p, idx: idx, title: enT, hay: norm(enT + " " + (p.url || "") + " " + (p.group || "main")) };
    }).filter(function (r) {
      return !qWords.length || qWords.every(function (w) { return r.hay.indexOf(w) !== -1; });
    });

    var left = el("div", { className: "panel" }, [
      el("div", { className: "row-actions field" }, [
        el("button", {
          className: "primary",
          onClick: function () {
            state.isNew = true;
            state.pendingUpload = null;
            state.selected = {
              idx: -1,
              group: "main",
              pos: "end",
              slug: "",
              url: "",
              imgMode: "none",
              imgPath: "",
              ml: {
                title: { en: "", ru: "", be: "", pl: "" },
                text: { en: "", ru: "", be: "", pl: "" },
                shot: { en: "", ru: "", be: "", pl: "" }
              }
            };
            render();
          }
        }, "+ Новый проект")
      ]),
      el("div", { className: "field" }, el("input", {
        type: "search", placeholder: "Поиск проекта…", value: state.q,
        onInput: function (e) { state.q = e.target.value; render(); }
      })),
      el("ul", { className: "list" }, filtered.map(function (r) {
        var active = !state.isNew && state.selected && state.selected.idx === r.idx;
        return el("li", null, el("button", {
          className: "list-btn" + (active ? " active" : ""),
          onClick: function () {
            var p = r.p;
            var imgMode = "none";
            if (p.image) imgMode = "logo";
            else if (p.shot) imgMode = (p.shot_smooth || p.shot_photo) ? "photo" : "pixel";
            var ml = { title: {}, text: {}, shot: {} };
            LANGS.forEach(function (l) {
              ml.title[l] = (i18n[l] && i18n[l][p.title_key]) || "";
              ml.text[l] = (i18n[l] && p.text_key && i18n[l][p.text_key]) || "";
              ml.shot[l] = (i18n[l] && p.shot_alt_key && i18n[l][p.shot_alt_key]) || "";
            });
            state.isNew = false;
            state.pendingUpload = null;
            state.selected = {
              idx: r.idx,
              group: p.group === "hardware" ? "hardware" : "main",
              url: p.local ? ("local:" + p.url) : (p.url || ""),
              imgMode: imgMode,
              imgPath: p.image || p.shot || "",
              ml: ml
            };
            render();
          }
        }, [
          r.title,
          el("span", { className: "list-meta" }, (r.p.group === "hardware" ? "Электроника" : "Основной") + (r.p.added ? " · " + r.p.added : ""))
        ]));
      }))
    ]);

    var right;
    if (!state.selected) {
      right = el("div", { className: "panel" }, el("p", { className: "note" }, "Выберите проект слева или нажмите «+ Новый проект»."));
    } else {
      var sel = state.selected;
      var groupSel = el("select", {
        onChange: function (e) { sel.group = e.target.value; }
      }, [
        el("option", { value: "main" }, "Основной список"),
        el("option", { value: "hardware" }, "Электроника и открытый код")
      ]);
      groupSel.value = sel.group;

      var posSel = null;
      if (state.isNew) {
        posSel = el("select", { onChange: function (e) { sel.pos = e.target.value; } }, [
          el("option", { value: "end" }, "В конец раздела"),
          el("option", { value: "start" }, "В начало раздела")
        ]);
        posSel.value = sel.pos;
      }

      var imgModeSel = el("select", { onChange: function (e) { sel.imgMode = e.target.value; render(); } }, [
        el("option", { value: "none" }, "Без картинки"),
        el("option", { value: "photo" }, "Фото / сглаженный скриншот"),
        el("option", { value: "pixel" }, "Пиксель-арт"),
        el("option", { value: "logo" }, "Логотип слева (только основной список)")
      ]);
      imgModeSel.value = sel.imgMode;

      var fileInp = el("input", {
        type: "file",
        accept: "image/png,image/jpeg,image/gif,image/webp",
        onChange: function (e) {
          var f = e.target.files && e.target.files[0];
          if (!f) return;
          if (f.size > 6 * 1024 * 1024) {
            state.status = { ok: false, text: "Файл больше 6 МБ." }; render(); return;
          }
          var reader = new FileReader();
          reader.onload = function () {
            var dataUrl = reader.result;
            var img = new Image();
            img.onload = function () {
              var safeName = f.name.toLowerCase().replace(/[^a-z0-9._-]+/g, "-");
              var targetPath = "/images/projects/" + safeName;
              state.pendingUpload = {
                repoPath: targetPath.slice(1),
                base64: String(dataUrl).split(",")[1],
                dataUrl: dataUrl,
                w: img.naturalWidth,
                h: img.naturalHeight
              };
              sel.imgPath = targetPath;
              if (sel.imgMode === "none") sel.imgMode = "photo";
              render();
            };
            img.src = dataUrl;
          };
          reader.readAsDataURL(f);
        }
      });

      function mlSection(label, field, isArea) {
        return el("div", { className: "subbox" }, [
          el("div", { className: "row-actions field" }, [
            el("strong", null, label),
            el("button", {
              onClick: function () {
                var base = sel.ml[field].en;
                LANGS.forEach(function (l) { if (!sel.ml[field][l]) sel.ml[field][l] = base; });
                render();
              }
            }, "Заполнить пустые из EN")
          ]),
          el("div", { className: "lang-grid" }, LANGS.map(function (l) {
            var ctrl = el(isArea ? "textarea" : "input", {
              type: isArea ? null : "text",
              value: sel.ml[field][l] || "",
              onInput: function (e) { sel.ml[field][l] = e.target.value; }
            });
            return el("div", { className: "field" }, [el("label", null, l.toUpperCase()), ctrl]);
          }))
        ]);
      }

      right = el("div", { className: "panel" }, [
        el("h3", null, state.isNew ? "Новый проект" : "Редактирование проекта"),
        el("div", { className: "two-col" }, [
          el("div", { className: "field" }, [el("label", null, "Раздел"), groupSel]),
          posSel ? el("div", { className: "field" }, [el("label", null, "Позиция"), posSel]) :
            el("div", { className: "field" }, [el("label", null, "Порядок"), el("div", { className: "row-actions" }, [
              el("button", { disabled: sel.idx <= 0 || state.busy, onClick: function () {
                var np = cloneJson(projects);
                var tmp = np[sel.idx - 1]; np[sel.idx - 1] = np[sel.idx]; np[sel.idx] = tmp;
                commitFiles([{ path: projFile.path, contentUtf8: dumpYaml(projFile.header, np) }], "Порядок проектов")
                  .then(function () { if (state.status.ok) { projFile.data = np; sel.idx--; render(); } });
              } }, "↑ Выше"),
              el("button", { disabled: sel.idx >= projects.length - 1 || state.busy, onClick: function () {
                var np = cloneJson(projects);
                var tmp = np[sel.idx + 1]; np[sel.idx + 1] = np[sel.idx]; np[sel.idx] = tmp;
                commitFiles([{ path: projFile.path, contentUtf8: dumpYaml(projFile.header, np) }], "Порядок проектов")
                  .then(function () { if (state.status.ok) { projFile.data = np; sel.idx++; render(); } });
              } }, "↓ Ниже")
            ])])
        ]),
        state.isNew ? el("div", { className: "field" }, [
          el("label", null, "ID slug (латиницей, необязательно)"),
          el("input", { type: "text", value: sel.slug || "", placeholder: "x220", onInput: function (e) { sel.slug = e.target.value; } })
        ]) : null,
        el("div", { className: "field" }, [
          el("label", null, "Ссылка (https://..., /stat/... или local:about/#publications)"),
          el("input", { type: "text", value: sel.url || "", onInput: function (e) { sel.url = e.target.value; } })
        ]),
        mlSection("Название (4 языка)", "title", false),
        mlSection("Описание (4 языка, можно HTML <a href='...'>)", "text", true),
        el("div", { className: "two-col" }, [
          el("div", { className: "field" }, [el("label", null, "Стиль картинки"), imgModeSel]),
          sel.imgMode !== "none" ? el("div", { className: "field" }, [
            el("label", null, "Путь к картинке"),
            el("input", { type: "text", value: sel.imgPath || "", placeholder: "/images/projects/...", onInput: function (e) { sel.imgPath = e.target.value; } })
          ]) : null
        ]),
        sel.imgMode !== "none" ? el("div", { className: "field" }, [
          el("label", null, "Загрузить картинку в images/projects/ (необязательно)"),
          fileInp,
          state.pendingUpload ? el("img", { className: "img-preview", src: state.pendingUpload.dataUrl, alt: "preview" }) : null
        ]) : null,
        (sel.imgMode === "photo" || sel.imgMode === "pixel") ? mlSection("Подпись к картинке (alt)", "shot", false) : null,
        el("div", { className: "row-actions" }, [
          el("button", {
            className: "primary",
            disabled: state.busy,
            onClick: function () {
              for (var i = 0; i < LANGS.length; i++) {
                var l = LANGS[i];
                if (!(sel.ml.title[l] || "").trim() || !(sel.ml.text[l] || "").trim()) {
                  state.status = { ok: false, text: "Заполните название и описание на всех 4 языках (или нажмите «Заполнить пустые из EN»)." };
                  render(); return;
                }
              }
              if (sel.imgMode === "logo" && sel.group === "hardware") {
                state.status = { ok: false, text: "«Логотип слева» поддерживается только в основном списке." }; render(); return;
              }
              var nextProj = cloneJson(projects);
              var nextI18n = cloneJson(i18n);
              var usedKeys = {};
              LANGS.forEach(function (l) { Object.keys(nextI18n[l] || {}).forEach(function (k) { usedKeys[k] = true; }); });

              var entry = state.isNew ? {} : cloneJson(nextProj[sel.idx]);
              if (state.isNew) {
                var slug = (sel.slug || "").trim().toLowerCase() || slugifyProject(sel.ml.title.en, usedKeys);
                if (!/^[a-z0-9][a-z0-9_-]{0,48}$/.test(slug)) {
                  state.status = { ok: false, text: "Некорректный ID slug." }; render(); return;
                }
                if (usedKeys["proj_" + slug + "_title"]) {
                  state.status = { ok: false, text: "Ключ proj_" + slug + "_title уже занят." }; render(); return;
                }
                entry.title_key = "proj_" + slug + "_title";
                entry.text_key = "proj_" + slug + "_text";
                entry.added = todayIso();
              }

              if (sel.group === "hardware") entry.group = "hardware";
              else delete entry.group;

              var rawUrl = (sel.url || "").trim();
              delete entry.url; delete entry.external; delete entry.local;
              if (rawUrl) {
                if (/^https?:\/\//.test(rawUrl)) { entry.external = true; entry.url = rawUrl; }
                else if (rawUrl.indexOf("local:") === 0) { entry.local = true; entry.url = rawUrl.slice(6).replace(/^\/+/, ""); }
                else if (rawUrl[0] === "/") { entry.url = rawUrl; }
                else { state.status = { ok: false, text: "URL должен начинаться с https://, / или local:" }; render(); return; }
              }

              LANGS.forEach(function (l) {
                nextI18n[l] = nextI18n[l] || {};
                nextI18n[l][entry.title_key] = sel.ml.title[l].trim();
                nextI18n[l][entry.text_key] = sel.ml.text[l].trim();
              });

              var oldShotKey = entry.shot_alt_key;
              delete entry.image; delete entry.shot; delete entry.shot_alt_key;
              delete entry.shot_smooth; delete entry.shot_photo;
              if (sel.imgMode === "none" || !(sel.imgPath || "").trim()) {
                delete entry.shot_w; delete entry.shot_h;
                if (oldShotKey) LANGS.forEach(function (l) { delete nextI18n[l][oldShotKey]; });
              } else if (sel.imgMode === "logo") {
                entry.image = sel.imgPath.trim();
                delete entry.shot_w; delete entry.shot_h;
                if (oldShotKey) LANGS.forEach(function (l) { delete nextI18n[l][oldShotKey]; });
              } else {
                var sk = oldShotKey || entry.title_key.replace(/_title$/, "_shot");
                if (sel.imgMode === "photo") entry.shot_smooth = true;
                entry.shot = sel.imgPath.trim();
                entry.shot_alt_key = sk;
                if (state.pendingUpload && state.pendingUpload.w && state.pendingUpload.h) {
                  if (state.pendingUpload.w !== 512 || state.pendingUpload.h !== 256) {
                    entry.shot_w = state.pendingUpload.w;
                    entry.shot_h = state.pendingUpload.h;
                  } else { delete entry.shot_w; delete entry.shot_h; }
                }
                LANGS.forEach(function (l) {
                  nextI18n[l][sk] = (sel.ml.shot[l] || "").trim() || sel.ml.title[l].trim();
                });
              }

              if (state.isNew) {
                var hwIdx = nextProj.findIndex(function (x) { return x.group === "hardware"; });
                if (hwIdx < 0) hwIdx = nextProj.length;
                if (sel.group === "main") nextProj.splice(sel.pos === "start" ? 0 : hwIdx, 0, entry);
                else if (sel.pos === "start") nextProj.splice(hwIdx, 0, entry);
                else nextProj.push(entry);
              } else {
                nextProj[sel.idx] = entry;
              }

              var changes = [
                { path: projFile.path, contentUtf8: dumpYaml(projFile.header, nextProj) },
                { path: i18nFile.path, contentUtf8: dumpYaml(i18nFile.header, nextI18n) }
              ];
              if (state.pendingUpload) changes.push({ path: state.pendingUpload.repoPath, contentBase64: state.pendingUpload.base64 });

              commitFiles(changes, (state.isNew ? "Добавлен проект: " : "Изменён проект: ") + sel.ml.title.en.slice(0, 70))
                .then(function () {
                  if (state.status.ok) {
                    projFile.data = nextProj;
                    i18nFile.data = nextI18n;
                    state.selected = null;
                    state.isNew = false;
                    render();
                  }
                });
            }
          }, "Сохранить в GitHub"),
          !state.isNew ? el("button", {
            className: "danger",
            disabled: state.busy,
            onClick: function () {
              if (!window.confirm("Удалить проект «" + sel.ml.title.en + "»?")) return;
              var nextProj = cloneJson(projects);
              var nextI18n = cloneJson(i18n);
              var rem = nextProj.splice(sel.idx, 1)[0];
              [rem.title_key, rem.text_key, rem.shot_alt_key].forEach(function (k) {
                if (k) LANGS.forEach(function (l) { if (nextI18n[l]) delete nextI18n[l][k]; });
              });
              commitFiles([
                { path: projFile.path, contentUtf8: dumpYaml(projFile.header, nextProj) },
                { path: i18nFile.path, contentUtf8: dumpYaml(i18nFile.header, nextI18n) }
              ], "Удалён проект: " + sel.ml.title.en.slice(0, 70)).then(function () {
                if (state.status.ok) { projFile.data = nextProj; i18nFile.data = nextI18n; state.selected = null; render(); }
              });
            }
          }, "Удалить") : null
        ])
      ]);
    }

    return el("div", { className: "grid" }, [left, right]);
  }

  function render() {
    clear(root);
    if (!state.token) { renderAuth(); return; }

    var header = el("div", { className: "topbar" }, [
      el("h1", null, "Админка · " + OWNER + "/" + REPO),
      el("div", { className: "tabs" }, [
        ["media", "СМИ"],
        ["publications", "Публикации"],
        ["projects", "Проекты"]
      ].map(function (t) {
        return el("button", {
          className: "tab" + (state.tab === t[0] ? " active" : ""),
          onClick: function () { state.tab = t[0]; state.q = ""; state.secFilter = ""; state.selected = null; state.isNew = false; state.newSecOpen = false; render(); }
        }, t[1]);
      })),
      el("div", { className: "inline" }, [
        el("button", { disabled: state.busy, onClick: loadAll }, "Обновить из GitHub"),
        el("button", {
          onClick: function () {
            state.token = ""; state.data = null; state.selected = null;
            try { sessionStorage.removeItem(SESSION_KEY); } catch (e) {}
            render();
          }
        }, "Выйти")
      ])
    ]);

    root.appendChild(header);
    if (state.status) {
      root.appendChild(el("div", { className: "status " + (state.status.ok ? "ok" : "err") }, state.status.text));
    }
    if (!state.data) return;

    root.appendChild(state.tab === "projects" ? renderProjectsTab() : renderArchiveTab(state.tab));
  }

  try { state.token = sessionStorage.getItem(SESSION_KEY) || ""; } catch (e) {}
  if (state.token) loadAll();
  else render();
})();
