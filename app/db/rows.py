"""A stable mapping/sequence row shared by SQLite and PostgreSQL."""

from collections.abc import Mapping


class DatabaseRow(Mapping):
    __slots__ = ("_columns", "_values", "_index")

    def __init__(self, columns, values):
        self._columns = tuple(str(column) for column in columns)
        self._values = tuple(values)
        self._index = {column: index for index, column in enumerate(self._columns)}

    @classmethod
    def from_row(cls, row, columns=None):
        if row is None or isinstance(row, cls):
            return row
        if hasattr(row, "keys"):
            names = tuple(row.keys())
            return cls(names, tuple(row[name] for name in names))
        if columns is None:
            raise TypeError("column names are required for sequence rows")
        return cls(columns, row)

    def __getitem__(self, key):
        if isinstance(key, (int, slice)):
            return self._values[key]
        return self._values[self._index[key]]

    def __iter__(self):
        return iter(self._columns)

    def __len__(self):
        return len(self._values)

    def keys(self):
        return self._columns

    def values(self):
        return self._values

    def items(self):
        return zip(self._columns, self._values)

    def __repr__(self):
        values = ", ".join(
            f"{key}={value!r}" for key, value in zip(self._columns, self._values))
        return f"DatabaseRow({values})"
