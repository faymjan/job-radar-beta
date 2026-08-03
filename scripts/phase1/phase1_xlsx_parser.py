#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Phase1 · XLSX 多Sheet结构化解析器

接收 WorkBuddy-A 通过官方导出获得的 XLSX/CSV 结构化文件,
对每个 Sheet 独立解析并输出行数统计。

复用 app/collectors/__init__.py 的 parse_xlsx_export (标准库 zipfile+xml),
扩展为多Sheet独立统计。

用法:
  python3 phase1_xlsx_parser.py --xlsx <file.xlsx> --source-id <sid> --doc-id <did>
  python3 phase1_xlsx_parser.py --csv-dir <dir> --manifest <manifest.json>

输出: 逐Sheet行数统计 JSON
"""
import os, sys, json, re, zipfile, io, csv, argparse, hashlib, datetime
from collections import defaultdict

# 复用 collectors 的 XLSX 解析和字段映射逻辑
# (不导入app模块, 内联关键逻辑以避免依赖问题)

FIELD_KEYS = {
    "company":   ["企业名称","公司名称","公司","雇主","单位","company"],
    "position":  ["招聘岗位","岗位","职位","jd名称","title","post","position","pos"],
    "location":  ["工作地点","工作地","城市","地点","地区","location","loc"],
    "industry":  ["行业大类","所属行业","行业","领域","industry","ind"],
    "company_nature": ["企业性质","公司性质","单位性质","公司类型","企业类型","单位类型","company_nature","nature"],
    "deadline":  ["截止时间","截止日期","投递截止","报名截止","截止","due","deadline","dead"],
    "jiebie":    ["招聘对象","面向届","届别","届","年级","jiebie","grade"],
    "batch":     ["招聘类型","类别","批次","提前批","正式批","批","阶段","batch","type"],
    "apply_url": ["投递方式","投递链接","相关链接","网申链接","投递","网申","报名","申请","url","apply","apply_url"],
    "notice_url":["官方公告","招聘公告","公告","notice"],
    "recruit_status": ["网申状态","招聘状态","投递状态","岗位状态","recruit_status","status"],
    "requirements": ["要求","职责","jd","任职","qualification","描述"],
}
_EXCLUDE_FIELD_NAMES = {"更新时间","序号","内推码","内推码/备注","备注","是否笔试"}
_CLASSIFICATION_COMPANIES = {"民营企业","民营","民企","央国企","央企","国企","外企","中外合资","合资",
                              "股份制","事业单位","互联网","上市公司","独角兽"}
_CATEGORY_NAME_RE = re.compile(
    r"^(?:国有企业|国企|央企|央国企|民营企业|民营|民企|私企|外资企业|外企|外资|"
    r"外商独资企业|外商独资|中外合资|合资企业|合资|股份制企业|股份制|事业单位|上市公司|"
    r"互联网|独角兽|其他企业)(?:[（(][^()（）]{0,60}[）)])?$"
)
_PROMPT_POSITIONS = {"\\","选择岗位","点击链接","请点击","更多岗位","详见","查看详情","见链接","/"}
_COLLECTION_KEYWORDS = ["实习生岗位","详情见官网","下属单位","各岗位","多个岗位","详见官网",
                        "招聘项目","岗位合集","众多岗位","各类岗位","多个职位","见官网"]

def _match_field(key):
    k = (key or "").strip().lower()
    if not k: return None
    if "jd名称" in k or "jd name" in k: return "position"
    if any(alias in k for alias in ("网申状态","招聘状态","投递状态","岗位状态","recruit_status")): return "recruit_status"
    if any(alias in k for alias in ("企业性质","公司性质","单位性质","公司类型","企业类型","单位类型","company_nature","nature")): return "company_nature"
    if (key or "").strip() in _EXCLUDE_FIELD_NAMES: return None
    for field, kws in FIELD_KEYS.items():
        for kw in kws:
            if kw.lower() in k: return field
    return None

def _is_valid_job(company, position):
    company = (company or "").strip(); position = (position or "").strip()
    if not position: return False
    if company in _CLASSIFICATION_COMPANIES or _CATEGORY_NAME_RE.fullmatch(company): return False
    if position in _PROMPT_POSITIONS: return False
    if not re.sub(r"[\s\\/,，、（）()【】\[\]|／]", "", position): return False
    return True

def _is_job_collection(position, company=""):
    s = position or ""
    for kw in _COLLECTION_KEYWORDS:
        if kw in s: return True
    if len(s) >= 20 and (s.count("类") + s.count("/")) >= 4: return True
    return False

def _clean_deadline(s):
    s = (s or "").strip()
    if s and s.isdigit() and len(s) >= 8: return ""
    return s

def parse_xlsx_multi_sheet(path):
    """解析 XLSX 文件, 返回 {sheets: [{name, rows: [[header...], [val...]]}]}.
    复用 collectors.parse_xlsx_export 逻辑 (标准库 zipfile+xml)."""
    with open(path, "rb") as f:
        data = f.read()
    archive = zipfile.ZipFile(io.BytesIO(data))
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
          "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
    pns = {"p": "http://schemas.openxmlformats.org/package/2006/relationships"}
    shared = []
    if "xl/sharedStrings.xml" in archive.namelist():
        root = __import__("xml.etree.ElementTree", fromlist=["ET"]).fromstring(archive.read("xl/sharedStrings.xml"))
        for item in root.findall("m:si", ns):
            shared.append("".join(node.text or "" for node in item.iter() if node.tag.endswith("}t")))
    import xml.etree.ElementTree as ET
    workbook = ET.fromstring(archive.read("xl/workbook.xml"))
    workbook_rels = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
    targets = {rel.attrib.get("Id"): rel.attrib.get("Target","") for rel in workbook_rels.findall("p:Relationship", pns)}
    sheets = []
    for sheet in workbook.findall("m:sheets/m:sheet", ns):
        rid = sheet.attrib.get("{%s}id" % ns["r"])
        target = targets.get(rid, "")
        if not target: continue
        sheet_path = target.lstrip("/")
        if not sheet_path.startswith("xl/"): sheet_path = "xl/" + sheet_path
        if sheet_path not in archive.namelist(): continue
        # hyperlinks
        hyperlinks = {}
        rel_path = sheet_path.rsplit("/",1)[0] + "/_rels/" + sheet_path.rsplit("/",1)[1] + ".rels"
        rel_targets = {}
        if rel_path in archive.namelist():
            rel_root = ET.fromstring(archive.read(rel_path))
            rel_targets = {rel.attrib.get("Id"): rel.attrib.get("Target","") for rel in rel_root.findall("p:Relationship", pns)}
        sheet_root = ET.fromstring(archive.read(sheet_path))
        for link in sheet_root.findall(".//m:hyperlink", ns):
            ref = link.attrib.get("ref",""); rid2 = link.attrib.get("{%s}id" % ns["r"])
            url = rel_targets.get(rid2,"")
            if ref and url: hyperlinks[ref] = url
        rows = []
        for row in sheet_root.findall(".//m:sheetData/m:row", ns):
            values = {}; max_col = -1
            for cell in row.findall("m:c", ns):
                ref = cell.attrib.get("r","")
                letters = re.match(r"[A-Z]+", ref.upper())
                col = 0
                if letters:
                    for ch in letters.group(0): col = col * 26 + ord(ch) - 64
                    col -= 1
                max_col = max(max_col, col)
                ct = cell.attrib.get("t")
                vn = cell.find("m:v", ns); il = cell.find("m:is", ns)
                val = ""
                if il is not None:
                    val = "".join(n.text or "" for n in il.iter() if n.tag.endswith("}t"))
                elif vn is not None:
                    val = vn.text or ""
                    if ct == "s":
                        try: val = shared[int(val)]
                        except: pass
                    elif ct == "b":
                        val = "是" if val == "1" else "否"
                lnk = hyperlinks.get(ref,"")
                if lnk.lower().startswith(("http://","https://")): val = lnk
                values[col] = val
            if max_col >= 0:
                rows.append([values.get(i,"") for i in range(max_col+1)])
        if rows:
            sheets.append({"name": sheet.attrib.get("name",""), "rows": rows})
    if not sheets: raise ValueError("XLSX 中没有可读工作表数据")
    return {"sheets": sheets}

def _xlsx_col_index(ref):
    letters = re.match(r"[A-Z]+", str(ref or "").upper())
    if not letters: return 0
    v = 0
    for ch in letters.group(0): v = v * 26 + ord(ch) - 64
    return v - 1

def analyze_sheet(sheet_name, rows):
    """对单个 Sheet 做行数统计.
    返回: physicalRows, nonEmptyRows, validJobRows, nonJobOrGuidanceRows,
         parseRejectedRows, uniqueSourceRecords, duplicateWithinSheet,
         multiPositionRows, splitOpeningCount
    """
    if not rows:
        return {"physicalRows": 0, "nonEmptyRows": 0, "validJobRows": 0,
                "nonJobOrGuidanceRows": 0, "parseRejectedRows": 0,
                "uniqueSourceRecords": 0, "duplicateWithinSheet": 0,
                "multiPositionRows": 0, "splitOpeningCount": 0}

    # 找表头行
    header_index = None; headers = []; semantic = []
    for idx, row in enumerate(rows[:30]):
        if not isinstance(row, list): continue
        recognized = [_match_field(str(c or "")) for c in row]
        score = len({f for f in recognized if f})
        has_identity = "company" in recognized and "position" in recognized
        if has_identity or score >= 2:
            header_index = idx; headers = [str(c or "").strip() for c in row]
            semantic = recognized; break

    physical_rows = len(rows) - (header_index + 1 if header_index is not None else 0)
    if header_index is None:
        return {"physicalRows": len(rows), "nonEmptyRows": 0, "validJobRows": 0,
                "nonJobOrGuidanceRows": len(rows), "parseRejectedRows": 0,
                "uniqueSourceRecords": 0, "duplicateWithinSheet": 0,
                "multiPositionRows": 0, "splitOpeningCount": 0,
                "note": "未找到表头, 全部计为非岗位"}

    # 逐行分析
    non_empty = 0; valid_jobs = 0; non_job = 0; rejected = 0
    job_records = []; seen_keys = set(); dup_count = 0
    multi_pos = 0; split_count = 0

    for row in rows[header_index + 1:]:
        if not isinstance(row, list): continue
        # 提取语义字段
        vals = {f: "" for f in ("company","position","location","industry","deadline",
                                 "jiebie","batch","apply_url","notice_url","recruit_status",
                                 "requirements","company_nature")}
        for i in range(min(len(headers), len(row))):
            f = semantic[i] if i < len(semantic) else None
            if f and f in vals and not vals[f]:
                v = str(row[i] or "").strip()
                if v: vals[f] = v

        company = vals["company"]; position = vals["position"]
        name_reasons = []
        if company in _CLASSIFICATION_COMPANIES or _CATEGORY_NAME_RE.fullmatch(company):
            vals["company_nature"] = vals["company_nature"] or company
            company = ""
            name_reasons = ["INVALID_PUBLIC_NAME", "CATEGORY_LABEL_AS_NAME"]
        elif not company:
            name_reasons = ["INVALID_PUBLIC_NAME"]
            if (vals["company_nature"] in _CLASSIFICATION_COMPANIES
                    or _CATEGORY_NAME_RE.fullmatch(vals["company_nature"])):
                name_reasons.append("CATEGORY_LABEL_AS_NAME")
        if not company and not position:
            non_job += 1; continue  # 空行或非岗位
        non_empty += 1

        if not _is_valid_job(company, position):
            rejected += 1; continue

        if _is_job_collection(position, company):
            multi_pos += 1
            # 拆分: 粗略按 / 、 等分隔
            parts = re.split(r"[/、，,；;]", position)
            parts = [p.strip() for p in parts if p.strip() and len(p.strip()) >= 2]
            split_count += max(len(parts), 1) if parts else 1
        else:
            split_count += 1

        # 稳定键 (source_id + doc_id + sheet_id + row_index 在调用方构建)
        job_key = f"{company}|{position}|{vals.get('location','')}"
        if job_key in seen_keys:
            dup_count += 1
        else:
            seen_keys.add(job_key)
            valid_jobs += 1
            job_records.append({"company": company, "position": position,
                               "location": vals.get("location",""), "batch": vals.get("batch", ""),
                               "company_nature": vals.get("company_nature", ""),
                               "company_name_status": "NAME_PENDING" if not company else "",
                               "public_name_status": "INVALID_PUBLIC_NAME" if not company else "",
                               "public_name_reasons": name_reasons})

    return {
        "physicalRows": physical_rows,
        "nonEmptyRows": non_empty,
        "validJobRows": valid_jobs,
        "nonJobOrGuidanceRows": non_job,
        "parseRejectedRows": rejected,
        "uniqueSourceRecords": valid_jobs,
        "duplicateWithinSheet": dup_count,
        "multiPositionRows": multi_pos,
        "splitOpeningCount": split_count,
        "header_found": header_index is not None,
        "headers": headers[:15],
        "semantic_fields": [f for f in semantic if f],
    }

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--xlsx", help="单个 XLSX 文件路径")
    ap.add_argument("--csv-dir", help="CSV 文件目录 (每文件一个Sheet)")
    ap.add_argument("--source-id", help="source_id (如 td1)")
    ap.add_argument("--doc-id", help="provider_document_id")
    ap.add_argument("--manifest", help="manifest.json (含 Sheet 清单)")
    args = ap.parse_args()

    results = []
    if args.xlsx:
        if not os.path.isfile(args.xlsx):
            print(f"FATAL: {args.xlsx} not found"); sys.exit(3)
        wb = parse_xlsx_multi_sheet(args.xlsx)
        for sheet in wb["sheets"]:
            stats = analyze_sheet(sheet["name"], sheet["rows"])
            stats["source_id"] = args.source_id or ""
            stats["provider_document_id"] = args.doc_id or ""
            stats["sheet_name"] = sheet["name"]
            stats["source_sheet_key"] = f"{args.source_id or ''}:{args.doc_id or ''}:{sheet['name']}"
            results.append(stats)
    elif args.csv_dir:
        for fname in sorted(os.listdir(args.csv_dir)):
            if not fname.endswith(".csv"): continue
            path = os.path.join(args.csv_dir, fname)
            with open(path, "r", encoding="utf-8-sig") as f:
                reader = csv.reader(f)
                rows = list(reader)
            stats = analyze_sheet(fname, rows)
            stats["source_id"] = args.source_id or ""
            stats["sheet_name"] = fname
            results.append(stats)

    report = {
        "parsed_at": datetime.datetime.now().isoformat(),
        "results": results,
        "summary": {
            "total_sheets": len(results),
            "total_physicalRows": sum(r.get("physicalRows",0) for r in results),
            "total_validJobRows": sum(r.get("validJobRows",0) for r in results),
            "total_splitOpeningCount": sum(r.get("splitOpeningCount",0) for r in results),
        }
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
