# -*- coding: utf-8 -*-
"""Provider response extraction stays structured and credential-free."""
import os
import sys
import base64
import json
import zlib

ROOT = os.path.dirname(os.path.dirname(__file__))
APP = os.path.join(ROOT, "app")
sys.path.insert(0, APP)

import collectors
import document_capture


def _varint(value):
    value = int(value)
    out = bytearray()
    while value > 0x7F:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _pb_varint(field, value):
    return _varint((field << 3) | 0) + _varint(value)


def _pb_bytes(field, value):
    value = bytes(value)
    return _varint((field << 3) | 2) + _varint(len(value)) + value


def _tencent_cell(row, col, text_index):
    value_ref = _pb_varint(1, text_index)
    value_ref = _pb_bytes(2, value_ref)
    value_ref = _pb_bytes(3, value_ref)
    return _pb_varint(1, row) + _pb_varint(2, col) + value_ref


def _tencent_response(direct=False, sheet_id="BB08J2"):
    pool = [
        "\x01企业名称",
        "招聘岗位",
        "招聘地区",
        "Example Corp.",
        "产品经理",
        "上海",
    ]
    content = b"".join(_pb_bytes(5, value.encode("utf-8")) for value in pool)
    content += b"".join(
        _pb_bytes(6, _tencent_cell(row, col, index))
        for row, values in (
            (0, (0, 1, 2)),
            (1, (3, 4, 5)),
        )
        for col, index in enumerate(values)
    )
    # root.field1.field5.field19 is the path observed in Tencent's sheet
    # payload; the block's row offset makes the fixture representative of a
    # later virtualized chunk rather than only the first page.
    sheet = _pb_bytes(19, content)
    workbook = _pb_bytes(5, sheet)
    root = _pb_bytes(1, _pb_bytes(5, workbook))
    encoded = base64.b64encode(zlib.compress(root)).decode("ascii")
    node = {
        "related_sheet": encoded,
        "start_row_index": 256,
        "end_row_index": 257,
        "sheet_id": sheet_id,
    } if direct else {
        "block_datas": [{
            "start_row_index": 256,
            "end_row_index": 257,
            "sheet_id": sheet_id,
            "related_sheet": encoded,
        }]
    }
    return {
        "data": {
            "sheetId": sheet_id,
            "initialAttributedText": {
                "text": [node]
            }
        }
    }


def main():
    feishu_payload = {
        "data": {
            "fields": [
                {"field_id": "fld_company", "field_name": "企业名称"},
                {"field_id": "fld_position", "field_name": "招聘岗位"},
                {"field_id": "fld_status", "field_name": "网申状态"},
            ],
            "records": [{
                "record_id": "rec-1",
                "fields": {
                    "fld_company": [{"text": "示例半导体"}],
                    "fld_position": [{"text": "芯片验证工程师"}],
                    "fld_status": [{"text": "已截止"}],
                },
            }],
        },
    }
    rows_payload = {
        "values": [
            ["公司名称", "岗位", "地点", "招聘状态"],
            ["Example Consulting", "Graduate Analyst", "上海", "招聘中"],
        ],
    }
    envelope = document_capture.extract_tabular_payload(
        [feishu_payload, rows_payload])
    assert envelope["sheets"]
    feishu_jobs = collectors.parse_tabular_export(
        envelope, "fs24")
    assert len(feishu_jobs) == 2
    closed = next(job for job in feishu_jobs if job["company"] == "示例半导体")
    assert closed["recruit_status"] == "已截止"

    parsed_jsonp = document_capture._json_from_text(
        'clientVarsCallback({"data":{"records":[]}});')
    assert parsed_jsonp == {"data": {"records": []}}
    tencent_sheets = document_capture.decode_tencent_response(_tencent_response())
    assert len(tencent_sheets) == 1
    assert tencent_sheets[0]["rows"][0][:3] == ["企业名称", "招聘岗位", "招聘地区"]
    assert tencent_sheets[0]["rows"][1][:3] == ["Example Corp.", "产品经理", "上海"]
    tencent_jobs = collectors.parse_tabular_export(
        {"sheets": tencent_sheets}, "td1")
    assert len(tencent_jobs) == 1
    assert tencent_jobs[0]["company"] == "Example Corp."
    assert tencent_jobs[0]["position"] == "产品经理"
    direct_sheets = document_capture.decode_tencent_response(
        _tencent_response(direct=True), expected_sheet_id="BB08J2")
    assert len(direct_sheets) == 1
    assert document_capture.decode_tencent_response(
        _tencent_response(direct=True), expected_sheet_id="PAID01") == []
    company_leads = collectors.parse_company_leads({
        "rows": [
            ["更新时间", "行业", "企业名称", "企业性质", "届次", "招聘批次", "网申地址"],
            ["2026/7/24", "科技", "Example Mobility", "外企", "27届", "秋招提前批",
             "https://careers.example.com/campus"],
        ],
    }, "td27_delivery")
    assert len(company_leads) == 1
    assert company_leads[0]["company"] == "Example Mobility"
    assert company_leads[0]["apply_url"] == "https://careers.example.com/campus"
    print("[OK] 授权页面响应可提取字段映射、二维表和招聘状态，且不包含凭据")


if __name__ == "__main__":
    main()
