"""Loading the saved run (data/last_run.pkl) and the player-ratings cache (data/lineup_ratings.pkl) without letting
the file run code.

Both files can arrive in a download (GitHub's saved data). An ordinary pickle may name any function to call while it
loads, so a tampered file could run commands on GitHub or on this PC. This loader rebuilds only the pandas, numpy and
OddSea types those two files are made of; any other name stops the load with `Blocked`, and the caller carries on
without the file (a model run rebuilds both)."""
from __future__ import annotations

import io
import os
import pickle
from pathlib import Path

_NP_CORE = ("numpy._core", "numpy.core")  # numpy 2 and numpy 1 spell the same helpers differently

ALLOWED = frozenset({
    ("betmodel.engine", "RunResult"), ("betmodel.lineup", "PlayerRatings"),
    ("builtins", "slice"), ("builtins", "set"), ("builtins", "frozenset"),
    ("collections", "OrderedDict"),
    ("datetime", "datetime"), ("datetime", "date"), ("datetime", "timedelta"), ("datetime", "timezone"),
    ("numpy", "dtype"), ("numpy", "ndarray"),
    *((f"{c}.multiarray", n) for c in _NP_CORE for n in ("_reconstruct", "scalar")),
    *((f"{c}.numeric", "_frombuffer") for c in _NP_CORE),
    ("pandas", "DataFrame"), ("pandas", "Series"), ("pandas", "Index"), ("pandas", "RangeIndex"),
    ("pandas", "DatetimeIndex"), ("pandas", "Timestamp"), ("pandas", "Timedelta"), ("pandas", "StringDtype"),
    ("pandas", "NA"), ("pandas._libs.missing", "NA"), ("pandas._libs.missing", "NAType"),
    ("pandas.core.frame", "DataFrame"), ("pandas.core.series", "Series"),
    ("pandas.core.arrays.string_", "StringDtype"), ("pandas.core.arrays.string_", "StringArray"),
    ("pandas.arrays", "DatetimeArray"), ("pandas.arrays", "StringArray"), ("pandas.arrays", "TimedeltaArray"),
    ("pandas._libs.arrays", "__pyx_unpickle_NDArrayBacked"),
    ("pandas._libs.internals", "_unpickle_block"),
    ("pandas._libs.tslibs.timestamps", "_unpickle_timestamp"),
    ("pandas._libs.tslibs.timedeltas", "_timedelta_unpickle"),
    ("pandas.core.indexes.base", "_new_Index"),
    ("pandas.core.internals.managers", "BlockManager"), ("pandas.core.internals.managers", "SingleBlockManager"),
})


class Blocked(pickle.UnpicklingError):
    """The file names something outside ALLOWED."""


class _Unpickler(pickle.Unpickler):
    def find_class(self, module, name):
        if (module, name) in ALLOWED:
            return super().find_class(module, name)
        raise Blocked(f"the file asks for {module}.{name}, which a saved run never contains")


def loads(data: bytes):
    return _Unpickler(io.BytesIO(data)).load()


def load(path: str | Path):
    return loads(Path(path).read_bytes())


def dump(obj, path: str | Path) -> None:
    """Written to a temporary file next to it, then swapped in, so a crash never leaves half a file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(pickle.dumps(obj))
    os.replace(tmp, path)
