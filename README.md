# PowerRename for Linux

A batch file renamer for Linux, modelled on Microsoft PowerToys PowerRename. It is
written in Python with PySide6 (Qt 6) and runs on Pop!_OS 22.04 / GNOME.

![PowerRename preview](docs/preview.png)

## Features

- **Live preview**: the Renamed Name column updates as you type in *Search for* and *Replace with*.
- **Regular expressions** (on by default) with capture groups. In *Replace with* you can use
  PowerRename/JavaScript style (`$1`, `$2`, `$&`) or Python style (`\1`, `\2`, `\g<1>`);
  `$$` gives a literal `$`. A pattern that is not valid yet shows a red note under the fields
  instead of crashing. Turn regex off for plain-text search and replace.
- **Match all occurrences** (on by default) or only the first match.
- **Case sensitive** matching (off by default).
- **Apply to**: *Filename only* (default), *Extension only*, or *Filename + extension*.
- **Text formatting**: None, lowercase, UPPERCASE, Title Case, Capitalize each word.
- **Include subfolders** (off by default) lists files in subfolders; names are shown relative
  to the opened folder. **Include folders** (off by default) also lists folders.
  **Show hidden files** includes names starting with a dot.
- **Per-item checkboxes**, plus *Select All*, *Select None* and *Only show matching*.
- **Conflict detection**: duplicate new names, a new name already used by a file that is not
  being renamed away, empty names and names containing `/` are flagged, and *Apply* stays
  disabled until they are resolved.
- **Safe renames**: renames go through temporary names, so swaps (`a` <-> `b`), chains
  (`a` -> `b`, `b` -> `c`) and case-only changes never overwrite anything. A failed batch is
  rolled back.
- **Undo Last Batch** (button or `Ctrl+Z`) restores the previous batch. The undo record is kept
  between sessions in `~/.local/state/powerrename/last_batch.json`.

## Quick reference

| Replace with | Meaning (regex mode) |
| --- | --- |
| `$1`, `$2` ... or `\1`, `\2` ... | capture group 1, 2, ... |
| `\g<1>`, `\g<name>` | capture group by number or name |
| `$&` or `$0` | the whole match |
| `$$` | a literal `$` |

Example: search `(\d+)_(.+)` and replace with `$2_$1` turns `01_beach sunset.jpg` into
`beach sunset_01.jpg`.

| Key | Action |
| --- | --- |
| `Ctrl+Z` | Undo Last Batch (when the cursor is not in a text field; in a text field it undoes typing) |
| `Enter` | Apply (when Apply is enabled) |

## Starting it

- **Files (Nautilus)**: select a folder or one or more files, right-click >
  *Scripts* > *Rename with Regex*. Right-clicking empty space in a folder opens that folder.
- **Terminal**:
  ```bash
  powerrename                  # empty window (use Open Folder... / Add Files...)
  powerrename /path/to/folder  # lists the files in the folder
  powerrename a.jpg b.jpg ...  # lists exactly those items
  ```

## Install (per user, no sudo)

```bash
git clone https://github.com/ErnieAllen/powerrename.git ~/.local/opt/powerrename
cd ~/.local/opt/powerrename
python3 -m venv venv
venv/bin/pip install -r packaging/requirements.txt

install -m 755 packaging/powerrename ~/.local/bin/powerrename
install -m 644 packaging/powerrename.desktop ~/.local/share/applications/powerrename.desktop
install -Dm 644 icon/powerrename.svg ~/.local/share/icons/hicolor/scalable/apps/powerrename.svg
install -Dm 755 "packaging/Rename with Regex" "$HOME/.local/share/nautilus/scripts/Rename with Regex"
```

Installed locations:

| What | Where |
| --- | --- |
| App and venv | `~/.local/opt/powerrename/` |
| Launcher | `~/.local/bin/powerrename` |
| Menu entry | `~/.local/share/applications/powerrename.desktop` |
| Icon | `~/.local/share/icons/hicolor/scalable/apps/powerrename.svg` |
| Files right-click script | `~/.local/share/nautilus/scripts/Rename with Regex` |
| Undo record | `~/.local/state/powerrename/last_batch.json` |

## Tests

```bash
QT_QPA_PLATFORM=offscreen ~/.local/opt/powerrename/venv/bin/python -m unittest -v \
    ~/.local/opt/powerrename/tests/test_powerrename.py
```

## Branches

- `main`: release 0.1 (tag `v0.1`).
- `devel`: future updates.
