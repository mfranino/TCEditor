"""OpenGL startup and shader-cache compatibility for PyQtGraph 0.14."""
import functools

from qtpy import QtCore, QtGui, QtWidgets
from OpenGL import GL
import pyqtgraph.opengl as gl


def configure_opengl():
    """Request sharing before QApplication creation; respect an existing IDE app."""
    app = QtWidgets.QApplication.instance()
    if app is None:
        QtCore.QCoreApplication.setAttribute(QtCore.Qt.AA_ShareOpenGLContexts, True)
    sharing = QtCore.QCoreApplication.testAttribute(QtCore.Qt.AA_ShareOpenGLContexts)
    print(f"TCEditor OpenGL: context sharing={sharing}, existing QApplication={app is not None}")
    install_shader_guards()


def install_shader_guards():
    """Check cached programs in the current context before PyQtGraph uses them.

    Do not delete foreign-context program IDs. Reset only the Python cache
    entry when the current context cannot use it.
    """
    for cls in (gl.GLLinePlotItem, gl.GLScatterPlotItem, gl.GLMeshItem):
        original = getattr(cls, "getShaderProgram", None)
        if original is None or not hasattr(cls, "_shaderProgram"):
            continue
        if getattr(original, "_tceditor_guard", False):
            continue

        def make_guard(owner, getter):
            @functools.wraps(getter)
            def guarded(*args, **kwargs):
                context = QtGui.QOpenGLContext.currentContext()
                cached = owner._shaderProgram
                if context is not None and cached is not None:
                    if not GL.glIsProgram(int(cached)):
                        owner._shaderProgram = None
                        print(f"TCEditor OpenGL: rebuilding stale {owner.__name__} shader")
                return getter(*args, **kwargs)
            guarded._tceditor_guard = True
            return guarded

        # The supported PyQtGraph line/scatter shader getters are static.
        # Avoid altering descriptors of other types or unsupported versions.
        if isinstance(cls.__dict__.get("getShaderProgram"), staticmethod):
            cls.getShaderProgram = staticmethod(make_guard(cls, original))
