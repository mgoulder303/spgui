"""Headless smoke test: open the window, load example files, draw every plot.

Run with:  uv run python tests/smoke_test.py
Uses Qt's "offscreen" platform, so it works without a display (e.g. in CI).
"""
import io
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from PySide6.QtWidgets import QApplication  # noqa: E402

from spgui import data as D  # noqa: E402
from spgui.app import SKRF_DATA, MainWindow  # noqa: E402


def main() -> int:
    files = [os.path.join(SKRF_DATA, n) for n in ("ring slot.s2p", "tee.s3p", "delay_short.s1p")]
    app = QApplication([])
    w = MainWindow(files)
    w.resize(1200, 800)
    w.show()
    app.processEvents()
    assert [n.nports for n in w.networks] == [2, 3, 1], "files did not load"

    failures = []
    for rep in ("S", "Z", "Y"):
        w.rep_combo.setCurrentText(rep)
        for pt in D.PLOT_TYPES:
            w.type_combo.setCurrentText(pt)
            for layout in range(3):
                w.layout_combo.setCurrentIndex(layout)
                w.replot()
                if "Plot error" in w.status_label.text() or not w.traces:
                    failures.append(f"{rep} / {pt} / layout {layout}: {w.status_label.text()}")

    # markers, CSV export and figure rendering
    w.rep_combo.setCurrentText("S")
    w.type_combo.setCurrentText("Magnitude (dB)")
    w.layout_combo.setCurrentIndex(0)
    w.marker_x_edit.setText("80, 90")
    w._add_markers_from_edit()
    w.replot()
    if w.marker_table.rowCount() == 0:
        failures.append("markers: no rows")
    buf = io.BytesIO()
    w.fig.savefig(buf, format="png")
    if buf.tell() < 1000:
        failures.append("figure render produced no image")
    img = w.figure_to_image(dpi=72)
    if img.isNull():
        failures.append("figure_to_image returned an empty image")

    for f in failures:
        print("FAIL:", f)
    print(f"{'FAILED' if failures else 'OK'}: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
