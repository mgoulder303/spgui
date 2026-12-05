"""Qt main window for the S-parameter plotter."""
from __future__ import annotations

import glob
import io
import os
import sys

import matplotlib as mpl
import matplotlib.style as mstyle
import numpy as np
import skrf as rf
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.figure import Figure
from PySide6.QtCore import QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QImage, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QColorDialog, QComboBox,
    QDoubleSpinBox, QFileDialog, QFormLayout, QGridLayout, QGroupBox,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea,
    QSpinBox, QSplitter, QTableWidget, QTableWidgetItem, QTabWidget,
    QVBoxLayout, QWidget,
)

from . import data as D

LINESTYLES = {"solid": "-", "dashed": "--", "dotted": ":", "dash-dot": "-."}
MARKERS = {"none": "", "circle": "o", "point": ".", "square": "s", "triangle": "^",
           "x": "x", "plus": "+", "diamond": "D"}
LEGEND_LOCS = ["best", "upper right", "upper left", "lower left", "lower right",
               "center right", "center left", "lower center", "upper center",
               "center", "outside right", "outside bottom"]
COLORMAPS = ["tab10", "tab20", "Set1", "Dark2", "Paired", "viridis", "plasma",
             "cividis", "turbo", "coolwarm"]
SKRF_DATA = os.path.dirname(rf.data.__file__)


def _float_or_none(text: str):
    text = text.strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _float_list(text: str) -> list[float]:
    out = []
    for tok in text.replace(";", ",").split(","):
        v = _float_or_none(tok)
        if v is not None:
            out.append(v)
    return out


# --------------------------------------------------------------------------
# Parameter selection matrix
# --------------------------------------------------------------------------

class ParamMatrix(QWidget):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.grid = QGridLayout(self)
        self.grid.setSpacing(2)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.boxes: dict[tuple[int, int], QCheckBox] = {}
        self.n = 0

    def set_ports(self, n: int, labels: list[list[str]]):
        prev = self.selected()
        first_time = self.n == 0
        for b in self.boxes.values():
            b.setParent(None)
            b.deleteLater()
        self.boxes.clear()
        self.n = n
        for i in range(n):
            for j in range(n):
                cb = QCheckBox(labels[i][j])
                cb.setStyleSheet("QCheckBox { font-size: 11px; }")
                cb.toggled.connect(self.changed)
                self.grid.addWidget(cb, i, j)
                self.boxes[(i, j)] = cb
        if first_time or not prev:
            if n <= 4:
                sel = {(i, j) for i in range(n) for j in range(n)}
            else:
                sel = {(i, i) for i in range(n)} | {(i, 0) for i in range(n)}
        else:
            sel = prev
        self.set_selected(sel)

    def relabel(self, labels):
        for (i, j), cb in self.boxes.items():
            cb.setText(labels[i][j])

    def selected(self) -> set[tuple[int, int]]:
        return {k for k, b in self.boxes.items() if b.isChecked()}

    def set_selected(self, sel):
        for k, b in self.boxes.items():
            b.blockSignals(True)
            b.setChecked(k in sel)
            b.blockSignals(False)
        self.changed.emit()

    def preset(self, which: str):
        n = self.n
        allp = [(i, j) for i in range(n) for j in range(n)]
        sel = {
            "all": allp,
            "none": [],
            "reflection": [(i, i) for i in range(n)],
            "transmission": [(i, j) for i, j in allp if i != j],
            "forward": [(i, j) for i, j in allp if i > j],
            "reverse": [(i, j) for i, j in allp if i < j],
        }[which]
        self.set_selected(set(sel))


# --------------------------------------------------------------------------
# Main window
# --------------------------------------------------------------------------

class MainWindow(QMainWindow):
    def __init__(self, files: list[str] | None = None):
        super().__init__()
        self.setWindowTitle("S-Parameter Plotter (scikit-rf)")
        self.resize(1500, 900)
        self.setAcceptDrops(True)
        self.settings = QSettings("SP-GUI", "SParamPlotter")

        self.networks: list[D.LoadedNetwork] = []
        self.traces: list[D.Trace] = []
        self.overrides: dict[str, dict] = {}       # per-trace style overrides
        self.markers: list[dict] = []              # {"x": base units, "key": str|None, "domain": "freq"|"time"}
        self.line_map: list[tuple] = []            # (ax, trace, line) for click-picking
        self._table_keys: list[str] = []
        self._effective_styles: dict[str, dict] = {}

        self._replot_timer = QTimer(self, singleShot=True, interval=60)
        self._replot_timer.timeout.connect(self.replot)

        # Figure ------------------------------------------------------------
        self.fig = Figure(layout="constrained")
        self.canvas = FigureCanvasQTAgg(self.fig)
        self.toolbar = NavigationToolbar2QT(self.canvas, self)
        self.canvas.mpl_connect("button_press_event", self._on_click)
        self.toolbar.addSeparator()
        copy_act = self.toolbar.addAction("Copy", self.copy_figure)
        copy_act.setToolTip("Copy plot to clipboard (Ctrl/⌘+Shift+C)")
        self.status_label = QLabel()
        self.status_label.setStyleSheet("color: #b36b00;")
        self.status_label.setWordWrap(True)

        plot_panel = QWidget()
        pl = QVBoxLayout(plot_panel)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.addWidget(self.toolbar)
        pl.addWidget(self.canvas, 1)
        pl.addWidget(self.status_label)

        # Controls ----------------------------------------------------------
        self.tabs = QTabWidget()
        self.tabs.addTab(self._scroll(self._build_data_tab()), "Data")
        self.tabs.addTab(self._scroll(self._build_plot_tab()), "Plot")
        self.tabs.addTab(self._scroll(self._build_axes_tab()), "Axes")
        self.tabs.addTab(self._scroll(self._build_style_tab()), "Style")
        self.tabs.addTab(self._build_traces_tab(), "Traces")
        self.tabs.addTab(self._build_markers_tab(), "Markers")
        self.tabs.addTab(self._build_info_tab(), "Info")
        self.tabs.setMinimumWidth(470)

        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(self.tabs)
        splitter.addWidget(plot_panel)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([480, 1020])
        self.setCentralWidget(splitter)

        self._build_menus()
        self._update_enabled_controls()
        for f in files or []:
            self.add_files([f])
        self.replot()

    # ------------------------------------------------------------------ UI
    @staticmethod
    def _scroll(w: QWidget) -> QScrollArea:
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setWidget(w)
        return sa

    def _watch(self, *widgets):
        """Connect any control's change signal to a (debounced) replot."""
        for w in widgets:
            if isinstance(w, QComboBox):
                w.currentIndexChanged.connect(self.schedule_replot)
            elif isinstance(w, QCheckBox):
                w.toggled.connect(self.schedule_replot)
            elif isinstance(w, (QSpinBox, QDoubleSpinBox)):
                w.valueChanged.connect(self.schedule_replot)
            elif isinstance(w, QLineEdit):
                w.editingFinished.connect(self.schedule_replot)

    def _build_data_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)

        g = QGroupBox("Files  (check to show, drag && drop *.sNp here)")
        gl = QVBoxLayout(g)
        self.file_list = QListWidget()
        self.file_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.file_list.itemChanged.connect(self._on_file_item_changed)
        self.file_list.currentRowChanged.connect(self._update_info)
        self.file_list.setMinimumHeight(140)
        gl.addWidget(self.file_list)
        row = QHBoxLayout()
        for text, slot in (("Open…", self.open_dialog), ("Remove", self.remove_selected),
                           ("Clear", self.clear_files)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        gl.addLayout(row)
        v.addWidget(g)

        g = QGroupBox("Parameters")
        f = QFormLayout(g)
        self.rep_combo = QComboBox()
        self.rep_combo.addItems(D.REPRESENTATIONS)
        self.rep_combo.currentIndexChanged.connect(self._on_rep_changed)
        f.addRow("Representation", self.rep_combo)
        self.pair_combo = QComboBox()
        self.pair_combo.addItems(D.MIXED_PAIRINGS.keys())
        self._watch(self.pair_combo)
        f.addRow("Diff. pairs", self.pair_combo)
        v.addWidget(g)

        g = QGroupBox("Traces to plot  (row = receiving port, col = driving port)")
        gl = QVBoxLayout(g)
        row = QHBoxLayout()
        self.matrix = ParamMatrix()
        self.matrix.changed.connect(self.schedule_replot)
        for text, key in (("All", "all"), ("None", "none"), ("Refl.", "reflection"),
                          ("Trans.", "transmission"), ("Fwd", "forward"), ("Rev", "reverse")):
            b = QPushButton(text)
            b.setToolTip({"reflection": "Diagonal terms (S11, S22, …)",
                          "transmission": "All off-diagonal terms",
                          "forward": "Lower triangle (S21, S31, S32, …)",
                          "reverse": "Upper triangle (S12, S13, S23, …)"}.get(key, ""))
            b.clicked.connect(lambda _=False, k=key: self.matrix.preset(k))
            b.setMaximumWidth(64)
            row.addWidget(b)
        gl.addLayout(row)
        gl.addWidget(self.matrix)
        v.addWidget(g)
        v.addStretch(1)
        return w

    def _build_plot_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)

        g = QGroupBox("Plot type")
        f = QFormLayout(g)
        self.type_combo = QComboBox()
        self.type_combo.addItems(D.PLOT_TYPES.keys())
        self.type_combo.currentIndexChanged.connect(self._update_enabled_controls)
        f.addRow("Type", self.type_combo)
        self.layout_combo = QComboBox()
        self.layout_combo.addItems(["Overlay (single axes)", "Matrix (subplot per parameter)",
                                    "Subplot per file"])
        f.addRow("Layout", self.layout_combo)
        self.share_axes = QCheckBox("Share x/y axes between subplots")
        self.share_axes.setChecked(True)
        f.addRow(self.share_axes)
        self._watch(self.type_combo, self.layout_combo, self.share_axes)
        v.addWidget(g)

        g = QGroupBox("Frequency")
        f = QFormLayout(g)
        self.unit_combo = QComboBox()
        self.unit_combo.addItems(D.FREQ_UNITS.keys())
        self.unit_combo.setCurrentText("GHz")
        self.unit_combo.currentTextChanged.connect(self._on_unit_changed)
        self._last_unit = "GHz"
        f.addRow("Unit", self.unit_combo)
        self.fmin_edit = QLineEdit(placeholderText="full range")
        self.fmax_edit = QLineEdit(placeholderText="full range")
        f.addRow("Start", self.fmin_edit)
        f.addRow("Stop", self.fmax_edit)
        self.smooth_spin = QSpinBox(minimum=1, maximum=501, singleStep=2)
        self.smooth_spin.setToolTip("Moving-average window in points (1 = off)")
        f.addRow("Smoothing (pts)", self.smooth_spin)
        self._watch(self.fmin_edit, self.fmax_edit, self.smooth_spin)
        v.addWidget(g)

        self.smith_group = g = QGroupBox("Smith / polar")
        f = QFormLayout(g)
        self.smith_type = QComboBox()
        self.smith_type.addItems(["Impedance (Z)", "Admittance (Y)", "Both (ZY)"])
        f.addRow("Chart grid", self.smith_type)
        self.smith_labels = QCheckBox("Draw grid labels")
        self.smith_labels.setChecked(True)
        f.addRow(self.smith_labels)
        self.smith_radius = QDoubleSpinBox(minimum=0.1, maximum=100, value=1.0, singleStep=0.1)
        f.addRow("Outer radius", self.smith_radius)
        self.smith_vswr = QLineEdit(placeholderText="e.g. 1.5, 2")
        self.smith_vswr.setToolTip("Draw constant-VSWR circles")
        f.addRow("VSWR circles", self.smith_vswr)
        self.mark_ends = QCheckBox("Mark start (○) / stop (□) points")
        self.mark_ends.setChecked(True)
        f.addRow(self.mark_ends)
        self._watch(self.smith_type, self.smith_labels, self.smith_radius,
                    self.smith_vswr, self.mark_ends)
        v.addWidget(g)

        self.td_group = g = QGroupBox("Time domain")
        f = QFormLayout(g)
        self.td_window = QComboBox()
        self.td_window.addItems(D.TIME_WINDOWS)
        f.addRow("Window", self.td_window)
        self.td_pad = QSpinBox(minimum=0, maximum=200000, singleStep=256)
        self.td_pad.setToolTip("Zero padding (points) for finer time resolution")
        f.addRow("Zero pad", self.td_pad)
        self.td_distance = QCheckBox("Show x-axis as distance")
        f.addRow(self.td_distance)
        self.td_vf = QDoubleSpinBox(minimum=0.01, maximum=1.0, value=0.66, singleStep=0.01, decimals=3)
        self.td_vf.setToolTip("Velocity factor. Distance = t·c·vf / 2 for reflections (S_ii), t·c·vf for transmission.")
        f.addRow("Velocity factor", self.td_vf)
        f.addRow(QLabel("<small>Frequency data is extrapolated to DC. "
                        "Needs uniformly spaced frequencies.</small>"))
        self._watch(self.td_window, self.td_pad, self.td_distance, self.td_vf)
        v.addWidget(g)
        v.addStretch(1)
        return w

    def _build_axes_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)

        g = QGroupBox("Labels  (leave blank for automatic)")
        f = QFormLayout(g)
        self.title_edit = QLineEdit()
        self.xlabel_edit = QLineEdit()
        self.ylabel_edit = QLineEdit()
        f.addRow("Title", self.title_edit)
        f.addRow("X label", self.xlabel_edit)
        f.addRow("Y label", self.ylabel_edit)
        self._watch(self.title_edit, self.xlabel_edit, self.ylabel_edit)
        v.addWidget(g)

        g = QGroupBox("Limits  (blank = auto)")
        grid = QGridLayout(g)
        self.xmin_edit, self.xmax_edit = QLineEdit(), QLineEdit()
        self.ymin_edit, self.ymax_edit = QLineEdit(), QLineEdit()
        for e in (self.xmin_edit, self.xmax_edit, self.ymin_edit, self.ymax_edit):
            e.setPlaceholderText("auto")
        grid.addWidget(QLabel("X"), 0, 0)
        grid.addWidget(self.xmin_edit, 0, 1)
        grid.addWidget(QLabel("to"), 0, 2)
        grid.addWidget(self.xmax_edit, 0, 3)
        grid.addWidget(QLabel("Y"), 1, 0)
        grid.addWidget(self.ymin_edit, 1, 1)
        grid.addWidget(QLabel("to"), 1, 2)
        grid.addWidget(self.ymax_edit, 1, 3)
        b = QPushButton("Grab current zoom")
        b.setToolTip("Copy the current (zoomed) view limits into these fields")
        b.clicked.connect(self._grab_limits)
        grid.addWidget(b, 2, 0, 1, 2)
        b = QPushButton("Reset to auto")
        b.clicked.connect(self._reset_limits)
        grid.addWidget(b, 2, 2, 1, 2)
        self.logx = QCheckBox("Log X")
        self.logy = QCheckBox("Log Y")
        grid.addWidget(self.logx, 3, 0, 1, 2)
        grid.addWidget(self.logy, 3, 2, 1, 2)
        self._watch(self.xmin_edit, self.xmax_edit, self.ymin_edit, self.ymax_edit,
                    self.logx, self.logy)
        v.addWidget(g)

        g = QGroupBox("Grid")
        h = QHBoxLayout(g)
        self.grid_major = QCheckBox("Major")
        self.grid_major.setChecked(True)
        self.grid_minor = QCheckBox("Minor")
        h.addWidget(self.grid_major)
        h.addWidget(self.grid_minor)
        self._watch(self.grid_major, self.grid_minor)
        v.addWidget(g)

        g = QGroupBox("Legend")
        f = QFormLayout(g)
        self.legend_show = QCheckBox("Show legend")
        self.legend_show.setChecked(True)
        f.addRow(self.legend_show)
        self.legend_loc = QComboBox()
        self.legend_loc.addItems(LEGEND_LOCS)
        f.addRow("Location", self.legend_loc)
        self.legend_cols = QSpinBox(minimum=1, maximum=10)
        f.addRow("Columns", self.legend_cols)
        self.legend_fs = QDoubleSpinBox(minimum=4, maximum=30, value=9)
        f.addRow("Font size", self.legend_fs)
        self.legend_frame = QCheckBox("Frame")
        self.legend_frame.setChecked(True)
        f.addRow(self.legend_frame)
        self._watch(self.legend_show, self.legend_loc, self.legend_cols, self.legend_fs,
                    self.legend_frame)
        v.addWidget(g)

        g = QGroupBox("Reference / limit lines  (comma separated)")
        f = QFormLayout(g)
        self.hlines_edit = QLineEdit(placeholderText="e.g. -10, -3")
        self.vlines_edit = QLineEdit(placeholderText="x values in plot units")
        f.addRow("Horizontal at y =", self.hlines_edit)
        f.addRow("Vertical at x =", self.vlines_edit)
        self._watch(self.hlines_edit, self.vlines_edit)
        v.addWidget(g)
        v.addStretch(1)
        return w

    def _build_style_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        g = QGroupBox("Appearance")
        f = QFormLayout(g)
        self.style_combo = QComboBox()
        styles = ["default"] + sorted(s for s in mstyle.available if not s.startswith("_"))
        self.style_combo.addItems(styles)
        f.addRow("Matplotlib style", self.style_combo)
        self.cmap_combo = QComboBox()
        self.cmap_combo.addItems(["(style default)"] + COLORMAPS)
        f.addRow("Color palette", self.cmap_combo)
        self.font_spin = QDoubleSpinBox(minimum=5, maximum=30, value=10)
        f.addRow("Font size", self.font_spin)
        self.lw_spin = QDoubleSpinBox(minimum=0.1, maximum=10, value=1.5, singleStep=0.25)
        f.addRow("Line width", self.lw_spin)
        self.marker_combo = QComboBox()
        self.marker_combo.addItems(MARKERS.keys())
        f.addRow("Point markers", self.marker_combo)
        self.marker_size = QDoubleSpinBox(minimum=0.5, maximum=20, value=4)
        f.addRow("Marker size", self.marker_size)
        self.ls_by_file = QCheckBox("Vary line style by file (overlay)")
        self.ls_by_file.setToolTip("Color by parameter, line style by file - handy when comparing files")
        f.addRow(self.ls_by_file)
        self._watch(self.style_combo, self.cmap_combo, self.font_spin, self.lw_spin,
                    self.marker_combo, self.marker_size, self.ls_by_file)
        v.addWidget(g)

        g = QGroupBox("Export")
        f = QFormLayout(g)
        self.dpi_spin = QSpinBox(minimum=50, maximum=1200, value=300)
        f.addRow("DPI", self.dpi_spin)
        self.exp_w = QDoubleSpinBox(minimum=0, maximum=50, value=0, singleStep=0.5)
        self.exp_h = QDoubleSpinBox(minimum=0, maximum=50, value=0, singleStep=0.5)
        self.exp_w.setSpecialValueText("window")
        self.exp_h.setSpecialValueText("window")
        f.addRow("Width (in)", self.exp_w)
        f.addRow("Height (in)", self.exp_h)
        self.exp_transparent = QCheckBox("Transparent background")
        f.addRow(self.exp_transparent)
        row = QHBoxLayout()
        for text, slot in (("Save figure…", self.save_figure), ("Export CSV…", self.export_csv),
                           ("Copy to clipboard", self.copy_figure)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        f.addRow(row)
        v.addWidget(g)
        v.addStretch(1)
        return w

    def _build_traces_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel("Per-trace styling. Changes are remembered for each trace."))
        self.trace_table = QTableWidget(0, 6)
        self.trace_table.setHorizontalHeaderLabels(["Show", "Label", "Color", "Line", "Width", "Marker"])
        hh = self.trace_table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        self.trace_table.verticalHeader().setVisible(False)
        v.addWidget(self.trace_table, 1)
        row = QHBoxLayout()
        b = QPushButton("Show all")
        b.clicked.connect(lambda: self._set_all_visible(True))
        row.addWidget(b)
        b = QPushButton("Hide all")
        b.clicked.connect(lambda: self._set_all_visible(False))
        row.addWidget(b)
        b = QPushButton("Reset styles")
        b.clicked.connect(self._reset_styles)
        row.addWidget(b)
        v.addLayout(row)
        return w

    def _build_markers_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        self.click_markers = QCheckBox("Left-click on plot adds a marker on nearest trace")
        self.click_markers.setChecked(True)
        v.addWidget(self.click_markers)
        v.addWidget(QLabel("<small>Right-click removes the nearest marker. "
                           "Turn off zoom/pan in the toolbar to place markers.</small>"))
        row = QHBoxLayout()
        self.marker_x_edit = QLineEdit(placeholderText="x in plot units, e.g. 2.4, 5.8")
        row.addWidget(self.marker_x_edit, 1)
        b = QPushButton("Add on all traces")
        b.clicked.connect(self._add_markers_from_edit)
        self.marker_x_edit.returnPressed.connect(self._add_markers_from_edit)
        row.addWidget(b)
        v.addLayout(row)
        self.marker_table = QTableWidget(0, 4)
        self.marker_table.setHorizontalHeaderLabels(["Marker", "Trace", "X", "Value"])
        self.marker_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.marker_table.horizontalHeader().setStretchLastSection(True)
        self.marker_table.verticalHeader().setVisible(False)
        self.marker_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.marker_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        v.addWidget(self.marker_table, 1)
        row = QHBoxLayout()
        self.marker_annot = QCheckBox("Annotate values on plot")
        self.marker_annot.setChecked(True)
        self._watch(self.marker_annot)
        row.addWidget(self.marker_annot)
        b = QPushButton("Delete selected")
        b.clicked.connect(self._delete_selected_markers)
        row.addWidget(b)
        b = QPushButton("Clear all")
        b.clicked.connect(self._clear_markers)
        row.addWidget(b)
        v.addLayout(row)
        return w

    def _build_info_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        self.info_text = QPlainTextEdit(readOnly=True)
        self.info_text.setPlaceholderText("Select a file in the Data tab to see its details.")
        v.addWidget(self.info_text)
        return w

    def _build_menus(self):
        m = self.menuBar().addMenu("&File")
        a = QAction("&Open…", self, shortcut=QKeySequence.Open, triggered=self.open_dialog)
        m.addAction(a)
        ex = m.addMenu("Open scikit-rf example")
        for p in sorted(glob.glob(os.path.join(SKRF_DATA, "*.s*p"))):
            ex.addAction(os.path.basename(p), lambda p=p: self.add_files([p]))
        m.addSeparator()
        m.addAction(QAction("&Save figure…", self, shortcut=QKeySequence.Save,
                            triggered=self.save_figure))
        m.addAction(QAction("&Export plotted data (CSV)…", self, triggered=self.export_csv))
        m.addAction(QAction("&Copy figure to clipboard", self, shortcut="Ctrl+Shift+C",
                            statusTip="Copy the plot as an image using the Style tab export settings",
                            triggered=self.copy_figure))
        m.addSeparator()
        m.addAction(QAction("&Quit", self, shortcut=QKeySequence.Quit, triggered=self.close))
        m = self.menuBar().addMenu("&View")
        m.addAction(QAction("&Redraw", self, shortcut="Ctrl+R", triggered=self.replot))

    # ------------------------------------------------------------ files
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.add_files([u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()])

    def open_dialog(self):
        start = self.settings.value("last_dir", os.path.expanduser("~"))
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Open Touchstone files", start,
            "Touchstone (*.s*p *.S*P *.ts *.TS);;All files (*)")
        if paths:
            self.settings.setValue("last_dir", os.path.dirname(paths[0]))
            self.add_files(paths)

    def add_files(self, paths):
        errors = []
        for p in paths:
            if os.path.isdir(p):
                self.add_files(sorted(glob.glob(os.path.join(p, "*.[sS]*[pP]"))))
                continue
            if any(os.path.abspath(n.path) == os.path.abspath(p) for n in self.networks):
                continue
            try:
                ln = D.load_network(p)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{os.path.basename(p)}: {exc}")
                continue
            self.networks.append(ln)
            item = QListWidgetItem(f"{ln.name}   [{ln.nports}-port, {len(ln.network.f)} pts]")
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked)
            item.setToolTip(ln.path)
            self.file_list.blockSignals(True)
            self.file_list.addItem(item)
            self.file_list.blockSignals(False)
        if errors:
            QMessageBox.warning(self, "Could not load", "\n".join(errors))
        if self.networks and self.file_list.currentRow() < 0:
            self.file_list.setCurrentRow(0)
        self._refresh_matrix()
        self.schedule_replot()

    def remove_selected(self):
        rows = sorted({i.row() for i in self.file_list.selectedIndexes()}, reverse=True)
        if not rows and self.file_list.currentRow() >= 0:
            rows = [self.file_list.currentRow()]
        for r in rows:
            self.file_list.takeItem(r)
            del self.networks[r]
        self._refresh_matrix()
        self._update_info()
        self.schedule_replot()

    def clear_files(self):
        self.file_list.clear()
        self.networks.clear()
        self.markers.clear()
        self._refresh_matrix()
        self._update_info()
        self.schedule_replot()

    def _on_file_item_changed(self, item):
        r = self.file_list.row(item)
        if 0 <= r < len(self.networks):
            self.networks[r].enabled = item.checkState() == Qt.Checked
        self._refresh_matrix()
        self.schedule_replot()

    def _max_ports(self) -> int:
        enabled = [n.nports for n in self.networks if n.enabled]
        return max(enabled or [n.nports for n in self.networks] or [0])

    def _refresh_matrix(self):
        n = self._max_ports()
        labels = D.param_labels(self.rep_combo.currentText(), n)
        if n != self.matrix.n:
            self.matrix.set_ports(n, labels)
        else:
            self.matrix.relabel(labels)

    def _on_rep_changed(self):
        self._refresh_matrix()
        self._update_enabled_controls()
        self.schedule_replot()

    def _update_info(self):
        r = self.file_list.currentRow()
        if 0 <= r < len(self.networks):
            self.info_text.setPlainText(D.network_summary(self.networks[r]))
        else:
            self.info_text.clear()

    def _on_unit_changed(self, unit):
        """Rescale frequency fields so they keep meaning the same frequency."""
        old = self._last_unit
        self._last_unit = unit
        if self._kind() == "time":
            self.schedule_replot()
            return
        k = D.FREQ_UNITS[old] / D.FREQ_UNITS[unit]
        edits = [self.fmin_edit, self.fmax_edit]
        if self._kind() == "rect":
            edits += [self.xmin_edit, self.xmax_edit]
        for e in edits:
            v = _float_or_none(e.text())
            if v is not None:
                e.setText(f"{v * k:.10g}")
        vl = _float_list(self.vlines_edit.text())
        if vl and self._kind() == "rect":
            self.vlines_edit.setText(", ".join(f"{x * k:.10g}" for x in vl))
        self.schedule_replot()

    def _kind(self) -> str:
        return D.PLOT_TYPES[self.type_combo.currentText()][1]

    def _update_enabled_controls(self):
        kind = self._kind()
        self.smith_group.setEnabled(kind in ("smith", "polar"))
        self.smith_type.setEnabled(kind == "smith")
        self.smith_labels.setEnabled(kind == "smith")
        self.smith_vswr.setEnabled(kind == "smith")
        self.td_group.setEnabled(kind == "time")
        self.pair_combo.setEnabled(self.rep_combo.currentText() == "Mixed-mode S")
        rect = kind in ("rect", "time")
        for wdg in (self.logx, self.logy, self.hlines_edit, self.vlines_edit):
            wdg.setEnabled(rect)

    # ---------------------------------------------------------- plotting
    def schedule_replot(self, *_):
        self._replot_timer.start()

    def _effective_rep(self, warnings):
        rep = self.rep_combo.currentText()
        pt = self.type_combo.currentText()
        needs_s = self._kind() in ("smith", "time") or pt == "VSWR"
        if needs_s and rep in ("Z", "Y"):
            warnings.append(f"{pt} uses S-parameters; showing S instead of {rep}.")
            return "S"
        return rep

    def _x_label(self, kind) -> str:
        if kind == "time":
            return "Distance (m)" if self.td_distance.isChecked() else "Time (ns)"
        return f"Frequency ({self.unit_combo.currentText()})"

    def _y_label(self, pt) -> str:
        label = D.PLOT_TYPES[pt][0]
        rep = self.rep_combo.currentText()
        if rep in ("Z", "Y") and pt in ("Magnitude (linear)", "Real", "Imaginary", "Real + Imaginary"):
            label += " (Ω)" if rep == "Z" else " (S)"
        return label

    def _colors(self, n: int):
        name = self.cmap_combo.currentText()
        if name == "(style default)":
            cyc = mpl.rcParams["axes.prop_cycle"].by_key().get("color", ["C0"])
            if n <= len(cyc):
                return list(cyc[:n])
            name = "tab20"  # avoid repeating colors when there are many traces
        cmap = mpl.colormaps[name]
        if getattr(cmap, "N", 256) <= 20:  # qualitative
            return [mpl.colors.to_hex(cmap(k % cmap.N)) for k in range(n)]
        return [mpl.colors.to_hex(cmap(k / max(n - 1, 1) * 0.9)) for k in range(n)]

    def replot(self):
        warnings: list[str] = []
        pt = self.type_combo.currentText()
        kind = self._kind()
        rep = self._effective_rep(warnings)
        layout = self.layout_combo.currentIndex()  # 0 overlay, 1 matrix, 2 per file
        sel = self.matrix.selected()

        traces, w2 = D.build_traces(
            self.networks, sel, pt, rep=rep,
            freq_unit=self.unit_combo.currentText(),
            fmin=_float_or_none(self.fmin_edit.text()),
            fmax=_float_or_none(self.fmax_edit.text()),
            pairing=D.MIXED_PAIRINGS[self.pair_combo.currentText()],
            td_window=self.td_window.currentText(), td_pad=self.td_pad.value(),
            smoothing=self.smooth_spin.value(),
        )
        warnings += w2
        if kind == "time" and self.td_distance.isChecked():
            c = 299_792_458.0 * self.td_vf.value()
            for t in traces:
                t.x = t.x * 1e-9 * c / (2 if t.i == t.j else 1)
        self.traces = traces
        self.line_map = []

        style = self.style_combo.currentText()
        rc = {"font.size": self.font_spin.value(), "lines.linewidth": self.lw_spin.value(),
              "lines.markersize": self.marker_size.value()}
        try:
            with mstyle.context(style), mpl.rc_context(rc):
                self._draw(traces, pt, kind, layout, sel, rep, warnings)
        except Exception as exc:  # noqa: BLE001 - never let a bad setting kill the app
            warnings.append(f"Plot error: {exc}")
            self.fig.clear()
        self.canvas.draw_idle()
        self.status_label.setText("  ⚠ " + "   ⚠ ".join(dict.fromkeys(warnings)) if warnings else "")
        self._sync_trace_table()
        self._refresh_marker_table()

    def _make_axes(self, kind, nrows, ncols, idx, share=None):
        kw = {}
        if share is not None and self.share_axes.isChecked() and kind in ("rect", "time"):
            kw = {"sharex": share, "sharey": share}
        if kind == "polar":
            return self.fig.add_subplot(nrows, ncols, idx, projection="polar")
        ax = self.fig.add_subplot(nrows, ncols, idx, **kw)
        if kind == "smith":
            chart = {0: "z", 1: "y", 2: "zy"}[self.smith_type.currentIndex()]
            vswr = _float_list(self.smith_vswr.text()) or None
            rf.plotting.smith(ax=ax, chart_type=chart, draw_labels=self.smith_labels.isChecked(),
                              smithR=self.smith_radius.value(), draw_vswr=vswr)
        return ax

    def _draw(self, traces, pt, kind, layout, sel, rep, warnings):
        fig = self.fig
        fig.clear()
        fig.set_facecolor(mpl.rcParams["figure.facecolor"])

        if not traces:
            ax = fig.add_subplot(111)
            ax.set_axis_off()
            msg = ("Open Touchstone files (File ▸ Open, or drag & drop)" if not self.networks
                   else "No traces selected")
            ax.text(0.5, 0.5, msg, ha="center", va="center", transform=ax.transAxes,
                    fontsize=13, color="gray")
            self._effective_styles = {}
            return

        # --- axes layout --------------------------------------------------
        axes: dict = {}
        if layout == 1:  # matrix
            labels = D.param_labels(rep, self._max_ports())
            rows = sorted({i for i, _ in sel if i < self._max_ports()})
            cols = sorted({j for _, j in sel if j < self._max_ports()})
            if len(rows) * len(cols) > 100:
                warnings.append("Too many subplots for matrix layout; reduce the selection.")
                return
            first = None
            for (i, j) in sorted(sel):
                if i not in rows or j not in cols:
                    continue
                ax = self._make_axes(kind, len(rows), len(cols),
                                     rows.index(i) * len(cols) + cols.index(j) + 1, first)
                first = first or ax
                ax.set_title(labels[i][j], fontsize=mpl.rcParams["font.size"])
                ax._sp_pos = (rows.index(i) == len(rows) - 1, cols.index(j) == 0)
                axes[(i, j)] = ax
            axis_of = lambda t: axes.get((t.i, t.j))  # noqa: E731
        elif layout == 2:  # per file
            files = list(dict.fromkeys(t.file for t in traces))
            ncols = int(np.ceil(np.sqrt(len(files))))
            nrows = int(np.ceil(len(files) / ncols))
            first = None
            for k, name in enumerate(files):
                ax = self._make_axes(kind, nrows, ncols, k + 1, first)
                first = first or ax
                ax.set_title(name, fontsize=mpl.rcParams["font.size"])
                ax._sp_pos = (k >= len(files) - ncols, k % ncols == 0)
                axes[name] = ax
            axis_of = lambda t: axes[t.file]  # noqa: E731
        else:
            ax = self._make_axes(kind, 1, 1, 1)
            ax._sp_pos = (True, True)
            axes[None] = ax
            axis_of = lambda t: axes[None]  # noqa: E731

        # --- default colors / styles -------------------------------------
        files = list(dict.fromkeys(t.file for t in traces))
        params = list(dict.fromkeys(t.param for t in traces))
        series = list(dict.fromkeys((t.file, t.param) for t in traces))
        ls_cycle = ["-", "--", ":", "-."]
        if layout == 1:
            colors = dict(zip(files, self._colors(len(files))))
            color_of = lambda t: colors[t.file]  # noqa: E731
        elif layout == 2 or self.ls_by_file.isChecked():
            colors = dict(zip(params, self._colors(len(params))))
            color_of = lambda t: colors[t.param]  # noqa: E731
        else:
            colors = dict(zip(series, self._colors(len(series))))
            color_of = lambda t: colors[(t.file, t.param)]  # noqa: E731

        multi_file = len(files) > 1
        eff = {}
        for t in traces:
            ls = "-"
            if t.part == "im":
                ls = "--"
            elif layout == 0 and self.ls_by_file.isChecked():
                ls = ls_cycle[files.index(t.file) % len(ls_cycle)]
            if layout == 1:
                label = t.file + (" (im)" if t.part == "im" else " (re)" if t.part == "re" else "")
            elif layout == 2:
                label = t.label.split(": ", 1)[-1]
            else:
                label = t.label if multi_file else t.label.split(": ", 1)[-1]
            d = {"visible": True, "label": label, "color": color_of(t), "ls": ls,
                 "lw": self.lw_spin.value(), "marker": MARKERS[self.marker_combo.currentText()]}
            d.update(self.overrides.get(t.key, {}))
            eff[t.key] = d
        self._effective_styles = eff

        # --- draw traces --------------------------------------------------
        for t in traces:
            s = eff[t.key]
            ax = axis_of(t)
            if ax is None or not s["visible"]:
                continue
            kw = dict(color=s["color"], ls=s["ls"], lw=s["lw"], marker=s["marker"] or None,
                      label=s["label"])
            if kind == "smith":
                (line,) = ax.plot(t.y.real, t.y.imag, **kw)
            elif kind == "polar":
                (line,) = ax.plot(np.angle(t.y), np.abs(t.y), **kw)
            else:
                (line,) = ax.plot(t.x, t.y, **kw)
            if kind in ("smith", "polar") and self.mark_ends.isChecked() and len(t.y):
                pts = t.y[[0, -1]]
                xs, ys = ((pts.real, pts.imag) if kind == "smith" else (np.angle(pts), np.abs(pts)))
                ax.plot(xs[0], ys[0], "o", mfc="none", color=s["color"], ms=7)
                ax.plot(xs[1], ys[1], "s", mfc="none", color=s["color"], ms=7)
            self.line_map.append((ax, t, line))

        # --- decorate -----------------------------------------------------
        xlabel = self.xlabel_edit.text() or self._x_label(kind)
        ylabel = self.ylabel_edit.text() or self._y_label(pt)
        title = self.title_edit.text()
        if not title and layout == 0:
            title = f"{rep} parameters - {pt}" if kind != "smith" else f"{rep} parameters - Smith chart"
        if title:
            if layout == 0:
                next(iter(axes.values())).set_title(title)
            else:
                fig.suptitle(title)

        xlim = (_float_or_none(self.xmin_edit.text()), _float_or_none(self.xmax_edit.text()))
        ylim = (_float_or_none(self.ymin_edit.text()), _float_or_none(self.ymax_edit.text()))
        hl, vl = _float_list(self.hlines_edit.text()), _float_list(self.vlines_edit.text())
        for ax in axes.values():
            bottom, left = getattr(ax, "_sp_pos", (True, True))
            if kind in ("rect", "time"):
                if bottom:
                    ax.set_xlabel(xlabel)
                if left:
                    ax.set_ylabel(ylabel)
                if self.logx.isChecked():
                    ax.set_xscale("log")
                if self.logy.isChecked():
                    ax.set_yscale("log")
                for y in hl:
                    ax.axhline(y, color="red", ls="--", lw=1, alpha=0.8)
                for x in vl:
                    ax.axvline(x, color="red", ls="--", lw=1, alpha=0.8)
                if any(v is not None for v in xlim):
                    ax.set_xlim(*xlim)
                if any(v is not None for v in ylim):
                    ax.set_ylim(*ylim)
                ax.grid(self.grid_major.isChecked(), which="major")
                if self.grid_minor.isChecked():
                    ax.minorticks_on()
                    ax.grid(True, which="minor", alpha=0.3, ls=":")
            elif kind == "polar":
                ax.grid(self.grid_major.isChecked())
                if ylim[1] is not None:
                    ax.set_ylim(0, ylim[1])
            elif kind == "smith":
                if any(v is not None for v in xlim):
                    ax.set_xlim(*xlim)
                if any(v is not None for v in ylim):
                    ax.set_ylim(*ylim)

        self._draw_markers(kind)

        if self.legend_show.isChecked():
            loc = self.legend_loc.currentText()
            lkw = dict(fontsize=self.legend_fs.value(), ncol=self.legend_cols.value(),
                       frameon=self.legend_frame.isChecked())
            if layout == 1:
                handles = {}
                for ax in axes.values():
                    for h, lab in zip(*ax.get_legend_handles_labels()):
                        handles.setdefault(lab, h)
                if handles:
                    self._place_legend(fig, list(handles.values()), list(handles.keys()), loc, lkw)
            else:
                for ax in axes.values():
                    if ax.get_legend_handles_labels()[0]:
                        self._place_legend(ax, None, None, loc, lkw)

    @staticmethod
    def _place_legend(target, handles, labels, loc, kw):
        args = (handles, labels) if handles is not None else ()
        if loc == "outside right":
            if handles is not None:
                target.legend(*args, loc="outside right upper", **kw)
            else:
                target.legend(loc="upper left", bbox_to_anchor=(1.02, 1), borderaxespad=0, **kw)
        elif loc == "outside bottom":
            if handles is not None:
                target.legend(*args, loc="outside lower center", **kw)
            else:
                target.legend(loc="upper center", bbox_to_anchor=(0.5, -0.15), **kw)
        elif handles is not None and loc == "best":
            # figure legends can't auto-place; keep them off the subplots
            target.legend(*args, loc="outside right upper", **kw)
        else:
            target.legend(*args, loc=loc, **kw)

    # ----------------------------------------------------------- markers
    def _marker_domain(self):
        return "time" if self._kind() == "time" else "freq"

    def _to_plot_x(self, x_base, domain):
        if domain == "freq":
            return x_base / D.FREQ_UNITS[self.unit_combo.currentText()]
        return x_base * 1e9  # seconds -> ns

    def _to_base_x(self, x_plot):
        if self._marker_domain() == "freq":
            return x_plot * D.FREQ_UNITS[self.unit_combo.currentText()]
        return x_plot * 1e-9

    def _marker_rows(self):
        """Yield (marker index, trace, plot-x, value) for every visible marker."""
        dom = self._marker_domain()
        if dom == "time" and self.td_distance.isChecked():
            return
        for mi, m in enumerate(self.markers):
            if m["domain"] != dom:
                continue
            xq = self._to_plot_x(m["x"], dom)
            for t in self.traces:
                if m["key"] not in (None, t.key):
                    continue
                if not self._effective_styles.get(t.key, {}).get("visible", True):
                    continue
                if len(t.x) == 0 or not (min(t.x[0], t.x[-1]) <= xq <= max(t.x[0], t.x[-1])):
                    continue
                yield mi, t, xq, D.value_at(t, xq)

    def _format_value(self, val, kind):
        if isinstance(val, complex) or np.iscomplexobj(val):
            mag = abs(val)
            db = 20 * np.log10(mag) if mag > 0 else -np.inf
            return (f"{val.real:.4g}{val.imag:+.4g}j  |{mag:.4g}| {db:.3f} dB "
                    f"∠{np.degrees(np.angle(val)):.2f}°")
        return f"{val:.6g}"

    def _draw_markers(self, kind):
        axes_of = {t.key: ax for ax, t, _ in self.line_map}
        annotate = self.marker_annot.isChecked()
        for mi, t, xq, val in self._marker_rows():
            ax = axes_of.get(t.key)
            if ax is None:
                continue
            color = self._effective_styles[t.key]["color"]
            if kind == "smith":
                px, py = val.real, val.imag
            elif kind == "polar":
                px, py = np.angle(val), abs(val)
            else:
                px, py = xq, val
            ax.plot(px, py, marker="v", color=color, ms=9, mec="black", mew=0.6, zorder=5)
            if annotate:
                if kind in ("smith", "polar"):
                    txt = f"M{mi + 1}\n{abs(val):.3g}∠{np.degrees(np.angle(val)):.1f}°"
                else:
                    txt = f"M{mi + 1}: {xq:.4g}, {val:.4g}"
                ax.annotate(txt, (px, py), xytext=(6, 8), textcoords="offset points",
                            fontsize=max(self.font_spin.value() - 2, 6), color=color,
                            bbox=dict(boxstyle="round,pad=0.2", fc="white", ec=color, alpha=0.8),
                            zorder=6)

    def _refresh_marker_table(self):
        rows = list(self._marker_rows())
        kind = self._kind()
        self.marker_table.setRowCount(len(rows))
        for r, (mi, t, xq, val) in enumerate(rows):
            label = self._effective_styles.get(t.key, {}).get("label", t.label)
            for c, txt in enumerate((f"M{mi + 1}", label, f"{xq:.6g}", self._format_value(val, kind))):
                item = QTableWidgetItem(txt)
                item.setData(Qt.UserRole, mi)
                self.marker_table.setItem(r, c, item)
        unit = "ns" if kind == "time" else self.unit_combo.currentText()
        self.marker_table.setHorizontalHeaderLabels(["Marker", "Trace", f"X ({unit})", "Value"])

    def _on_click(self, event):
        if self.toolbar.mode or event.inaxes is None or not self.line_map:
            return
        if not self.click_markers.isChecked():
            return
        if self._kind() == "time" and self.td_distance.isChecked():
            return
        click = np.array([event.x, event.y])
        if event.button == 3:  # remove nearest marker
            best, best_d = None, 30.0
            for mi, t, xq, val in self._marker_rows():
                ax = next((a for a, tt, _ in self.line_map if tt.key == t.key), None)
                if ax is not event.inaxes:
                    continue
                pt = self._data_point(t, xq, val)
                d = np.hypot(*(ax.transData.transform(pt) - click))
                if d < best_d:
                    best, best_d = mi, d
            if best is not None:
                del self.markers[best]
                self.schedule_replot()
            return
        if event.button != 1:
            return
        best = None
        best_d = 25.0
        for ax, t, line in self.line_map:
            if ax is not event.inaxes:
                continue
            xy = line.get_xydata()
            if len(xy) == 0:
                continue
            disp = ax.transData.transform(xy)
            d = np.hypot(disp[:, 0] - click[0], disp[:, 1] - click[1])
            k = int(np.nanargmin(d))
            if d[k] < best_d:
                best, best_d = (t, k), d[k]
        if best is None:
            return
        t, k = best
        self.markers.append({"x": self._to_base_x(t.x[k]), "key": t.key,
                             "domain": self._marker_domain()})
        self.schedule_replot()

    def _data_point(self, t, xq, val):
        kind = self._kind()
        if kind == "smith":
            return (val.real, val.imag)
        if kind == "polar":
            return (np.angle(val), abs(val))
        return (xq, val)

    def _add_markers_from_edit(self):
        xs = _float_list(self.marker_x_edit.text())
        for x in xs:
            self.markers.append({"x": self._to_base_x(x), "key": None,
                                 "domain": self._marker_domain()})
        if xs:
            self.marker_x_edit.clear()
            self.schedule_replot()

    def _delete_selected_markers(self):
        idx = {self.marker_table.item(i.row(), 0).data(Qt.UserRole)
               for i in self.marker_table.selectedIndexes()}
        for mi in sorted(idx, reverse=True):
            del self.markers[mi]
        self.schedule_replot()

    def _clear_markers(self):
        self.markers.clear()
        self.schedule_replot()

    # ------------------------------------------------------- trace table
    def _sync_trace_table(self):
        keys = [t.key for t in self.traces]
        if keys == self._table_keys:
            for r, k in enumerate(keys):
                btn = self.trace_table.cellWidget(r, 2)
                if btn is not None:
                    self._paint_color_button(btn, self._effective_styles.get(k, {}).get("color"))
            return
        self._table_keys = keys
        tbl = self.trace_table
        tbl.setRowCount(0)
        tbl.setRowCount(len(keys))
        for r, t in enumerate(self.traces):
            s = self._effective_styles.get(t.key)
            if s is None:
                continue
            k = t.key

            show = QCheckBox()
            show.setChecked(s["visible"])
            show.toggled.connect(lambda v, k=k: self._set_override(k, "visible", v))
            cell = QWidget()
            hl = QHBoxLayout(cell)
            hl.setContentsMargins(6, 0, 0, 0)
            hl.addWidget(show)
            tbl.setCellWidget(r, 0, cell)

            lab = QLineEdit(s["label"])
            lab.setFrame(False)
            lab.editingFinished.connect(lambda k=k, w=lab: self._set_override(k, "label", w.text()))
            tbl.setCellWidget(r, 1, lab)

            btn = QPushButton()
            btn.setFixedWidth(46)
            self._paint_color_button(btn, s["color"])
            btn.clicked.connect(lambda _=False, k=k: self._pick_color(k))
            tbl.setCellWidget(r, 2, btn)

            ls = QComboBox()
            ls.addItems(LINESTYLES.keys())
            inv = {v: n for n, v in LINESTYLES.items()}
            ls.setCurrentText(inv.get(s["ls"], "solid"))
            ls.currentTextChanged.connect(lambda v, k=k: self._set_override(k, "ls", LINESTYLES[v]))
            tbl.setCellWidget(r, 3, ls)

            lw = QDoubleSpinBox(minimum=0.1, maximum=10, singleStep=0.25, value=s["lw"])
            lw.valueChanged.connect(lambda v, k=k: self._set_override(k, "lw", v))
            tbl.setCellWidget(r, 4, lw)

            mk = QComboBox()
            mk.addItems(MARKERS.keys())
            invm = {v: n for n, v in MARKERS.items()}
            mk.setCurrentText(invm.get(s["marker"], "none"))
            mk.currentTextChanged.connect(lambda v, k=k: self._set_override(k, "marker", MARKERS[v]))
            tbl.setCellWidget(r, 5, mk)

    @staticmethod
    def _paint_color_button(btn, color):
        if color:
            btn.setStyleSheet(f"background-color: {mpl.colors.to_hex(color)}; border: 1px solid #666;")
            btn.setToolTip(mpl.colors.to_hex(color))

    def _pick_color(self, key):
        cur = self._effective_styles.get(key, {}).get("color", "#1f77b4")
        c = QColorDialog.getColor(QColor(mpl.colors.to_hex(cur)), self, "Trace color")
        if c.isValid():
            self._set_override(key, "color", c.name())

    def _set_override(self, key, field, value):
        self.overrides.setdefault(key, {})[field] = value
        self.schedule_replot()

    def _set_all_visible(self, v):
        for t in self.traces:
            self.overrides.setdefault(t.key, {})["visible"] = v
        self._table_keys = []
        self.schedule_replot()

    def _reset_styles(self):
        self.overrides.clear()
        self._table_keys = []
        self.schedule_replot()

    # ------------------------------------------------------------ limits
    def _grab_limits(self):
        if not self.fig.axes or self._kind() == "polar":
            return
        ax = self.fig.axes[0]
        (x0, x1), (y0, y1) = ax.get_xlim(), ax.get_ylim()
        for e, v in ((self.xmin_edit, x0), (self.xmax_edit, x1),
                     (self.ymin_edit, y0), (self.ymax_edit, y1)):
            e.setText(f"{v:.6g}")
        self.schedule_replot()

    def _reset_limits(self):
        for e in (self.xmin_edit, self.xmax_edit, self.ymin_edit, self.ymax_edit):
            e.clear()
        self.schedule_replot()

    # ------------------------------------------------------------ export
    def _export_figure(self, target, fmt=None, dpi=None):
        """Render the figure using the Export settings (size, DPI, transparency).

        `target` is a path or a binary file object. The on-screen figure is
        restored afterwards.
        """
        old = self.fig.get_size_inches().copy()
        w, h = self.exp_w.value() or old[0], self.exp_h.value() or old[1]
        transparent = self.exp_transparent.isChecked()
        try:
            self.fig.set_size_inches(w, h)
            self.fig.savefig(target, format=fmt, dpi=dpi or self.dpi_spin.value(),
                             transparent=transparent,
                             facecolor=None if transparent else self.fig.get_facecolor())
        finally:
            self.fig.set_size_inches(old)
            self.canvas.resize(self.canvas.size())
            self.replot()

    def save_figure(self):
        start = self.settings.value("last_save_dir", os.path.expanduser("~"))
        path, _ = QFileDialog.getSaveFileName(
            self, "Save figure", os.path.join(start, "sparams.png"),
            "PNG (*.png);;PDF (*.pdf);;SVG (*.svg);;EPS (*.eps);;JPEG (*.jpg)")
        if not path:
            return
        self.settings.setValue("last_save_dir", os.path.dirname(path))
        try:
            self._export_figure(path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Save failed", str(exc))

    def export_csv(self):
        if not self.traces:
            QMessageBox.information(self, "Export", "Nothing plotted.")
            return
        start = self.settings.value("last_save_dir", os.path.expanduser("~"))
        path, _ = QFileDialog.getSaveFileName(self, "Export CSV",
                                              os.path.join(start, "sparams.csv"), "CSV (*.csv)")
        if not path:
            return
        self.settings.setValue("last_save_dir", os.path.dirname(path))
        visible = [t for t in self.traces if self._effective_styles.get(t.key, {}).get("visible", True)]
        unit = self._x_label(self._kind())
        try:
            D.export_traces_csv(path, visible, unit)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Export failed", str(exc))

    def figure_to_image(self, dpi=None) -> QImage:
        """Render the current plot to a QImage using the Export settings.

        The image's physical resolution is set to the DPI, so apps such as
        Word and PowerPoint paste it at the intended size in inches.
        """
        dpi = dpi or self.dpi_spin.value()
        buf = io.BytesIO()
        self._export_figure(buf, fmt="png", dpi=dpi)
        img = QImage.fromData(buf.getvalue(), "PNG")
        if img.isNull():
            raise RuntimeError("Could not render the figure to an image.")
        dpm = round(dpi / 0.0254)
        img.setDotsPerMeterX(dpm)
        img.setDotsPerMeterY(dpm)
        return img

    def copy_figure(self):
        """Copy the plot to the system clipboard as an image, ready to paste."""
        try:
            img = self.figure_to_image()
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Copy failed", str(exc))
            return
        QApplication.clipboard().setImage(img)
        dpi = self.dpi_spin.value()
        self.statusBar().showMessage(
            f"Plot copied to clipboard ({img.width()}×{img.height()} px, "
            f"{img.width() / dpi:.1f}×{img.height() / dpi:.1f} in at {dpi} DPI)", 5000)


def main(argv=None):
    argv = sys.argv if argv is None else argv
    app = QApplication(argv)
    app.setApplicationName("S-Parameter Plotter")
    win = MainWindow(files=[a for a in argv[1:] if not a.startswith("-")])
    win.show()
    return app.exec()
