"""Defensive checks using benign fixtures and mocked desktop integrations."""

import io
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
import xml.etree.ElementTree as ET

from launcher import clipboard_offer, util
from launcher.providers import item
from launcher.providers import apps, calc, files, knowledge, omarchy, onepassword, plugins, scripts, system, text, web
from launcher.server import Server
from launcher.settings import Settings
from launcher.state import History


class BoundariesTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.settings = Settings(self.root / "settings.json")
        self.history = History(self.root / "history.json")
        self.ctx = mock.Mock(settings=self.settings, current_seq=1)

    def server(self):
        out = io.StringIO()
        with mock.patch("launcher.server.History", return_value=self.history), \
                mock.patch("launcher.server.Settings", return_value=self.settings), \
                mock.patch.object(omarchy, "load_menu", return_value={}):
            server = Server(out=out)
        return server, out

    def test_result_selection_is_bound_to_the_displayed_snapshot(self):
        server, out = self.server()
        row = item("shell", "run", "echo first", _cmd="echo first", recordable=False)
        old = server.remember([row])[0]["_selection"]
        self.assertEqual(server.remember([dict(row, score=2)])[0]["_selection"], old)
        new = server.remember([dict(row, title="echo second", _cmd="echo second")])[0]["_selection"]
        self.assertNotEqual(old, new)
        with mock.patch.object(server.by_id["shell"], "run", return_value=[]) as run:
            server.run(row["id"], "default", None, old, "1:2")
            run.assert_not_called()
            self.assertEqual(json.loads(out.getvalue().splitlines()[-1])["request"], "1:2")
            server.run(row["id"], "default", None, new, "2:3")
            self.assertEqual(run.call_args.args[0]["_cmd"], "echo second")

    def test_old_workers_cannot_publish_or_replace_newer_cached_rows(self):
        server, out = self.server()
        server._query_generation = 2
        fresh = item("shell", "run", "second", _cmd="echo second", recordable=False)
        server._emit_results(5, 2, [fresh], done=True)
        server._emit_results(5, 1, [dict(fresh, title="first", _cmd="echo first")], done=True)
        results = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(len(results), 1)
        token = results[0]["items"][0]["selection"]
        self.assertEqual(server.find(fresh["id"], token)["_cmd"], "echo second")

    def test_desktop_entries_use_parsed_command_and_current_action(self):
        server, _ = self.server()
        provider = server.by_id["apps"]
        data = {"id": "test.App", "name": "<b>Editor</b>", "command": ["/usr/bin/a program", "--flag"],
                "actions": [{"id": "new", "name": "New window"}]}
        provider.set_apps([data, {"id": "test.App#new", "name": "Another app"}, {"id": "foo/bar"}])
        self.assertEqual(provider.entries[0]["_keywords"], ["a program"])
        self.assertEqual(len({entry["id"] for entry in provider.entries}), 3)
        sub = provider.entries[1]
        old = server.remember([sub])[0]["_selection"]
        self.assertEqual(server.find(sub["id"], old)["_action"], "new")
        provider.set_apps([dict(data, actions=[])])
        self.assertIsNone(server.find(sub["id"], old))

    def test_shows_nested_desktop_file_from_xdg_precedence(self):
        system_dir = self.root / "system"
        user_dir = self.root / "user"
        nested = user_dir / "applications" / "vendor" / "editor-app.desktop"
        fallback = system_dir / "applications" / "vendor-editor-app.desktop"
        for path in (nested, fallback):
            path.parent.mkdir(parents=True)
            path.write_text("[Desktop Entry]\nType=Application\nName=Editor\nExec=editor\n")
        with mock.patch.dict(os.environ, XDG_DATA_HOME=str(user_dir), XDG_DATA_DIRS=str(system_dir)):
            self.assertEqual(apps.desktop_file("vendor-editor-app"), nested)
            nested.unlink()
            self.assertEqual(apps.desktop_file("vendor-editor-app"), fallback)
            self.assertIsNone(apps.desktop_file("vendor/editor-app"))

    def test_notification_separates_title_and_escapes_body(self):
        with mock.patch.object(util, "spawn") as spawn:
            util.notify("--example", "A <b>label</b> & description", icon="test")
        spawn.assert_called_once_with(["notify-send", "-a", "Launcher", "-i", "test", "--", "--example",
                                       "A &lt;b&gt;label&lt;/b&gt; &amp; description"])

    def test_clipboard_image_snapshot_survives_reordering(self):
        image_dir = self.root / "images"
        image_dir.mkdir()
        image = image_dir / "test.png"
        image.write_bytes(b"fixture")
        stored = self.root / "clipboard.json"
        entry = {"type": "image", "path": str(image), "mime": "image/png"}
        stored.write_text(json.dumps([entry]))
        provider = text.Clipboard(self.ctx)
        with mock.patch.object(text, "CLIP_HISTORY", stored), mock.patch.object(text, "CLIP_IMAGE_DIR", image_dir):
            shown = provider._entries()[0]
            stored.write_text(json.dumps([{"type": "text", "text": "latest"}, entry]))
            self.assertEqual(shown["id"], provider._entries()[1]["id"])
            image.write_bytes(b"new image fixture")
            with mock.patch.object(util, "spawn") as spawn:
                self.assertTrue(provider.run(shown, "copy", None)[0]["error"])
                spawn.assert_not_called()

    def test_clipboard_file_list_uses_one_encoded_uri_per_path(self):
        with mock.patch.object(subprocess, "run") as run:
            util.copy_files([str(self.root / "# two\nlines.txt")])
        text_arg = run.call_args.kwargs["input"]
        self.assertTrue(text_arg.endswith("/%23%20two%0Alines.txt\r\n"))
        self.assertEqual(len(text_arg.splitlines()), 1)

    def test_file_search_and_recent_bookmarks_preserve_literal_names(self):
        special = self.root / "two lines\nand a #"
        special.touch()
        xbel = self.root / "recent.xbel"
        root = ET.Element("xbel")
        ET.SubElement(root, "bookmark", href=special.as_uri(), visited="2026-01-01")
        ET.ElementTree(root).write(xbel, encoding="utf-8")
        with mock.patch.object(files, "RECENT_XBEL", xbel):
            self.assertEqual(files.recent_files(), [str(special)])
        self.settings.set_many({"files.roots": [str(self.root)]})
        with mock.patch.object(util, "have", return_value=True), \
                mock.patch.object(util, "communicate", return_value=(0, str(special) + "\0", "")) as run:
            self.assertEqual(files.Files(self.ctx)._fd("lines"), [str(special)])
            self.assertIn("--print0", run.call_args.args[0])

    def test_file_actions_distinguish_raw_bytes_from_a_unicode_replacement_character(self):
        raw = os.fsencode(self.root) + b"/fixture-\xff"
        with open(raw, "wb") as stream:
            stream.write(b"raw name")
        other = self.root / "fixture-\ufffd"
        other.write_bytes(b"UTF-8 name")
        payload = raw + b"\0" + os.fsencode(other) + b"\0"
        cmd = [sys.executable, "-c", f"import sys; sys.stdout.buffer.write({payload!r})"]
        rc, names, err = util.communicate(cmd, timeout=2, filesystem_stdout=True)
        provider = files.Files(self.ctx)
        self.settings.set_many({"files.roots": [str(self.root)]})
        with mock.patch.object(util, "have", return_value=True), \
                mock.patch.object(util, "communicate", return_value=(rc, names, err)) as run:
            found = provider._fd("fixture")
            self.assertTrue(run.call_args.kwargs["filesystem_stdout"])
        self.assertEqual([os.fsencode(p) for p in found], [raw, os.fsencode(other)])
        rows = [provider._item(p) for p in found]
        self.assertNotEqual(rows[0]["id"], rows[1]["id"])
        self.assertEqual(rows[0]["title"], r"fixture-\xff")
        for row in rows:
            row["id"].encode("utf-8")
        self.assertEqual(os.fsencode(provider.resolve(rows[0]["id"])["_path"]), raw)
        uri = Path(os.fsdecode(raw)).as_uri()
        if shutil.which("gio"):
            self.assertEqual(subprocess.check_output(["gio", "cat", uri], timeout=2), b"raw name")
        with mock.patch.object(util, "have", return_value=True), mock.patch.object(util, "app") as app, \
                mock.patch.object(util, "editor") as editor, mock.patch.object(util, "copy") as copy:
            provider.run(rows[0], "default", None)
            app.assert_called_once_with(["gio", "open", uri])
            self.assertNotIn("editor", [a["id"] for a in provider.actions(rows[0])])
            self.assertTrue(provider.run(rows[0], "editor", None)[0]["error"])
            editor.assert_not_called()
            provider.run(rows[0], "copy-path", None)
            copy.assert_called_once_with(uri)
        raw_dir = raw + b"-dir"
        os.mkdir(raw_dir)
        folder = provider._item(os.fsdecode(raw_dir))
        with mock.patch.object(util, "have", return_value=True), mock.patch.object(util, "app") as app, \
                mock.patch.object(util, "terminal") as terminal:
            provider.run(folder, "reveal", None)
            app.assert_called_once_with(["gio", "open", Path(os.fsdecode(raw_dir)).as_uri()])
            self.assertNotIn("terminal", [a["id"] for a in provider.actions(folder)])
            self.assertTrue(provider.run(folder, "terminal", None)[0]["error"])
            terminal.assert_not_called()
        bookmark = self.root / "recent.xbel"
        root = ET.Element("xbel")
        for path in found:
            ET.SubElement(root, "bookmark", href=Path(path).as_uri())
        ET.ElementTree(root).write(bookmark, encoding="utf-8")
        with mock.patch.object(files, "RECENT_XBEL", bookmark):
            self.assertEqual(set(map(os.fsencode, files.recent_files())), {raw, os.fsencode(other)})

    def make_script(self, mode, confirmation):
        path = self.root / "report"
        path.write_text(f"#!/bin/sh\n# @launcher.title Report\n# @launcher.mode {mode}\n"
                        f"# @launcher.needsConfirmation {confirmation}\n")
        path.chmod(0o700)
        return item("scripts", str(path), "Report", _path=str(path), _dir=str(self.root), _mode=mode, _prefix="report")

    def test_modified_script_requires_a_new_confirmation(self):
        provider = scripts.Scripts(self.ctx)
        row = self.make_script("silent", "yes")
        form_id = provider.run(row, "default", None)[0]["form"]["id"]
        with open(row["_path"], "a", encoding="utf-8") as f:
            f.write("# Updated report\n")
        with mock.patch.object(util, "spawn") as spawn:
            self.assertTrue(provider.submit(form_id, {})[0]["error"])
            spawn.assert_not_called()

    def test_list_search_validates_current_confirmation_settings(self):
        provider = scripts.Scripts(self.ctx)
        stale = self.make_script("list", "false")
        self.make_script("list", "true")
        with mock.patch.object(util, "communicate", return_value=(0, '{"title":"Report"}\n', "")) as run:
            self.assertIn("Confirm", provider.list_search(stale, "report")[0]["subtitle"])
            run.assert_not_called()
            form = provider.run(stale, "default", None)[0]["form"]
            self.ctx.scope.return_value = (("script", stale), "")
            provider.submit(form["id"], {})
            self.assertEqual(provider.list_search(stale, "report")[0]["title"], "Report")
            self.assertEqual(run.call_args.kwargs["max_output"], scripts.MAX_OUTPUT)

    def test_list_confirmation_does_not_run_another_source_on_prefix_conflict(self):
        server, _ = self.server()
        provider = server.by_id["scripts"]
        row = self.make_script("list", "true")
        with mock.patch.object(util, "communicate") as run:
            selected = provider.list_search(row, "Quarterly Results")[0]
            fid = provider.run(selected, "default", None)[0]["form"]["id"]
            self.settings.set_many({"sources.shell.prefix": "report"})
            server.providers = [server.by_id["shell"], provider]
            result = provider.submit(fid, {})
            self.assertTrue(result[0]["error"])
            self.assertIn("unique prefix", result[0]["text"])
            self.assertFalse(provider.confirmed_lists)
            run.assert_not_called()

    def test_list_resume_rechecks_scope_after_confirmation_and_on_refresh(self):
        server, out = self.server()
        provider = server.by_id["scripts"]
        row = self.make_script("list", "true")
        with open(row["_path"], "a", encoding="utf-8") as f:
            f.write("# @launcher.prefix report\n")
        with mock.patch.object(scripts, "script_dirs", return_value=[self.root]):
            provider.refresh()
        chosen = provider.list_search(provider.lists[0], "Quarterly Results")[0]
        fid = provider.run(chosen, "default", None)[0]["form"]["id"]
        resume = provider.submit(fid, {})[0]
        with mock.patch.object(server, "_scoped") as scoped:
            server.handle({"op": "query", "seq": 10, "q": resume["q"], "listScript": resume["listScript"]})
            self.assertEqual(scoped.call_args.args[2][1]["id"], row["id"])
            scoped.reset_mock()
            self.settings.set_many({"sources.shell.prefix": "report"})
            server.query(10, "", rerun=True)
            server.handle({"op": "query", "seq": 11, "q": resume["q"], "listScript": resume["listScript"]})
            scoped.assert_not_called()
            for line in out.getvalue().splitlines()[-2:]:
                reply = json.loads(line)
                self.assertEqual(reply["items"], [])
                self.assertIn("prefix changed", reply["error"])

    def test_script_argument_requests_consume_only_the_matching_prompt(self):
        server, out = self.server()
        row = self.make_script("silent", "false")
        with open(row["_path"], "a", encoding="utf-8") as f:
            f.write('# @launcher.argument1 {"placeholder": "First"}\n'
                    '# @launcher.argument2 {"placeholder": "Second"}\n')
        provider = server.by_id["scripts"]
        with mock.patch.object(scripts, "script_dirs", return_value=[self.root]):
            provider.refresh()
        shown = server.remember(provider.items)[0]
        selection = shown["_selection"]

        def run(value=None, prompt=None):
            server.run(shown["id"], "default", value, selection, prompt=prompt)
            return json.loads(out.getvalue().splitlines()[-1])["steps"]

        with mock.patch.object(util, "spawn") as spawn:
            first = run()[0]
            second = run("one", first["prompt"])[0]
            self.assertEqual(second["placeholder"], "Second")
            self.assertEqual(run("one", first["prompt"]), [])
            spawn.assert_not_called()
            self.assertEqual(run("two", second["prompt"])[0]["type"], "close")
            self.assertEqual(run("two", second["prompt"]), [])
            spawn.assert_called_once_with([row["_path"], "one", "two"], cwd=self.root)

    def test_child_output_limits_both_streams(self):
        cmd = [sys.executable, "-c", "import sys; print('a' * 30); print('b' * 30, file=sys.stderr)"]
        self.assertEqual(util.communicate(cmd, timeout=2, max_output=62),
                         (0, "a" * 30 + "\n", "b" * 30 + "\n"))
        with self.assertRaises(util.OutputLimitExceeded):
            util.communicate(cmd, timeout=2, max_output=61)

    def test_pid_actions_abandon_replaced_processes(self):
        target = item("processes", "123", "Editor", _pid=123, _start=15, recordable=False)
        provider = system.Processes(self.ctx)
        with mock.patch.object(os, "pidfd_open", return_value=4), mock.patch.object(os, "close") as close_fd, \
                mock.patch.object(provider, "_started", return_value=16), \
                mock.patch.object(system.signal, "pidfd_send_signal") as send:
            self.assertTrue(provider.run(target, "default", None)[0]["error"])
            send.assert_not_called()
            close_fd.assert_called_once_with(4)

    def test_wifi_actions_select_the_uuid_and_decode_names(self):
        uid = "01234567-0123-4567-89ab-0123456789ab"
        provider = system.Devices(self.ctx)
        with mock.patch.object(util, "have", return_value=True), \
                mock.patch.object(util, "run", return_value=uid + ":Office\\:Lab\\\\:802-11-wireless:no\n"):
            result = provider._wifi()[0]
        self.assertEqual(result["title"], "Office:Lab\\")
        with mock.patch.object(util, "spawn") as spawn:
            provider.run(result, "default", None)
            spawn.assert_called_once_with(["nmcli", "connection", "up", "uuid", uid])

    def test_settings_keeps_last_valid_snapshot_and_new_file_is_private(self):
        self.settings.set_many({"general.rows": 8})
        self.settings.path.write_text("{")
        self.settings.reload()
        self.assertEqual(self.settings.get("general.rows"), 8)
        self.settings.path.write_text(json.dumps({"favourites": [[], "onepassword:item", "apps:editor"],
                                                  "aliases": {"secret": "clipboard:item", "ed": "apps:editor"}}))
        self.settings.reload()
        self.settings.set_many({"general.rows": 12})
        saved = json.loads(self.settings.path.read_text())
        self.assertEqual(saved["favourites"], ["apps:editor"])
        self.assertEqual(saved["aliases"], {"ed": "apps:editor"})
        self.assertEqual(self.settings.path.stat().st_mode & 0o777, 0o600)

    def test_history_does_not_change_on_failed_disk_write(self):
        old = item("apps", "editor", "Editor")
        self.history.record(old)
        with mock.patch("launcher.state.write_private_json", side_effect=OSError("disk unavailable")):
            with self.assertRaises(OSError):
                self.history.clear()
        self.assertIsNotNone(self.history.snapshot(old["id"]))
        self.assertIn(old["id"], json.loads(self.history.path.read_text()))

    def test_calculator_queries_are_scoped_offline_and_rates_are_fixed(self):
        provider = calc.Calculator(self.ctx)
        with mock.patch.object(util, "have", return_value=True), mock.patch.object(util, "run") as rates, \
                mock.patch.object(calc, "_currency_codes", return_value={"USD", "EUR", "NZD"}), \
                mock.patch.object(util, "communicate", return_value=(0, "152.4 cm\n", "")) as run:
            self.assertEqual(provider._qalc("5 ft to cm"), "152.4 cm")
            command = run.call_args.args[0]
            self.assertEqual(command[0], "bwrap")
            self.assertIn("--unshare-all", command)
            self.assertIn("--clearenv", command)
            self.assertEqual(command[-1], " 5 ft to cm")
            for q in ("report 12", "2026-01-03", "5 usd in cm", "12 books to usd"):
                provider._qalc(q)
            rates.assert_not_called()
            self.settings.set_many({"calculator.currency": False})
            provider._qalc("3 USD to EUR")
            rates.assert_not_called()
            self.settings.set_many({"calculator.currency": True})
            for q in ("3 usd to nzd", "$5 in EUR"):
                self.assertTrue(calc._currency_conversion(q))
                provider._qalc(q)
            rates.assert_called_once_with([calc.QALC, "-t", "-m", "800", "-e", "1"], timeout=6)

    def test_claude_startup_error_is_sanitized_and_uses_only_read_tools(self):
        provider = knowledge.Claude(self.ctx)
        with mock.patch.object(knowledge.subprocess, "Popen", side_effect=OSError("<b>unavailable</b>")) as start:
            provider._ask("Question", {"op": "chat", "turn": "1"}, "", 0)
        argv = start.call_args.args[0]
        self.assertEqual(argv[argv.index("--tools") + 1], "Read,Grep,Glob")
        self.assertIn("--strict-mcp-config", argv)
        self.assertIn('"disableAllHooks":true', argv[argv.index("--settings") + 1])
        self.assertNotIn("Question", argv)
        reply = self.ctx.emit.call_args.args[0]
        self.assertIn("&lt;b&gt;unavailable&lt;/b&gt;", reply["text"])
        self.assertTrue(reply["done"])

    def test_onepassword_account_switch_invalidates_old_rows(self):
        provider = onepassword.OnePassword(self.ctx)
        self.settings.set_many({"onepassword.account": "personal"})
        old = item("onepassword", "example", "Demo", recordable=False, _account="work", _urls=[])
        with mock.patch.object(util, "open_target") as open_target:
            self.assertTrue(provider.run(old, "app", None)[0]["error"])
            open_target.assert_not_called()

    def test_removed_rows_and_old_query_tokens_expire(self):
        server, _ = self.server()
        row = item("shell", "run", "Demo", _cmd="demo", recordable=False)
        old = server.remember([row])[0]["_selection"]
        server.remember([])
        self.assertIsNone(server.find(row["id"], old))
        token = server.remember([row])[0]["_selection"]
        with mock.patch.object(server, "home", return_value=[row]):
            server.query(1, "")
        self.assertIsNone(server.find(row["id"], token))
        self.assertIsNone(server.find(row["id"]))   # tokenless navigation cannot revive a shell row
        self.assertIsNotNone(server.find("launcher:settings"))

    def test_missing_current_source_never_runs_a_history_payload(self):
        doc = self.root / "current.txt"
        doc.touch()
        previous = [
            item("files", str(doc), "Old name", _path=str(self.root / "old.txt")),
            item("shell", "run", "Old command", _cmd="demo"),
        ]
        self.history.path.write_text(json.dumps({row["id"]: {"item": row} for row in previous}))
        self.history = History(self.history.path)
        server, _ = self.server()
        with mock.patch.object(server, "suggestions", return_value=[]):
            page = server.home()
        self.assertEqual([(r["title"], r["_path"]) for r in page], [("current.txt", str(doc))])
        self.assertNotIn("_cmd", self.history.snapshot("shell:run"))
        self.assertIsNone(server.find("shell:run"))

    def test_only_latest_waiting_search_runs_for_each_slow_provider(self):
        server, _ = self.server()
        started, release, completed = (threading.Event() for _ in range(3))
        orders = []

        def first():
            started.set()
            release.wait(2)
            orders.append("first")

        def last():
            orders.append("last")
            completed.set()

        server._schedule("test", 0, first)
        try:
            self.assertTrue(started.wait(2))
            for generation in range(1, 21):
                server._query_generation = generation
                server._schedule("test", generation, last if generation == 20 else lambda: orders.append("stale"))
            server._schedule("test", 19, lambda: orders.append("out of order"))
        finally:
            release.set()
        self.assertTrue(completed.wait(2))
        self.assertEqual(orders, ["first", "last"])

    def test_leaving_a_confirmation_or_disabling_scripts_prevents_submit(self):
        server, out = self.server()
        row = self.make_script("silent", "true")
        for disable in (False, True):
            live = server.remember([row])[0]
            fid = server.by_id["scripts"].run(live, "default", None)[0]["form"]["id"]
            if disable:
                self.settings.set_many({"sources.scripts.enabled": False})
            else:
                with mock.patch.object(server, "home", return_value=[]):
                    server.query(2, "")
            with mock.patch.object(util, "spawn") as spawn:
                server.submit(fid, {})
                self.assertTrue(json.loads(out.getvalue().splitlines()[-1])["steps"][0]["error"])
                spawn.assert_not_called()

    def test_saved_quicklinks_revalidate_the_displayed_template(self):
        server, _ = self.server()
        template = {"id": "test", "name": "Search", "keyword": "test", "url": "https://example.test/{query}"}
        self.settings.set_many({"quicklinks": [template]})
        row = server.by_id["quicklinks"].search("test folder", False)[0]
        token = server.remember([row])[0]["_selection"]
        self.assertIsNotNone(server.find(row["id"], token))
        self.settings.set_many({"quicklinks": [dict(template, url="https://other.test/{query}")]})
        with mock.patch.object(util, "open_target") as open_target:
            server.run(row["id"], "default", None, token)
            open_target.assert_not_called()

    def test_web_and_local_targets_keep_their_distinct_types(self):
        provider = web.Quicklinks(self.ctx)
        with mock.patch.object(util, "app") as app:
            self.assertTrue(provider.submit("quicklink:new", {"url": "demo://example"})[0]["error"])
            self.assertTrue(provider.run({"_url": "demo://example"}, "default", None)[0]["error"])
            util.open_target("demo://example")
            app.assert_not_called()
            util.open_target("-manual")
            app.assert_called_once_with(["xdg-open", os.path.abspath("-manual")])
        provider = scripts.Scripts(self.ctx)
        with mock.patch.object(util, "open_target") as open_target:
            row = {"_row_action": {"open": "file://elsewhere/tmp/doc"}}
            self.assertTrue(provider._row(row, "default")[0]["error"])
            open_target.assert_not_called()
            row["_row_action"]["open"] = "file:///tmp/one%20file"
            provider._row(row, "default")
            open_target.assert_called_once_with("/tmp/one file")

    def test_web_action_uses_the_engine_named_when_selected(self):
        provider = web.Web(self.ctx)
        row = provider.fallback("a word")
        self.settings.set_many({"web.engine": "google"})
        with mock.patch.object(util, "open_target") as open_target:
            provider.run(row, "default", None)
            open_target.assert_called_once_with("https://duckduckgo.com/?q=a+word")

    def test_invalid_settings_are_not_overwritten_while_being_edited(self):
        self.settings.set_many({"general.rows": 10})
        self.settings.path.write_text("{")
        with self.assertRaises(ValueError):
            self.settings.set_many({"general.rows": 12})
        self.assertEqual(self.settings.path.read_text(), "{")
        self.assertEqual(self.settings.get("general.rows"), 10)
        self.settings.path.write_text("{}")
        self.settings.set_many({"general.rows": 12})
        self.assertEqual(self.settings.get("general.rows"), 12)

    def test_bounded_file_reads_and_large_writes_preserve_existing_data(self):
        path = self.root / "data"
        path.write_bytes(b"fixture")
        self.assertEqual(util.read_bounded(path, limit=7), b"fixture")
        with self.assertRaises(ValueError):
            util.read_bounded(path, limit=6)
        with mock.patch.object(util, "MAX_JSON", 7), self.assertRaises(ValueError):
            util.write_private_json(path, {"label": "longer"})
        self.assertEqual(path.read_bytes(), b"fixture")
        fifo = self.root / "fifo"
        os.mkfifo(fifo)
        with self.assertRaises(ValueError):
            util.read_bounded(fifo)

    def test_settings_form_changes_only_its_controls(self):
        server, _ = self.server()
        source = server.by_id["launcher"]
        source.submit("settings", {"general.rows": "500", "snippets": [], "fallback.web": False})
        self.assertEqual(self.settings.get("general.rows"), 20)
        self.assertTrue(self.settings.get("snippets"))
        self.assertEqual(self.settings.get("general.fallbacks"), ["claude", "files"])
        source.submit("sources", {"sources.shell.state": "off", "sources.launcher.state": "off",
                                  "sources.missing.state": "global"})
        self.assertTrue(self.settings.source("launcher")["enabled"])
        self.assertFalse(self.settings.source("shell")["enabled"])
        self.assertNotIn("missing", self.settings.get("sources"))

    def test_settings_saves_only_changed_fields_and_reports_same_field_conflicts(self):
        server, out = self.server()
        self.settings.set_many({"general.width": 1100, "general.fallbacks": ["files"]})
        server.submit("settings", {"general.rows": 10, "_original": {"general.rows": 9}})
        self.assertEqual(self.settings.get("general.rows"), 10)
        self.assertEqual(self.settings.get("general.width"), 1100)
        self.assertEqual(self.settings.get("general.fallbacks"), ["files"])
        server.submit("settings", {"general.rows": 12, "_original": {"general.rows": 9}})
        self.assertEqual(self.settings.get("general.rows"), 10)
        self.assertTrue(json.loads(out.getvalue().splitlines()[-1])["steps"][0]["error"])
        self.settings.set_many({"sources.shell.prefix": "command"})
        server.submit("sources", {"sources.shell.prefix": "exec", "_original": {"sources.shell.prefix": ">"}})
        self.assertEqual(self.settings.source("shell")["prefix"], "command")

    def test_settings_preserve_an_edit_made_during_the_save(self):
        server, out = self.server()
        self.settings.set_many({"general.rows": 8})
        competing = {"general": {"rows": 12}}

        def write(path, data, **kwargs):
            path.write_text(json.dumps(competing))
            util.write_private_json(path, data, **kwargs)

        with mock.patch("launcher.settings.write_private_json", side_effect=write):
            server.submit("settings", {"general.rows": 10, "_original": {"general.rows": 8}})
        self.assertEqual(json.loads(self.settings.path.read_text()), competing)
        self.assertTrue(json.loads(out.getvalue().splitlines()[-1])["steps"][0]["error"])

    def test_projects_respect_new_roots_and_run_the_displayed_primary(self):
        server, out = self.server()
        projects = server.by_id["projects"]
        old, new = self.root / "Old project", self.root / "New project"
        for folder in (old, new):
            folder.mkdir()
        self.settings.set_many({"projects.roots": [str(old)]})
        selected = projects.browse()[0]
        self.assertEqual(selected["_path"], str(old))
        token = server.remember([selected])[0]["_selection"]
        server.actions(1, selected["id"], token)
        primary = json.loads(out.getvalue().splitlines()[-1])["actions"][0]
        self.assertEqual((primary["id"], primary["title"], primary["primary"]), ("terminal", "Open terminal here", True))
        self.settings.set_many({"projects.open": "editor"})
        with mock.patch.object(util, "terminal") as terminal, mock.patch.object(util, "editor") as editor:
            server.run(selected["id"], primary["id"], None, token)
            terminal.assert_called_once_with(cwd=str(old))
            editor.assert_not_called()
        self.settings.set_many({"projects.roots": [str(new)]})
        self.assertEqual([it["_path"] for it in projects.browse()], [str(new)])
        self.assertIsNone(server.find(selected["id"], token))

    def test_project_rescan_runs_in_the_search_worker(self):
        server, out = self.server()
        projects = server.by_id["projects"]
        new = self.root / "New project"
        new.mkdir()
        self.settings.set_many({"projects.roots": [str(new)]})
        with mock.patch.object(server, "_schedule") as schedule, \
                mock.patch.object(projects, "refresh", wraps=projects.refresh) as refresh:
            server.query(1, "pj ")
            refresh.assert_not_called()
            self.assertEqual(schedule.call_args.args[0], "projects")
            schedule.call_args.args[2]()
            refresh.assert_called_once()
            self.assertEqual(json.loads(out.getvalue().splitlines()[-1])["items"][0]["title"], "New project")

    def test_recent_skips_unavailable_rows_before_applying_the_limit(self):
        server, _ = self.server()
        projects = server.by_id["projects"]
        live = item("projects", "live", "Live", _path=str(self.root))
        projects.items = [live]
        self.history.record(live)
        for n in range(13):
            self.history.record(item("projects", f"removed-{n}", "Removed"))
        with mock.patch.object(server, "suggestions", return_value=[]):
            self.assertEqual([(r["id"], r["section"]) for r in server.home()], [(live["id"], "Recent")])

    def test_disabled_chat_and_missing_helper_fail_without_side_effects(self):
        server, out = self.server()
        self.settings.set_many({"sources.claude.enabled": False})
        with mock.patch.object(server.by_id["claude"], "chat") as chat:
            server.handle({"op": "chat", "turn": "1", "q": "Example?"})
            chat.assert_not_called()
            self.assertTrue(json.loads(out.getvalue())["done"])
        row = item("web", "search", "Search", _url="https://example.test/", recordable=False)
        token = server.remember([row])[0]["_selection"]
        with mock.patch.object(subprocess, "Popen", side_effect=FileNotFoundError(2, "not installed")):
            server.run(row["id"], "copy", None, token)
        response = json.loads(out.getvalue().splitlines()[-1])["steps"]
        self.assertTrue(response[0]["error"])
        self.assertNotIn("close", [s["type"] for s in response])

    def test_secret_diagnostics_and_malformed_fields_do_not_reach_clipboard_or_notifications(self):
        provider = onepassword.OnePassword(self.ctx)
        row = {"_uid": "fixture", "_account": "", "title": "Example"}
        for response in (subprocess.CompletedProcess([], 1, "", "private fixture"),
                         subprocess.CompletedProcess([], 0, "private fixture", "")):
            with mock.patch.object(onepassword.time, "sleep"), mock.patch.object(onepassword, "op_run", return_value=response), \
                    mock.patch.object(util, "copy") as copy, mock.patch.object(util, "notify") as notify:
                provider._copy(row, "password")
                copy.assert_not_called()
                self.assertNotIn("private fixture", str(notify.call_args))

    def test_onepassword_passes_configured_clipboard_expiry(self):
        provider = onepassword.OnePassword(self.ctx)
        row = {"_uid": "fixture", "_account": "", "title": "Example"}
        response = subprocess.CompletedProcess([], 0, "123456\n", "")
        with mock.patch.object(onepassword.time, "sleep"), mock.patch.object(onepassword, "op_run", return_value=response), \
                mock.patch.object(util, "copy") as copy, mock.patch.object(util, "notify"):
            for seconds in (30, 0, 60):
                self.settings.set_many({"onepassword.clearAfter": seconds})
                provider._copy(row, "otp")
                copy.assert_called_with("123456", sensitive=True, expires_in=seconds)

    def test_onepassword_copies_only_an_unambiguous_builtin_credential(self):
        provider = onepassword.OnePassword(self.ctx)
        row = {"_uid": "fixture", "_account": "", "title": "Example", "_category": "DATABASE"}
        password = {"id": "password", "purpose": "PASSWORD", "type": "CONCEALED",
                    "label": "renamed", "value": "fixture password"}
        database = {key: value for key, value in password.items() if key != "purpose"}
        pin = {"id": "custom", "type": "CONCEALED", "label": "password", "value": "fixture pin"}
        other_section = dict(pin, id="password", section={"id": "custom section"})
        with mock.patch.object(onepassword.time, "sleep"), mock.patch.object(onepassword, "op_run") as op, \
                mock.patch.object(util, "copy") as copy, mock.patch.object(util, "notify"):
            for fields, expected in ((password, True), (database, True), ([pin, password], True), (pin, False),
                                     (other_section, False), ([password, password], False)):
                op.return_value = subprocess.CompletedProcess([], 0, json.dumps(fields), "")
                provider._copy(row, "password")
                args = op.call_args.args[0]
                self.assertIn("type=concealed", args)
                if expected:
                    copy.assert_called_once_with("fixture password", sensitive=True, expires_in=30)
                else:
                    copy.assert_not_called()
                copy.reset_mock()
            username = {"id": "username", "type": "STRING", "label": "Account label", "value": "fixture user"}
            op.return_value = subprocess.CompletedProcess([], 0, json.dumps([username]), "")
            provider._copy(row, "username")
            copy.assert_called_once_with("fixture user", sensitive=True, expires_in=30)
            copy.reset_mock()
            provider._copy(dict(row, _category="SECURE_NOTE"), "username")
            copy.assert_not_called()
            identity = dict(username, section={"id": "internet"})
            op.return_value = subprocess.CompletedProcess([], 0, json.dumps(identity), "")
            provider._copy(dict(row, _category="IDENTITY"), "username")
            copy.assert_called_once_with("fixture user", sensitive=True, expires_in=30)

    def test_expired_vault_cache_does_not_survive_a_failed_refresh(self):
        provider = onepassword.OnePassword(self.ctx)
        provider.loaded_account = ""
        provider.loaded_at = 1.0
        provider.items = [item("onepassword", "example", "Example")]
        with mock.patch.object(onepassword.time, "monotonic", return_value=1000), \
                mock.patch.object(onepassword, "op_run", return_value=subprocess.CompletedProcess([], 1, "", "locked")):
            rows = provider.search("", scoped=True)
        self.assertEqual([r["id"] for r in rows], ["onepassword:unlock"])
        self.assertIsNone(provider.resolve("onepassword:example"))

    def test_oversized_protocol_frame_does_not_consume_the_next_request(self):
        server, _ = self.server()
        stdin = io.StringIO('{"test":"' + "x" * 100 + '"}\n{"op":"open"}\n')
        with mock.patch("launcher.server.MAX_MESSAGE", 32), mock.patch.object(server, "handle") as handle, \
                mock.patch.object(server, "refresh_all"):
            server.serve(stdin)
        handle.assert_called_once_with({"op": "open"})

    def test_selection_token_does_not_survive_backend_restart(self):
        first, _ = self.server()
        second, _ = self.server()
        row = item("shell", "run", "Demo", _cmd="demo", recordable=False)
        old = first.remember([row])[0]["_selection"]
        second.remember([row])
        self.assertIsNone(second.find(row["id"], old))

    def test_changed_script_body_requires_a_fresh_result_even_without_confirmation(self):
        provider = scripts.Scripts(self.ctx)
        row = self.make_script("silent", "false")
        with mock.patch.object(scripts, "script_dirs", return_value=[self.root]):
            provider.refresh()
        shown = provider.items[0]
        with open(row["_path"], "a") as f:
            f.write("# benign revision\n")
        with mock.patch.object(util, "spawn") as spawn:
            self.assertTrue(provider.run(shown, "default", None)[0]["error"])
            spawn.assert_not_called()

    def test_shell_output_uses_command_operand_not_an_invocation_option(self):
        provider = system.Shell(self.ctx)
        with mock.patch.object(util, "run_ok", return_value=(False, "unknown command")) as run:
            provider.run({"_cmd": "--version"}, "output", None)
            run.assert_called_once_with(["bash", "-lc", "--", "--version"], timeout=15)

    def test_chat_watchdog_ends_stalled_local_fixture(self):
        provider = knowledge.Claude(self.ctx)
        start = subprocess.Popen
        self.settings.set_many({"claude.folder": str(self.root)})
        def fake_start(_, **kwargs):
            return start([sys.executable, "-c", "import time; time.sleep(10)"], **kwargs)
        with mock.patch.object(knowledge, "CHAT_TIMEOUT", 0.1), mock.patch.object(subprocess, "Popen", fake_start):
            provider._ask("Question", {"op": "chat", "turn": "1"}, "", 0)
        reply = self.ctx.emit.call_args.args[0]
        self.assertTrue(reply["done"])
        self.assertIn("timed out", reply["text"])

    def test_op_output_fixture_keeps_session_and_does_not_exceed_the_cap(self):
        # A local Python process, never op. Its session is relevant even
        # without an account or desktop: other helpers must not share it.
        cmd = [sys.executable, "-c", "import os; print(os.getsid(0))"]
        result = onepassword.op_run(cmd, timeout=2)
        self.assertEqual(int(result.stdout), os.getsid(0))
        with mock.patch.object(util, "MAX_OUTPUT", 2), self.assertRaises(util.OutputLimitExceeded):
            onepassword.op_run([sys.executable, "-c", "print('fixture')"], timeout=2)

    def test_scoped_and_global_refresh_keep_tokens_until_authoritative_results(self):
        for scoped in (True, False):
            server, out = self.server()
            slow = server.by_id["calc"]
            fast = server.by_id["shell"]
            server.providers = [fast, slow]
            row = item("calc", "result", "2", score=999, _expr="1+1")
            server.current_seq, server.current_q = 5, "= 1+1" if scoped else "1+1"
            original = server.remember([row])[0]["_selection"]
            with mock.patch.object(server, "_schedule") as schedule, mock.patch.object(server, "fallbacks", return_value=[]), \
                    mock.patch.object(server, "in_global", return_value=True), mock.patch.object(fast, "search", return_value=[]), \
                    mock.patch.object(slow, "search", side_effect=([row], [])):
                for still_present in (True, False):
                    count = len(out.getvalue().splitlines())
                    server.query(5, server.current_q, rerun=True)
                    self.assertEqual(len(out.getvalue().splitlines()), count)
                    self.assertIsNotNone(server.find(row["id"], original))
                    schedule.call_args.args[2]()
                    self.assertEqual(server.find(row["id"], original) is not None, still_present)
                    response = json.loads(out.getvalue().splitlines()[-1])
                    self.assertTrue(response["done"])
                    self.assertEqual([r["selection"] for r in response["items"]], [original] if still_present else [])

    def test_confirmation_remains_bound_to_script_not_result_rank(self):
        server, _ = self.server()
        row = self.make_script("silent", "true")
        live = server.remember([row])[0]
        provider = server.by_id["scripts"]
        fid = provider.run(live, "default", None)[0]["form"]["id"]
        server.remember([])   # unrelated rows displaced this one; same query
        self.assertIsNone(server.find(live["id"], live["_selection"]))
        with mock.patch.object(util, "spawn") as spawn:
            provider.submit(fid, {})
            spawn.assert_called_once_with([row["_path"]], cwd=row["_dir"])

    def test_primary_action_names_field_and_legacy_default_uses_displayed_field(self):
        server, out = self.server()
        p = server.by_id["onepassword"]
        p.loaded_account, p.loaded_at = "", onepassword.time.monotonic()
        p.items = [item(p.id, "fixture", "Demo", recordable=False, _account="", _uid="fixture", _urls=[])]
        self.settings.set_many({"onepassword.primary": "username"})
        with mock.patch.object(p, "available", return_value=True), mock.patch.object(onepassword.threading, "Thread") as thread:
            row = p.search("demo", False)[0]
            token = server.remember([row])[0]["_selection"]
            server.actions(1, row["id"], token)
            acts = json.loads(out.getvalue().splitlines()[-1])["actions"]
            self.assertEqual([(a["id"], a["title"]) for a in acts[:1]], [("username", "Copy username")])
            self.assertIs(acts[0]["primary"], True)
            self.assertNotIn("default", [a["id"] for a in acts])
            self.settings.set_many({"onepassword.primary": "otp"})
            for aid, selection in (("username", token), ("default", token), ("default", None)):
                server.run(row["id"], aid, None, selection)
                self.assertEqual(thread.call_args.kwargs["args"][1], "username")
                thread.reset_mock()
            self.assertEqual(p.actions(p.resolve(row["id"]))[0]["id"], "otp")
            self.assertEqual(p.actions({"_unlock": True})[0]["id"], "default")

    def test_saved_entries_return_to_configured_source(self):
        server, _ = self.server()
        for key, form, entry in (("quicklinks", "quicklink:new", {"url": "https://example.test/"}),
                                 ("snippets", "snippet:new", {"text": "Demo"})):
            for prefix, expect in (("go", "go "), ("!", "!"), ("", "")):
                self.settings.set_many({f"sources.{key}.prefix": prefix})
                self.assertEqual(server.by_id[key].submit(form, entry)[-1], {"type": "query", "q": expect})

    def test_open_requires_acknowledgement_as_well_as_status(self):
        main = runpy.run_path(str(Path(__file__).resolve().parents[1] / "bin/launcher"))["main"]
        for status, reply, expect in ((0, b"unknown\n", 1), (0, b"", 1), (3, b"ok\n", 3), (0, b"ok\n", 0)):
            with mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], status, reply)) as run, \
                    mock.patch.object(sys, "stderr", io.StringIO()), mock.patch.object(sys, "stdout", io.StringIO()) as out:
                self.assertEqual(main(["launcher", "open", "two", "words"]), expect)
                self.assertEqual(json.loads(run.call_args.args[0][-1]), {"query": "two words"})
                self.assertEqual(out.getvalue(), "ok\n" if expect == 0 else "")

    def test_xdg_override_only_changes_clipboard_image_directory(self):
        env = dict(os.environ, HOME=str(self.root), XDG_STATE_HOME=str(self.root / "xdg"))
        probe = ("from launcher.providers.text import CLIP_HISTORY, CLIP_IMAGE_DIR; "
                 "print(CLIP_HISTORY); print(CLIP_IMAGE_DIR)")
        paths = subprocess.check_output([sys.executable, "-c", probe], env=env, text=True).splitlines()
        self.assertEqual(paths, [str(self.root / ".local/state/omarchy/clipboard-history.json"),
                                 str(self.root / "xdg/omarchy/clipboard-images")])

    def test_offer_callback_refuses_unclassified_input_without_reading_it(self):
        for state in ("sensitive", "nil", "clear", None, "unknown"):
            with tempfile.TemporaryDirectory() as d:
                reply, source = io.BytesIO(), mock.Mock()
                clipboard_offer.write_offer(d, 64, state, source, reply)
                source.read.assert_not_called()
                # Another offer cannot replace the first decision.
                clipboard_offer.write_offer(d, 64, "data", source, reply)
                source.read.assert_not_called()
                self.assertEqual(reply.getvalue(), b"\xff" * 4)
        for data, frame in ((b"abc", b"\0\0\0\3abc"), (b"long", b"\xff" * 4)):
            with tempfile.TemporaryDirectory() as d:
                reply = io.BytesIO()
                clipboard_offer.write_offer(d, 3, "data", io.BytesIO(data), reply)
                self.assertEqual(reply.getvalue(), frame)

    def test_offer_reader_accepts_only_one_complete_bounded_text_offer(self):
        for frame, expected in ((b"\0\0\0\3a\nb", "a\nb"), (b"\xff" * 4, None),
                                (b"\0\0\0\3a", None), (b"\0\0\0\1\xff", None)):
            fd, writer = os.pipe()
            os.write(writer, frame)
            os.close(writer)
            proc = mock.Mock(stdout=os.fdopen(fd, "rb"))
            with mock.patch.object(util, "run", return_value="wl-clipboard 2.3.0"), \
                    mock.patch.dict(os.environ, CLIPBOARD_STATE="data"), \
                    mock.patch.object(subprocess, "Popen", return_value=proc) as start, mock.patch.object(util, "kill_group") as kill:
                if expected is None:
                    with self.assertRaises(util.ActionUnavailable):
                        clipboard_offer.snippet_clipboard()
                else:
                    self.assertEqual(clipboard_offer.snippet_clipboard(), expected)
                self.assertEqual(start.call_args.args[0][:7],
                                 ["timeout", "--kill-after=1s", "2s", "wl-paste", "--type", "text", "--watch"])
                self.assertNotIn("CLIPBOARD_STATE", start.call_args.kwargs["env"])
                kill.assert_called_once_with(proc)
                proc.wait.assert_called_once()

    def test_old_watchers_and_marked_offers_never_reach_snippet_copy_or_paste(self):
        with mock.patch.object(util, "run", return_value="wl-clipboard 2.2.1"), mock.patch.object(subprocess, "Popen") as start:
            with self.assertRaises(util.ActionUnavailable):
                clipboard_offer.snippet_clipboard()
            start.assert_not_called()
        server, out = self.server()
        self.settings.set_many({"snippets": [{"id": "test", "text": "{clipboard} / {clipboard}"}]})
        row = server.by_id["snippets"].resolve("snippets:test")
        token = server.remember([row])[0]["_selection"]
        with mock.patch.object(text, "snippet_clipboard", side_effect=util.ActionUnavailable("Unavailable")), \
                mock.patch.object(util, "copy") as copy, mock.patch.object(util, "prepare_paste") as paste:
            for aid in ("default", "copy"):
                server.run(row["id"], aid, None, token)
                steps = json.loads(out.getvalue().splitlines()[-1])["steps"]
                self.assertEqual([s["type"] for s in steps], ["toast"])
                self.assertTrue(steps[0]["error"])
            copy.assert_not_called()
            paste.assert_not_called()
        with mock.patch.object(text, "snippet_clipboard", return_value="one") as offer:
            self.assertEqual(text.expand_snippet(row["_text"]), "one / one")
            offer.assert_called_once_with()

    def test_paste_is_one_use_after_dismissal_and_stale_ack_has_no_effect(self):
        server, out = self.server()
        row = item("clipboard", "demo", "Demo", _text="example", recordable=False)
        token = server.remember([row])[0]["_selection"]
        with mock.patch.object(util, "prepare_paste") as paste, mock.patch.object(server, "refresh_all"):
            for reopen in (False, True):
                server.run(row["id"], "default", None, token, "1:2")
                step, = json.loads(out.getvalue().splitlines()[-1])["steps"]
                self.assertEqual(set(step), {"type", "token"})
                self.assertEqual(step["type"], "paste")
                paste.assert_not_called()
                server._finish_paste("unknown")
                if reopen:
                    server.handle({"op": "open"})
                for _ in range(2):
                    server._finish_paste(step["token"])
                if reopen:
                    paste.assert_not_called()
                else:
                    paste.assert_called_once_with("example")
                    self.assertEqual(json.loads(out.getvalue().splitlines()[-1]),
                                     {"op": "paste-ready", "token": step["token"]})
                    paste.reset_mock()

    def test_reopening_during_paste_preparation_cancels_the_ticket(self):
        server, out = self.server()
        row = item("clipboard", "demo", "Demo", _text="example", recordable=False)
        token = server.remember([row])[0]["_selection"]
        with mock.patch.object(server, "refresh_all"), \
                mock.patch.object(util, "prepare_paste", side_effect=lambda _: server.handle({"op": "open"})):
            server.run(row["id"], "default", None, token, "1:2")
            step, = json.loads(out.getvalue().splitlines()[-1])["steps"]
            server._finish_paste(step["token"])
            self.assertNotIn("paste-ready", out.getvalue())

    def test_reopening_while_action_is_running_cannot_create_ticket(self):
        server, out = self.server()
        row = item("clipboard", "demo", "Demo", _text="example", recordable=False)
        token = server.remember([row])[0]["_selection"]
        provider = server.by_id["clipboard"]
        run = provider.run

        def reopen(*args):
            server.handle({"op": "open"})
            return run(*args)

        with mock.patch.object(provider, "run", side_effect=reopen), mock.patch.object(server, "refresh_all"):
            server.run(row["id"], "default", None, token, "1:2")
            self.assertEqual(json.loads(out.getvalue().splitlines()[-1])["steps"], [])
            self.assertFalse(server._pastes)

    def test_expired_paste_cannot_send_input(self):
        server, out = self.server()
        row = item("calc", "value", "3", _expr="1+2", recordable=False)
        token = server.remember([row])[0]["_selection"]
        with mock.patch("launcher.server.time.monotonic", return_value=100), mock.patch.object(util, "prepare_paste") as paste:
            server.run(row["id"], "paste", None, token)
            step, = json.loads(out.getvalue().splitlines()[-1])["steps"]
            with mock.patch("launcher.server.time.monotonic", return_value=106):
                server._finish_paste(step["token"])
            paste.assert_not_called()

    def test_script_and_emoji_insertions_only_execute_at_ack(self):
        with mock.patch.object(util, "prepare_paste") as paste:
            emoji = text.Emoji(self.ctx).run({"_emoji": "A"}, "default", None)[0]
            row = scripts.Scripts(self.ctx)._row({"_row_action": {"paste": "Demo"}}, "default")[0]
            self.assertEqual((row["type"], emoji["type"]), ("paste", "paste"))
            paste.assert_not_called()
            row["_perform"]()
            emoji["_perform"]()
            self.assertEqual(paste.call_args_list, [mock.call("Demo"), mock.call("A", True)])

    def test_image_paste_preparation_rechecks_file_and_reports_copy_failure(self):
        image = self.root / "example.png"
        image.write_bytes(b"fixture")
        with mock.patch.object(text, "CLIP_IMAGE_DIR", self.root), mock.patch.object(util, "have", return_value=True), \
                mock.patch.object(subprocess, "run", side_effect=subprocess.CalledProcessError(1, ["wl-copy"])) as copy:
            p, identity = text._clipboard_image(str(image), "image/png")
            row = item("clipboard", "demo", "Demo", _path=p, _identity=identity, _mime="image/png")
            step, = text.Clipboard(self.ctx).run(row, "default", None)
            copy.assert_not_called()
            with self.assertRaises(util.ActionUnavailable):
                step["_perform"]()
            self.assertEqual(copy.call_count, 1)
            image.unlink()
            with self.assertRaises(util.ActionUnavailable):
                step["_perform"]()
            self.assertEqual(copy.call_count, 1)

    def test_spawn_reaps_child_and_rejects_nul_in_onepassword_account(self):
        proc = mock.Mock()
        reaper = mock.Mock()
        with mock.patch.object(subprocess, "Popen", return_value=proc), \
                mock.patch.object(util.threading, "Thread", return_value=reaper) as thread:
            util.spawn(["true"])
        thread.assert_called_once_with(target=proc.wait, daemon=True)
        reaper.start.assert_called_once_with()
        with self.assertRaises(ValueError):
            onepassword.op_argv("bad\x00account", "whoami")

    def test_netwatch_filled_block_requires_installed_helper(self):
        provider = plugins.Plugins(self.ctx)
        with mock.patch.object(plugins, "installed", side_effect=lambda pid: pid == "jvdp.netwatch"), \
                mock.patch.object(plugins.os.path, "exists", return_value=False):
            self.assertEqual(provider.search("block example.com", False), [])
        with mock.patch.object(plugins, "installed", side_effect=lambda pid: pid == "jvdp.netwatch"), \
                mock.patch.object(plugins.os.path, "exists", return_value=True):
            rows = provider.search("block example.com", False)
            self.assertTrue(any(r["id"] == "plugins:nw-block:filled" for r in rows))

    def test_netwatch_rejects_line_breaks_before_url_paths(self):
        provider = plugins.Plugins(self.ctx)
        with mock.patch.object(util, "spawn") as spawn:
            result = provider.run({"_run": "nw-block"}, "default", "https://example.test\n/path")
            self.assertTrue(result[0]["error"])
            spawn.assert_not_called()

    def test_meeting_preview_binds_the_displayed_link_and_cannot_replay(self):
        server, out = self.server()
        start = plugins.time.time() + 120
        event = {"id": "appointment", "title": "Design review", "start": start, "end": start + 3600,
                 "url": "https://meeting.example.test/room"}
        earlier = dict(event, id="other", title="Different meeting", start=start - 60,
                       url="https://other.example.test/other")
        ambiguous = dict(earlier, url="https://%65xample.test/room")

        def result():
            return json.loads(out.getvalue().splitlines()[-1])["steps"][0]

        with mock.patch.object(plugins, "installed", side_effect=lambda name: name == "jvdp.clock"), \
                mock.patch.object(plugins, "_events", return_value=[ambiguous, event]) as events, \
                mock.patch.object(util, "open_target") as open_target:
            provider = server.by_id["plugins"]
            rows = {r["id"]: r for r in server.remember(provider.browse())}
            agenda = rows["plugins:agenda"]
            server.run(agenda["id"], "default", None, agenda["_selection"])
            self.assertEqual(result()["actions"][0]["id"], "join")
            server.run(agenda["id"], "join", None, agenda["_selection"])
            preview = result()["form"]
            self.assertTrue(preview["backToDetail"])
            self.assertIn("Design review", preview["fields"][0]["label"])
            self.assertEqual(preview["fields"][1]["label"], "Opens: meeting.example.test")
            open_target.assert_not_called()
            events.return_value = [earlier, event]
            server.submit(preview["id"], {})
            open_target.assert_called_once_with(event["url"])
            server.submit(preview["id"], {})
            self.assertTrue(result()["error"])
            open_target.reset_mock()
            direct = rows["plugins:join"]
            server.run(direct["id"], "default", None, direct["_selection"])
            preview = result()["form"]
            self.assertNotIn("backToDetail", preview)
            self.assertEqual(preview["fields"][1]["label"], "Opens: other.example.test")
            events.return_value = [dict(earlier, url=event["url"]), event]
            server.submit(preview["id"], {})
            self.assertTrue(result()["error"])
            open_target.assert_not_called()

    def test_calendar_host_is_unambiguous_and_keeps_canonical_ip_literals(self):
        for authority in ("%65xample.test", "127.1", "0x7f000001", "0177.0.0.1",
                          "wrong.test@right.test", "[::1]unexpected", "[v1.future]"):
            self.assertEqual(plugins.meeting_host(f"https://{authority}/meeting"), "", authority)
        self.assertEqual(plugins.meeting_host("https://127.0.0.1:8080/meeting"), "127.0.0.1:8080")
        self.assertEqual(plugins.meeting_host("https://[0:0::1]/meeting"), "[::1]")
        self.assertEqual(plugins.meeting_host("https://xn--p1ai.example.test/meeting"), "xn--p1ai.example.test")

    def test_stale_calendar_lookup_cannot_replace_a_new_preview(self):
        provider = plugins.Plugins(self.ctx)
        start = plugins.time.time() + 120
        old = {"title": "Old", "start": start, "end": start + 3600, "url": "https://old.example.test/"}
        new = dict(old, title="New", url="https://new.example.test/")
        shown = []

        def finish_old():
            provider.leave_query()
            with mock.patch.object(plugins, "upcoming_meetings", return_value=[new]):
                shown.extend(provider.run({"_run": "join"}, "default", None))
            return [old]

        with mock.patch.object(plugins, "upcoming_meetings", side_effect=finish_old):
            self.assertEqual(provider.run({"_run": "join"}, "default", None), [])
        with mock.patch.object(plugins, "upcoming_meetings", return_value=[new]), \
                mock.patch.object(plugins, "installed", return_value=True), \
                mock.patch.object(util, "open_target") as open_target:
            provider.submit(shown[0]["form"]["id"], {})
            open_target.assert_called_once_with(new["url"])

    def test_shell_activation_uses_the_displayed_mode_after_a_setting_change(self):
        server, out = self.server()
        provider = server.by_id["shell"]
        row = server.remember(provider.search("printf fixture", True))[0]
        server.actions(1, row["id"], row["_selection"])
        actions = json.loads(out.getvalue().splitlines()[-1])["actions"]
        self.assertEqual((actions[0]["id"], actions[0]["primary"]), ("terminal", True))
        self.settings.set_many({"shell.mode": "background"})
        with mock.patch.object(util, "terminal") as terminal, mock.patch.object(util, "spawn_shell") as background:
            server.run(row["id"], actions[0]["id"], None, row["_selection"])
            terminal.assert_called_once()
            background.assert_not_called()
        self.assertEqual(provider.actions(provider.search("printf fixture", True)[0])[0]["id"], "background")

    def test_qml_sources_are_valid_utf8(self):
        repo = Path(__file__).resolve().parents[1]
        for path in repo.rglob("*.qml"):
            text_content = path.read_bytes().decode("utf-8")
            self.assertNotIn("\ufffd", text_content, str(path))
