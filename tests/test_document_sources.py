# -*- coding: utf-8 -*-
"""Dynamic document registry and generic tabular export parsing."""
import json
import os
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
sys.path.insert(0, APP)
os.environ.update({
    "SESSION_SECRET": "x" * 24,
    "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24,
    "SYNC_SECRET": "s" * 24,
})

import collectors
import config
import server


def _write_minimal_xlsx(path):
    """Create a dependency-free XLSX with a hyperlink-backed apply cell."""
    files = {
        "[Content_Types].xml": """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
 <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
 <Default Extension="xml" ContentType="application/xml"/>
 <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
 <Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
</Types>""",
        "xl/workbook.xml": """<?xml version="1.0" encoding="UTF-8"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
 xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
 <sheets><sheet name="岗位" sheetId="1" r:id="rId1"/></sheets>
</workbook>""",
        "xl/_rels/workbook.xml.rels": """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
</Relationships>""",
        "xl/worksheets/sheet1.xml": """<?xml version="1.0" encoding="UTF-8"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
 xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
 <sheetData>
  <row r="1">
   <c r="A1" t="inlineStr"><is><t>企业名称</t></is></c>
   <c r="B1" t="inlineStr"><is><t>JD名称</t></is></c>
   <c r="C1" t="inlineStr"><is><t>招聘地区</t></is></c>
   <c r="D1" t="inlineStr"><is><t>投递链接</t></is></c>
  </row>
  <row r="2">
   <c r="A2" t="inlineStr"><is><t>Example Inc.</t></is></c>
   <c r="B2" t="inlineStr"><is><t>Graduate Business Analyst</t></is></c>
   <c r="C2" t="inlineStr"><is><t>上海</t></is></c>
   <c r="D2" t="inlineStr"><is><t>点击投递</t></is></c>
  </row>
 </sheetData>
 <hyperlinks><hyperlink ref="D2" r:id="rIdApply"/></hyperlinks>
</worksheet>""",
        "xl/worksheets/_rels/sheet1.xml.rels": """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Id="rIdApply" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink"
  Target="https://careers.example.com/jobs/graduate-analyst" TargetMode="External"/>
</Relationships>""",
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)


def main():
    registry = json.load(open(os.path.join(APP, "document_sources.json"), encoding="utf-8"))
    sources = registry["sources"]
    assert sources
    assert len({item["url"].split("?")[0] for item in sources}) == len(sources)
    configured_ids = {item["id"] for item in config.SOURCES}
    assert {item["id"] for item in sources} <= configured_ids
    assert "td_niuma_delivery" in {item["id"] for item in sources}
    assert "fs27_early" not in {item["id"] for item in sources}
    assert set(server.Handler._ALLOWED_SOURCES) == configured_ids
    public_browser_sources = {
        item["id"] for item in sources if item.get("publicBrowserCapture")
    }
    assert public_browser_sources == {"td27_delivery"}
    assert all(
        item.get("requiresLogin") is False
        for item in sources if item["id"] in public_browser_sources
    )

    payload = {
        "rows": [
            ["欢迎加入求职群", "", "", "", "", "", "", "", "", "", "", ""],
            ["更新时间", "行业分类", "企业名称", "企业性质", "学历要求", "专业要求", "经验要求",
             "薪资范围", "招聘人数", "招聘方向", "招聘地区", "招聘岗位"],
            ["2026/7/22", "科技/互联网", "星纵物联", "私企/大厂", "本科及以上", "计算机相关",
             "不限", "15-25K", "3人", "后端研发", "厦门、杭州", "应用开发工程师"],
        ]
    }
    jobs = collectors.parse_tabular_export(payload, "wps_summary")
    assert len(jobs) == 1
    job = jobs[0]
    assert job["company"] == "星纵物联"
    assert job["position"] == "应用开发工程师"
    assert job["industry"] == "科技/互联网"
    assert job["company_nature"] == "私企/大厂"
    assert job["location"] == "厦门、杭州"
    assert job["education"] == "本科及以上"
    assert job["major"] == "计算机相关"
    assert job["experience"] == "不限"
    assert job["salary"] == "15-25K"
    assert job["headcount"] == "3人"
    assert job["position_direction"] == "后端研发"
    assert job["_source_row_number"] == 3
    assert job["sources"] == ["wps_summary"]

    duplicate_rows = {
        "sheets": [{"id": "sheet-stable", "rows": [
            ["企业名称", "招聘岗位", "工作地点"],
            ["同一公司", "数据分析师", "北京"],
            ["同一公司", "数据分析师", "北京"],
        ]}]
    }
    occurrences = collectors.parse_tabular_export(duplicate_rows, "wps_summary")
    assert len(occurrences) == 2
    assert [item["_source_row_number"] for item in occurrences] == [2, 3]
    assert len({item["source_job_key"] for item in occurrences}) == 2
    assert occurrences[0]["source_job_key"].endswith(":occ:1")
    assert occurrences[1]["source_job_key"].endswith(":occ:2")

    with tempfile.TemporaryDirectory(prefix="jobradar-xlsx-") as temp_dir:
        xlsx_path = os.path.join(temp_dir, "source.xlsx")
        _write_minimal_xlsx(xlsx_path)
        workbook = collectors.parse_xlsx_export(xlsx_path)
        xlsx_jobs = collectors.parse_tabular_export(workbook, "wps_foreign_july")
        assert len(xlsx_jobs) == 1
        assert xlsx_jobs[0]["company"] == "Example Inc."
        assert xlsx_jobs[0]["position"] == "Graduate Business Analyst"
        assert xlsx_jobs[0]["apply_url"] == "https://careers.example.com/jobs/graduate-analyst"

    print("[OK] 动态来源注册一致，WPS/腾讯/飞书导出均进入统一归一化入口")


if __name__ == "__main__":
    main()
