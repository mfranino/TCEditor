"""Two-point axis-aligned SVG to engineering coordinate calibration."""
from dataclasses import dataclass
import numpy as np
from qtpy import QtCore, QtWidgets


@dataclass
class TwoPointCalibration:
    source: np.ndarray
    target: np.ndarray

    def __post_init__(self):
        self.source = np.asarray(self.source, dtype=float).copy()
        self.target = np.asarray(self.target, dtype=float).copy()
        if self.source.shape != (2, 2) or self.target.shape != (2, 2):
            raise ValueError("Two reference points with X and Y coordinates are required.")
        if not np.isfinite(self.source).all() or not np.isfinite(self.target).all():
            raise ValueError("Coordinates must be finite.")
        ds = self.source[1] - self.source[0]
        dt = self.target[1] - self.target[0]
        if np.any(ds == 0) or np.any(dt == 0):
            raise ValueError("Reference points must differ along both axes, in SVG and engineering coordinates.")
        with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
            self.scale = dt / ds
        if not np.isfinite(self.scale).all() or np.any(self.scale == 0):
            raise ValueError("Invalid calibration scale.")

    def transform(self, points):
        return (np.asarray(points) - self.source[0]) * self.scale + self.target[0]

    def inverse(self, points):
        return (np.asarray(points) - self.target[0]) / self.scale + self.source[0]


class CalibrationDialog(QtWidgets.QDialog):
    points_changed = QtCore.Signal()
    applied = QtCore.Signal(object)

    def __init__(self, parent, calibration=None):
        super().__init__(parent)
        self.setWindowTitle("Calibrations")
        self.setModal(False)
        self.points = [None, None] if calibration is None else list(calibration.source.copy())
        self.pick_index = None
        layout = QtWidgets.QVBoxLayout(self)
        self.hint = QtWidgets.QLabel("Choose two grid intersections with different X and Y coordinates.")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        grid = QtWidgets.QGridLayout()
        layout.addLayout(grid)
        for col, label in enumerate(["Reference", "SVG X", "SVG Y", "N11", "Q11"]):
            grid.addWidget(QtWidgets.QLabel(label), 0, col)
        self.source_labels = []
        self.inputs = []
        for i in range(2):
            button = QtWidgets.QPushButton(f"Pick point {i+1}")
            button.clicked.connect(lambda checked=False, index=i: self.start_pick(index))
            grid.addWidget(button, i+1, 0)
            labels = [QtWidgets.QLabel("—"), QtWidgets.QLabel("—")]
            self.source_labels.append(labels)
            for j, label in enumerate(labels):
                grid.addWidget(label, i+1, j+1)
            fields = [QtWidgets.QLineEdit(), QtWidgets.QLineEdit()]
            self.inputs.append(fields)
            for j, field in enumerate(fields):
                field.setPlaceholderText("Enter value")
                field.textChanged.connect(self.update_status)
                grid.addWidget(field, i+1, j+3)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Apply | QtWidgets.QDialogButtonBox.Cancel)
        self.apply_button = buttons.button(QtWidgets.QDialogButtonBox.Apply)
        self.apply_button.clicked.connect(self.apply)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.status = QtWidgets.QLabel("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        if calibration is not None:
            for i in range(2):
                for j in range(2):
                    self.inputs[i][j].setText(str(calibration.target[i, j]))
        self.update_status()

    def start_pick(self, index):
        self.pick_index = index
        self.status.setText(f"Click reference point {index+1} on the HillChart graph.")

    def set_point(self, point):
        index = self.pick_index
        if index is None:
            return
        self.points[index] = np.asarray(point, dtype=float)
        self.pick_index = None
        self.points_changed.emit()
        self.update_status()
        self.raise_()

    def calibration(self):
        if any(p is None for p in self.points):
            raise ValueError("Pick both reference points.")
        try:
            values = [[float(field.text()) for field in row] for row in self.inputs]
        except ValueError:
            raise ValueError("Enter numeric N11 and Q11 values for both points.")
        return TwoPointCalibration(self.points, values)

    def update_status(self, *args):
        if not hasattr(self, "apply_button"):
            return
        for i, point in enumerate(self.points):
            for j, label in enumerate(self.source_labels[i]):
                label.setText("—" if point is None else f"{point[j]:.6g}")
        try:
            self.calibration()
        except ValueError as exc:
            self.apply_button.setEnabled(False)
            self.status.setText(str(exc))
        else:
            self.apply_button.setEnabled(True)
            self.status.setText("Ready to apply calibration.")

    def apply(self):
        try:
            calibration = self.calibration()
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        self.applied.emit(calibration)
        self.accept()
