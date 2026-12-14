"""Portable snapshots of characteristic and VIS data."""
from pathlib import Path
import numpy as np
from characteristic_parser import CharacteristicData, CharacteristicGroup
from tceditor_vis import VisMeasurement


def encode_array(values):
    # JSON has no non-finite numbers; preserve missing and infinite samples explicitly.
    return [float(v) if np.isfinite(v) else str(float(v)) for v in values]


def decode_array(values, length=None):
    a = np.asarray(values, dtype=float)
    if a.ndim != 1 or (length is not None and len(a) != length):
        raise ValueError("Invalid characteristic or VIS array shape")
    return a


def encode_characteristic(data):
    return dict(source_file=str(data.source_file), header=data.header,
                metadata=data.metadata, group_column=data.group_column,
                groups=[dict(name=g.name, value=g.value, x=encode_array(g.x),
                             row_count=g.row_count,
                             channels={k: encode_array(v) for k,v in g.channels.items()})
                        for g in data.groups])


def decode_characteristic(data):
    groups = []
    for g in data["groups"]:
        n = g["row_count"]
        if type(n) is not int or n < 0 or not np.isfinite(g["value"]):
            raise ValueError("Invalid characteristic group")
        groups.append(CharacteristicGroup(g["name"], g["value"],
                      decode_array(g["x"], n),
                      {k: decode_array(v, n) for k,v in g["channels"].items()}, n))
    return CharacteristicData(Path(data["source_file"]), data["header"],
                              data["metadata"], data["group_column"], groups)


def encode_vis(data):
    return dict(source_file=str(data.source_file), name=data.name,
                time=encode_array(data.time),
                channels={k: encode_array(v) for k,v in data.channels.items()},
                units=data.units, metadata=data.metadata)


def decode_vis(data):
    time = decode_array(data["time"])
    if len(time) < 2 or not np.isfinite(time).all() or np.any(np.diff(time) <= 0):
        raise ValueError("Invalid VIS time axis")
    return VisMeasurement(Path(data["source_file"]), data["name"], time,
                          {k: decode_array(v, len(time)) for k,v in data["channels"].items()},
                          data["units"], data["metadata"])
