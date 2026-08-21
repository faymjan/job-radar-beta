"""Small dependency-free XLSX exports for unresolved governance handoff."""

from __future__ import annotations

import datetime
import io
import zipfile
from xml.sax.saxutils import escape


def _cell(value):
    text = "" if value is None else str(value)
    return '<c t="inlineStr"><is><t xml:space="preserve">{}</t></is></c>'.format(
        escape(text)
    )


def build_xlsx(headers, rows, *, sheet_name="review"):
    """Return a valid, portable XLSX byte stream using only the stdlib."""
    all_rows = [list(headers)] + [list(row) for row in rows]
    body = []
    for row_number, row in enumerate(all_rows, 1):
        body.append('<row r="{}">{}</row>'.format(
            row_number, "".join(_cell(value) for value in row)))
    sheet = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
             '<sheetData>{}</sheetData></worksheet>').format("".join(body))
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    files = {
        "[Content_Types].xml": """<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>
<Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\">
<Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/>
<Default Extension=\"xml\" ContentType=\"application/xml\"/>
<Override PartName=\"/xl/workbook.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml\"/>
<Override PartName=\"/xl/worksheets/sheet1.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml\"/>
<Override PartName=\"/docProps/core.xml\" ContentType=\"application/vnd.openxmlformats-package.core-properties+xml\"/>
</Types>""",
        "_rels/.rels": """<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>
<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">
<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument\" Target=\"xl/workbook.xml\"/>
<Relationship Id=\"rId2\" Type=\"http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties\" Target=\"docProps/core.xml\"/>
</Relationships>""",
        "xl/workbook.xml": """<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>
<workbook xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\" xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\">
<sheets><sheet name=\"{}\" sheetId=\"1\" r:id=\"rId1\"/></sheets></workbook>""".format(
            escape(str(sheet_name)[:31] or "review")),
        "xl/_rels/workbook.xml.rels": """<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>
<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">
<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet\" Target=\"worksheets/sheet1.xml\"/>
</Relationships>""",
        "xl/worksheets/sheet1.xml": sheet,
        "docProps/core.xml": """<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>
<cp:coreProperties xmlns:cp=\"http://schemas.openxmlformats.org/package/2006/metadata/core-properties\" xmlns:dc=\"http://purl.org/dc/elements/1.1/\"><dc:creator>JobRadar governance</dc:creator><dcterms:created xmlns:dcterms=\"http://purl.org/dc/terms/\" xmlns:xsi=\"http://www.w3.org/2001/XMLSchema-instance\" xsi:type=\"dcterms:W3CDTF\">{}</dcterms:created></cp:coreProperties>""".format(now),
    }
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content.encode("utf-8"))
    return output.getvalue()


def unresolved_review_xlsx(rows, field_name):
    headers = [
        "subject_type", "subject_id", "field_name", "normalized_value",
        "display_value", "status", "decision", "source_type", "source_ref",
        "evidence_hash", "evidence_json", "version",
    ]
    values = []
    for item in rows:
        values.append([item.get(key, "") for key in headers])
    return build_xlsx(headers, values, sheet_name=field_name.replace("_", "-")[:31])
