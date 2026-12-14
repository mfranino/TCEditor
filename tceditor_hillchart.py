"""HillChart workspace: import SVG datasets and toggle groups or curves."""
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from qtpy import QtCore, QtWidgets

from hillchart_svg import import_svg
from hillchart_3d import HillChart3DView
from hillchart_project import encode_dataset, save_project, load_project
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
        self.splitter = splitter
        self.project_path = None
        layout.addWidget(splitter)
        sidebar = QtWidgets.QWidget()
        controls = QtWidgets.QVBoxLayout(sidebar)
        self.import_button = QtWidgets.QPushButton("Import SVG...")
        self.import_button.clicked.connect(self.choose_svg)
        project_row = QtWidgets.QHBoxLayout()
        self.open_project_button = QtWidgets.QPushButton("Open Project...")
        self.save_project_button = QtWidgets.QPushButton("Save Project...")
        self.open_project_button.clicked.connect(self.open_project)
        self.save_project_button.clicked.connect(self.save_project)
        project_row.addWidget(self.open_project_button)
        project_row.addWidget(self.save_project_button)
        controls.addLayout(project_row)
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
        self.tree.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._tree_context_menu)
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
        plot_panel = QtWidgets.QWidget()
        plot_layout = QtWidgets.QVBoxLayout(plot_panel)
        plot_layout.setContentsMargins(0, 0, 0, 0)
        toolbar = QtWidgets.QHBoxLayout()
        self.view_toggle = QtWidgets.QPushButton("3D View")
        self.view_toggle.clicked.connect(self._toggle_view)
        toolbar.addWidget(self.view_toggle)
        toolbar.addStretch()
        plot_layout.addLayout(toolbar)
        self.group_panel = QtWidgets.QWidget()
        self.group_layout = QtWidgets.QVBoxLayout(self.group_panel)
        self.group_layout.setContentsMargins(4, 0, 4, 0)
        self.group_panel.hide()
        plot_layout.addWidget(self.group_panel)
        self.group_buttons = QtWidgets.QButtonGroup(self)
        self.group_buttons.setExclusive(True)
        self.group_buttons.buttonClicked.connect(self._group_3d_clicked)
        self.group_checks = {}
        self.group_3d_key = None
        self.plot_stack = QtWidgets.QStackedWidget()
        self.plot_stack.addWidget(self.plot)
        self.view_3d = HillChart3DView()
        self.plot_stack.addWidget(self.view_3d)
        plot_layout.addWidget(self.plot_stack, 1)
        self.view_3d_status = QtWidgets.QLabel()
        self.view_3d_status.setWordWrap(True)
        self.view_3d_status.hide()
        plot_layout.addWidget(self.view_3d_status)
        splitter.addWidget(plot_panel)
        self.data_table = QtWidgets.QTableWidget(0, 4)
        self.data_table.setObjectName("HillChartDataTable")
        self.data_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.data_table.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.data_table.setAlternatingRowColors(True)
        self.data_table.setHorizontalHeaderLabels(["Parameter", "Row", "SVG X", "SVG Y"])
        self.data_table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Interactive)
        splitter.addWidget(self.data_table)
        splitter.setStretchFactor(2, 0)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([320, 900, 330])
        self.plot.scene().sigMouseClicked.connect(self._calibration_click)
        self.plot.scene().sigMouseMoved.connect(self._calibration_hover)
        self.plot.viewport().installEventFilter(self)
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
        self._update_summary()
        self._refresh_data_table()
        self._rebuild_3d_groups()
        if self.datasets:
            self.plot.autoRange()
        if errors:
            QtWidgets.QMessageBox.warning(self, "SVG import errors", "\n".join(errors))

    def _update_summary(self):
        self.calibrate_button.setEnabled(bool(self.datasets))
        total_groups = sum(len(d.groups) for d in self.datasets.values())
        total_curves = sum(len(g.curves) for d in self.datasets.values() for g in d.groups)
        self.summary.setText(
            f"{len(self.datasets)} datasets | {total_groups} groups | {total_curves} curves")

    def _add_dataset(self, dataset):
        # Build items and curves before publishing them in the tree.
        parent = QtWidgets.QTreeWidgetItem([dataset.name])
        parent.setToolTip(0, dataset.source_path)
        parent.setFlags(parent.flags() | QtCore.Qt.ItemIsUserCheckable | QtCore.Qt.ItemIsAutoTristate)
        pending = []
        for group in dataset.groups:
            node = QtWidgets.QTreeWidgetItem(parent, [f"{group.name} ({len(group.curves)})"])
            node.group = group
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

    def _tree_context_menu(self, position):
        item = self.tree.itemAt(position)
        if item is None or not (hasattr(item, "curve") or hasattr(item, "group")):
            return
        menu = QtWidgets.QMenu(self.tree)
        rename = menu.addAction("Rename")
        if menu.exec(self.tree.viewport().mapToGlobal(position)) == rename:
            self._rename_tree_item(item)

    def _rename_tree_item(self, item):
        is_curve = hasattr(item, "curve")
        model = item.curve if is_curve else item.group
        name, accepted = QtWidgets.QInputDialog.getText(
            self, "Rename curve" if is_curve else "Rename group",
            "Name:", QtWidgets.QLineEdit.Normal, model.name)
        if not accepted:
            return
        name = name.strip()
        if not name or name == model.name:
            return
        model.name = name
        if is_curve:
            model.value = self._numeric_line_name(name)
            model.quantity = item.parent().group.name if model.value is not None else None
        else:
            for curve in model.curves:
                if curve.value is not None:
                    curve.quantity = name
        # A display name is not an identifier; retain the original SVG IDs.
        previous = self.tree.blockSignals(True)
        try:
            item.setText(0, name if is_curve else f"{name} ({len(model.curves)})")
        finally:
            self.tree.blockSignals(previous)
        self._refresh_data_table()
        self._rebuild_3d_groups()

    def _visibility_changed(self, item, column):
        # Qt auto-tristate propagates group/file check states to their leaves.
        if hasattr(item, "plot_item"):
            item.plot_item.setVisible(item.checkState(0) == QtCore.Qt.Checked)
            if self.calibration_dialog is not None:
                self.snap_marker.setData([], [])
            self._refresh_3d()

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
        self._refresh_data_table()

    @staticmethod
    def _numeric_line_name(name):
        try:
            value = float(name.strip().replace(',', '.'))
        except (ValueError, TypeError):
            return None
        return value if np.isfinite(value) else None

    def _refresh_data_table(self):
        if not hasattr(self, 'data_table'):
            return
        selected = self.tree.selectedItems()
        # A selected line limits the table to that line; a group or dataset
        # includes its descendants. No selection shows all assigned curves.
        scope = selected[0] if selected else None
        entries = []
        parameters = []
        for address, item in self._tree_nodes():
            if not hasattr(item, 'curve'):
                continue
            if scope is not None and scope not in (item, item.parent(), item.parent().parent()):
                continue
            curve = item.curve
            value = self._numeric_line_name(curve.name)
            if value is None or curve.value is None:
                continue
            parameter = item.parent().group.name
            if parameter not in parameters:
                parameters.append(parameter)
            entries.append((parameter, value, self._display_points(curve.points)))
        axes = ['SVG X', 'SVG Y'] if self.calibration is None else ['N11', 'Q11']
        headers = (parameters or ['Parameter']) + ['Row'] + axes
        table = self.data_table
        table.setUpdatesEnabled(False)
        try:
            table.clearContents()
            table.setColumnCount(len(headers))
            table.setHorizontalHeaderLabels(headers)
            table.setRowCount(sum(len(points) for _, _, points in entries))
            row = 0
            for parameter, value, points in entries:
                col = parameters.index(parameter)
                for index, (x, y) in enumerate(points, 1):
                    for j, v in ((col, value), (len(parameters), index),
                                 (len(parameters)+1, x), (len(parameters)+2, y)):
                        cell = QtWidgets.QTableWidgetItem(str(v) if j == len(parameters) else format(v, '.12g'))
                        cell.setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
                        table.setItem(row, j, cell)
                    row += 1
        finally:
            table.setUpdatesEnabled(True)

    def _display_points(self, points):
        return points if self.calibration is None else self.calibration.transform(points)

    def open_calibration(self):
        if not self.datasets:
            return
        if self.calibration_dialog is not None:
            self.calibration_dialog.raise_()
            return
        self._set_view_mode(False)
        self.view_toggle.setEnabled(False)
        dialog = CalibrationDialog(self, self.calibration)
        self.calibration_dialog = dialog
        self.import_button.setEnabled(False)
        self.open_project_button.setEnabled(False)
        self.save_project_button.setEnabled(False)
        self.marker = pg.ScatterPlotItem(size=12, symbol="+", pen=pg.mkPen("k", width=2))
        self.marker.setZValue(100)
        self.plot.addItem(self.marker, ignoreBounds=True)
        self.snap_marker = pg.ScatterPlotItem(
            size=13, symbol="o", pen=pg.mkPen("#0078d4", width=2),
            brush=pg.mkBrush(0, 0, 0, 0))
        self.snap_marker.setZValue(101)
        self.plot.addItem(self.snap_marker, ignoreBounds=True)
        dialog.points_changed.connect(self._show_calibration_points)
        dialog.applied.connect(self._apply_calibration)
        dialog.finished.connect(self._close_calibration)
        self._show_calibration_points()
        dialog.show()

    SNAP_RADIUS_PX = 12

    def _nearest_visible_point(self, scene_pos):
        """Return the original vertex nearest to the cursor in screen pixels."""
        view = self.plot.getViewBox()
        if not view.sceneBoundingRect().contains(scene_pos):
            return None
        # Map from plot coordinates to viewport pixels, including axis scaling,
        # zoom, inversion and the graphics view transform.
        transform = view.childGroup.deviceTransform(self.plot.viewportTransform())
        cursor = self.plot.viewportTransform().map(scene_pos)
        best = None
        best_d2 = self.SNAP_RADIUS_PX ** 2
        iterator = QtWidgets.QTreeWidgetItemIterator(self.tree)
        while iterator.value():
            item = iterator.value()
            if hasattr(item, "plot_item") and item.plot_item.isVisible():
                raw = item.curve.points
                xy = self._display_points(raw)
                if len(xy):
                    px = transform.m11()*xy[:, 0] + transform.m21()*xy[:, 1] + transform.dx()
                    py = transform.m12()*xy[:, 0] + transform.m22()*xy[:, 1] + transform.dy()
                    d2 = (px-cursor.x())**2 + (py-cursor.y())**2
                    # Exclude vertices outside the visible plotting area.
                    bounds = view.viewRange()
                    inside = ((xy[:, 0] >= bounds[0][0]) & (xy[:, 0] <= bounds[0][1]) &
                              (xy[:, 1] >= bounds[1][0]) & (xy[:, 1] <= bounds[1][1]))
                    d2 = np.where(inside & np.isfinite(d2), d2, np.inf)
                    index = int(np.argmin(d2))
                    if d2[index] <= best_d2:
                        best_d2 = d2[index]
                        best = raw[index].copy()
            iterator += 1
        return best

    def _calibration_hover(self, scene_pos):
        dialog = self.calibration_dialog
        if dialog is None:
            return
        point = None if dialog.pick_index is None else self._nearest_visible_point(scene_pos)
        if point is None:
            self.snap_marker.setData([], [])
        else:
            xy = self._display_points(point)
            self.snap_marker.setData(x=[xy[0]], y=[xy[1]])

    def eventFilter(self, watched, event):
        if hasattr(self, "plot") and watched is self.plot.viewport() and event.type() == QtCore.QEvent.Leave:
            if self.calibration_dialog is not None:
                self.snap_marker.setData([], [])
        return super().eventFilter(watched, event)

    def _calibration_click(self, event):
        dialog = self.calibration_dialog
        if dialog is None or dialog.pick_index is None or event.button() != QtCore.Qt.LeftButton:
            return
        view = self.plot.getViewBox()
        if not view.sceneBoundingRect().contains(event.scenePos()):
            return
        point = self._nearest_visible_point(event.scenePos())
        event.accept()
        if point is None:
            dialog.status.setText("Move within 12 pixels of a visible curve point and click again.")
            return
        self.snap_marker.setData([], [])
        dialog.set_point(point)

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
        self._refresh_data_table()
        self._refresh_3d()

    def _close_calibration(self, result):
        self.plot.removeItem(self.snap_marker)
        self.snap_marker = None
        self.plot.removeItem(self.marker)
        self.marker = None
        dialog = self.calibration_dialog
        self.calibration_dialog = None
        self.import_button.setEnabled(True)
        self.open_project_button.setEnabled(True)
        self.save_project_button.setEnabled(True)
        self.view_toggle.setEnabled(True)
        dialog.deleteLater()


    def _toggle_view(self):
        self._set_view_mode(self.plot_stack.currentIndex() == 0)

    def _set_view_mode(self, use_3d):
        self.plot_stack.setCurrentIndex(1 if use_3d else 0)
        self.view_toggle.setText("2D View" if use_3d else "3D View")
        self.group_panel.setVisible(use_3d)
        self.view_3d_status.setVisible(use_3d)
        if use_3d:
            self._rebuild_3d_groups()

    def _rebuild_3d_groups(self):
        for button in list(self.group_checks.values()):
            self.group_buttons.removeButton(button)
            self.group_layout.removeWidget(button)
            button.deleteLater()
        self.group_checks.clear()
        for address, node in self._tree_nodes():
            if not hasattr(node, "group"):
                continue
            key = address
            label = f"{node.parent().text(0)} / {node.group.name}"
            check = QtWidgets.QCheckBox(label)
            self.group_buttons.addButton(check)
            self.group_layout.addWidget(check)
            self.group_checks[key] = check
        if self.group_3d_key not in self.group_checks:
            self.group_3d_key = None
        if self.group_3d_key is not None:
            self.group_checks[self.group_3d_key].setChecked(True)
        self._refresh_3d()

    def _group_3d_clicked(self, button):
        self.group_3d_key = next((key for key, check in self.group_checks.items()
                                  if check is button), None)
        self._refresh_3d(reset_camera=True)

    def _refresh_3d(self, reset_camera=False):
        if not hasattr(self, "plot_stack") or self.plot_stack.currentIndex() != 1:
            return
        group = next((node for address, node in self._tree_nodes()
                      if address == self.group_3d_key and hasattr(node, "group")), None)
        curves = []
        if group is not None:
            for i in range(group.childCount()):
                leaf = group.child(i)
                curve = leaf.curve
                value = self._numeric_line_name(curve.name)
                if value is None or curve.value is None or leaf.checkState(0) != QtCore.Qt.Checked:
                    continue
                xy = self._display_points(curve.points)
                xyz = np.column_stack((xy, np.full(len(xy), value)))
                if len(xyz) >= 2 and np.isfinite(xyz).all():
                    curves.append((xyz, curve.color))
        axes = ("SVG X", "SVG Y") if self.calibration is None else ("N11", "Q11")
        self.view_3d.set_curves(curves, (*axes, group.group.name if group is not None else "Parameter"),
                                reset_camera=reset_camera)
        if group is None:
            message = "Select one group above to display its 3D curves."
        elif not curves:
            message = "No visible curves with assigned numeric values in this group."
        else:
            message = f"{group.group.name}: {len(curves)} curves | Z = line value"
        self.view_3d_status.setText(message)

    def _tree_nodes(self):
        """Stable positional addresses within the serialized dataset order."""
        for i in range(self.tree.topLevelItemCount()):
            root = self.tree.topLevelItem(i)
            yield (i,), root
            for j in range(root.childCount()):
                group = root.child(j)
                yield (i, j), group
                for k in range(group.childCount()):
                    yield (i, j, k), group.child(k)

    def _project_payload(self):
        view = self.plot.getViewBox()
        return {
            "datasets": [encode_dataset(d) for d in self.datasets.values()],
            "view_3d": self.plot_stack.currentIndex() == 1,
            "group_3d": list(self.group_3d_key) if self.group_3d_key is not None else None,
            "characteristic": self.window().characteristic_project_payload(),
            "calibration": None if self.calibration is None else {
                "source": self.calibration.source.tolist(),
                "target": self.calibration.target.tolist()},
            "tolerance": self.tolerance.value(),
            "splitter_sizes": self.splitter.sizes(),
            "view_range": view.viewRange(),
            "aspect_locked": view.state["aspectLocked"],
            "invert_x": view.state["xInverted"],
            "invert_y": view.state["yInverted"],
            "auto_range": view.autoRangeEnabled(),
            "tree": [{"path": list(address),
                      "expanded": node.isExpanded(),
                      "selected": node.isSelected(),
                      "visible": node.checkState(0) == QtCore.Qt.Checked}
                     for address, node in self._tree_nodes()]
        }

    def save_project(self):
        if self.calibration_dialog is not None:
            return
        filename, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Save TCEditor project", self.project_path or "TCEditor.hcp",
            "TCEditor projects (*.hcp);;All files (*.*)")
        if not filename:
            return
        if not filename.lower().endswith(".hcp"):
            filename += ".hcp"
        try:
            save_project(filename, self._project_payload())
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Save project failed", str(exc))
            return
        self.project_path = filename
        self.window().statusBar().showMessage(f"TCEditor project saved: {filename}", 5000)

    def _validate_project(self, data, datasets):
        cal = data["calibration"]
        calibration = None if cal is None else TwoPointCalibration(cal["source"], cal["target"])
        tolerance = float(data["tolerance"])
        if not np.isfinite(tolerance) or not self.tolerance.minimum() <= tolerance <= self.tolerance.maximum():
            raise ValueError("Invalid import tolerance")
        ranges = np.asarray(data["view_range"], dtype=float)
        if ranges.shape != (2, 2) or not np.isfinite(ranges).all() or np.any(ranges[:, 1] <= ranges[:, 0]):
            raise ValueError("Invalid plot range")
        sizes = data["splitter_sizes"]
        if len(sizes) not in (2, 3) or any(type(s) is not int or s < 0 for s in sizes):
            raise ValueError("Invalid splitter sizes")
        aspect = data["aspect_locked"]
        if aspect is not False and (not isinstance(aspect, (int, float)) or not np.isfinite(aspect) or aspect <= 0):
            raise ValueError("Invalid plot aspect ratio")
        for key in ("invert_x", "invert_y"):
            if type(data[key]) is not bool:
                raise ValueError("Invalid axis orientation")
        auto = data["auto_range"]
        if len(auto) != 2 or any(not isinstance(a, (bool, float, int)) or not np.isfinite(a) or not 0 <= a <= 1 for a in auto):
            raise ValueError("Invalid auto-range settings")
        expected = set()
        for i, d in enumerate(datasets):
            expected.add((i,))
            for j, g in enumerate(d.groups):
                expected.add((i, j))
                for k, curve in enumerate(g.curves):
                    expected.add((i, j, k))
                    pg.mkPen(curve.color)
                    if calibration is not None and not np.isfinite(calibration.transform(curve.points)).all():
                        raise ValueError("Non-finite calibrated curve")
        states = {}
        for state in data["tree"]:
            address = tuple(state["path"])
            if address in states or address not in expected:
                raise ValueError("Invalid tree address")
            if any(type(state[key]) is not bool for key in ("visible", "expanded", "selected")):
                raise ValueError("Invalid tree state")
            states[address] = state
        if set(states) != expected or sum(s["selected"] for s in states.values()) > 1:
            raise ValueError("Incomplete or invalid tree state")
        return calibration, states

    def _restore_project(self, data, datasets):
        calibration, states = self._validate_project(data, datasets)
        self._set_view_mode(False)
        self.tree.clear()
        self.plot.clear()
        self.datasets.clear()
        self.calibration = calibration
        self.tolerance.setValue(float(data["tolerance"]))
        for dataset in datasets:
            self._add_dataset(dataset)
            self.datasets[dataset.source_path] = dataset
        self.tree.blockSignals(True)
        try:
            for address, node in self._tree_nodes():
                state = states[address]
                if hasattr(node, "plot_item"):
                    node.setCheckState(0, QtCore.Qt.Checked if state["visible"] else QtCore.Qt.Unchecked)
                    node.plot_item.setVisible(state["visible"])
                node.setExpanded(state["expanded"])
                node.setSelected(state["selected"])
                if state["selected"]:
                    self.tree.setCurrentItem(node)
        finally:
            self.tree.blockSignals(False)
        self._selection_changed()
        self._update_summary()
        sizes = data["splitter_sizes"]
        self.splitter.setSizes(sizes if len(sizes) == 3 else [*sizes, 330])
        view = self.plot.getViewBox()
        self.plot.setLabel("bottom", "SVG X" if calibration is None else "N11")
        self.plot.setLabel("left", "SVG Y" if calibration is None else "Q11")
        view.invertX(data["invert_x"])
        view.invertY(data["invert_y"])
        aspect = data["aspect_locked"]
        view.setAspectLocked(aspect is not False, ratio=aspect if aspect else 1)
        view.setRange(xRange=data["view_range"][0], yRange=data["view_range"][1], padding=0)
        view.enableAutoRange(x=data["auto_range"][0], y=data["auto_range"][1])
        key = data.get("group_3d")
        self.group_3d_key = tuple(key) if key is not None else None
        self._rebuild_3d_groups()
        self._set_view_mode(bool(data.get("view_3d", False)))

    def open_project(self):
        if self.calibration_dialog is not None:
            return
        filename, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Open TCEditor project", self.project_path or "",
            "TCEditor projects (*.hcp);;All files (*.*)")
        if not filename:
            return
        try:
            data, datasets = load_project(filename)
            self._validate_project(data, datasets)
            if "characteristic" in data:
                self.window().validate_characteristic_project(data["characteristic"])
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Open project failed", str(exc))
            return
        owner = self.window()
        if (self.datasets or owner.files or owner.vis_files) and QtWidgets.QMessageBox.question(
                self, "Replace project workspace",
                "Opening this project replaces the saved workspaces. Continue?",
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                QtWidgets.QMessageBox.No) != QtWidgets.QMessageBox.Yes:
            return
        backup, previous = self._project_payload(), list(self.datasets.values())
        try:
            self._restore_project(data, datasets)
            if "characteristic" in data:
                owner.restore_characteristic_project(data["characteristic"])
        except Exception as exc:
            try:
                self._restore_project(backup, previous)
                if "characteristic" in data:
                    owner.restore_characteristic_project(backup["characteristic"])
            except Exception as rollback:
                QtWidgets.QMessageBox.critical(self, "Restore failed", f"{exc}\nRollback: {rollback}")
                return
            QtWidgets.QMessageBox.warning(self, "Open project failed", str(exc))
            return
        self.project_path = filename
        self.window().statusBar().showMessage(f"TCEditor project opened: {filename}", 5000)
