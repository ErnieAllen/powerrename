#!/usr/bin/env python3
"""PowerRename for Linux: batch-rename files with search/replace and regular expressions.

Modelled on Microsoft PowerToys PowerRename.  PySide6 (Qt 6) GUI.

Usage:
  powerrename                      open empty (use Open Folder... / Add Files...)
  powerrename DIR                  load the files in DIR
  powerrename FILE [FILE|DIR ...]  load exactly those selected items
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

APP_NAME = "PowerRename"
def _read_version() -> str:
    try:
        v = (Path(__file__).resolve().parent / "VERSION").read_text().strip()
        return v or "0.1"
    except OSError:
        return "0.1"


APP_VERSION = _read_version()
WM_CLASS = "powerrename"

SCOPE_NAME = "name"
SCOPE_EXT = "ext"
SCOPE_BOTH = "both"
SCOPE_LABELS = [("Filename only", SCOPE_NAME), ("Extension only", SCOPE_EXT),
                ("Filename + extension", SCOPE_BOTH)]

FMT_NONE = "none"
FMT_LOWER = "lower"
FMT_UPPER = "upper"
FMT_TITLE = "title"
FMT_CAPITALIZE = "capitalize"
FMT_LABELS = [("None", FMT_NONE), ("lowercase", FMT_LOWER), ("UPPERCASE", FMT_UPPER),
              ("Title Case", FMT_TITLE), ("Capitalize each word", FMT_CAPITALIZE)]


def state_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return Path(base) / "powerrename"


# --------------------------------------------------------------------------
# Name splitting
# --------------------------------------------------------------------------

def split_ext(name: str, is_dir: bool = False) -> tuple[str, str]:
    """Split a file name into (stem, extension including the dot).

    Folders have no extension.  A leading-dot name such as ".bashrc" is all stem.
    """
    if is_dir:
        return name, ""
    idx = name.rfind(".")
    if idx <= 0:
        return name, ""
    return name[:idx], name[idx:]


# --------------------------------------------------------------------------
# Replacement
# --------------------------------------------------------------------------

@dataclass
class Options:
    search: str = ""
    replace: str = ""
    use_regex: bool = True
    match_all: bool = True
    case_sensitive: bool = False
    scope: str = SCOPE_NAME
    formatting: str = FMT_NONE


class PatternError(ValueError):
    pass


def compile_pattern(opts: Options):
    """Return a compiled regex, or None when search is empty.  Raises PatternError."""
    if opts.search == "":
        return None
    flags = 0 if opts.case_sensitive else re.IGNORECASE
    src = opts.search if opts.use_regex else re.escape(opts.search)
    try:
        return re.compile(src, flags)
    except re.error as e:
        raise PatternError(str(e)) from None


def _group(m: re.Match, n: int) -> str:
    if n == 0:
        return m.group(0)
    if n > (m.re.groups or 0):
        raise PatternError(f"replacement refers to group {n}, but the search has {m.re.groups} group(s)")
    g = m.group(n)
    return "" if g is None else g


def expand_replacement(template: str, m: re.Match, regex_mode: bool) -> str:
    """Expand a replacement template for one match.

    In regex mode both PowerRename/JavaScript style (\$1, \$2, \$&, \$0, \$\$, \$`, \$')
    and Python style (\\1, \\2, \\g<1>, \\g<name>) are honoured.  In plain-text
    mode the replacement is always literal.
    """
    if not regex_mode:
        return template
    out: list[str] = []
    i, n = 0, len(template)
    named = m.re.groupindex
    ngroups = m.re.groups or 0
    while i < n:
        c = template[i]
        if c == "$" and i + 1 < n:
            d = template[i + 1]
            if d == "$":
                out.append("$"); i += 2; continue
            if d == "&":
                out.append(m.group(0)); i += 2; continue
            if d == "`":
                out.append(m.string[: m.start()]); i += 2; continue
            if d == "'":
                out.append(m.string[m.end():]); i += 2; continue
            if d.isdigit():
                two = template[i + 1:i + 3]
                if len(two) == 2 and two.isdigit() and 0 < int(two) <= ngroups:
                    out.append(_group(m, int(two))); i += 3; continue
                num = int(d)
                if num == 0 or num <= ngroups:
                    out.append(_group(m, num)); i += 2; continue
                raise PatternError(f"replacement refers to group {num}, but the search has {ngroups} group(s)")
            out.append("$"); i += 1; continue
        if c == "\\" and i + 1 < n:
            d = template[i + 1]
            if d == "\\":
                out.append("\\"); i += 2; continue
            if d.isdigit() and d != "0":
                two = template[i + 1:i + 3]
                if len(two) == 2 and two.isdigit() and int(two) <= ngroups:
                    out.append(_group(m, int(two))); i += 3; continue
                out.append(_group(m, int(d))); i += 2; continue
            if d == "g" and i + 2 < n and template[i + 2] == "<":
                k = template.find(">", i + 3)
                if k != -1:
                    key = template[i + 3:k]
                    if key.isdigit():
                        out.append(_group(m, int(key)))
                    elif key in named:
                        g = m.group(key)
                        out.append("" if g is None else g)
                    else:
                        raise PatternError(f"replacement refers to unknown group '{key}'")
                    i = k + 1
                    continue
            if d == "n":
                out.append("\n"); i += 2; continue
            if d == "t":
                out.append("\t"); i += 2; continue
            out.append(d); i += 2; continue
        out.append(c)
        i += 1
    return "".join(out)


_WORD_RE = re.compile(r"[^\W_]+(?:'[^\W_]+)?", re.UNICODE)


def apply_formatting(text: str, fmt: str) -> str:
    if fmt == FMT_LOWER:
        return text.lower()
    if fmt == FMT_UPPER:
        return text.upper()
    if fmt == FMT_TITLE:
        return _WORD_RE.sub(lambda w: w.group(0)[:1].upper() + w.group(0)[1:].lower(), text)
    if fmt == FMT_CAPITALIZE:
        return _WORD_RE.sub(lambda w: w.group(0)[:1].upper() + w.group(0)[1:], text)
    return text


def transform_part(part: str, opts: Options, pattern) -> str:
    if pattern is not None:
        count = 0 if opts.match_all else 1

        def rep(m: re.Match) -> str:
            return expand_replacement(opts.replace, m, opts.use_regex)

        part = pattern.sub(rep, part, count=count)
    return apply_formatting(part, opts.formatting)


def compute_new_name(name: str, is_dir: bool, opts: Options, pattern) -> str:
    """Return the new base name for *name* under *opts* (may raise PatternError)."""
    stem, ext = split_ext(name, is_dir)
    scope = opts.scope
    if is_dir and scope == SCOPE_EXT:
        return name
    if scope == SCOPE_NAME:
        return transform_part(stem, opts, pattern) + ext
    if scope == SCOPE_EXT:
        if not ext:
            return name
        return stem + "." + transform_part(ext[1:], opts, pattern)
    return transform_part(name, opts, pattern)

# --------------------------------------------------------------------------
# Items and loading
# --------------------------------------------------------------------------

@dataclass
class Item:
    path: str            # absolute path
    root: str            # folder the item was loaded from (for relative display)
    is_dir: bool
    checked: bool = True
    new_name: str = ""   # new base name
    status: str = ""     # "", "changed", "conflict", "invalid"
    message: str = ""

    @property
    def name(self) -> str:
        return os.path.basename(self.path)

    @property
    def parent(self) -> str:
        return os.path.dirname(self.path)

    @property
    def display(self) -> str:
        try:
            rel = os.path.relpath(self.path, self.root)
        except ValueError:
            rel = self.path
        return rel if not rel.startswith("..") else self.path

    @property
    def new_display(self) -> str:
        rel = self.display
        d = os.path.dirname(rel)
        return os.path.join(d, self.new_name) if d else self.new_name


def scan_folder(folder: str, recursive: bool, include_folders: bool, show_hidden: bool = False) -> list[Item]:
    folder = os.path.abspath(folder)
    items: list[Item] = []

    def walk(d: str):
        try:
            entries = sorted(os.scandir(d), key=lambda e: e.name.lower())
        except OSError:
            return
        subdirs = []
        for e in entries:
            if not show_hidden and e.name.startswith("."):
                continue
            try:
                is_dir = e.is_dir(follow_symlinks=False)
            except OSError:
                is_dir = False
            if is_dir:
                subdirs.append(e.path)
                if include_folders:
                    items.append(Item(e.path, folder, True))
            else:
                items.append(Item(e.path, folder, False))
        if recursive:
            for s in subdirs:
                walk(s)

    walk(folder)
    return items


def load_paths(paths: list[str], recursive: bool = False, include_folders: bool = False,
               show_hidden: bool = False) -> tuple[str, list[str], list[Item]]:
    """Return (mode, inputs, items).

    mode "folder": exactly one argument which is a directory -> its contents.
    mode "selection": anything else -> exactly the given items.
    mode "empty": no arguments.
    """
    paths = [os.path.abspath(os.path.expanduser(p)) for p in paths if p]
    if not paths:
        return "empty", [], []
    if len(paths) == 1 and os.path.isdir(paths[0]):
        return "folder", paths, scan_folder(paths[0], recursive, include_folders, show_hidden)
    items = []
    seen = set()
    for p in paths:
        p = p.rstrip(os.sep) if len(p) > 1 else p
        if not os.path.lexists(p) or p in seen:
            continue
        seen.add(p)
        items.append(Item(p, os.path.dirname(p), os.path.isdir(p) and not os.path.islink(p)))
    return "selection", paths, items


def rescan_selection(paths: list[str], recursive: bool, include_folders: bool,
                     show_hidden: bool = False) -> list[Item]:
    """Selection mode with Include subfolders: the selected items plus the contents of selected folders."""
    if not recursive:
        return load_paths(paths)[2]
    items: list[Item] = []
    seen = set()
    for p in paths:
        p = os.path.abspath(p)
        if not os.path.lexists(p):
            continue
        is_dir = os.path.isdir(p) and not os.path.islink(p)
        if p not in seen:
            items.append(Item(p, os.path.dirname(p), is_dir))
            seen.add(p)
        if is_dir:
            for it in scan_folder(p, True, include_folders, show_hidden):
                if it.path not in seen:
                    items.append(it)
                    seen.add(it.path)
    return items


# --------------------------------------------------------------------------
# Preview and conflict detection
# --------------------------------------------------------------------------

def _norm(p: str) -> str:
    return os.path.normpath(p)


def validate_name(new: str) -> str | None:
    if new == "":
        return "The new name is empty"
    if "/" in new or "\0" in new:
        return "The new name contains '/'"
    if new in (".", ".."):
        return "'.' and '..' are not valid names"
    if len(os.fsencode(new)) > 255:
        return "The new name is too long"
    return None


def build_preview(items: list[Item], opts: Options) -> tuple[str | None, dict]:
    """Compute new names and statuses in place.  Returns (regex_error, summary)."""
    err = None
    try:
        pattern = compile_pattern(opts)
    except PatternError as e:
        err = str(e)
        pattern = None

    for it in items:
        it.message = ""
        it.status = ""
        it.new_name = it.name
        if err:
            continue
        try:
            it.new_name = compute_new_name(it.name, it.is_dir, opts, pattern)
        except PatternError as e:
            err = str(e)

    if err:
        for it in items:
            it.new_name = it.name
        s = summarize(items)
        s["regex_error"] = err
        return err, s

    def will_rename(it: Item) -> bool:
        return it.checked and it.new_name != it.name

    for it in items:
        if will_rename(it):
            msg = validate_name(it.new_name)
            if msg:
                it.status = "invalid"
                it.message = msg

    # Where each item's own entry ends up (in its current parent), before parent folders move.
    targets: dict[int, str] = {}
    for i, it in enumerate(items):
        if will_rename(it) and it.status != "invalid":
            targets[i] = _norm(os.path.join(it.parent, it.new_name))
        else:
            targets[i] = _norm(it.path)

    # Folder renames move everything inside them: old folder path -> new folder path.
    folder_moves: dict[str, str] = {}
    for i, it in enumerate(items):
        if it.is_dir and targets[i] != _norm(it.path):
            folder_moves[_norm(it.path)] = targets[i]

    def final_location(path: str) -> str:
        best = None
        for old in folder_moves:
            if path.startswith(old + os.sep) and (best is None or len(old) > len(best)):
                best = old
        if best is None:
            return path
        return folder_moves[best] + path[len(best):]

    final: dict[int, str] = {}
    for i, it in enumerate(items):
        parent_final = final_location(_norm(it.parent))
        final[i] = _norm(os.path.join(parent_final, os.path.basename(targets[i])))

    by_final: dict[str, list[int]] = {}
    for i, f in final.items():
        by_final.setdefault(f, []).append(i)
    listed = {_norm(it.path) for it in items}
    vacated = {_norm(it.path) for i, it in enumerate(items) if final[i] != _norm(it.path)}

    for i, it in enumerate(items):
        if not (will_rename(it) and it.status != "invalid"):
            continue
        f = final[i]
        others = [j for j in by_final.get(f, []) if j != i]
        if others:
            it.status = "conflict"
            names = ", ".join(items[j].name for j in others[:3])
            it.message = f"Same new name as: {names}"
            continue
        if os.path.lexists(f) and f not in vacated and f != _norm(it.path):
            it.status = "conflict"
            it.message = ("Another listed item keeps this name" if f in listed
                          else "A file or folder with this name already exists")
            continue
        it.status = "changed"

    # An item that is carried into a renamed parent folder can collide there too.
    for i, it in enumerate(items):
        if it.status or not it.is_dir:
            continue
    s = summarize(items)
    s["regex_error"] = None
    return None, s


def summarize(items: list[Item]) -> dict:
    total = len(items)
    changed = sum(1 for it in items if it.status == "changed")
    conflicts = sum(1 for it in items if it.status in ("conflict", "invalid"))
    matching = sum(1 for it in items if it.new_name != it.name)
    return {"total": total, "changed": changed, "conflicts": conflicts, "matching": matching}


def summary_text(s: dict) -> str:
    t = f"{s['total']} item{'s' if s['total'] != 1 else ''}, {s['changed']} will be renamed"
    if s["conflicts"]:
        t += f", {s['conflicts']} conflict{'s' if s['conflicts'] != 1 else ''}"
    return t


def has_blocking_conflict(items: list[Item]) -> bool:
    return any(it.checked and it.status in ("conflict", "invalid") for it in items)


# --------------------------------------------------------------------------
# Safe rename engine (two-phase) and undo log
# --------------------------------------------------------------------------

class RenameError(Exception):
    pass


def _temp_name(directory: str) -> str:
    while True:
        cand = os.path.join(directory, f".powerrename-tmp-{uuid.uuid4().hex}")
        if not os.path.lexists(cand):
            return cand


def execute_pairs(pairs: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Rename src -> dst for each pair safely, via temporary names (two phases).

    Handles swaps, chains and case-only renames.  On failure everything done so
    far is rolled back and RenameError is raised.
    """
    pairs = [(s, d) for s, d in pairs if _norm(s) != _norm(d)]
    phase1: list[tuple[str, str, str]] = []  # (src, tmp, dst)
    done: list[tuple[str, str]] = []
    try:
        for src, dst in pairs:
            if not os.path.lexists(src):
                raise RenameError(f"Source no longer exists: {src}")
            tmp = _temp_name(os.path.dirname(src))
            os.rename(src, tmp)
            phase1.append((src, tmp, dst))
    except (OSError, RenameError) as e:
        for src, tmp, _ in reversed(phase1):
            try:
                os.rename(tmp, src)
            except OSError:
                pass
        raise RenameError(str(e)) from None

    try:
        for src, tmp, dst in phase1:
            if os.path.lexists(dst):
                raise RenameError(f"Target already exists: {dst}")
            os.rename(tmp, dst)
            done.append((src, dst))
    except (OSError, RenameError) as e:
        rb = []
        for src, dst in done:
            try:
                t = _temp_name(os.path.dirname(dst))
                os.rename(dst, t)
                rb.append((src, t))
            except OSError:
                pass
        finished = {s for s, _ in done}
        for src, tmp, dst in phase1:
            if src not in finished:
                try:
                    os.rename(tmp, src)
                except OSError:
                    pass
        for src, t in rb:
            try:
                os.rename(t, src)
            except OSError:
                pass
        raise RenameError(str(e)) from None
    return done


def plan_batch(items: list[Item]) -> list[list[tuple[str, str]]]:
    """Build ordered rename steps for the checked, changed items.

    Each step is a list of (src, dst) pairs executed together by execute_pairs.
    Items inside a folder that is itself renamed go first (deepest first), then
    the folders, so paths stay valid.
    """
    todo = [it for it in items if it.status == "changed" and it.checked]
    folder_paths = [_norm(it.path) for it in todo if it.is_dir]

    def depth(p: str) -> int:
        return _norm(p).count(os.sep)

    inner, outer = [], []
    for it in todo:
        p = _norm(it.path)
        if any(p.startswith(f + os.sep) for f in folder_paths):
            inner.append(it)
        else:
            outer.append(it)
    steps: list[list[tuple[str, str]]] = []
    if inner:
        inner.sort(key=lambda it: depth(it.path), reverse=True)
        cur = None
        for it in inner:
            d = depth(it.path)
            if d != cur:
                steps.append([])
                cur = d
            steps[-1].append((it.path, os.path.join(it.parent, it.new_name)))
    if outer:
        steps.append([(it.path, os.path.join(it.parent, it.new_name)) for it in outer])
    return [s for s in steps if s]


def apply_batch(items: list[Item], log: bool = True) -> list[list[tuple[str, str]]]:
    steps = plan_batch(items)
    completed: list[list[tuple[str, str]]] = []
    try:
        for step in steps:
            execute_pairs(step)
            completed.append(step)
    except RenameError:
        for step in reversed(completed):
            execute_pairs([(d, s) for s, d in step])
        raise
    if log and completed:
        save_undo(completed)
    return completed


def undo_file() -> Path:
    return state_dir() / "last_batch.json"


def save_undo(steps: list[list[tuple[str, str]]]) -> None:
    try:
        state_dir().mkdir(parents=True, exist_ok=True)
        undo_file().write_text(json.dumps({"time": time.time(), "steps": steps}))
    except OSError:
        pass


def load_undo() -> list[list[tuple[str, str]]] | None:
    try:
        data = json.loads(undo_file().read_text())
        steps = [[(s, d) for s, d in step] for step in data["steps"]]
        return steps or None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def clear_undo() -> None:
    try:
        undo_file().unlink()
    except OSError:
        pass


def undo_batch(steps: list[list[tuple[str, str]]]) -> None:
    """Reverse a batch: steps undone in reverse order, each with two-phase safety."""
    done = []
    try:
        for step in reversed(steps):
            rev = [(d, s) for s, d in step]
            missing = [d for d, _ in rev if not os.path.lexists(d)]
            if missing:
                raise RenameError("Can't undo: not found: " + ", ".join(os.path.basename(m) for m in missing[:3]))
            execute_pairs(rev)
            done.append(step)
    except RenameError:
        for step in reversed(done):
            execute_pairs(step)
        raise
    clear_undo()


# --------------------------------------------------------------------------
# GUI
# --------------------------------------------------------------------------

def _gui():
    from PySide6.QtCore import Qt, QSettings, QItemSelectionModel
    from PySide6.QtGui import QColor, QKeySequence, QShortcut, QBrush, QIcon, QAction
    from PySide6.QtWidgets import (
        QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
        QLineEdit, QCheckBox, QComboBox, QPushButton, QTableWidget, QTableWidgetItem,
        QHeaderView, QFileDialog, QMessageBox, QAbstractItemView, QSplitter, QGroupBox,
        QSizePolicy,
    )

    COL_CHECK, COL_ORIG, COL_NEW, COL_STATUS = range(4)
    STATUS_TEXT = {"": "", "changed": "Changed", "conflict": "Conflict", "invalid": "Invalid"}

    class CheckItem(QTableWidgetItem):
        def __init__(self, checked: bool):
            super().__init__()
            self.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable)
            self.setCheckState(Qt.Checked if checked else Qt.Unchecked)
            self.setTextAlignment(Qt.AlignCenter)

    class MainWindow(QMainWindow):
        def __init__(self, args: list[str]):
            super().__init__()
            self.setWindowTitle(APP_NAME)
            self.resize(1080, 680)
            self.settings = QSettings("powerrename", "powerrename")
            self.mode = "empty"
            self.inputs: list[str] = []
            self.items: list[Item] = []
            self.undo_steps = load_undo()
            self.last_summary: dict = {}
            self._updating = False
            self._build_ui()
            self.load_arguments(args)

        # ---- UI construction -------------------------------------------------
        def _build_ui(self):
            central = QWidget()
            self.setCentralWidget(central)
            outer = QHBoxLayout(central)

            left = QWidget()
            left.setMinimumWidth(330)
            left.setMaximumWidth(420)
            lv = QVBoxLayout(left)
            lv.setContentsMargins(0, 0, 0, 0)

            src = QHBoxLayout()
            self.open_folder_btn = QPushButton("Open Folder…")
            self.add_files_btn = QPushButton("Add Files…")
            self.open_folder_btn.clicked.connect(self.on_open_folder)
            self.add_files_btn.clicked.connect(self.on_add_files)
            src.addWidget(self.open_folder_btn)
            src.addWidget(self.add_files_btn)
            lv.addLayout(src)
            self.source_label = QLabel("")
            self.source_label.setWordWrap(True)
            self.source_label.setStyleSheet("color: palette(mid);")
            lv.addWidget(self.source_label)

            lv.addWidget(QLabel("Search for"))
            self.search_edit = QLineEdit()
            self.search_edit.setPlaceholderText("Text or regular expression")
            lv.addWidget(self.search_edit)
            lv.addWidget(QLabel("Replace with"))
            self.replace_edit = QLineEdit()
            self.replace_edit.setPlaceholderText("Replacement, e.g. $1 or \\1")
            lv.addWidget(self.replace_edit)
            self.regex_error = QLabel("")
            self.regex_error.setWordWrap(True)
            self.regex_error.setStyleSheet("color: #d13438;")
            self.regex_error.hide()
            lv.addWidget(self.regex_error)

            self.regex_check = QCheckBox("Use regular expressions")
            self.regex_check.setChecked(True)
            self.match_all_check = QCheckBox("Match all occurrences")
            self.match_all_check.setChecked(True)
            self.case_check = QCheckBox("Case sensitive")
            self.case_check.setChecked(False)
            for w in (self.regex_check, self.match_all_check, self.case_check):
                lv.addWidget(w)

            grid = QGridLayout()
            grid.addWidget(QLabel("Apply to"), 0, 0)
            self.scope_combo = QComboBox()
            for label, val in SCOPE_LABELS:
                self.scope_combo.addItem(label, val)
            grid.addWidget(self.scope_combo, 0, 1)
            grid.addWidget(QLabel("Text formatting"), 1, 0)
            self.fmt_combo = QComboBox()
            for label, val in FMT_LABELS:
                self.fmt_combo.addItem(label, val)
            grid.addWidget(self.fmt_combo, 1, 1)
            grid.setColumnStretch(1, 1)
            lv.addLayout(grid)

            self.subfolders_check = QCheckBox("Include subfolders")
            self.folders_check = QCheckBox("Include folders")
            self.hidden_check = QCheckBox("Show hidden files")
            for w in (self.subfolders_check, self.folders_check, self.hidden_check):
                lv.addWidget(w)
            lv.addStretch(1)

            help_lbl = QLabel("Regex replace: $1 or \\1 = group, $& or $0 = whole match, $$ = $")
            help_lbl.setWordWrap(True)
            help_lbl.setStyleSheet("color: palette(mid);")
            lv.addWidget(help_lbl)

            right = QWidget()
            rv = QVBoxLayout(right)
            rv.setContentsMargins(0, 0, 0, 0)
            self.table = QTableWidget(0, 4)
            self.table.setHorizontalHeaderLabels(["", "Original Name", "Renamed Name", "Status"])
            self.table.verticalHeader().setVisible(False)
            self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
            self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
            hh = self.table.horizontalHeader()
            hh.setSectionResizeMode(COL_CHECK, QHeaderView.Fixed)
            self.table.setColumnWidth(COL_CHECK, 34)
            hh.setSectionResizeMode(COL_ORIG, QHeaderView.Stretch)
            hh.setSectionResizeMode(COL_NEW, QHeaderView.Stretch)
            hh.setSectionResizeMode(COL_STATUS, QHeaderView.ResizeToContents)
            self.table.setAlternatingRowColors(True)
            rv.addWidget(self.table, 1)

            bottom = QHBoxLayout()
            self.summary_label = QLabel("")
            bottom.addWidget(self.summary_label, 1)
            self.select_all_btn = QPushButton("Select All")
            self.select_none_btn = QPushButton("Select None")
            self.only_matching_btn = QPushButton("Only show matching")
            self.only_matching_btn.setCheckable(True)
            self.undo_btn = QPushButton("Undo Last Batch")
            self.undo_btn.setToolTip("Undo the last rename batch (Ctrl+Z)")
            self.apply_btn = QPushButton("Apply")
            self.apply_btn.setDefault(True)
            self.close_btn = QPushButton("Close")
            for b in (self.select_all_btn, self.select_none_btn, self.only_matching_btn,
                      self.undo_btn, self.apply_btn, self.close_btn):
                bottom.addWidget(b)
            rv.addLayout(bottom)

            outer.addWidget(left)
            outer.addWidget(right, 1)

            # signals
            self.search_edit.textChanged.connect(self.refresh_preview)
            self.replace_edit.textChanged.connect(self.refresh_preview)
            for w in (self.regex_check, self.match_all_check, self.case_check):
                w.toggled.connect(self.refresh_preview)
            self.scope_combo.currentIndexChanged.connect(self.refresh_preview)
            self.fmt_combo.currentIndexChanged.connect(self.refresh_preview)
            self.subfolders_check.toggled.connect(self.reload_items)
            self.folders_check.toggled.connect(self.reload_items)
            self.hidden_check.toggled.connect(self.reload_items)
            self.table.itemChanged.connect(self.on_item_changed)
            self.select_all_btn.clicked.connect(lambda: self.set_all_checked(True))
            self.select_none_btn.clicked.connect(lambda: self.set_all_checked(False))
            self.only_matching_btn.toggled.connect(self.apply_filter)
            self.undo_btn.clicked.connect(self.on_undo)
            self.apply_btn.clicked.connect(self.on_apply)
            self.close_btn.clicked.connect(self.close)
            self.undo_shortcut = QShortcut(QKeySequence.Undo, self)
            self.undo_shortcut.setContext(Qt.WindowShortcut)
            self.undo_shortcut.activated.connect(self.on_undo_shortcut)

            geo = self.settings.value("geometry")
            if geo is not None:
                self.restoreGeometry(geo)

        # ---- options ----------------------------------------------------------
        def options(self) -> Options:
            return Options(
                search=self.search_edit.text(),
                replace=self.replace_edit.text(),
                use_regex=self.regex_check.isChecked(),
                match_all=self.match_all_check.isChecked(),
                case_sensitive=self.case_check.isChecked(),
                scope=self.scope_combo.currentData(),
                formatting=self.fmt_combo.currentData(),
            )

        # ---- loading ----------------------------------------------------------
        def load_arguments(self, args: list[str]):
            mode, inputs, _ = load_paths(args)
            self.mode, self.inputs = mode, inputs
            self.reload_items()

        def reload_items(self, *_):
            prev_unchecked = {it.path for it in self.items if not it.checked}
            rec = self.subfolders_check.isChecked()
            inc = self.folders_check.isChecked()
            hid = self.hidden_check.isChecked()
            if self.mode == "folder":
                self.items = scan_folder(self.inputs[0], rec, inc, hid)
            elif self.mode == "selection":
                self.items = rescan_selection(self.inputs, rec, inc, hid)
            else:
                self.items = []
            for it in self.items:
                if it.path in prev_unchecked:
                    it.checked = False
            self.update_source_label()
            self.rebuild_table()
            self.refresh_preview()

        def update_source_label(self):
            if self.mode == "folder":
                self.source_label.setText("Folder: " + self.inputs[0])
                self.setWindowTitle(f"{APP_NAME} — {os.path.basename(self.inputs[0].rstrip(os.sep)) or '/'}")
            elif self.mode == "selection":
                n = len(self.inputs)
                self.source_label.setText(f"{n} selected item{'s' if n != 1 else ''}")
                self.setWindowTitle(APP_NAME)
            else:
                self.source_label.setText("No files loaded. Use Open Folder… or Add Files…")
                self.setWindowTitle(APP_NAME)

        def on_open_folder(self):
            start = self.inputs[0] if self.mode == "folder" else (os.path.dirname(self.inputs[0]) if self.inputs else os.path.expanduser("~"))
            d = QFileDialog.getExistingDirectory(self, "Open Folder", start)
            if d:
                self.load_arguments([d])

        def on_add_files(self):
            start = self.inputs[0] if self.mode == "folder" else (os.path.dirname(self.inputs[0]) if self.inputs else os.path.expanduser("~"))
            files, _ = QFileDialog.getOpenFileNames(self, "Add Files", start)
            if files:
                if self.mode == "selection":
                    merged = list(self.inputs) + [f for f in files if f not in self.inputs]
                else:
                    merged = list(files)
                self.mode = "selection"
                self.inputs = merged
                self.reload_items()

        # ---- table ------------------------------------------------------------
        def rebuild_table(self):
            self._updating = True
            try:
                self.table.setRowCount(len(self.items))
                for r, it in enumerate(self.items):
                    self.table.setItem(r, COL_CHECK, CheckItem(it.checked))
                    o = QTableWidgetItem(it.display)
                    o.setToolTip(it.path)
                    self.table.setItem(r, COL_ORIG, o)
                    self.table.setItem(r, COL_NEW, QTableWidgetItem(""))
                    self.table.setItem(r, COL_STATUS, QTableWidgetItem(""))
            finally:
                self._updating = False

        def refresh_preview(self, *_):
            err, summary = build_preview(self.items, self.options())
            self.last_summary = summary
            if err:
                self.regex_error.setText("Invalid regular expression: " + err)
                self.regex_error.show()
            else:
                self.regex_error.hide()
            dark = self.palette().window().color().lightness() < 128
            colors = {
                "changed": QColor("#6ccb5f") if dark else QColor("#0e700e"),
                "conflict": QColor("#ff99a4") if dark else QColor("#c42b1c"),
                "invalid": QColor("#fce100") if dark else QColor("#9d5d00"),
            }
            self._updating = True
            try:
                for r, it in enumerate(self.items):
                    new_item = self.table.item(r, COL_NEW)
                    st_item = self.table.item(r, COL_STATUS)
                    changed = it.new_name != it.name
                    new_item.setText(it.new_display if changed else "")
                    st_item.setText(STATUS_TEXT.get(it.status, ""))
                    st_item.setToolTip(it.message)
                    new_item.setToolTip(it.message)
                    for cell in (new_item, st_item, self.table.item(r, COL_ORIG)):
                        cell.setData(Qt.ForegroundRole, None)
                    if it.status in colors:
                        new_item.setForeground(QBrush(colors[it.status]))
                        st_item.setForeground(QBrush(colors[it.status]))
                    f = new_item.font()
                    f.setStrikeOut(changed and not it.checked)
                    new_item.setFont(f)
            finally:
                self._updating = False
            self.summary_label.setText(summary_text(summary))
            self.apply_btn.setEnabled(summary["changed"] > 0 and not has_blocking_conflict(self.items) and not err)
            self.undo_btn.setEnabled(bool(self.undo_steps))
            self.apply_filter()

        def apply_filter(self, *_):
            only = self.only_matching_btn.isChecked()
            for r, it in enumerate(self.items):
                self.table.setRowHidden(r, only and it.new_name == it.name)

        def on_item_changed(self, item):
            if self._updating or item.column() != COL_CHECK:
                return
            r = item.row()
            if 0 <= r < len(self.items):
                self.items[r].checked = item.checkState() == Qt.Checked
                self.refresh_preview()

        def set_all_checked(self, value: bool):
            for it in self.items:
                it.checked = value
            self._updating = True
            try:
                for r, it in enumerate(self.items):
                    self.table.item(r, COL_CHECK).setCheckState(Qt.Checked if value else Qt.Unchecked)
            finally:
                self._updating = False
            self.refresh_preview()

        # ---- apply / undo -------------------------------------------------------
        def on_apply(self):
            self.refresh_preview()
            if not self.apply_btn.isEnabled():
                return
            try:
                steps = apply_batch(self.items)
            except RenameError as e:
                QMessageBox.warning(self, APP_NAME, f"Rename failed and was rolled back:\n{e}")
                self.reload_items()
                return
            n = sum(len(s) for s in steps)
            if steps:
                self.undo_steps = steps
            # Follow renamed paths so selection mode keeps working
            mapping = {}
            for step in steps:
                for s, d in step:
                    mapping[s] = d
            if self.mode == "selection":
                new_inputs = []
                for p in self.inputs:
                    q = mapping.get(p, p)
                    for s, d in mapping.items():
                        if q.startswith(s + os.sep):
                            q = d + q[len(s):]
                    new_inputs.append(q)
                self.inputs = new_inputs
            self.reload_items()
            self.summary_label.setText(f"Renamed {n} item{'s' if n != 1 else ''}.  " + self.summary_label.text())

        def on_undo_shortcut(self):
            fw = QApplication.focusWidget()
            if isinstance(fw, QLineEdit):
                fw.undo()
                return
            self.on_undo()

        def on_undo(self):
            if not self.undo_steps:
                return
            steps = self.undo_steps
            try:
                undo_batch(steps)
            except RenameError as e:
                QMessageBox.warning(self, APP_NAME, str(e))
                self.undo_steps = load_undo()
                self.reload_items()
                return
            self.undo_steps = None
            mapping = {}
            for step in steps:
                for s, d in step:
                    mapping[d] = s
            if self.mode == "selection":
                new_inputs = []
                for p in self.inputs:
                    q = p
                    for d, s in mapping.items():
                        if q == d:
                            q = s
                    for d, s in mapping.items():
                        if q.startswith(d + os.sep):
                            q = s + q[len(d):]
                    new_inputs.append(q)
                self.inputs = new_inputs
            self.reload_items()
            n = sum(len(s) for s in steps)
            self.summary_label.setText(f"Undid {n} rename{'s' if n != 1 else ''}.  " + self.summary_label.text())

        def closeEvent(self, ev):
            self.settings.setValue("geometry", self.saveGeometry())
            super().closeEvent(ev)

    return QApplication, MainWindow


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    if len(argv) > 1 and argv[1] in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    if len(argv) > 1 and argv[1] in ("-V", "--version"):
        print(f"{APP_NAME} {APP_VERSION}")
        return 0
    args = [a for a in argv[1:] if not a.startswith("-psn_")]
    QApplication, MainWindow = _gui()
    QApplication.setApplicationName(WM_CLASS)
    QApplication.setApplicationDisplayName(APP_NAME)
    QApplication.setDesktopFileName(WM_CLASS)
    app = QApplication(argv[:1])
    win = MainWindow(args)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
