"""Backend tests: python3 -m unittest discover -s tests (from the repo root)."""

import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from launcher import match  # noqa: E402
from launcher.providers import calc, knowledge, omarchy, scripts, text, web, worldclock  # noqa: E402
from launcher.settings import Settings  # noqa: E402


class MatchTest(unittest.TestCase):
    def test_order_of_preference(self):
        q = "fire"
        exact = match.score_text(q, "fire")
        prefix = match.score_text(q, "Firefox")
        word = match.score_text(q, "Zen Firefox")
        sub = match.score_text(q, "Campfire")
        scattered = match.score_text(q, "First rare")
        self.assertGreater(exact, prefix)
        self.assertGreater(prefix, word)
        self.assertGreater(word, sub)
        self.assertGreater(sub, scattered)

    def test_initials_and_accents(self):
        self.assertGreaterEqual(match.score_text("vsc", "Visual Studio Code"), 700)
        self.assertGreater(match.score_text("cafe", "Café Noir"), 0)
        self.assertGreaterEqual(match.score_text("send", "LocalSend"), 700)

    def test_no_match(self):
        self.assertEqual(match.score_text("xyz", "Firefox"), 0)


class CalcTest(unittest.TestCase):
    def test_arithmetic(self):
        self.assertEqual(calc.format_number(calc.safe_eval("2*(3+4)")), "14")
        self.assertEqual(calc.format_number(calc.safe_eval("2^10")), "1024")
        self.assertEqual(calc.format_number(calc.safe_eval("sqrt(16) + 1")), "5")
        self.assertEqual(calc.format_number(calc.safe_eval("50% * 30")), "15")

    def test_refuses_code(self):
        for expr in ("__import__('os')", "open('x')", "().__class__", "9**99999", "factorial(10000)"):
            with self.assertRaises(Exception):
                calc.safe_eval(expr)

    def test_search_skips_words_and_dates(self):
        c = calc.Calculator(_Ctx())
        self.assertEqual(c.search("firefox", False), [])
        self.assertEqual(c.search("2026", False), [])
        self.assertEqual(c.search("1+1", False)[0]["title"], "2")


class WorldClockTest(unittest.TestCase):
    def test_phrasings(self):
        for q in ("time in tokyo", "what time is it in Tokyo?", "tokyo time", "time tokyo"):
            kind, groups = worldclock.parse(q)
            self.assertEqual(kind, "now", q)
            self.assertEqual(worldclock.find_zone(groups[0])[1], "Asia/Tokyo", q)

    def test_aliases_and_conversion(self):
        self.assertEqual(worldclock.find_zone("nyc")[1], "America/New_York")
        self.assertEqual(worldclock.find_zone("leiden")[1], "Europe/Amsterdam")
        clock = worldclock.WorldClock(_Ctx())
        res = clock.search("3pm london in tokyo", False)
        self.assertEqual(len(res), 1)
        self.assertRegex(res[0]["title"], r"^\d\d:\d\d$")

    def test_not_a_place(self):
        self.assertEqual(worldclock.WorldClock(_Ctx()).search("screen time", False), [])


class MarkdownTest(unittest.TestCase):
    def test_images_and_html_are_neutralised(self):
        md = 'Hi ![x](https://evil.example/t.png) <img src="https://evil.example/a"> and <b>bold</b>'
        out = knowledge.sanitize_markdown(md)
        self.assertNotIn("![", out)      # no image: the URL is at most a link, which nothing follows
        self.assertNotIn("<img", out)
        self.assertNotIn("<b>", out)

    def test_code_is_left_alone(self):
        md = "Run `a < b`:\n```\nif a < b:\n```\nthen <x>"
        out = knowledge.sanitize_markdown(md)
        self.assertIn("`a < b`", out)
        self.assertIn("if a < b:", out)
        self.assertIn("&lt;x&gt;", out)

    def test_unclosed_backtick(self):
        self.assertNotIn("<img", knowledge.sanitize_markdown("oops ` <img src=x>"))


class MarkdownBypassTest(unittest.TestCase):
    def check_inert(self, md):
        out = knowledge.sanitize_markdown(md)
        self.assertNotIn("![", out, md)
        self.assertNotRegex(out, r"<[A-Za-z/!?]", md)
        return out

    def test_mismatched_inline_backticks(self):
        self.check_inert("x ``` ![a](http://h/p.png) `` y `")

    def test_fence_with_backtick_in_info_string(self):
        out = self.check_inert("``` a`b\n![a](http://h/p.png)\n<img src=x>")
        self.assertNotIn("<img", out)

    def test_nested_fences(self):
        out = self.check_inert("````\n```\n![a](http://h/p.png)\n````\n![b](http://h/q.png)")
        self.assertIn("```\n", out)

    def test_reference_style_image(self):
        out = self.check_inert("![a][ref]\n\n[ref]: http://h/p.png")
        self.assertNotIn("]: http", out)

    def test_image_inside_code_is_defanged(self):
        self.check_inert("```\n![a](http://h/p.png)\n```\n`<img src=x>`")

    def test_normal_answer_stays_readable(self):
        md = "Edit it:\n\n```bash\nif [ $a -lt 3 ]; then echo hi; fi\nx=$((a < b))\n```\n\nThen run `omarchy-restart`."
        self.assertEqual(knowledge.sanitize_markdown(md), md)


class QalcGuardTest(unittest.TestCase):
    def test_side_effect_functions_never_reach_qalc(self):
        c = calc.Calculator(_Ctx())
        for q in ("command(touch /tmp/x) + 1", "EXPORT (1, /tmp/x) 2", "load(/etc/passwd)1", "plot(x) 2", "save(1, a) 3"):
            with mock.patch.object(calc.util, "communicate") as comm, mock.patch.object(calc.util, "have", return_value=True):
                self.assertIsNone(c._qalc(q), q)
                comm.assert_not_called()


class JsoncTest(unittest.TestCase):
    def test_comments_commas_and_urls(self):
        data = omarchy.parse_jsonc('{\n // c\n "a": {"url": "https://x.y//z", },\n /* b */ "b": [1,2,],\n}')
        self.assertEqual(data["a"]["url"], "https://x.y//z")
        self.assertEqual(data["b"], [1, 2])

    def test_real_menu_parses(self):
        rows = omarchy.load_menu()
        if os.path.exists(omarchy.MENU_DEFAULT):
            self.assertIn("system.lock", rows)


class ScriptHeaderTest(unittest.TestCase):
    def test_script_header(self):
        with tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False) as f:
            f.write("#!/bin/bash\n# @launcher.schemaVersion 1\n# @launcher.title Public IP\n"
                    "# @launcher.mode compact\n# @launcher.argument1 { \"type\": \"text\", \"placeholder\": \"Host\" }\n")
        try:
            meta = scripts.parse_header(f.name)
        finally:
            os.unlink(f.name)
        self.assertEqual(meta["title"], "Public IP")
        self.assertEqual(meta["mode"], "compact")
        self.assertEqual(meta["arguments"][0]["placeholder"], "Host")

    def test_no_header(self):
        with tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False) as f:
            f.write("#!/bin/bash\necho hi\n")
        try:
            self.assertIsNone(scripts.parse_header(f.name))
        finally:
            os.unlink(f.name)


class TextTest(unittest.TestCase):
    def test_snippet_placeholders(self):
        out = text.expand_snippet("{date} {clipboard} {nope}", clipboard="CLIP")
        self.assertRegex(out, r"^\d{4}-\d{2}-\d{2} CLIP \{nope\}$")

    def test_quicklink_fill(self):
        self.assertEqual(web.fill("https://github.com/{query}", "owner/repo"), "https://github.com/owner/repo")
        self.assertEqual(web.fill("https://x.y/?q={query}", "a b&c"), "https://x.y/?q=a+b%26c")


class SettingsTest(unittest.TestCase):
    def test_defaults_merge_and_prune(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "s.json")
            with open(path, "w") as f:
                json.dump({"general": {"width": "wide", "rows": 12}}, f)
            s = Settings(path, {"apps": {"enabled": True, "global": True, "prefix": ""}})
            self.assertEqual(s.get("general.width"), 760)    # wrong type → default
            self.assertEqual(s.get("general.rows"), 12)
            s.set_many({"general.rows": 9, "web.engine": "kagi"})
            with open(path) as f:
                saved = json.load(f)
            self.assertNotIn("rows", saved.get("general", {}))   # default again → dropped
            self.assertEqual(saved["web"]["engine"], "kagi")

    def test_manual_reads_the_configured_files(self):
        with tempfile.TemporaryDirectory() as d:
            doc = os.path.join(d, "notes.md")
            with open(doc, "w") as f:
                f.write("# Notes\n\n## Backups\n\nRestic every night.\n")
            path = os.path.join(d, "s.json")
            with open(path, "w") as f:
                json.dump({"manual": {"files": [doc]}}, f)
            ctx = _Ctx()
            ctx.settings = Settings(path)
            manual = knowledge.Manual(ctx)
            self.assertTrue(manual.available())
            manual.refresh()
            self.assertEqual([it["title"] for it in manual.items], ["Backups"])


class ServerTest(unittest.TestCase):
    def test_prefix_scoping_and_fallbacks(self):
        from launcher.server import Server
        buf = io.StringIO()
        server = Server(out=buf)
        p, rest = server.scope("= 2+2")
        self.assertEqual(p.id, "calc")
        self.assertEqual(rest, "2+2")
        p, rest = server.scope("kill firefox")
        self.assertEqual(p.id, "processes")
        p, rest = server.scope("killer queen")
        self.assertIsNone(p)
        fallback_ids = [it["id"] for it in server.fallbacks("abc")]
        self.assertIn("web:search", fallback_ids)


class SecurityTest(unittest.TestCase):
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def test_only_op_runs_in_the_backends_session(self):
        """1Password authorizes the backend's session; nothing else may run in it."""
        import re
        for dirpath, _, files in os.walk(os.path.join(self.ROOT, "launcher")):
            for name in files:
                if not name.endswith(".py"):
                    continue
                with open(os.path.join(dirpath, name), encoding="utf-8") as f:
                    src = f.read()
                for m in re.finditer(r"subprocess\.(run|Popen)\(", src):
                    call = src[m.start():src.find("\n\n", m.start())]
                    inside_op_run = "def op_run" in src[max(0, m.start() - 200):m.start()]
                    self.assertTrue("start_new_session=True" in call or inside_op_run,
                                    f"{name}: {call.splitlines()[0]}")

    def test_secret_never_in_argv(self):
        from unittest import mock
        from launcher import util
        calls = []
        with mock.patch.object(util, "spawn", lambda argv, **k: calls.append(argv)), \
                mock.patch.object(util, "run", lambda argv, **k: "hunter2"), \
                mock.patch("threading.Timer") as timer:
            util.clear_clipboard_after(30, "hunter2")
            timer.call_args[0][1]()          # fire the timer now
        import hashlib
        digest = hashlib.sha256(b"hunter2").hexdigest()
        self.assertEqual(calls, [["wl-copy", "--clear"]])
        self.assertFalse(any("hunter2" in a or digest in a for argv in calls for a in argv))

    def test_onepassword_items_are_not_recorded(self):
        from launcher.state import History
        with tempfile.TemporaryDirectory() as d:
            h = History(os.path.join(d, "h.json"))
            h.record({"id": "onepassword:abc", "title": "Bank", "_uid": "abc"})
            h.record({"id": "apps:foot", "title": "foot"})
            self.assertEqual(list(h.entries), ["apps:foot"])
            with open(os.path.join(d, "h.json")) as f:
                self.assertNotIn("Bank", f.read())


class ReviewRegressionTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def script(self, mode="silent", args=(), confirm="true"):
        """A real script in a temporary folder: the provider reads its header again when it runs."""
        path = os.path.join(self._tmp.name, "demo")
        header = ["#!/bin/sh", "# @launcher.title Demo", f"# @launcher.mode {mode}",
                  f"# @launcher.needsConfirmation {confirm}"]
        header += [f"# @launcher.argument{n + 1} " + json.dumps(a) for n, a in enumerate(args)]
        with open(path, "w") as f:
            f.write("\n".join(header) + "\n")
        os.chmod(path, 0o755)
        return dict(id="scripts:" + path, title="Demo", icon="", _path=path, _dir=self._tmp.name,
                    _mode=mode, _args=list(args), _confirm=True, _prefix="demo")

    def test_confirmation_is_required_and_one_use(self):
        from unittest import mock
        from launcher import util
        provider = scripts.Scripts(_Ctx())
        with mock.patch.object(util, "spawn") as spawn:
            steps = provider.run(self.script(), "default", None)
            spawn.assert_not_called()
            self.assertEqual(steps[0]["type"], "form")
            form_id = steps[0]["form"]["id"]
            provider.submit(form_id, {})
            spawn.assert_called_once_with([self._tmp.name + "/demo"], cwd=self._tmp.name)
            provider.submit(form_id, {})
            self.assertEqual(spawn.call_count, 1)

    def test_confirmation_keeps_collected_arguments(self):
        from unittest import mock
        from launcher import util
        provider = scripts.Scripts(_Ctx())
        script = self.script(args=[{"placeholder": "Value"}])
        with mock.patch.object(util, "spawn") as spawn:
            form_id = provider.run(script, "default", "a; echo unsafe")[0]["form"]["id"]
            spawn.assert_not_called()
            provider.submit(form_id, {})
            spawn.assert_called_once_with([self._tmp.name + "/demo", "a; echo unsafe"], cwd=self._tmp.name)

    def test_expired_confirmation_does_not_execute(self):
        from unittest import mock
        from launcher import util
        provider = scripts.Scripts(_Ctx())
        with mock.patch.object(scripts.time, "monotonic", return_value=100):
            form_id = provider.run(self.script(), "default", None)[0]["form"]["id"]
        with mock.patch.object(scripts.time, "monotonic", return_value=401), mock.patch.object(util, "spawn") as spawn:
            provider.submit(form_id, {})
            spawn.assert_not_called()

    def test_list_script_cannot_run_before_confirmation(self):
        from unittest import mock
        provider = scripts.Scripts(_Ctx())
        from launcher import util
        script = self.script(mode="list")
        with mock.patch.object(util, "communicate", return_value=(0, "", "")) as run:
            self.assertTrue(provider.list_search(script, "query"))
            run.assert_not_called()
            form_id = provider.run(script, "default", None)[0]["form"]["id"]
            self.assertEqual(provider.submit(form_id, {})[0]["type"], "query")
            provider.list_search(script, "query")
            run.assert_called_once()

    def test_clipboard_snapshot_survives_history_reordering(self):
        from unittest import mock
        from pathlib import Path
        from launcher import util
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "clipboard.json"
            old = {"type": "text", "text": "selected text"}
            path.write_text(json.dumps([old]))
            provider = text.Clipboard(_Ctx())
            with mock.patch.object(text, "CLIP_HISTORY", path):
                selected = provider._entries()[0]
                path.write_text(json.dumps([{"type": "text", "text": "new text"}, old]))
                reordered = provider._entries()[1]
                self.assertEqual(selected["id"], reordered["id"])
                with mock.patch.object(util, "prepare_paste") as paste, mock.patch.object(util, "copy") as copy:
                    step = provider.run(selected, "default", None)[0]
                    paste.assert_not_called()
                    self.assertEqual(step["type"], "paste")
                    step["_perform"]()
                    provider.run(selected, "copy", None)
                    paste.assert_called_once_with("selected text")
                    copy.assert_called_once_with("selected text")


class FixesTest(unittest.TestCase):
    """The bug review and security sweep of November 2026."""

    def test_markdown_image_bypasses(self):
        for md in ("![a [b] c](http://evil/c.png)", "![\\]](http://e/1.png)", "- [x]: http://e/4.png\n\n![x]"):
            out = knowledge.sanitize_markdown(md)
            self.assertNotIn("![", out, md)
            self.assertNotIn("]: http", out, md)
        self.assertIn("`!\u200b[x](y)`", knowledge.sanitize_markdown("`![x](y)`"), "code only gets an invisible joiner")

    def test_calculator(self):
        ev = calc.safe_eval
        self.assertEqual(ev("1,5 + 1"), 2.5)
        self.assertEqual(ev("1,000,000 + 1"), 1000001)
        self.assertEqual(ev("log(8,2)"), 3.0)
        self.assertEqual(ev("round(2.567, 2)"), 2.57)
        self.assertEqual(ev("10 % 3"), 1)
        self.assertEqual(ev("50 * 10%"), 5.0)
        for huge in ("((9**99)**999)**99", "((9**999)**999)**999", "2**10000000"):
            with self.assertRaises(ValueError):
                ev(huge)

    def test_confirmation_spellings(self):
        for v, want in (("true", True), ("True", True), ("yes", True), ("1", True), ("false", False), ("", False)):
            self.assertEqual(scripts.needs_confirmation({"needsConfirmation": v}), want, v)

    def test_cancelled_prompt_does_not_leak_arguments(self):
        from unittest import mock
        from launcher import util
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "two")
            with open(path, "w") as f:
                f.write('#!/bin/sh\n# @launcher.title Two\n# @launcher.argument1 {"placeholder": "A"}\n'
                        '# @launcher.argument2 {"placeholder": "B"}\n')
            os.chmod(path, 0o755)
            it = dict(id="scripts:" + path, title="Two", icon="", _path=path, _dir=d, _mode="silent",
                      _args=[{"placeholder": "A"}, {"placeholder": "B"}], _confirm=False, _prefix="")
            provider = scripts.Scripts(_Ctx())
            self.assertEqual(provider.run(it, "default", "first")[0]["type"], "arg")
            provider.pending_args.clear()          # what a new search does (Server.query)
            with mock.patch.object(util, "spawn") as spawn:
                self.assertEqual(provider.run(it, "default", "new")[0]["type"], "arg")
                provider.run(it, "default", "second")
                spawn.assert_called_once_with([path, "new", "second"], cwd=d)

    def test_snippets_get_stable_ids_and_favourites_follow(self):
        with tempfile.TemporaryDirectory() as d:
            st = Settings(os.path.join(d, "s.json"))
            st.set_many({"snippets": [{"name": "A", "text": "a"}, {"name": "B", "text": "b"}],
                         "favourites": ["snippets:1:B"]})
            ctx = _Ctx(); ctx.settings = st
            items = text.Snippets(ctx)._items()[1:]
            b = [i for i in items if i["title"] == "B"][0]
            self.assertEqual(st.get("favourites"), [b["id"]])
            # Deleting A keeps B's id.
            text.Snippets(ctx).run([i for i in items if i["title"] == "A"][0], "delete", None)
            self.assertEqual([i["id"] for i in text.Snippets(ctx)._items()[1:]], [b["id"]])
            self.assertEqual(oct(os.stat(os.path.join(d, "s.json")).st_mode & 0o777), "0o600")

    def test_filled_quicklink_has_its_own_id(self):
        with tempfile.TemporaryDirectory() as d:
            st = Settings(os.path.join(d, "s.json"))
            st.set_many({"quicklinks": [{"name": "GitHub", "keyword": "gh", "url": "https://github.com/{query}"}]})
            ctx = _Ctx(); ctx.settings = st
            ql = web.Quicklinks(ctx)
            found = ql.search("gh foo/bar", False)
            filled = [f for f in found if f.get("_filled")][0]
            plain = ql._items()[0]
            self.assertNotEqual(filled["id"], plain["id"])

    def test_web_open_is_http_only(self):
        w = web.Web(_Ctx())
        self.assertTrue(any(i["id"] == "web:open" for i in w.search("example.com", True)))
        self.assertFalse(any(i["id"] == "web:open" for i in w.search("file:///etc/passwd", True)))
        self.assertFalse(any(i["id"] == "web:open" for i in w.search("smb://nas.local/share", True)))

    def test_timeouts_end_the_whole_process_group(self):
        import subprocess
        from launcher import util
        marker = "31.4159"
        util.run_ok(["bash", "-c", f"sleep {marker} | cat"], timeout=0.5)
        left = subprocess.run(["pgrep", "-f", f"sleep {marker}"], capture_output=True, text=True).stdout
        self.assertEqual(left.strip(), "")

    def test_undecodable_output_does_not_crash(self):
        from launcher import util
        self.assertIn("\ufffd", util.run(["printf", "\\377ok"]))

    def test_notification_bodies_are_escaped(self):
        from launcher import util
        self.assertEqual(util.escape_markup("<b>a & b</b>"), "&lt;b&gt;a &amp; b&lt;/b&gt;")

    def test_terminal_command_keeps_its_pause(self):
        from unittest import mock
        from launcher import util
        from launcher.providers import system
        sh = system.Shell(_Ctx())
        with mock.patch.object(util, "terminal") as term:
            sh.run({"_cmd": "firefox &"}, "terminal", None)
        cmd = term.call_args[0][0][-1]
        self.assertTrue(cmd.startswith("firefox &\n"), cmd)

    def test_system_info(self):
        from launcher.providers import system
        info = system.SystemInfo(_Ctx())
        self.assertTrue(info.search("uptime", False))
        self.assertTrue(info.search("disk", False))
        self.assertEqual(info.search("q", False), [])
        up = info.search("uptime", False)[0]
        self.assertGreaterEqual(up["score"], 900)

    def test_manual_sections_with_the_same_heading(self):
        with tempfile.TemporaryDirectory() as d:
            doc = os.path.join(d, "README.md")
            with open(doc, "w") as f:
                f.write("## One\n### Install\na\n## Two\n### Install\nb\n")
            st = Settings(os.path.join(d, "s.json"))
            st.set_many({"manual": {"files": [doc]}})
            ctx = _Ctx(); ctx.settings = st
            m = knowledge.Manual(ctx)
            m.refresh()
            ids = [i["id"] for i in m.items if i["title"] == "Install"]
            self.assertEqual(len(set(ids)), 2)

    def test_history_keeps_no_command_of_runnable_sources(self):
        from launcher.state import History
        with tempfile.TemporaryDirectory() as d:
            h = History(os.path.join(d, "h.json"))
            h.record({"id": "scripts:/x/y", "title": "Y", "_path": "/x/y"})
            h.record({"id": "files:/a", "title": "a", "_path": "/a"})
            self.assertNotIn("_path", h.snapshot("scripts:/x/y"))
            self.assertEqual(h.snapshot("files:/a"), {"id": "files:/a", "title": "a"})
            self.assertEqual(oct(os.stat(os.path.join(d, "h.json")).st_mode & 0o777), "0o600")


class _Ctx:
    def __init__(self):
        self.settings = Settings(os.devnull)
        self.current_seq = 0


if __name__ == "__main__":
    unittest.main()
