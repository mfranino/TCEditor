"""HillChart workspace: import SVG datasets and toggle groups or curves."""
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from qtpy import QtCore, QtGui, QtWidgets

from hillchart_svg import import_svg, HillChartCurve
from hillchart_3d import HillChart3DView
from hillchart_project import encode_dataset, save_project, load_project
from hillchart_calibration import CalibrationDialog, TwoPointCalibration


def validate_prototype(data):
    if data is None:
        return None
    d, n = float(data["D"]), float(data["n"])
    c = np.asarray(data["a0_coefficients"], dtype=float)
    if not np.isfinite([d, n]).all() or d <= 0 or n <= 0:
        raise ValueError("Diameter and speed must be positive finite numbers.")
    if c.ndim != 1 or not c.size or not np.isfinite(c).all():
        raise ValueError("Enter finite polynomial coefficients, starting with c0.")
    result = {"D": d, "n": n, "a0_coefficients": c.tolist()}
    keys = ("H_min", "H_max", "Q_min", "Q_max")
    values = [data.get(key) for key in keys]
    if all(v is None or (isinstance(v, str) and not v.strip()) for v in values):
        return result
    if any(v is None or (isinstance(v, str) and not v.strip()) for v in values):
        raise ValueError("Enter all four operating limits or leave all blank.")
    hmin, hmax, qmin, qmax = map(float, values)
    if not np.isfinite([hmin, hmax, qmin, qmax]).all():
        raise ValueError("Operating limits must be finite.")
    if not 0 <= hmin < hmax or not qmin < qmax:
        raise ValueError("Require 0 <= H min < H max and Q min < Q max.")
    result.update(zip(keys, (hmin, hmax, qmin, qmax)))
    return result


class PrototypeDialog(QtWidgets.QDialog):
    def __init__(self, parent, data):
        super().__init__(parent)
        self.setWindowTitle("Prototype data")
        self.data = data
        layout = QtWidgets.QFormLayout(self)
        self.diameter = QtWidgets.QLineEdit()
        self.speed = QtWidgets.QLineEdit()
        self.coefficients = QtWidgets.QPlainTextEdit()
        self.coefficients.setPlaceholderText("c0\nc1\nc2\n...")
        self.coefficients.setMaximumHeight(150)
        layout.addRow("Reference diameter [m]", self.diameter)
        layout.addRow("Rotational speed [rpm]", self.speed)
        self.limit_fields = {}
        for key, label in (("H_min", "Minimum net head [m]"),
                           ("H_max", "Maximum net head [m]"),
                           ("Q_min", "Minimum discharge [m³/s]"),
                           ("Q_max", "Maximum discharge [m³/s]")):
            field = QtWidgets.QLineEdit()
            field.setPlaceholderText("Optional")
            if data is not None and key in data:
                field.setText(str(data[key]))
            self.limit_fields[key] = field
            layout.addRow(label, field)
        layout.addRow(QtWidgets.QLabel("a0 prototype [mm] = c0 + c1*a0 model + c2*a0 model² + ..."))
        layout.addRow("Coefficients (one per line, c0 first)", self.coefficients)
        self.preview_input = QtWidgets.QLineEdit()
        self.preview = QtWidgets.QLabel("—")
        layout.addRow("Model a0 [mm] (optional preview)", self.preview_input)
        layout.addRow("Prototype a0 [mm]", self.preview)
        self.coefficients.textChanged.connect(self.update_preview)
        self.preview_input.textChanged.connect(self.update_preview)
        if data is not None:
            self.diameter.setText(str(data["D"]))
            self.speed.setText(str(data["n"]))
            self.coefficients.setPlainText("\n".join(map(str, data["a0_coefficients"])))
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def read_coefficients(self):
        return [float(v) for v in self.coefficients.toPlainText().split()]

    def update_preview(self):
        try:
            c = self.read_coefficients()
            x = float(self.preview_input.text())
            y = np.polynomial.polynomial.polyval(x, c)
            self.preview.setText(format(y, ".12g") if np.isfinite(y) else "—")
        except (ValueError, IndexError):
            self.preview.setText("—")

    def save(self):
        try:
            self.data = validate_prototype({"D": self.diameter.text(), "n": self.speed.text(),
                                            "a0_coefficients": self.read_coefficients(),
                                            **{key: field.text() for key, field in self.limit_fields.items()}})
        except (ValueError, TypeError) as exc:
            QtWidgets.QMessageBox.warning(self, "Invalid prototype data", str(exc))
            return
        self.accept()


class HillChartWorkspace(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.datasets = {}
        self.calibration = None
        self.prototype_data = None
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
        self.group_by_color = QtWidgets.QCheckBox("Group paths by color")
        self.group_by_color.setToolTip("Apply to new SVG imports; existing datasets are unchanged.")
        controls.addWidget(self.group_by_color)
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
        self.tree.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.tree.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._tree_context_menu)
        self.merge_shortcut = QtWidgets.QShortcut(QtGui.QKeySequence("Ctrl+M"), self.tree)
        self.merge_shortcut.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
        self.merge_shortcut.activated.connect(self._merge_selected_paths)
        controls.addWidget(self.tree, 1)
        self.calibrate_button = QtWidgets.QPushButton("Calibrate")
        self.calibrate_button.setEnabled(False)
        self.calibrate_button.clicked.connect(self.open_calibration)
        controls.addWidget(self.calibrate_button)
        self.prototype_button = QtWidgets.QPushButton("Prototype data")
        self.prototype_button.clicked.connect(self.open_prototype_data)
        controls.addWidget(self.prototype_button)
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
        self._create_operating_envelope()
        plot_panel = QtWidgets.QWidget()
        plot_layout = QtWidgets.QVBoxLayout(plot_panel)
        plot_layout.setContentsMargins(0, 0, 0, 0)
        toolbar = QtWidgets.QHBoxLayout()
        self.view_toggle = QtWidgets.QPushButton("3D View")
        self.view_toggle.clicked.connect(self._toggle_view)
        toolbar.addWidget(self.view_toggle)
        self.prototype_check = QtWidgets.QCheckBox("Prototype")
        self.prototype_check.toggled.connect(self._prototype_changed)
        toolbar.addWidget(self.prototype_check)
        toolbar.addStretch()
        plot_layout.addLayout(toolbar)
        self.prototype_note = QtWidgets.QLabel()
        self.prototype_note.setWordWrap(True)
        self.prototype_note.hide()
        plot_layout.addWidget(self.prototype_note)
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
                dataset = import_svg(key, self.tolerance.value(),
                                     group_by_color=self.group_by_color.isChecked())
                self._add_dataset(dataset)
                self.datasets[key] = dataset
            except Exception as exc:
                errors.append(f"{Path(filename).name}: {exc}")
        self._update_summary()
        self._prototype_changed()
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
        if not item.isSelected():
            self.tree.clearSelection()
            item.setSelected(True)
        selected = self.tree.selectedItems()
        rename = menu.addAction("Rename")
        rename.setEnabled(len(selected) == 1)
        merge = menu.addAction("Merge")
        merge.setShortcut(QtGui.QKeySequence("Ctrl+M"))
        merge.setEnabled(self.calibration_dialog is None and self._can_merge(selected))
        delete = menu.addAction("Delete")
        delete.setEnabled(self.calibration_dialog is None and len(selected) == 1)
        action = menu.exec(self.tree.viewport().mapToGlobal(position))
        if action == rename:
            self._rename_tree_item(item)
        elif action == delete:
            self._delete_tree_item(item)
        elif action == merge:
            self._merge_tree_items(selected)

    @staticmethod
    def _can_merge(items):
        return (len(items) >= 2 and all(hasattr(item, "curve") for item in items)
                and all(item.parent() is items[0].parent() for item in items)
                and all(not item.curve.closed for item in items))

    @staticmethod
    def _join_paths(paths):
        """Join closest endpoints, reversing segments when necessary."""
        chains = [np.asarray(p, dtype=float).copy() for p in paths]
        max_gap = 0.0
        while len(chains) > 1:
            best = None
            for i, a in enumerate(chains):
                for j in range(i + 1, len(chains)):
                    b = chains[j]
                    for reverse_a in (False, True):
                        for reverse_b in (False, True):
                            gap = float(np.linalg.norm(a[0 if reverse_a else -1] -
                                                       b[-1 if reverse_b else 0]))
                            candidate = (gap, i, j, reverse_a, reverse_b)
                            if best is None or candidate < best:
                                best = candidate
            gap, i, j, ra, rb = best
            a, b = chains[i], chains[j]
            a = a[::-1] if ra else a
            b = b[::-1] if rb else b
            chains[i] = np.concatenate((a, b[1:] if gap == 0 else b))
            del chains[j]
            max_gap = max(max_gap, gap)
        return chains[0], max_gap

    def _merge_selected_paths(self):
        self._merge_tree_items(self.tree.selectedItems())

    def _merge_tree_items(self, items):
        if self.calibration_dialog is not None or not self._can_merge(items):
            return
        group_node = items[0].parent()
        group = group_node.group
        items = sorted(items, key=group_node.indexOfChild)
        indices = [group_node.indexOfChild(item) for item in items]
        first = items[0].curve
        points, gap = self._join_paths([item.curve.points for item in items])
        default_name = first.name if all(item.curve.name == first.name for item in items) else "Merged path"
        name, accepted = QtWidgets.QInputDialog.getText(
            self, "Merge paths", "Name of merged path:", QtWidgets.QLineEdit.Normal, default_name)
        if not accepted or not name.strip():
            return
        name = name.strip()
        if gap > self.tolerance.value():
            if QtWidgets.QMessageBox.question(
                    self, "Merge paths",
                    f"Largest endpoint gap: {gap:.6g} SVG units. "
                    "Connect gaps with straight lines?",
                    QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                    QtWidgets.QMessageBox.No) != QtWidgets.QMessageBox.Yes:
                return
        existing_ids = {node.curve.id for _, node in self._tree_nodes() if hasattr(node, "curve")}
        base = first.id + "-merged"
        cid, suffix = base, 2
        while cid in existing_ids:
            cid = f"{base}-{suffix}"
            suffix += 1
        value = self._numeric_line_name(name)
        curve = HillChartCurve(cid, name, group.id, first.color, points,
                               bool(np.array_equal(points[0], points[-1])),
                               group.name if value is not None else None, value)
        xy = self._display_points(points)
        plot_item = pg.PlotDataItem(xy[:, 0], xy[:, 1],
                                   pen=pg.mkPen(curve.color, width=1.5), connect="finite")
        leaf = QtWidgets.QTreeWidgetItem([name])
        leaf.curve, leaf.plot_item = curve, plot_item
        leaf.setFlags(leaf.flags() | QtCore.Qt.ItemIsUserCheckable)
        visible = any(item.checkState(0) == QtCore.Qt.Checked for item in items)
        leaf.setCheckState(0, QtCore.Qt.Checked if visible else QtCore.Qt.Unchecked)
        leaf.setToolTip(0, f"{len(points)} points | {curve.color}")
        previous = self.tree.blockSignals(True)
        try:
            self.plot.addItem(plot_item)
            plot_item.setVisible(visible and not self._prototype_blocker())
            for index in reversed(indices):
                self.plot.removeItem(group_node.child(index).plot_item)
                group_node.takeChild(index)
                del group.curves[index]
            group.curves.insert(indices[0], curve)
            group_node.insertChild(indices[0], leaf)
            group_node.setText(0, f"{group.name} ({len(group.curves)})")
            self.tree.clearSelection()
            self.tree.setCurrentItem(leaf)
            leaf.setSelected(True)
        finally:
            self.tree.blockSignals(previous)
        self._selection_changed()
        self._update_summary()
        self._rebuild_3d_groups()

    def _delete_tree_item(self, item):
        if self.calibration_dialog is not None:
            return
        is_curve = hasattr(item, "curve")
        group_node = item.parent() if is_curve else item
        root = group_node.parent()
        dataset = list(self.datasets.values())[self.tree.indexOfTopLevelItem(root)]
        group = group_node.group
        name = item.curve.name if is_curve else group.name
        message = (f'Delete line "{name}"?' if is_curve else
                   f'Delete group "{name}" and all {len(group.curves)} lines?')
        if QtWidgets.QMessageBox.question(
                self, "Delete", message + "\nThe original SVG file will not be changed.",
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                QtWidgets.QMessageBox.No) != QtWidgets.QMessageBox.Yes:
            return
        # Preserve the selected 3D group by identity, not positional address.
        selected_group = next((node.group for address, node in self._tree_nodes()
                               if address == self.group_3d_key and hasattr(node, "group")), None)
        previous = self.tree.blockSignals(True)
        try:
            if is_curve:
                self.plot.removeItem(item.plot_item)
                index = group_node.indexOfChild(item)
                del group.curves[index]
                group_node.takeChild(index)
            else:
                for i in range(group_node.childCount()):
                    self.plot.removeItem(group_node.child(i).plot_item)
                group.curves.clear()
            if not group.curves:
                index = root.indexOfChild(group_node)
                del dataset.groups[index]
                root.takeChild(index)
            else:
                group_node.setText(0, f"{group.name} ({len(group.curves)})")
            if not dataset.groups:
                self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(root))
                del self.datasets[dataset.source_path]
        finally:
            self.tree.blockSignals(previous)
        self.group_3d_key = next((address for address, node in self._tree_nodes()
                                  if hasattr(node, "group") and node.group is selected_group), None)
        self._selection_changed()
        self._update_summary()
        self._rebuild_3d_groups()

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
            item.plot_item.setVisible(item.checkState(0) == QtCore.Qt.Checked and not self._prototype_blocker())
            if self.calibration_dialog is not None:
                self.snap_marker.setData([], [])
            self._refresh_3d()

    def _selection_changed(self):
        selected = self.tree.selectedItems()
        chosen = selected
        iterator = QtWidgets.QTreeWidgetItemIterator(self.tree)
        while iterator.value():
            item = iterator.value()
            if hasattr(item, "plot_item"):
                active = item in chosen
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
        scope = selected
        entries = []
        parameters = []
        for address, item in self._tree_nodes():
            if not hasattr(item, 'curve'):
                continue
            if scope and not any(node in scope for node in (item, item.parent(), item.parent().parent())):
                continue
            curve = item.curve
            value = self._numeric_line_name(curve.name)
            if value is None or curve.value is None:
                continue
            parameter = item.parent().group.name
            if parameter not in parameters:
                parameters.append(parameter)
            if not self._prototype_blocker():
                entries.append((parameter, self._display_value(parameter, value), self._display_points(curve.points)))
        axes = list(self._axis_names())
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

    def _prototype_blocker(self):
        if not self.prototype_check.isChecked():
            return ""
        if self.prototype_data is None:
            return "Enter prototype data using the Prototype data button."
        if self.calibration is None:
            return "Calibrate the model chart before displaying prototype data."
        return ""

    def _axis_names(self):
        if self.prototype_check.isChecked():
            return ("Hn [m]", "Q [m³/s]")
        return ("SVG X", "SVG Y") if self.calibration is None else ("N11", "Q11")

    def _display_value(self, parameter, value):
        name = "".join(ch for ch in parameter.casefold() if ch.isalnum())
        if self.prototype_check.isChecked() and self.prototype_data is not None and name in ("a0", "a0mm"):
            return float(np.polynomial.polynomial.polyval(value, self.prototype_data["a0_coefficients"]))
        return value

    def _display_points(self, points):
        if not self.prototype_check.isChecked():
            return points if self.calibration is None else self.calibration.transform(points)
        if self._prototype_blocker():
            return np.empty((0, 2), dtype=float)
        xy = self.calibration.transform(points)
        n11, q11 = xy[..., 0], xy[..., 1]
        d, n = self.prototype_data["D"], self.prototype_data["n"]
        with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
            h = np.where(n11 > 0, (d*n/n11)**2, np.nan)
            q = q11*d**2*np.sqrt(h)
        valid = np.isfinite(h) & np.isfinite(q)
        return np.stack((np.where(valid, h, np.nan), np.where(valid, q, np.nan)), axis=-1)

    def open_prototype_data(self):
        dialog = PrototypeDialog(self, self.prototype_data)
        if dialog.exec() == QtWidgets.QDialog.Accepted:
            self.prototype_data = dialog.data
            self._prototype_changed()

    def _create_operating_envelope(self):
        self.operating_envelope = pg.PlotDataItem(
            pen=pg.mkPen("#d62728", width=2))
        self.operating_envelope.setZValue(20)
        self.plot.addItem(self.operating_envelope)
        self.operating_envelope.hide()

    def _refresh_operating_envelope(self):
        data = self.prototype_data or {}
        keys = ("H_min", "H_max", "Q_min", "Q_max")
        visible = (self.prototype_check.isChecked()
                   and not self._prototype_blocker()
                   and all(key in data for key in keys))
        if visible:
            hmin, hmax, qmin, qmax = (data[key] for key in keys)
            self.operating_envelope.setData(
                [hmin, hmax, hmax, hmin, hmin],
                [qmin, qmin, qmax, qmax, qmin])
        else:
            self.operating_envelope.setData([], [])
        self.operating_envelope.setVisible(visible)

    def _prototype_changed(self, *_):
        blocker = self._prototype_blocker()
        self.prototype_note.setText(blocker)
        self.prototype_note.setVisible(bool(blocker))
        for _, item in self._tree_nodes():
            if hasattr(item, "plot_item"):
                points = self._display_points(item.curve.points)
                item.plot_item.setData(points[:, 0], points[:, 1], connect="finite")
                item.plot_item.setVisible(not blocker and item.checkState(0) == QtCore.Qt.Checked)
        x, y = self._axis_names()
        self.plot.setLabel("bottom", x)
        self.plot.setLabel("left", y)
        raw = self.calibration is None and not self.prototype_check.isChecked()
        self.plot.setAspectLocked(raw)
        self.plot.invertY(raw)
        self._refresh_operating_envelope()
        self.plot.autoRange()
        self._refresh_data_table()
        self._refresh_3d(reset_camera=True)

    def open_calibration(self):
        if not self.datasets:
            return
        if self.calibration_dialog is not None:
            self.calibration_dialog.raise_()
            return
        self.prototype_check.setChecked(False)
        self.prototype_check.setEnabled(False)
        self.prototype_button.setEnabled(False)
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
        self.prototype_check.setEnabled(True)
        self.prototype_button.setEnabled(True)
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
        if group is not None and not self._prototype_blocker():
            for i in range(group.childCount()):
                leaf = group.child(i)
                curve = leaf.curve
                value = self._numeric_line_name(curve.name)
                if value is None or curve.value is None or leaf.checkState(0) != QtCore.Qt.Checked:
                    continue
                xy = self._display_points(curve.points)
                value = self._display_value(group.group.name, value)
                xyz = np.column_stack((xy, np.full(len(xy), value)))
                valid = np.isfinite(xyz).all(axis=1)
                for segment in np.split(xyz, np.flatnonzero(~valid)):
                    segment = segment[np.isfinite(segment).all(axis=1)]
                    if len(segment) >= 2:
                        curves.append((segment, curve.color))
        axes = self._axis_names()
        self.view_3d.set_curves(curves, (*axes, group.group.name if group is not None else "Parameter"),
                                reset_camera=reset_camera)
        if self._prototype_blocker():
            message = self._prototype_blocker()
        elif group is None:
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
            "prototype_data": self.prototype_data,
            "prototype_view": self.prototype_check.isChecked(),
            "view_3d": self.plot_stack.currentIndex() == 1,
            "group_3d": list(self.group_3d_key) if self.group_3d_key is not None else None,
            "characteristic": self.window().characteristic_project_payload(),
            "calibration": None if self.calibration is None else {
                "source": self.calibration.source.tolist(),
                "target": self.calibration.target.tolist()},
            "tolerance": self.tolerance.value(),
            "group_by_color": self.group_by_color.isChecked(),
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
        validate_prototype(data.get("prototype_data"))
        if type(data.get("prototype_view", False)) is not bool:
            raise ValueError("Invalid prototype view state")
        cal = data["calibration"]
        calibration = None if cal is None else TwoPointCalibration(cal["source"], cal["target"])
        if type(data.get("group_by_color", False)) is not bool:
            raise ValueError("Invalid SVG grouping setting")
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
        if set(states) != expected:
            raise ValueError("Incomplete or invalid tree state")
        return calibration, states

    def _restore_project(self, data, datasets):
        calibration, states = self._validate_project(data, datasets)
        self._set_view_mode(False)
        self.tree.clear()
        self.plot.clear()
        self._create_operating_envelope()
        self.datasets.clear()
        self.calibration = calibration
        self.prototype_data = validate_prototype(data.get("prototype_data"))
        self.prototype_check.blockSignals(True)
        self.prototype_check.setChecked(bool(data.get("prototype_view", False)))
        self.prototype_check.blockSignals(False)
        self.tolerance.setValue(float(data["tolerance"]))
        self.group_by_color.setChecked(data.get("group_by_color", False))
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

        finally:
            self.tree.blockSignals(False)
        self._selection_changed()
        self._update_summary()
        self._prototype_changed()
        sizes = data["splitter_sizes"]
        self.splitter.setSizes(sizes if len(sizes) == 3 else [*sizes, 330])
        view = self.plot.getViewBox()
        x, y = self._axis_names()
        self.plot.setLabel("bottom", x)
        self.plot.setLabel("left", y)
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
