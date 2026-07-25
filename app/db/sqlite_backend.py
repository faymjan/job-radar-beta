"""SQLite backend preserving the current WAL/single-writer behavior."""

import sqlite3


def connect(path, functions=()):
    connection = sqlite3.connect(path, timeout=30, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    for name, arity, callback in functions:
        connection.create_function(name, arity, callback)
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA busy_timeout=15000")
    connection.execute("PRAGMA synchronous=NORMAL")
    return connection


def health_check(connection):
    return connection.execute("SELECT 1").fetchone()[0] == 1
