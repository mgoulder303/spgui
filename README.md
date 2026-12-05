# S-Parameter Plotter

A desktop GUI for viewing Touchstone files (`*.s1p` … `*.sNp`, `*.ts`), built on
[scikit-rf](https://scikit-rf.org), PySide6 and matplotlib.

## Run

This is a [uv](https://docs.astral.sh/uv/) project: dependencies are declared in
`pyproject.toml` and pinned in `uv.lock`, and `.python-version` selects Python
3.14 (tested on 3.14.4). uv creates `.venv` automatically.

```bash
uv run spgui                    # empty window
uv run spgui a.s2p b.s4p        # open files directly
uv run main.py                  # same thing, via the script
```

Other useful commands:

```bash
uv sync                         # create/update .venv from uv.lock
uv lock --upgrade               # move to the newest compatible package versions
uv add <package>                # add a dependency
```

### Windows

Install uv once (`winget install astral-sh.uv`), then copy the project
**without** the `.venv` folder (it holds macOS binaries).

**Easiest:** double-click `launch_windows.bat`. It runs `uv sync --frozen`
(a minute on the first run, instant afterwards) and then starts the GUI with no
console window. Drag `.sNp` files or a folder onto the `.bat` to open them. If
the app doesn't appear, run `launch_windows.bat --console` from a Command
Prompt to see the error.

**From a terminal:** `uv run spgui` works the same as on macOS. After a sync,
`.venv\Scripts\spgui-gui.exe` starts the app without a console window.

Load files with **File ▸ Open**, drag and drop (files or folders), or try
**File ▸ Open scikit-rf example**.

## Features

| Tab | What it controls |
|-----|------------------|
| **Data** | Loaded files (checkbox = show/hide), representation (S, Z, Y, mixed-mode S with selectable differential-pair layout), and an N×N grid to pick parameters, with presets for all, reflection, transmission, forward and reverse. |
| **Plot** | Plot type: dB, linear magnitude, phase (wrapped or unwrapped), group delay, real, imaginary, real + imaginary, VSWR, Smith chart (Z/Y/ZY grid, VSWR circles), polar, and time-domain impulse/step (window, zero padding, time or distance axis). Layout: overlay, matrix (one subplot per parameter), or one subplot per file. Frequency unit, start/stop range and smoothing. |
| **Axes** | Title and axis labels, x/y limits (or grab the current zoom), log scales, major/minor grid, legend (location including outside the plot, columns, font size, frame), and horizontal/vertical limit lines. |
| **Style** | Any matplotlib style sheet, color palette, font size, line width, point markers, and line style varied by file. Export settings: DPI, size in inches, transparency. |
| **Traces** | Per-trace visibility, legend label, color, line style, width and marker. These settings are kept when you replot. |
| **Markers** | Click a trace to drop a marker (right-click removes one), or type x values to put markers on every trace. A table lists the values; for Smith and polar plots it shows the complex value as mag/dB/∠. |
| **Info** | Port count, number of points, frequency span and spacing, Z0, whether the network is reciprocal, passive, lossless or symmetric, and the file's comments. |

The matplotlib toolbar above the plot provides zoom, pan and save. Its "edit
axis" button opens matplotlib's own figure-options editor for more tweaks.
**File ▸ Export plotted data (CSV)** writes the visible traces as you see them.

**Copy to clipboard** (⌘⇧C / Ctrl+Shift+C, the toolbar's *Copy* button, or the
Style tab) renders the plot as an image using the Style tab's export DPI, size
and transparency, ready to paste into PowerPoint, Word, Outlook, Slack and so on.
The image carries its DPI, so Office apps paste it at the chosen size in inches.

## Install from GitHub

Install it on any machine as a global `spgui` / `spgui-gui` command, straight
from the repository (works for private repos once git can sign in to GitHub):

```bash
uv tool install --python 3.14 git+https://github.com/<username>/spgui
```

Update later with `uv tool upgrade spgui`.

## CI and releases

`.github/workflows/ci.yml` runs `tests/smoke_test.py` on Windows and macOS for
every push and pull request, then builds the wheel. Pushing a version tag also
creates a GitHub Release with the wheel attached:

```bash
uv version --bump patch          # e.g. 0.1.0 -> 0.1.1 in pyproject.toml
uv lock
git commit -am "Release 0.1.1"
git tag v0.1.1 && git push --follow-tags
```

Run the smoke test locally with `uv run python tests/smoke_test.py`.

## Layout

- `spgui/data.py` - loading files, representations and trace computation (no Qt, so you can script it)
- `spgui/app.py` - the Qt window
- `pyproject.toml`, `uv.lock`, `.python-version` - uv project definition, pinned versions, Python version
- `launch_windows.bat` - double-click launcher for Windows
- `tests/smoke_test.py` - headless test of every plot type (also run by CI)
- `.github/workflows/ci.yml` - GitHub Actions: test, build, release on tags
