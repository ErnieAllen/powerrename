"""Automated tests for PowerRename (run offscreen).

  QT_QPA_PLATFORM=offscreen ~/.local/opt/powerrename/venv/bin/python -m unittest -v tests/test_powerrename.py

Filesystem tests use /media/eallen/writable/data/_tmp_powerrename_test/ (falls back to the
system temp dir if that drive isn't mounted).  The undo log is redirected to a temp dir.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

APP_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP_DIR))
import powerrename as pr  # noqa: E402

WRITABLE_TMP = "/media/eallen/writable/data/_tmp_powerrename_test"
TMP_ROOT = WRITABLE_TMP if os.path.isdir(os.path.dirname(WRITABLE_TMP)) else tempfile.gettempdir()
NAUTILUS_SCRIPT = os.path.expanduser("~/.local/share/nautilus/scripts/Rename with Regex")


def O(**kw):
    return pr.Options(**kw)


def new_name(name, is_dir=False, **kw):
    o = O(**kw)
    pat = pr.compile_pattern(o)
    return pr.compute_new_name(name, is_dir, o, pat)


class TestReplacement(unittest.TestCase):
    def test_literal_search(self):
        self.assertEqual(new_name("holiday photo.jpg", search="photo", replace="pic", use_regex=False),
                         "holiday pic.jpg")
        # regex metacharacters are literal when regex is off
        self.assertEqual(new_name("a.b.c.txt", search=".", replace="_", use_regex=False), "a_b_c.txt")
        self.assertEqual(new_name("a.b.c.txt", search=".", replace="_", use_regex=False, match_all=False),
                         "a_b.c.txt")

    def test_regex_dollar_groups(self):
        self.assertEqual(new_name("01_photo.jpg", search=r"(\d+)_(.+)", replace="$2_$1"), "photo_01.jpg")
        self.assertEqual(new_name("ab.txt", search="(a)(b)", replace="$2$1-$$-$&-$0"), "ba-$-ab-ab.txt")

    def test_regex_backslash_groups(self):
        self.assertEqual(new_name("01_photo.jpg", search=r"(\d+)_(.+)", replace=r"\2_\1"), "photo_01.jpg")
        self.assertEqual(new_name("01_photo.jpg", search=r"(\d+)_(.+)", replace=r"\g<2>_\g<1>"), "photo_01.jpg")

    def test_plain_mode_replacement_is_literal(self):
        self.assertEqual(new_name("x1.txt", search="x", replace="$1", use_regex=False), "$11.txt")

    def test_invalid_regex(self):
        o = O(search="(unclosed", replace="x")
        with self.assertRaises(pr.PatternError):
            pr.compile_pattern(o)
        items = [pr.Item("/nonexistent/a.txt", "/nonexistent", False)]
        err, s = pr.build_preview(items, o)
        self.assertTrue(err)
        self.assertEqual(items[0].new_name, "a.txt")

    def test_bad_group_reference_is_error_not_crash(self):
        items = [pr.Item("/nonexistent/a.txt", "/nonexistent", False)]
        err, s = pr.build_preview(items, O(search="a", replace="$3"))
        self.assertTrue(err)

    def test_case_sensitivity(self):
        self.assertEqual(new_name("Hello hello.txt", search="hello", replace="hi"), "hi hi.txt")
        self.assertEqual(new_name("Hello hello.txt", search="hello", replace="hi", case_sensitive=True),
                         "Hello hi.txt")
        self.assertEqual(new_name("ABC.txt", search="abc", replace="x", use_regex=False, case_sensitive=True),
                         "ABC.txt")

    def test_match_all_vs_first(self):
        self.assertEqual(new_name("banana.txt", search="a", replace="o"), "bonono.txt")
        self.assertEqual(new_name("banana.txt", search="a", replace="o", match_all=False), "bonana.txt")

    def test_scopes(self):
        self.assertEqual(new_name("txt file.txt", search="txt", replace="md", scope=pr.SCOPE_NAME), "md file.txt")
        self.assertEqual(new_name("txt file.txt", search="txt", replace="md", scope=pr.SCOPE_EXT), "txt file.md")
        self.assertEqual(new_name("txt file.txt", search="txt", replace="md", scope=pr.SCOPE_BOTH), "md file.md")
        self.assertEqual(new_name("folder.txt", is_dir=True, search="txt", replace="md", scope=pr.SCOPE_EXT),
                         "folder.txt")

    def test_formatting(self):
        self.assertEqual(new_name("Hello WORLD.txt", formatting=pr.FMT_LOWER), "hello world.txt")
        self.assertEqual(new_name("Hello WORLD.txt", formatting=pr.FMT_UPPER), "HELLO WORLD.txt")
        self.assertEqual(new_name("hello wORLD.txt", formatting=pr.FMT_TITLE), "Hello World.txt")
        self.assertEqual(new_name("hello wORLD.txt", formatting=pr.FMT_CAPITALIZE), "Hello WORLD.txt")
        # formatting only touches the filename when scope is filename only
        self.assertEqual(new_name("Hello.TXT", formatting=pr.FMT_LOWER, scope=pr.SCOPE_NAME), "hello.TXT")


class FsCase(unittest.TestCase):
    def setUp(self):
        os.makedirs(TMP_ROOT, exist_ok=True)
        self.dir = tempfile.mkdtemp(prefix="case_", dir=TMP_ROOT)
        self.state = tempfile.mkdtemp(prefix="state_", dir=TMP_ROOT)
        self._old_state = os.environ.get("XDG_STATE_HOME")
        os.environ["XDG_STATE_HOME"] = self.state

    def tearDown(self):
        if self._old_state is None:
            os.environ.pop("XDG_STATE_HOME", None)
        else:
            os.environ["XDG_STATE_HOME"] = self._old_state
        shutil.rmtree(self.dir, ignore_errors=True)
        shutil.rmtree(self.state, ignore_errors=True)

    def mk(self, rel, content=None):
        p = os.path.join(self.dir, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(content if content is not None else "content of " + rel)
        return p

    def snapshot(self):
        out = {}
        for root, dirs, files in os.walk(self.dir):
            for n in files + dirs:
                p = os.path.join(root, n)
                rel = os.path.relpath(p, self.dir)
                if os.path.isfile(p):
                    with open(p) as f:
                        out[rel] = f.read()
                else:
                    out[rel + "/"] = None
        return out


class TestLoading(FsCase):
    def test_folder_non_recursive_and_recursive(self):
        self.mk("b.txt"); self.mk("a.txt"); self.mk("sub/c.txt"); self.mk("sub/deep/d.txt")
        os.mkdir(os.path.join(self.dir, "empty"))
        mode, inputs, items = pr.load_paths([self.dir])
        self.assertEqual(mode, "folder")
        self.assertEqual(sorted(i.name for i in items), ["a.txt", "b.txt"])
        _, _, items = pr.load_paths([self.dir], recursive=True)
        self.assertEqual(sorted(i.display for i in items), ["a.txt", "b.txt", "sub/c.txt", "sub/deep/d.txt"])
        _, _, items = pr.load_paths([self.dir], recursive=False, include_folders=True)
        self.assertEqual(sorted(i.name for i in items), ["a.txt", "b.txt", "empty", "sub"])
        _, _, items = pr.load_paths([self.dir], recursive=True, include_folders=True)
        self.assertEqual(sorted(i.display for i in items),
                         ["a.txt", "b.txt", "empty", "sub", "sub/c.txt", "sub/deep", "sub/deep/d.txt"])

    def test_multi_file_and_single_file(self):
        a = self.mk("a.txt"); b = self.mk("b.txt"); self.mk("c.txt")
        mode, inputs, items = pr.load_paths([b, a])
        self.assertEqual(mode, "selection")
        self.assertEqual([i.name for i in items], ["b.txt", "a.txt"])
        mode, _, items = pr.load_paths([a])
        self.assertEqual(mode, "selection")
        self.assertEqual([i.name for i in items], ["a.txt"])
        mode, _, items = pr.load_paths([])
        self.assertEqual(mode, "empty")
        self.assertEqual(items, [])

    def test_selection_mix_dir_and_subfolders(self):
        a = self.mk("a.txt"); self.mk("sub/c.txt")
        sub = os.path.join(self.dir, "sub")
        mode, inputs, items = pr.load_paths([a, sub])
        self.assertEqual(mode, "selection")
        self.assertEqual([i.name for i in items], ["a.txt", "sub"])
        items = pr.rescan_selection([a, sub], recursive=True, include_folders=False)
        self.assertEqual(sorted(i.name for i in items), ["a.txt", "c.txt", "sub"])


class TestConflicts(FsCase):
    def preview(self, items, **kw):
        return pr.build_preview(items, O(**kw))

    def test_duplicate_targets(self):
        self.mk("a1.txt"); self.mk("a2.txt")
        _, _, items = pr.load_paths([self.dir])
        self.preview(items, search=r"a\d", replace="a")
        self.assertEqual([i.status for i in items], ["conflict", "conflict"])
        self.assertTrue(pr.has_blocking_conflict(items))

    def test_existing_file_target(self):
        self.mk("a.txt"); self.mk("b.txt")
        _, _, items = pr.load_paths([os.path.join(self.dir, "a.txt"), os.path.join(self.dir, "b.txt")][:1] * 1)
        items = [pr.Item(os.path.join(self.dir, "a.txt"), self.dir, False)]
        self.preview(items, search="a", replace="b")
        self.assertEqual(items[0].status, "conflict")

    def test_target_vacated_by_chain_is_ok(self):
        self.mk("a.txt"); self.mk("b.txt"); self.mk("c.txt")
        _, _, items = pr.load_paths([self.dir])
        # a -> b, b -> c, c -> d : every target is freed by the next rename
        self.preview(items, search=r"^(\w)\.txt$", replace="", scope=pr.SCOPE_BOTH)
        shift = {"a.txt": "b.txt", "b.txt": "c.txt", "c.txt": "d.txt"}
        for i in items:
            i.new_name = shift[i.name]
        # re-run conflict detection through the public API using a regex that performs the shift
        self.preview(items, search=r"^(a|b|c)(?=\.txt)", replace="", scope=pr.SCOPE_NAME)
        by = {i.name: i for i in items}
        by["a.txt"].new_name = "b.txt"; by["b.txt"].new_name = "c.txt"; by["c.txt"].new_name = "d.txt"
        self.check_manual(items)
        self.assertEqual({i.name: i.status for i in items},
                         {"a.txt": "changed", "b.txt": "changed", "c.txt": "changed"})

    def check_manual(self, items):
        # Evaluate conflicts for manually assigned new names by using a lookup replace.
        table = {i.name: i.new_name for i in items}
        orig = pr.compute_new_name
        try:
            pr.compute_new_name = lambda name, is_dir, opts, pattern: table.get(name, name)
            pr.build_preview(items, pr.Options(search="zzz"))
        finally:
            pr.compute_new_name = orig

    def test_chain_ok(self):
        self.mk("b.txt"); self.mk("c.txt")
        _, _, items = pr.load_paths([self.dir])
        by = {i.name: i for i in items}
        by["b.txt"].new_name = "c.txt"; by["c.txt"].new_name = "d.txt"
        self.check_manual(items)
        self.assertEqual({i.name: i.status for i in items}, {"b.txt": "changed", "c.txt": "changed"})

    def test_swap_ok(self):
        self.mk("a.txt"); self.mk("b.txt")
        _, _, items = pr.load_paths([self.dir])
        by = {i.name: i for i in items}
        by["a.txt"].new_name = "b.txt"; by["b.txt"].new_name = "a.txt"
        self.check_manual(items)
        self.assertEqual({i.name: i.status for i in items}, {"a.txt": "changed", "b.txt": "changed"})

    def test_unchecked_items_ignored(self):
        self.mk("a1.txt"); self.mk("a2.txt")
        _, _, items = pr.load_paths([self.dir])
        items[1].checked = False
        self.preview(items, search=r"a\d", replace="a")
        self.assertEqual(items[0].status, "changed")
        self.assertEqual(items[1].status, "")
        self.assertFalse(pr.has_blocking_conflict(items))

    def test_unchecked_target_blocks(self):
        self.mk("a.txt"); self.mk("b.txt")
        _, _, items = pr.load_paths([self.dir])
        by = {i.name: i for i in items}
        by["b.txt"].checked = False
        self.preview(items, search="^a", replace="b")
        self.assertEqual(by["a.txt"].status, "conflict")

    def test_invalid_names(self):
        self.mk("a.txt"); self.mk("bb.txt")
        _, _, items = pr.load_paths([self.dir])
        self.preview(items, search=r"^a\.txt$", replace="", scope=pr.SCOPE_BOTH)
        by = {i.name: i for i in items}
        self.assertEqual(by["a.txt"].status, "invalid")
        self.preview(items, search="^a", replace="x/")
        by = {i.name: i for i in items}
        self.assertEqual(by["a.txt"].status, "invalid")
        self.assertTrue(pr.has_blocking_conflict(items))


class TestRenameAndUndo(FsCase):
    def test_swap_rename_and_undo(self):
        self.mk("a.txt", "AAA"); self.mk("b.txt", "BBB")
        before = self.snapshot()
        items = [pr.Item(os.path.join(self.dir, "a.txt"), self.dir, False),
                 pr.Item(os.path.join(self.dir, "b.txt"), self.dir, False)]
        # a -> b, b -> a via regex swap of names
        pr.build_preview(items, O(search=r"^(a|b)\.txt$", replace="", scope=pr.SCOPE_BOTH))
        items[0].new_name, items[1].new_name = "b.txt", "a.txt"
        items[0].status = items[1].status = "changed"
        steps = pr.apply_batch(items)
        self.assertEqual(self.snapshot(), {"a.txt": "BBB", "b.txt": "AAA"})
        saved = pr.load_undo()
        self.assertEqual(saved, steps)
        pr.undo_batch(saved)
        self.assertEqual(self.snapshot(), before)
        self.assertIsNone(pr.load_undo())

    def test_swap_via_preview(self):
        self.mk("left.txt", "L"); self.mk("right.txt", "R")
        _, _, items = pr.load_paths([self.dir])
        pr.build_preview(items, O(search=r"^(left|right)$", replace=r"$1"))
        by = {i.name: i for i in items}
        by["left.txt"].new_name = "right.txt"; by["right.txt"].new_name = "left.txt"
        pr.build_preview  # noqa
        # conflict logic for a manual swap: use engine directly
        by["left.txt"].status = by["right.txt"].status = "changed"
        pr.apply_batch(items)
        self.assertEqual(self.snapshot(), {"left.txt": "R", "right.txt": "L"})

    def test_chain_rename(self):
        self.mk("f1.txt", "1"); self.mk("f2.txt", "2"); self.mk("f3.txt", "3")
        _, _, items = pr.load_paths([self.dir])
        pr.build_preview(items, O(search=r"f(\d)", replace=r"f$1"))
        # shift: f1->f2, f2->f3, f3->f4
        for i in items:
            n = int(i.name[1])
            i.new_name = f"f{n+1}.txt"
            i.status = "changed"
        pr.apply_batch(items)
        self.assertEqual(self.snapshot(), {"f2.txt": "1", "f3.txt": "2", "f4.txt": "3"})
        pr.undo_batch(pr.load_undo())
        self.assertEqual(self.snapshot(), {"f1.txt": "1", "f2.txt": "2", "f3.txt": "3"})

    def test_case_only_rename(self):
        self.mk("readme.md", "R")
        _, _, items = pr.load_paths([self.dir])
        pr.build_preview(items, O(formatting=pr.FMT_UPPER))
        self.assertEqual(items[0].status, "changed")
        pr.apply_batch(items)
        self.assertEqual(sorted(os.listdir(self.dir)), ["README.md"])

    def test_regex_apply_and_undo_restores_contents(self):
        for n in ("01_photo.jpg", "02_beach.jpg", "notes.txt"):
            self.mk(n)
        before = self.snapshot()
        mode, _, items = pr.load_paths([self.dir])
        _, s = pr.build_preview(items, O(search=r"(\d+)_(.+)", replace="$2_$1"))
        self.assertEqual(s["changed"], 2)
        pr.apply_batch(items)
        self.assertEqual(sorted(os.listdir(self.dir)), ["beach_02.jpg", "notes.txt", "photo_01.jpg"])
        pr.undo_batch(pr.load_undo())
        self.assertEqual(self.snapshot(), before)

    def test_folder_and_contents_rename(self):
        self.mk("sub_1/x_1.txt", "X")
        before = self.snapshot()
        _, _, items = pr.load_paths([self.dir], recursive=True, include_folders=True)
        pr.build_preview(items, O(search="_1", replace="_9", scope=pr.SCOPE_BOTH))
        self.assertEqual({i.display: i.status for i in items}, {"sub_1": "changed", "sub_1/x_1.txt": "changed"})
        pr.apply_batch(items)
        self.assertEqual(self.snapshot(), {"sub_9/": None, "sub_9/x_9.txt": "X"})
        pr.undo_batch(pr.load_undo())
        self.assertEqual(self.snapshot(), before)


_APP = None


def app():
    global _APP
    from PySide6.QtWidgets import QApplication
    _APP = QApplication.instance() or QApplication([])
    return _APP


class TestGui(FsCase):
    def setUp(self):
        super().setUp()
        app()

    def window(self, args):
        _, MW = pr._gui()
        w = MW(args)
        return w

    def test_defaults_and_live_preview(self):
        for n in ("01_photo.jpg", "02_beach.jpg", "notes.txt"):
            self.mk(n)
        w = self.window([self.dir])
        self.assertTrue(w.regex_check.isChecked())
        self.assertTrue(w.match_all_check.isChecked())
        self.assertFalse(w.case_check.isChecked())
        self.assertEqual(w.scope_combo.currentText(), "Filename only")
        self.assertEqual(w.fmt_combo.currentText(), "None")
        self.assertFalse(w.subfolders_check.isChecked())
        self.assertFalse(w.folders_check.isChecked())
        self.assertEqual(w.table.rowCount(), 3)
        w.search_edit.setText(r"(\d+)_(.+)")
        w.replace_edit.setText("$2_$1")
        names = {w.table.item(r, 1).text(): (w.table.item(r, 2).text(), w.table.item(r, 3).text())
                 for r in range(w.table.rowCount())}
        self.assertEqual(names["01_photo.jpg"], ("photo_01.jpg", "Changed"))
        self.assertEqual(names["notes.txt"], ("", ""))
        self.assertEqual(w.summary_label.text(), "3 items, 2 will be renamed")
        self.assertTrue(w.apply_btn.isEnabled())
        # invalid regex shows inline error, no crash
        w.search_edit.setText("(oops")
        self.assertFalse(w.regex_error.isHidden())
        self.assertFalse(w.apply_btn.isEnabled())
        w.search_edit.setText(r"(\d+)_(.+)")
        self.assertTrue(w.regex_error.isHidden())
        w.close()

    def test_uncheck_and_select_buttons(self):
        self.mk("a1.txt"); self.mk("a2.txt")
        w = self.window([self.dir])
        w.search_edit.setText("a")
        w.replace_edit.setText("b")
        from PySide6.QtCore import Qt
        w.table.item(0, 0).setCheckState(Qt.Unchecked)
        self.assertFalse(w.items[0].checked)
        self.assertEqual(w.last_summary["changed"], 1)
        w.select_none_btn.click()
        self.assertEqual(w.last_summary["changed"], 0)
        self.assertFalse(w.apply_btn.isEnabled())
        w.select_all_btn.click()
        self.assertEqual(w.last_summary["changed"], 2)
        w.only_matching_btn.setChecked(True)
        w.search_edit.setText("a1")
        self.assertTrue(w.table.isRowHidden(1))
        self.assertFalse(w.table.isRowHidden(0))
        w.close()

    def test_conflict_disables_apply(self):
        self.mk("a1.txt"); self.mk("a2.txt")
        w = self.window([self.dir])
        w.search_edit.setText(r"a\d")
        w.replace_edit.setText("a")
        self.assertFalse(w.apply_btn.isEnabled())
        self.assertIn("2 conflicts", w.summary_label.text())
        self.assertEqual(w.table.item(0, 3).text(), "Conflict")
        w.close()

    def test_subfolder_toggle_and_apply_undo_buttons(self):
        self.mk("top_1.txt", "T"); self.mk("sub/inner_1.txt", "I")
        before = self.snapshot()
        w = self.window([self.dir])
        self.assertEqual(w.table.rowCount(), 1)
        w.subfolders_check.setChecked(True)
        self.assertEqual(w.table.rowCount(), 2)
        self.assertIn("sub/inner_1.txt", [w.table.item(r, 1).text() for r in range(2)])
        w.search_edit.setText("_1")
        w.replace_edit.setText("_2")
        w.apply_btn.click()
        self.assertEqual(self.snapshot(), {"top_2.txt": "T", "sub/": None, "sub/inner_2.txt": "I"})
        self.assertTrue(w.undo_btn.isEnabled())
        w.undo_btn.click()
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(w.undo_btn.isEnabled())
        w.close()

    def test_selection_mode_window(self):
        a = self.mk("a.txt"); b = self.mk("b.txt"); self.mk("c.txt")
        w = self.window([a, b])
        self.assertEqual(w.mode, "selection")
        self.assertEqual(w.table.rowCount(), 2)
        w.close()
        w = self.window([])
        self.assertEqual(w.mode, "empty")
        self.assertEqual(w.table.rowCount(), 0)
        w.close()


@unittest.skipUnless(os.path.exists(NAUTILUS_SCRIPT), "Nautilus script not installed")
class TestNautilusScript(FsCase):
    def run_script(self, selected, current_uri=""):
        out = os.path.join(self.state, "launched.txt")
        env = dict(os.environ, POWERRENAME_DRY_RUN="1", POWERRENAME_DRY_RUN_OUT=out,
                   NAUTILUS_SCRIPT_SELECTED_FILE_PATHS=selected,
                   NAUTILUS_SCRIPT_CURRENT_URI=current_uri)
        subprocess.run([NAUTILUS_SCRIPT], env=env, check=True, timeout=30)
        with open(out) as f:
            return [l for l in f.read().split("\n") if l]

    def test_folder(self):
        self.assertEqual(self.run_script(self.dir + "\n"), [self.dir])

    def test_multiple_files(self):
        a = self.mk("a b.txt"); b = self.mk("c.txt")
        self.assertEqual(self.run_script(f"{a}\n{b}\n"), [a, b])

    def test_nothing_selected_uses_current_folder(self):
        from urllib.parse import quote
        uri = "file://" + quote(self.dir)
        self.assertEqual(self.run_script("", uri), [self.dir])


if __name__ == "__main__":
    unittest.main(verbosity=2)
