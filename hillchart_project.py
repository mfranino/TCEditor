"""Versioned, self-contained HillChart project files."""
import json
import os
from pathlib import Path
import tempfile

import numpy as np

from hillchart_svg import HillChartDataset, HillChartGroup, HillChartCurve

FORMAT = "TCEditor.HillChart"
VERSION = 1


def encode_dataset(dataset):
    return {
        "name": dataset.name, "source_path": dataset.source_path,
        "groups": [{
            "id": g.id, "name": g.name, "color": g.color,
            "curves": [{
                "id": c.id, "name": c.name, "group_id": c.group_id,
                "color": c.color, "points": c.points.tolist(),
                "closed": c.closed, "quantity": c.quantity, "value": c.value
            } for c in g.curves]
        } for g in dataset.groups]
    }


def decode_dataset(data):
    groups = []
    for g in data["groups"]:
        curves = []
        for c in g["curves"]:
            points = np.asarray(c["points"], dtype=float)
            if points.ndim != 2 or points.shape[1] != 2 or len(points) < 2 or not np.isfinite(points).all():
                raise ValueError("Invalid curve coordinates")
            if c["group_id"] != g["id"]:
                raise ValueError("Invalid curve group reference")
            for key in ("id", "name", "color", "group_id"):
                if not isinstance(c[key], str):
                    raise ValueError("Invalid curve metadata")
            curves.append(HillChartCurve(c["id"], c["name"], c["group_id"],
                                         c["color"], points, c["closed"],
                                         c.get("quantity"), c.get("value")))
        groups.append(HillChartGroup(g["id"], g["name"], g["color"], curves))
    return HillChartDataset(data["name"], data["source_path"], groups)


def save_project(filename, payload):
    """Replace destination only after a complete successful write."""
    path = Path(filename)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".hillchart-", delete=False) as stream:
            temp = Path(stream.name)
            json.dump({"format": FORMAT, "version": VERSION, **payload},
                      stream, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if temp is not None and temp.exists():
            temp.unlink()


def load_project(filename):
    with open(filename, encoding="utf-8") as stream:
        data = json.load(stream)
    if data.get("format") != FORMAT or data.get("version") != VERSION:
        raise ValueError("Unsupported HillChart project format or version")
    datasets = [decode_dataset(d) for d in data["datasets"]]
    if len({d.source_path for d in datasets}) != len(datasets):
        raise ValueError("Duplicate dataset source paths")
    return data, datasets
