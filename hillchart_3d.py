"""Embedded 3D HillChart line view; original coordinates remain untouched."""
import numpy as np
import pyqtgraph as pg
import pyqtgraph.opengl as gl
from qtpy import QtGui


class HillChart3DView(gl.GLViewWidget):
    SPANS = np.array([12., 8., 6.])

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setBackgroundColor("w")
        self._geometry = []
        self._fitted = False

    def _add(self, item):
        self.addItem(item)
        self._geometry.append(item)

    def set_curves(self, curves, labels, reset_camera=False):
        for item in self._geometry:
            self.removeItem(item)
        self._geometry.clear()
        if not curves:
            self._fitted = False
            return
        vertices = np.vstack([v for v, color in curves])
        lower, upper = vertices.min(axis=0), vertices.max(axis=0)
        spans = upper - lower
        # Constant axes have a single tick and are centered in the display.
        scale = np.where(spans > 0, spans, 1.)
        offset = np.where(spans > 0, 0., self.SPANS / 2)
        for points, color in curves:
            xyz = (points-lower)/scale*self.SPANS + offset
            self._add(gl.GLLinePlotItem(pos=xyz, color=pg.mkColor(color).getRgbF(),
                                       width=2, antialias=True, mode="line_strip"))
        sx, sy, sz = self.SPANS
        axis = gl.GLAxisItem()
        axis.setSize(x=sx, y=sy, z=sz)
        self._add(axis)
        grid = gl.GLGridItem()
        grid.setSize(x=sx, y=sy)
        grid.setSpacing(x=sx/10, y=sy/10)
        grid.translate(sx/2, sy/2, 0)
        self._add(grid)
        font = QtGui.QFont("Arial", 10)
        title_font = QtGui.QFont("Arial", 12)
        title_font.setBold(True)
        def text(pos, label, f):
            self._add(gl.GLTextItem(pos=np.asarray(pos, dtype=float), text=label,
                                    color=(20,20,20,255), font=f))
        for axis_index in range(3):
            ticks = np.linspace(0, self.SPANS[axis_index], 5) if spans[axis_index] > 0 else [self.SPANS[axis_index]/2]
            for t in ticks:
                value = lower[axis_index] + t/self.SPANS[axis_index]*spans[axis_index]
                pos = [(t,-.45,-.18),(-.65,t,-.18),(-.65,-.35,t)][axis_index]
                text(pos, f"{value:.5g}", font)
        for pos, label in zip([(sx+.5,0,0),(0,sy+.5,0),(0,0,sz+.5)], labels):
            text(pos, label, title_font)
        if reset_camera or not self._fitted:
            self.opts["center"] = pg.Vector(*(self.SPANS/2))
            self.setCameraPosition(distance=26, elevation=25, azimuth=-45)
        self._fitted = True
