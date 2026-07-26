#!/usr/bin/env python3
"""Regression: PostgreSQL NUMERIC/Decimal values must serialise to JSON.

Background
----------
psycopg returns ``decimal.Decimal`` for PostgreSQL ``NUMERIC`` columns and
native ``datetime`` objects for timestamps, while SQLite returns plain
``int``/``float``/``str`` for the same logical values.  The stdlib ``json``
encoder cannot serialise ``Decimal``/``datetime``, which previously crashed
``/api/v2/admin/openings/stats`` with::

    Object of type Decimal is not JSON serializable

The fix installs a ``default=`` hook (``server._json_default``) on every JSON
response so the payload is identical across both backends.  This test locks in
that behaviour and, crucially, verifies parity: an integral Decimal must encode
as an integer (``1112``) not a float (``1112.0``).
"""

import datetime
import decimal
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")


def _load_server():
    data_dir = tempfile.mkdtemp(prefix="jobradar_decimal_")
    os.environ.update({
        "DATABASE_BACKEND": "sqlite",
        "DATABASE_URL": "",
        "JOBRADAR_DATA_DIR": data_dir,
        "SESSION_SECRET": "decimal-session-secret",
        "SIGN_SECRET": "decimal-sign-secret",
        "CSRF_SECRET": "decimal-csrf-secret",
        "SYNC_SECRET": "decimal-sync-secret",
        "SECURE_COOKIE": "0",
    })
    if APP not in sys.path:
        sys.path.insert(0, APP)
    import server  # noqa: E402
    return server, data_dir


class _FakeHandler:
    """Minimal BaseHTTPRequestHandler stand-in that captures the response."""

    def __init__(self):
        self.status = None
        self.headers = {}
        self._chunks = []

        class _Writer:
            def __init__(self, sink):
                self._sink = sink

            def write(self, data):
                self._sink.append(data)

        self.wfile = _Writer(self._chunks)

    def send_response(self, code):
        self.status = code

    def send_header(self, key, value):
        self.headers[key] = value

    def end_headers(self):
        pass

    @property
    def body_bytes(self):
        return b"".join(self._chunks)


def main():
    server, data_dir = _load_server()
    try:
        default = server._json_default

        # 1. Integral Decimal -> int (parity with SQLite counts/totals).
        assert default(decimal.Decimal("1112")) == 1112
        assert isinstance(default(decimal.Decimal("1112")), int)

        # 2. Fractional Decimal -> float (parity with SQLite scores).
        assert default(decimal.Decimal("0.75")) == 0.75
        assert isinstance(default(decimal.Decimal("0.75")), float)

        # 3. datetime / date / time -> ISO-8601 strings.
        assert default(datetime.date(2026, 7, 27)) == "2026-07-27"
        assert default(
            datetime.datetime(2026, 7, 27, 1, 2, 3)) == "2026-07-27T01:02:03"

        # 4. bytes -> utf-8 text.
        assert default(b"hello") == "hello"

        # 5. Unknown types still raise (no silent data loss).
        raised = False
        try:
            default(object())
        except TypeError:
            raised = True
        assert raised, "unknown types must still raise TypeError"

        # 6. json.dumps end-to-end over an openings/stats-shaped payload.
        payload = {
            "total": decimal.Decimal("16656"),
            "active": decimal.Decimal("16646"),
            "avgConfidence": decimal.Decimal("0.8123"),
            "generatedAt": datetime.datetime(2026, 7, 27, 1, 0, 0),
            "byTier": {"EXACT_MATCH": decimal.Decimal("245")},
        }
        encoded = json.dumps(payload, ensure_ascii=False,
                             default=server._json_default)
        decoded = json.loads(encoded)
        assert decoded["total"] == 16656
        assert decoded["active"] == 16646
        assert decoded["byTier"]["EXACT_MATCH"] == 245
        assert decoded["generatedAt"] == "2026-07-27T01:00:00"
        # Integral totals must NOT gain a decimal point.
        assert '"total": 16656' in encoded
        assert "16656.0" not in encoded

        # 7. Full _send_json path must not raise on Decimal payloads.
        handler = _FakeHandler()
        server._send_json(handler, 200, payload)
        assert handler.status == 200
        assert handler.headers.get("Content-Type") == \
            "application/json; charset=utf-8"
        sent = json.loads(handler.body_bytes.decode("utf-8"))
        assert sent["total"] == 16656
        assert sent["avgConfidence"] == 0.8123

        print("json decimal serialization: PASS")
        return 0
    finally:
        import shutil
        shutil.rmtree(data_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
