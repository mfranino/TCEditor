"""Import SVG linework as grouped numerical curves (SVG user coordinates)."""
from dataclasses import dataclass
from pathlib import Path
import re
import xml.etree.ElementTree as ET

import numpy as np


@dataclass
class HillChartCurve:
    id: str
    name: str
    group_id: str
    color: str
    points: np.ndarray
    closed: bool = False
    quantity: str | None = None
    value: float | None = None


@dataclass
class HillChartGroup:
    id: str
    name: str
    color: str
    curves: list[HillChartCurve]


@dataclass
class HillChartDataset:
    name: str
    source_path: str
    groups: list[HillChartGroup]


_NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
_TOKEN = re.compile(_NUMBER + r"|[A-Za-z]")


def _distance(p, a, b):
    d = b - a
    length2 = np.dot(d, d)
    if length2 == 0:
        return np.linalg.norm(p - a)
    return np.linalg.norm(p - a - np.clip(np.dot(p - a, d) / length2, 0, 1) * d)


def _flatten_cubic(a, b, c, d, tolerance, out, depth=0):
    # The control polygon bounds the distance from the curve to the chord.
    if max(_distance(b, a, d), _distance(c, a, d)) <= tolerance:
        out.append(d)
        return
    if depth >= 24:
        raise ValueError("Bezier subdivision exceeded safe recursion limit")
    ab, bc, cd = (a+b)/2, (b+c)/2, (c+d)/2
    abc, bcd = (ab+bc)/2, (bc+cd)/2
    mid = (abc+bcd)/2
    _flatten_cubic(a, ab, abc, mid, tolerance, out, depth+1)
    _flatten_cubic(mid, bcd, cd, d, tolerance, out, depth+1)


def path_points(data, tolerance=0.25):
    """Return separate (N,2) arrays and closed flags for M/L/H/V/C/Z paths.

    Supports relative commands and implicit repeated coordinate sets.
    Unsupported path commands raise rather than silently distort geometry.
    """
    if not np.isfinite(tolerance) or tolerance <= 0:
        raise ValueError("Tolerance must be finite and positive")
    if _TOKEN.sub("", data).strip(" ,\t\r\n"):
        raise ValueError("Invalid SVG path syntax")
    tokens = _TOKEN.findall(data)
    pos = np.zeros(2)
    start = None
    points = []
    result = []
    cmd = None
    i = 0

    def flush(closed=False):
        if len(points) >= 2:
            result.append((np.asarray(points, dtype=float), closed))

    while i < len(tokens):
        if tokens[i].isalpha():
            cmd = tokens[i]
            i += 1
        if cmd is None:
            raise ValueError("Missing SVG path command")
        op = cmd.upper()
        relative = cmd.islower()
        if op == "Z":
            if start is None:
                raise ValueError("Close without move")
            if not np.array_equal(pos, start):
                points.append(start.copy())
            pos = start.copy()
            flush(True)
            points = [pos.copy()]
            cmd = None
            continue
        count = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6}.get(op)
        if count is None:
            raise ValueError(f"Unsupported SVG path command: {cmd}")
        if i+count > len(tokens) or any(t.isalpha() for t in tokens[i:i+count]):
            raise ValueError(f"Incomplete SVG path command: {cmd}")
        v = np.array([float(t) for t in tokens[i:i+count]])
        if not np.all(np.isfinite(v)):
            raise ValueError("Non-finite SVG coordinates")
        i += count
        if op == "M":
            flush()
            pos = v + pos if relative else v
            start = pos.copy()
            points = [pos.copy()]
            cmd = "l" if relative else "L"
            continue
        if start is None:
            raise ValueError("Path must start with M")
        if op == "C":
            b, c, d = v.reshape(3, 2)
            if relative:
                b, c, d = b+pos, c+pos, d+pos
            _flatten_cubic(pos, b, c, d, tolerance, points)
            pos = d
        else:
            if op == "L":
                pos = v + pos if relative else v
            else:
                pos = pos.copy()
                axis = 0 if op == "H" else 1
                pos[axis] = pos[axis]+v[0] if relative else v[0]
            points.append(pos.copy())
    flush()
    return result


def import_svg(filename, tolerance=0.25):
    """Read groups and stroked paths, keeping source coordinates and IDs.

    Background rectangles and non-linework decorations are not imported.
    SVG transforms and unsupported path commands are rejected explicitly.
    """
    if not np.isfinite(tolerance) or tolerance <= 0:
        raise ValueError("Tolerance must be finite and positive")
    path = Path(filename).resolve()
    root = ET.parse(path).getroot()
    groups = []
    used_ids = set()

    def tag(el):
        return el.tag.rsplit("}", 1)[-1]

    def stroke(el, inherited):
        style = dict(part.split(":", 1) for part in el.get("style", "").split(";")
                     if ":" in part)
        return next((v.strip() for k, v in style.items() if k.strip() == "stroke"),
                    el.get("stroke", inherited))

    def visit(el, group, color):
        kind = tag(el)
        if kind in {"defs", "metadata", "title", "desc", "clipPath", "mask"}:
            return
        if el.get("transform"):
            raise ValueError("SVG transforms are not supported in this import version")
        color = stroke(el, color)
        if kind == "g":
            gid = el.get("id", f"group-{len(groups)+1}")
            label = next((v for k, v in el.attrib.items() if k.endswith("}label")), gid)
            group = HillChartGroup(gid, label, color, [])
            groups.append(group)
        elif kind == "path" and color != "none":
            if group is None:
                group = next((g for g in groups if g.id == "ungrouped"), None)
                if group is None:
                    group = HillChartGroup("ungrouped", "Ungrouped", color, [])
                    groups.append(group)
            base = el.get("id", f"{group.id}-{len(group.curves)+1:02d}")
            for index, (points, closed) in enumerate(path_points(el.get("d", ""), tolerance)):
                cid = base if index == 0 else f"{base}-{index+1}"
                original = cid
                n = 2
                while cid in used_ids:
                    cid = f"{original}-{n}"
                    n += 1
                used_ids.add(cid)
                group.curves.append(HillChartCurve(cid, cid, group.id, color, points, closed))
        for child in el:
            visit(child, group, color)

    visit(root, None, "none")
    groups = [g for g in groups if g.curves]
    if not groups:
        raise ValueError("No supported stroked SVG paths found")
    return HillChartDataset(path.name, str(path), groups)
