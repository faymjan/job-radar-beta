# -*- coding: utf-8 -*-
"""Authorized browser capture for login-protected recruitment tables.

Only response bodies already loaded by the provider page and rendered table
rows are inspected. Credentials, cookies, browser storage and raw response
bodies are never returned or persisted.
"""
import asyncio
import base64
import json
import re
import urllib.parse
import zlib

from collectors import _match_field


MAX_RESPONSE_BYTES = 24 * 1024 * 1024
MAX_CAPTURE_BYTES = 96 * 1024 * 1024
MAX_NODES = 120000
MAX_RECORDS = 50000
MAX_PROTO_BYTES = 32 * 1024 * 1024
MAX_PROTO_DEPTH = 12
CAPTURE_URL_MARKERS = {
    "tencent_docs": ("opendoc", "sheet", "workbook", "cell", "slice", "grid"),
    "feishu": ("bitable", "base", "record", "table", "view", "field"),
    "wps": ("sheet", "workbook", "cell", "record", "table", "range"),
}


def _json_from_text(text):
    value = str(text or "").strip()
    if not value:
        return None
    value = re.sub(r"^\)\]\}',?\s*", "", value)
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        pass
    match = re.match(r"^[\w.$]+\s*\((.*)\)\s*;?\s*$", value, re.S)
    if match:
        try:
            return json.loads(match.group(1))
        except (TypeError, ValueError):
            return None
    return None


def _protobuf_varint(data, offset):
    """Read one protobuf varint without depending on a third-party package."""
    value = 0
    shift = 0
    length = len(data)
    while offset < length and shift <= 70:
        byte = data[offset]
        offset += 1
        value |= (byte & 0x7F) << shift
        if byte < 0x80:
            return value, offset
        shift += 7
    raise ValueError("invalid protobuf varint")


def _protobuf_fields(data):
    """Return ``(field_number, wire_type, value)`` tuples for a protobuf message.

    Tencent's sheet endpoint embeds a small protobuf message inside a zlib/base64
    wrapper.  The decoder deliberately supports only the protobuf wire types
    needed by that response and stops on malformed/truncated input.
    """
    if not isinstance(data, (bytes, bytearray)) or len(data) > MAX_PROTO_BYTES:
        raise ValueError("protobuf payload too large")
    result = []
    offset = 0
    while offset < len(data):
        key, offset = _protobuf_varint(data, offset)
        field_number, wire_type = key >> 3, key & 0x07
        if not field_number:
            raise ValueError("protobuf field number is zero")
        if wire_type == 0:
            value, offset = _protobuf_varint(data, offset)
        elif wire_type == 1:
            end = offset + 8
            if end > len(data):
                raise ValueError("truncated protobuf fixed64")
            value, offset = data[offset:end], end
        elif wire_type == 2:
            size, offset = _protobuf_varint(data, offset)
            end = offset + size
            if size > MAX_PROTO_BYTES or end > len(data):
                raise ValueError("truncated protobuf bytes")
            value, offset = data[offset:end], end
        elif wire_type == 5:
            end = offset + 4
            if end > len(data):
                raise ValueError("truncated protobuf fixed32")
            value, offset = data[offset:end], end
        else:
            raise ValueError("unsupported protobuf wire type")
        result.append((field_number, wire_type, value))
    return result


def _protobuf_message_children(data, depth=0):
    """Yield nested length-delimited protobuf messages with a small depth cap."""
    if depth >= MAX_PROTO_DEPTH:
        return
    try:
        fields = _protobuf_fields(data)
    except ValueError:
        return
    for _, wire_type, value in fields:
        if wire_type != 2:
            continue
        yield value
        yield from _protobuf_message_children(value, depth + 1)


def _protobuf_printable_text(data):
    if not isinstance(data, (bytes, bytearray)) or not data:
        return ""
    try:
        text = bytes(data).decode("utf-8")
    except UnicodeDecodeError:
        return ""
    # A protobuf message can contain a few printable bytes by chance.  Require
    # a clean UTF-8 string before treating it as a text-pool entry.
    if "\x00" in text:
        return ""
    visible = sum(1 for char in text if char.isprintable() or char in "\r\n\t")
    if visible < max(1, int(len(text) * 0.85)):
        return ""
    return _clean_tencent_cell_text(text)


def _protobuf_strings(data, depth=0):
    """Extract printable strings from a protobuf value in source order."""
    if depth >= MAX_PROTO_DEPTH:
        return []
    text = _protobuf_printable_text(data)
    if text:
        return [text]
    try:
        fields = _protobuf_fields(data)
    except ValueError:
        return []
    values = []
    for _, wire_type, value in fields:
        if wire_type == 2:
            values.extend(_protobuf_strings(value, depth + 1))
    return values


def _protobuf_first_varint(data, field_number):
    try:
        fields = _protobuf_fields(data)
    except ValueError:
        return None
    for number, wire_type, value in fields:
        if number == field_number and wire_type == 0:
            return int(value)
    return None


def _protobuf_path_varint(data, path):
    """Read a varint from a nested protobuf path such as ``3 -> 2 -> 1``."""
    current = data
    for field_number in path[:-1]:
        try:
            fields = _protobuf_fields(current)
        except ValueError:
            return None
        current = next(
            (value for number, wire_type, value in fields
             if number == field_number and wire_type == 2),
            None,
        )
        if current is None:
            return None
    return _protobuf_first_varint(current, path[-1])


def _clean_tencent_cell_text(value):
    """Remove rich-text control bytes that Tencent prefixes to cell strings."""
    text = str(value or "").replace("\u00a0", " ").strip()
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", "", text)
    return re.sub(r"[ \t]+\n", "\n", text).strip()


def _tencent_content_candidates(raw):
    """Find candidate sheet-content messages in an opaque Tencent protobuf."""
    candidates = []
    seen = set()

    def visit(data, depth=0):
        if depth > MAX_PROTO_DEPTH or not isinstance(data, (bytes, bytearray)):
            return
        marker = (len(data), bytes(data[:24]))
        if marker in seen:
            return
        seen.add(marker)
        try:
            fields = _protobuf_fields(data)
        except ValueError:
            return
        text_fields = [value for number, wire_type, value in fields
                       if number == 5 and wire_type == 2]
        cell_fields = [value for number, wire_type, value in fields
                       if number == 6 and wire_type == 2]
        cell_count = sum(
            1 for value in cell_fields
            if _protobuf_first_varint(value, 1) is not None
        )
        if text_fields and cell_count:
            candidates.append((len(text_fields) + cell_count, data))
        for _, wire_type, value in fields:
            if wire_type == 2:
                visit(value, depth + 1)

    visit(raw)
    return [data for _, data in sorted(candidates, key=lambda item: item[0], reverse=True)]


def _decode_tencent_sheet_block(raw, start_row=0, end_row=None):
    """Decode one compressed Tencent ``related_sheet`` block into sparse rows."""
    candidates = _tencent_content_candidates(raw)
    if not candidates:
        return []
    content = candidates[0]
    try:
        fields = _protobuf_fields(content)
    except ValueError:
        return []

    text_pool = []
    for number, wire_type, value in fields:
        if number != 5 or wire_type != 2:
            continue
        strings = _protobuf_strings(value)
        if not strings:
            text_pool.append("")
        elif len(strings) == 1:
            text_pool.append(strings[0])
        else:
            # Some versions wrap each pool entry in a message containing one
            # or more text fragments.  Preserve all fragments in that entry.
            text_pool.extend(strings)

    cells = []
    for number, wire_type, value in fields:
        if number != 6 or wire_type != 2:
            continue
        row = _protobuf_first_varint(value, 1)
        if row is None:
            continue
        col = _protobuf_first_varint(value, 2) or 0
        index = _protobuf_path_varint(value, (3, 2, 1))
        if index is None:
            index = 0
        text = text_pool[index] if 0 <= index < len(text_pool) else ""
        cells.append((int(row), int(col), _clean_tencent_cell_text(text)))
    if not cells:
        return []

    rows = {}
    min_row = min(row for row, _, _ in cells)
    max_row = max(row for row, _, _ in cells)
    block_size = (int(end_row) - int(start_row) + 1) if end_row is not None else 0
    # Depending on the Tencent rollout, row indexes are either absolute or
    # zero-based within the block.  Add the advertised offset only when the
    # values fit the latter shape.
    row_offset = int(start_row) if (
        int(start_row) and min_row < int(start_row)
        and block_size > 0 and max_row < block_size
    ) else 0
    for row, col, text in cells:
        absolute_row = row + row_offset
        rows.setdefault(absolute_row, {})[col] = text
    max_col = max(col for _, col, _ in cells)
    return [
        [row_values.get(col, "") for col in range(max_col + 1)]
        for _, row_values in sorted(rows.items())
    ]


def decode_tencent_response(payload, expected_sheet_id=""):
    """Convert Tencent's JSON + zlib/protobuf response to tabular sheets."""
    if not isinstance(payload, dict):
        return []
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    response_sheet_id = str(data.get("sheetId") or data.get("sheet_id") or "")
    if expected_sheet_id and response_sheet_id and response_sheet_id != expected_sheet_id:
        return []
    attributed = data.get("initialAttributedText") if isinstance(data, dict) else None
    text_nodes = attributed.get("text") if isinstance(attributed, dict) else None
    if not isinstance(text_nodes, list):
        return []
    blocks = []
    for node in text_nodes:
        if not isinstance(node, dict):
            continue
        block_datas = list(node.get("block_datas") or node.get("blockDatas") or [])
        if node.get("related_sheet") or node.get("relatedSheet"):
            block_datas.append(node)
        if not isinstance(block_datas, list):
            continue
        for block in block_datas:
            if not isinstance(block, dict):
                continue
            encoded = block.get("related_sheet") or block.get("relatedSheet")
            if not encoded:
                continue
            try:
                compressed = base64.b64decode(str(encoded), validate=False)
                raw = zlib.decompress(compressed)
            except (ValueError, TypeError, zlib.error):
                continue
            if len(raw) > MAX_PROTO_BYTES:
                continue
            rows = _decode_tencent_sheet_block(
                raw,
                start_row=block.get("start_row_index") or block.get("startRowIndex") or 0,
                end_row=block.get("end_row_index") or block.get("endRowIndex"),
            )
            if rows:
                sheet_key = (
                    block.get("sheet_id") or block.get("sheetId")
                    or block.get("tab_id") or block.get("tabId")
                    or response_sheet_id or "default"
                )
                blocks.append((str(sheet_key), rows))
    if not blocks:
        return []
    grouped = {}
    for sheet_key, rows in blocks:
        grouped.setdefault(sheet_key, []).extend(rows)
    return [{"rows": rows, "name": sheet_key, "sheetId": sheet_key}
            for sheet_key, rows in grouped.items() if rows]


def _cell_scalar(value, depth=0):
    if value is None or depth > 6:
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        parts = [_cell_scalar(item, depth + 1) for item in value[:100]]
        return " ".join(part for part in parts if part).strip()
    if not isinstance(value, dict):
        return str(value).strip()
    for key in ("url", "href", "link"):
        candidate = value.get(key)
        if isinstance(candidate, str) and candidate.lower().startswith(("http://", "https://")):
            return candidate.strip()
    for key in ("text", "value", "name", "title", "label", "displayValue", "display_value"):
        candidate = value.get(key)
        if candidate not in (None, "", [], {}):
            scalar = _cell_scalar(candidate, depth + 1)
            if scalar:
                return scalar
    parts = [_cell_scalar(item, depth + 1) for item in list(value.values())[:30]]
    return " ".join(part for part in parts if part).strip()


def _field_name_map(payload):
    names = {}
    stack = [payload]
    visited = 0
    while stack and visited < MAX_NODES:
        node = stack.pop()
        visited += 1
        if isinstance(node, dict):
            identifier = node.get("field_id") or node.get("fieldId")
            name = node.get("field_name") or node.get("fieldName") or node.get("name")
            if identifier and isinstance(name, str) and _match_field(name):
                names[str(identifier)] = name.strip()
            stack.extend(list(node.values())[:300])
        elif isinstance(node, list):
            stack.extend(node[:2000])
    return names


def _semantic_record(record, field_names):
    if not isinstance(record, dict):
        return None
    raw_fields = record.get("fields") if isinstance(record.get("fields"), dict) else record
    native_record_id = (
        record.get("record_id") or record.get("recordId")
        or record.get("id") or record.get("rid")
    )
    if raw_fields is record and not native_record_id:
        if any(str(key) in field_names for key in raw_fields):
            return None
        direct_semantics = {_match_field(str(key)) for key in raw_fields}
        if not {"company", "position"}.issubset(direct_semantics):
            # A nested provider ``fields`` map can otherwise be rediscovered as
            # a second anonymous record after its owning record was captured.
            return None
    fields = {}
    semantic = set()
    for key, value in list(raw_fields.items())[:300]:
        label = field_names.get(str(key), str(key))
        matched = _match_field(label)
        if not matched:
            continue
        scalar = _cell_scalar(value)
        if not scalar:
            continue
        semantic.add(matched)
        fields[label] = {"value": scalar}
    if not {"company", "position"}.issubset(semantic):
        return None
    return {
        "record_id": str(
            native_record_id or ""
        ),
        "fields": fields,
    }


def _looks_like_rows(rows):
    if not isinstance(rows, list) or len(rows) < 2:
        return False
    sequences = [row for row in rows[:20] if isinstance(row, (list, tuple))]
    if len(sequences) < 2:
        return False
    for row in sequences[:8]:
        values = [_cell_scalar(cell) for cell in row[:80]]
        matches = {_match_field(value) for value in values if value}
        matches.discard(None)
        if (
            "company" in matches
            and ("position" in matches or len(matches) >= 3)
        ):
            return True
    return False


def extract_tabular_payload(payloads):
    """Return the generic collector envelope found in provider responses."""
    sheets = []
    seen_records = set()
    seen_rows = set()
    node_count = 0
    for payload in payloads:
        field_names = _field_name_map(payload)
        stack = [payload]
        while stack and node_count < MAX_NODES and len(seen_records) < MAX_RECORDS:
            node = stack.pop()
            node_count += 1
            if isinstance(node, dict):
                candidates = []
                records = node.get("records") or node.get("items")
                if isinstance(records, list):
                    candidates.extend(records[:MAX_RECORDS])
                record_map = node.get("recordMap") or node.get("record_map")
                if isinstance(record_map, dict):
                    candidates.extend(list(record_map.values())[:MAX_RECORDS])
                direct = _semantic_record(node, field_names)
                if direct:
                    candidates.append(node)
                normalized = []
                for candidate in candidates:
                    record = _semantic_record(candidate, field_names)
                    if not record:
                        continue
                    fingerprint = json.dumps(record, ensure_ascii=False, sort_keys=True)
                    if fingerprint in seen_records:
                        continue
                    seen_records.add(fingerprint)
                    normalized.append(record)
                if normalized:
                    sheets.append({"records": normalized})
                for key in ("rows", "values", "data"):
                    rows = node.get(key)
                    if _looks_like_rows(rows):
                        normalized_rows = [
                            [_cell_scalar(cell) for cell in row[:200]]
                            for row in rows[:MAX_RECORDS]
                            if isinstance(row, (list, tuple))
                        ]
                        fingerprint = json.dumps(normalized_rows, ensure_ascii=False)
                        if fingerprint not in seen_rows:
                            seen_rows.add(fingerprint)
                            sheets.append({"rows": normalized_rows})
                stack.extend(list(node.values())[:500])
            elif isinstance(node, list):
                if _looks_like_rows(node):
                    normalized_rows = [
                        [_cell_scalar(cell) for cell in row[:200]]
                        for row in node[:MAX_RECORDS]
                        if isinstance(row, (list, tuple))
                    ]
                    fingerprint = json.dumps(normalized_rows, ensure_ascii=False)
                    if fingerprint not in seen_rows:
                        seen_rows.add(fingerprint)
                        sheets.append({"rows": normalized_rows})
                stack.extend(node[:3000])
    return {"sheets": sheets}


def discover_sheet_descriptors(payloads):
    """Find provider-native Sheet/table identifiers without a fixed registry."""
    descriptors = {}
    stack = list(payloads or [])
    visited = 0
    while stack and visited < MAX_NODES:
        node = stack.pop()
        visited += 1
        if isinstance(node, dict):
            identifier = (
                node.get("sheetId") or node.get("sheet_id")
                or node.get("tableId") or node.get("table_id"))
            if identifier:
                identifier = str(identifier).strip()
                name = str(
                    node.get("sheetName") or node.get("sheet_name")
                    or node.get("tableName") or node.get("table_name")
                    or node.get("title") or node.get("name") or identifier
                ).strip()
                descriptors.setdefault(identifier, {
                    "sheetId": identifier, "name": name,
                })
            stack.extend(list(node.values())[:500])
        elif isinstance(node, list):
            stack.extend(node[:3000])
    return list(descriptors.values())


def _capture_response_allowed(provider, url, content_type):
    lower_url = str(url or "").lower()
    host = urllib.parse.urlparse(lower_url).hostname or ""
    allowed_hosts = {
        "tencent_docs": ("docs.qq.com", "gtimg.com"),
        "feishu": ("feishu.cn", "larksuite.com"),
        "wps": ("kdocs.cn", "wps.cn"),
    }
    if not any(host == item or host.endswith("." + item)
               for item in allowed_hosts.get(provider, ())):
        return False
    markers = CAPTURE_URL_MARKERS.get(provider, ())
    structured_type = "json" in str(content_type or "").lower()
    return structured_type or any(marker in lower_url for marker in markers)


async def _rendered_rows(page):
    return await page.evaluate("""() => {
      const clean = (value) => String(value || '').replace(/\\s+/g, ' ').trim();
      const tables = [];
      for (const table of Array.from(document.querySelectorAll('table')).slice(0, 20)) {
        const rows = Array.from(table.querySelectorAll('tr')).slice(0, 5000)
          .map(row => Array.from(row.querySelectorAll('th,td')).slice(0, 200)
            .map(cell => clean(cell.innerText || cell.textContent)));
        if (rows.length > 1) tables.push(rows);
      }
      const roleRows = Array.from(document.querySelectorAll('[role="row"]')).slice(0, 5000)
        .map(row => Array.from(row.querySelectorAll(
          '[role="columnheader"],[role="rowheader"],[role="gridcell"]'
        )).slice(0, 200).map(cell => clean(cell.innerText || cell.textContent)))
        .filter(row => row.length > 1);
      if (roleRows.length > 1) tables.push(roleRows);
      return tables;
    }""")


async def _rendered_sheet_descriptors(page):
    return await page.evaluate("""() => {
      const clean = value => String(value || '').replace(/\\s+/g, ' ').trim();
      const found = new Map();
      const candidates = document.querySelectorAll(
        '[data-sheet-id],[data-tab-id],[data-table-id],[role="tab"],a[href*="tab="]'
      );
      for (const node of Array.from(candidates).slice(0, 1000)) {
        let id = node.getAttribute('data-sheet-id') ||
          node.getAttribute('data-tab-id') || node.getAttribute('data-table-id') || '';
        if (!id && node.href) {
          try { id = new URL(node.href, location.href).searchParams.get('tab') || ''; }
          catch (_) { id = ''; }
        }
        const name = clean(node.innerText || node.textContent || node.getAttribute('aria-label'));
        if (id) found.set(String(id), {sheetId: String(id), name: name || String(id)});
      }
      return Array.from(found.values());
    }""")


async def _activate_sheet(page, sheet_id):
    """Activate a discovered provider tab by its native identifier."""
    return await page.evaluate("""(targetId) => {
      const candidates = document.querySelectorAll(
        '[data-sheet-id],[data-tab-id],[data-table-id],[role="tab"],a[href*="tab="]'
      );
      for (const node of Array.from(candidates).slice(0, 1000)) {
        let id = node.getAttribute('data-sheet-id') ||
          node.getAttribute('data-tab-id') || node.getAttribute('data-table-id') || '';
        if (!id && node.href) {
          try { id = new URL(node.href, location.href).searchParams.get('tab') || ''; }
          catch (_) { id = ''; }
        }
        if (String(id) === String(targetId)) {
          node.click();
          return true;
        }
      }
      return false;
    }""", str(sheet_id))


async def capture_authorized_table(page, source, access_checker):
    """Navigate, observe provider responses, scroll virtual rows and parse a table envelope."""
    provider = source["provider"]
    expected_tencent_sheet = (
        urllib.parse.parse_qs(
            urllib.parse.urlsplit(source.get("sourceUrl") or "").query
        ).get("tab", [""])[0]
        if provider == "tencent_docs" else ""
    )
    payloads = []
    tencent_sheets = []
    payload_fingerprints = set()
    pending = set()
    captured_bytes = 0
    capture_truncated = False

    async def capture_response(response):
        nonlocal captured_bytes, capture_truncated
        try:
            headers = await response.all_headers()
            content_type = headers.get("content-type", "")
            if not _capture_response_allowed(provider, response.url, content_type):
                return
            body = await response.body()
            if not body or len(body) > MAX_RESPONSE_BYTES:
                capture_truncated = capture_truncated or bool(body)
                return
            if captured_bytes + len(body) > MAX_CAPTURE_BYTES:
                capture_truncated = True
                return
            text = body.decode("utf-8", "replace")
            payload = _json_from_text(text)
            if payload is None:
                return
            fingerprint = (response.url.split("?", 1)[0], len(body), text[:160])
            if fingerprint in payload_fingerprints:
                return
            payload_fingerprints.add(fingerprint)
            if provider == "tencent_docs" and "/dop-api/get/sheet" in response.url:
                # The response wrapper is JSON, but the actual grid is a
                # compressed protobuf in ``related_sheet``.  Keep only the
                # decoded rows in memory; never persist the response body.
                tencent_sheets.extend(decode_tencent_response(payload))
            captured_bytes += len(body)
            payloads.append(payload)
        except Exception:
            return

    def on_response(response):
        task = asyncio.create_task(capture_response(response))
        pending.add(task)
        task.add_done_callback(pending.discard)

    page.on("response", on_response)
    await page.goto(source["sourceUrl"], wait_until="domcontentloaded", timeout=60000)
    await page.wait_for_timeout(2500)
    accessible = await access_checker(page)
    if not accessible:
        return {"accessible": False, "payload": None, "diagnostic": "login_required"}

    rendered_tables = []
    rendered_sheets = []
    rendered_identified_sheets = []
    try:
        rendered_tables.extend(await _rendered_rows(page))
        rendered_sheets.extend(await _rendered_sheet_descriptors(page))
    except Exception:
        pass

    viewport = page.viewport_size or {"width": 1280, "height": 800}
    await page.mouse.move(int(viewport["width"] * 0.62), int(viewport["height"] * 0.62))
    quiet_rounds = 0
    quiet_complete = False
    previous_payload_count = len(payloads)
    for index in range(140):
        await page.mouse.wheel(0, 1500)
        await page.wait_for_timeout(120)
        if index % 8 == 7:
            try:
                rendered_tables.extend(await _rendered_rows(page))
                rendered_sheets.extend(await _rendered_sheet_descriptors(page))
            except Exception:
                pass
            current_count = len(payloads)
            quiet_rounds = quiet_rounds + 1 if current_count == previous_payload_count else 0
            previous_payload_count = current_count
            if quiet_rounds >= 5 and index >= 47:
                quiet_complete = True
                break
    if pending:
        await asyncio.gather(*list(pending), return_exceptions=True)
    descriptor_queue = discover_sheet_descriptors(payloads) + rendered_sheets
    descriptors = {}
    fetched_sheet_ids = set()
    all_sheet_fetches_complete = True
    queue_index = 0
    while queue_index < len(descriptor_queue) and len(descriptors) < 1000:
        descriptor = descriptor_queue[queue_index]
        queue_index += 1
        identifier = str(descriptor.get("sheetId") or "").strip()
        if not identifier or identifier in descriptors:
            continue
        descriptors[identifier] = descriptor
        try:
            activated = await _activate_sheet(page, identifier)
        except Exception:
            activated = False
        if not activated:
            all_sheet_fetches_complete = False
            continue
        fetched_sheet_ids.add(identifier)
        await page.wait_for_timeout(1000)
        sheet_quiet_rounds = 0
        previous_sheet_payload_count = len(payloads)
        sheet_complete = False
        for sheet_index in range(80):
            await page.mouse.wheel(0, 1500)
            await page.wait_for_timeout(120)
            if sheet_index % 8 == 7:
                try:
                    for rows in await _rendered_rows(page):
                        if _looks_like_rows(rows):
                            rendered_identified_sheets.append({
                                "sheetId": identifier,
                                "name": descriptor.get("name") or identifier,
                                "rows": rows,
                            })
                    newly_rendered = await _rendered_sheet_descriptors(page)
                    descriptor_queue.extend(newly_rendered)
                except Exception:
                    pass
                current_count = len(payloads)
                sheet_quiet_rounds = (
                    sheet_quiet_rounds + 1
                    if current_count == previous_sheet_payload_count else 0)
                previous_sheet_payload_count = current_count
                if sheet_quiet_rounds >= 3 and sheet_index >= 31:
                    sheet_complete = True
                    break
        all_sheet_fetches_complete = all_sheet_fetches_complete and sheet_complete
        if pending:
            await asyncio.gather(*list(pending), return_exceptions=True)
        descriptor_queue.extend(discover_sheet_descriptors(payloads))
    payloads.extend({"rows": rows} for rows in rendered_tables if _looks_like_rows(rows))
    envelope = extract_tabular_payload(payloads)
    identified_sheets = tencent_sheets + rendered_identified_sheets
    if identified_sheets:
        generic = envelope.get("sheets") or []
        envelope["sheets"] = identified_sheets + generic
    discovered = dict(descriptors)
    for descriptor in discover_sheet_descriptors(payloads) + rendered_sheets:
        identifier = str(descriptor.get("sheetId") or "").strip()
        if identifier:
            discovered.setdefault(identifier, descriptor)
    for sheet in identified_sheets:
        identifier = str(sheet.get("sheetId") or "").strip()
        if identifier:
            discovered.setdefault(identifier, {
                "sheetId": identifier, "name": sheet.get("name") or identifier})
    return {
        "accessible": True,
        "payload": envelope,
        "diagnostic": {
            "responses": len(payloads),
            "capturedBytes": captured_bytes,
            "tableChunks": len(envelope.get("sheets") or []),
            "captureComplete": bool(
                quiet_complete and all_sheet_fetches_complete
                and not capture_truncated),
            "discoveryComplete": bool(
                quiet_complete and all_sheet_fetches_complete
                and not capture_truncated and discovered
                and set(discovered).issubset(fetched_sheet_ids)),
            "discoveredSheets": list(discovered.values()),
        },
    }
