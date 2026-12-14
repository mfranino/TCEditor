"""HillChart workspace: import SVG datasets and toggle groups or curves."""
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from qtpy import QtCore, QtWidgets

from hillchart_svg import import_svg
from hillchart_calibration import CalibrationDialog, TwoPointCalibration


class HillChartWorkspace(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.datasets = {}
        self.calibration = None
        self.calibration_dialog = None
        self.setObjectName("HillChartWorkspace")
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        layout.addWidget(splitter)
        sidebar = QtWidgets.QWidget()
        controls = QtWidgets.QVBoxLayout(sidebar)
        self.import_button = QtWidgets.QPushButton("Import SVG...")
        self.import_button.clicked.connect(self.choose_svg)
        controls.addWidget(self.import_button)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Bezier tolerance [SVG units]"))
        self.tolerance = QtWidgets.QDoubleSpinBox()
        self.tolerance.setDecimals(3)
        self.tolerance.setRange(0.001, 100.0)
        self.tolerance.setValue(0.25)
        row.addWidget(self.tolerance)
        controls.addLayout(row)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setHeaderLabels(["Datasets / Groups / Curves"])
        self.tree.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        controls.addWidget(self.tree, 1)
        self.calibrate_button = QtWidgets.QPushButton("Calibrate")
        self.calibrate_button.setEnabled(False)
        self.calibrate_button.clicked.connect(self.open_calibration)
        controls.addWidget(self.calibrate_button)
        self.summary = QtWidgets.QLabel("No SVG datasets loaded")
        self.summary.setWordWrap(True)
        controls.addWidget(self.summary)
        splitter.addWidget(sidebar)
        self.plot = pg.PlotWidget()
        self.plot.setBackground("w")
        self.plot.setLabel("bottom", "SVG X")
        self.plot.setLabel("left", "SVG Y")
        self.plot.setAspectLocked(True)
        self.plot.invertY(True)
        splitter.addWidget(self.plot)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([320, 900])
        self.plot.scene().sigMouseClicked.connect(self._calibration_click)
        self.tree.itemChanged.connect(self._visibility_changed)
        self.tree.itemSelectionChanged.connect(self._selection_changed)

    def choose_svg(self):
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, "Import hill chart SVG", "", "SVG files (*.svg);;All files (*.*)")
        if paths:
            self.load_svg_files(paths)

    def load_svg_files(self, paths):
        errors = []
        for filename in paths:
            key = str(Path(filename).resolve())
            if key in self.datasets:
                continue
            try:
                dataset = import_svg(key, self.tolerance.value())
                self._add_dataset(dataset)
                self.datasets[key] = dataset
            except Exception as exc:
                errors.append(f"{Path(filename).name}: {exc}")
        self.calibrate_button.setEnabled(bool(self.datasets))
        total_groups = sum(len(d.groups) for d in self.datasets.values())
        total_curves = sum(len(g.curves) for d in self.datasets.values() for g in d.groups)
        self.summary.setText(
            f"{len(self.datasets)} datasets | {total_groups} groups | {total_curves} curves")
        if self.datasets:
            self.plot.autoRange()
        if errors:
            QtWidgets.QMessageBox.warning(self, "SVG import errors", "\n".join(errors))

    def _add_dataset(self, dataset):
        # Build items and curves before publishing them in the tree.
        parent = QtWidgets.QTreeWidgetItem([dataset.name])
        parent.setToolTip(0, dataset.source_path)
        parent.setFlags(parent.flags() | QtCore.Qt.ItemIsUserCheckable | QtCore.Qt.ItemIsAutoTristate)
        pending = []
        for group in dataset.groups:
            node = QtWidgets.QTreeWidgetItem(parent, [f"{group.name} ({len(group.curves)})"])
            node.setFlags(node.flags() | QtCore.Qt.ItemIsUserCheckable | QtCore.Qt.ItemIsAutoTristate)
            for curve in group.curves:
                leaf = QtWidgets.QTreeWidgetItem(node, [curve.name])
                leaf.setFlags(leaf.flags() | QtCore.Qt.ItemIsUserCheckable)
                leaf.setCheckState(0, QtCore.Qt.Checked)
                leaf.setToolTip(0, f"{len(curve.points)} points | {curve.color}")
                points = self._display_points(curve.points)
                item = pg.PlotDataItem(
                    points[:, 0], points[:, 1],
                    pen=pg.mkPen(curve.color, width=1.5))
                leaf.curve = curve
                leaf.plot_item = item
                pending.append(item)
            node.setCheckState(0, QtCore.Qt.Checked)
        parent.setCheckState(0, QtCore.Qt.Checked)
        self.tree.blockSignals(True)
        added = []
        try:
            for item in pending:
                self.plot.addItem(item)
                added.append(item)
            self.tree.addTopLevelItem(parent)
            parent.setExpanded(True)
        except Exception:
            for item in added:
                self.plot.removeItem(item)
            raise
        finally:
            self.tree.blockSignals(False)

    def _visibility_changed(self, item, column):
        # Qt auto-tristate propagates group/file check states to their leaves.
        if hasattr(item, "plot_item"):
            item.plot_item.setVisible(item.checkState(0) == QtCore.Qt.Checked)

    def _selection_changed(self):
        selected = self.tree.selectedItems()
        chosen = selected[0] if selected else None
        iterator = QtWidgets.QTreeWidgetItemIterator(self.tree)
        while iterator.value():
            item = iterator.value()
            if hasattr(item, "plot_item"):
                active = item is chosen
                item.plot_item.setPen(pg.mkPen(item.curve.color, width=3 if active else 1.5))
                item.plot_item.setZValue(1 if active else 0)
            iterator += 1


    def _display_points(self, points):
        return points if self.calibration is None else self.calibration.transform(points)

    def open_calibration(self):
        if not self.datasets:
            return
        if self.calibration_dialog is not None:
            self.calibration_dialog.raise_()
            return
        dialog = CalibrationDialog(self, self.calibration)
        self.calibration_dialog = dialog
        self.import_button.setEnabled(False)
        self.marker = pg.ScatterPlotItem(size=12, symbol="+", pen=pg.mkPen("k", width=2))
        self.marker.setZValue(100)
        self.plot.addItem(self.marker, ignoreBounds=True)
        dialog.points_changed.connect(self._show_calibration_points)
        dialog.applied.connect(self._apply_calibration)
        dialog.finished.connect(self._close_calibration)
        self._show_calibration_points()
        dialog.show()

    def _calibration_click(self, event):
        dialog = self.calibration_dialog
        if dialog is None or dialog.pick_index is None or event.button() != QtCore.Qt.LeftButton:
            return
        view = self.plot.getViewBox()
        if not view.sceneBoundingRect().contains(event.scenePos()):
            return
        p = view.mapSceneToView(event.scenePos())
        point = np.array([p.x(), p.y()])
        if self.calibration is not None:
            point = self.calibration.inverse(point)
        dialog.set_point(point)
        event.accept()

    def _show_calibration_points(self):
        dialog = self.calibration_dialog
        if dialog is None:
            return
        points = [p for p in dialog.points if p is not None]
        if points:
            xy = self._display_points(np.asarray(points))
            self.marker.setData(x=xy[:, 0], y=xy[:, 1])
        else:
            self.marker.setData([], [])

    def _apply_calibration(self, calibration):
        self.calibration = calibration
        iterator = QtWidgets.QTreeWidgetItemIterator(self.tree)
        while iterator.value():
            item = iterator.value()
            if hasattr(item, "plot_item"):
                points = self._display_points(item.curve.points)
                item.plot_item.setData(points[:, 0], points[:, 1])
            iterator += 1
        self.plot.setAspectLocked(False)
        self.plot.invertY(False)
        self.plot.setLabel("bottom", "N11")
        self.plot.setLabel("left", "Q11")
        self.plot.autoRange()

    def _close_calibration(self, result):
        self.plot.removeItem(self.marker)
        self.marker = None
        dialog = self.calibration_dialog
        self.calibration_dialog = None
        self.import_button.setEnabled(True)
        dialog.deleteLater()
