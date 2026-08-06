#!/usr/bin/env python3
"""Validate a GPT enterprise-nature review file without writing the database."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

ALLOWED_NATURES = {
    "央企", "地方国企", "其他国有企业", "民营企业", "外商独资", "中外合资",
    "其他外资企业", "事业单位", "政府或公共机构", "集体企业", "其他",
}
ALLOWED_DECISIONS = {"CONFIRMED", "NEEDS_REVIEW", "UNRESOLVED"}
PENDING_STATUSES = {"PENDING_REVIEW", "BLOCKED_CONFLICT", "INVALID_SOURCE_ONLY"}
EXPLICIT_STATUSES = {"MANUAL_CONFIRMED", "SAFE_NORMALIZED", "CONDITIONAL_NORMALIZED"}


def read_only_url(value: str) -> str:
    parsed = urlsplit(value)
    if (parsed.hostname, parsed.port, parsed.path.rsplit("/", 1)[-1]) != (
            "127.0.0.1", 55441, "jobradar_local"):
        raise ValueError("database must be fixed local jobradar_local on port 55441")
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    query["options"] = "-c default_transaction_read_only=on -c statement_timeout=120000"
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path,
                       urlencode(query, quote_via=quote), parsed.fragment))


def load_rows(path: Path) -> list[dict]:
    if path.suffix.lower() == ".json":
        payload = json.loads(path.read_text(encoding="utf-8"))
        rows = payload.get("records", payload) if isinstance(payload, dict) else payload
        if not isinstance(rows, list):
            raise ValueError("JSON must contain a records list")
        return [dict(row) for row in rows]
    if path.suffix.lower() == ".csv":
        with path.open(newline="", encoding="utf-8-sig") as handle:
            return [dict(row) for row in csv.DictReader(handle)]
    if path.suffix.lower() in {".xlsx", ".xlsm"}:
        try:
            from openpyxl import load_workbook
        except ImportError as exc:  # pragma: no cover - environment-specific
            raise ValueError("openpyxl is required to validate .xlsx files") from exc
        workbook = load_workbook(path, read_only=True, data_only=True)
        rows = []
        for sheet in workbook.worksheets:
            values = list(sheet.values)
            if not values:
                continue
            headers = [str(value or "").strip() for value in values[0]]
            # The master workbook stores queue indexes alongside the full data
            # sheets, while each shard calls its data sheet ``Review``. Select
            # by the row contract instead of relying on a sheet name.
            required = {"canonical_employer_id", "review_decision"}
            if not required.issubset(headers):
                continue
            for values_row in values[1:]:
                if any(value not in (None, "") for value in values_row):
                    rows.append({headers[index]: values_row[index] if index < len(values_row) else ""
                                 for index in range(len(headers)) if headers[index]})
        return rows
    raise ValueError("input must be .json, .csv, or .xlsx")


def validate_rows(rows: list[dict], database_rows: dict[str, dict]) -> dict:
    errors = []
    seen = set()
    confirmed = []
    for index, row in enumerate(rows, 2):
        employer_id = str(row.get("canonical_employer_id") or "").strip()
        decision = str(row.get("review_decision") or "").strip().upper()
        nature = str(row.get("confirmed_enterprise_nature") or "").strip()
        if not employer_id:
            errors.append(f"row {index}: canonical_employer_id is empty")
            continue
        if employer_id in seen:
            errors.append(f"row {index}: duplicate canonical_employer_id {employer_id}")
        seen.add(employer_id)
        current = database_rows.get(employer_id)
        if current is None:
            errors.append(f"row {index}: unknown canonical_employer_id {employer_id}")
            continue
        if current["enterprise_nature_status"] == "MANUAL_CONFIRMED":
            errors.append(f"row {index}: refuses to overwrite MANUAL_CONFIRMED {employer_id}")
        if not decision:
            review_fields = (
                "confirmed_enterprise_nature", "confidence", "evidence_basis",
                "evidence_url", "normalized_subject_name", "parent_group", "review_note",
            )
            if any(str(row.get(field) or "").strip() for field in review_fields):
                errors.append(f"row {index}: review_decision is required when review fields are populated")
            continue
        if decision not in ALLOWED_DECISIONS:
            errors.append(f"row {index}: invalid review_decision {decision!r}")
        if decision == "CONFIRMED":
            if nature not in ALLOWED_NATURES:
                errors.append(f"row {index}: invalid/missing confirmed_enterprise_nature {nature!r}")
            if not str(row.get("evidence_basis") or "").strip():
                errors.append(f"row {index}: CONFIRMED requires evidence_basis")
            if not str(row.get("evidence_url") or "").strip():
                errors.append(f"row {index}: CONFIRMED requires evidence_url")
            confirmed.append({"row": index, "employer_id": employer_id,
                              "nature": nature, "decision": decision})
        elif nature:
            errors.append(f"row {index}: non-CONFIRMED row must leave confirmed_enterprise_nature empty")
    return {
        "ok": not errors,
        "row_count": len(rows),
        "unique_id_count": len(seen),
        "confirmed_count": len(confirmed),
        "errors": errors,
        "confirmed": confirmed,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("--database-url", default=os.environ.get(
        "DATABASE_URL", "postgresql://faymeg@127.0.0.1:55441/jobradar_local"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    rows = load_rows(args.input)
    os.environ.update({
        "DATABASE_BACKEND": "postgresql",
        "DATABASE_URL": read_only_url(args.database_url),
        "DB_STATEMENT_TIMEOUT": "0",
        "DB_POOL_MIN_SIZE": "1",
        "DB_POOL_MAX_SIZE": "2",
    })
    import store  # noqa: PLC0415
    connection = store.conn()
    identity = dict(connection.execute("""SELECT current_database() AS database,
        inet_server_port() AS port,current_setting('transaction_read_only') AS read_only""").fetchone())
    if identity != {"database": "jobradar_local", "port": 55441, "read_only": "on"}:
        raise RuntimeError(f"unexpected database identity: {identity}")
    database_rows = {
        str(row["employer_id"]): dict(row)
        for row in connection.execute("""SELECT employer_id,enterprise_nature,
            enterprise_nature_status FROM employer_entities""").fetchall()
    }
    connection.close()
    result = validate_rows(rows, database_rows)
    result.update({
        "input": str(args.input),
        "input_sha256": hashlib.sha256(args.input.read_bytes()).hexdigest(),
        "database": identity,
        "read_only": True,
    })
    output = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(output, encoding="utf-8")
    print(output, end="")
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
