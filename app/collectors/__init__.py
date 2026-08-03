# -*- coding: utf-8 -*-
"""job-radar-beta v4.1.1 · 来源采集适配器包。

重要纪律(对应验收要求 #一/#五/#八):
- 四个真实来源(td1/td4/fs24/xiaolin)均为登录态来源, 服务器端没有浏览器登录态(CDP 9222)时
  不可直读。适配器在无法读取时必须抛出 SourceUnavailable, 由 tasks.collect 记录
  unavailable 状态 —— 绝不回填合成岗位、绝不伪造成功、绝不因此关闭已有岗位。
- 复用工作区已建好的真实采集/解析逻辑: 适配器消费工作区采集器产出的「真实导出格式」
  (腾讯文档 grid 解析记录 / 飞书 recordMap / 小林多附表归一化行), 而非简单透传
  {"jobs":[...]}。运维如需导入某来源的实时采集结果, 可将真实导出文件经环境变量
  JOBRADAR_COLLECT_<ID>(如 JOBRADAR_COLLECT_TD1) 指向; 适配器将解析并归一化为岗位字典。
- 若来源确实只依赖本地 Chrome 登录态, 适配器如实抛 SourceUnavailable(标记「需要客户端同步」),
  绝不声称「服务端自动化监控」。
"""
import os, json, sys, abc, re, hashlib, io, zipfile, datetime
import xml.etree.ElementTree as ET

# 允许适配器导入 app 顶层模块(config 等)
APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from canonical import canonical_job_key, canonical_key_repr
from store import detect_rolling_evidence

# 字段中文/英文关键词 → 语义字段(有序; deadline 在 apply_url 之前, 避免「投递截止」误入 apply_url)
FIELD_KEYS = {
    "company":   ["企业名称", "公司名称", "公司", "雇主", "单位", "company"],
    "position":  ["招聘岗位", "岗位", "职位", "jd名称", "title", "post", "position", "pos"],
    "location":  ["工作地点", "工作地", "城市", "地点", "地区", "location", "loc"],
    "industry":  ["行业大类", "所属行业", "行业", "领域", "industry", "ind"],
    "company_nature": ["企业性质", "公司性质", "单位性质", "公司类型", "企业类型", "单位类型", "company_nature", "nature"],
    "deadline":  ["截止时间", "截止日期", "投递截止", "报名截止", "截止", "due", "deadline", "dead"],
    "jiebie":    ["招聘对象", "面向届", "届别", "届", "年级", "jiebie", "grade"],
    "batch":     ["招聘类型", "类别", "批次", "提前批", "正式批", "批", "阶段", "batch", "type"],
    "apply_url": ["投递方式", "投递链接", "相关链接", "网申链接", "投递", "网申", "报名", "申请", "url", "apply", "apply_url"],
    "notice_url":["官方公告", "招聘公告", "公告", "notice"],
    "recruit_status": ["网申状态", "招聘状态", "投递状态", "岗位状态",
                       "recruit_status", "recruit status", "status"],
    "requirements": ["要求", "职责", "jd", "任职", "qualification", "描述"],
    "position_direction": ["招聘方向", "岗位方向", "职能方向", "业务方向", "position_direction", "direction"],
    "education": ["学历要求", "最低学历", "学历", "学位要求", "学位", "education", "degree"],
    "major": ["专业要求", "所需专业", "专业", "major"],
    "experience": ["经验要求", "工作经验", "实习经验", "经验", "experience"],
    "salary": ["薪资范围", "薪酬范围", "薪资", "薪酬", "工资", "年薪", "月薪", "待遇", "salary"],
    "headcount": ["招聘人数", "需求人数", "计划人数", "人数", "名额", "headcount", "openings"],
}
# 明确「非岗位字段」的列名(企业性质/公司类型/网申状态/更新时间/序号/内推码/是否笔试 等),
# 不得映射为 company/deadline 等(避免企业性质→公司、更新时间→截止 的串列污染)。
_EXCLUDE_FIELD_NAMES = {
    "更新时间", "序号", "内推码", "内推码/备注", "备注", "是否笔试",
}
# 无效 company: 企业性质分类值(不是真实公司名)
_CLASSIFICATION_COMPANIES = {
    "民营企业", "民营", "民企", "央国企", "央企", "国企", "外企", "中外合资", "合资",
    "股份制", "事业单位", "互联网", "上市公司", "独角兽",
}
_CATEGORY_NAME_RE = re.compile(
    r"^(?:国有企业|国企|央企|央国企|民营企业|民营|民企|私企|外资企业|外企|外资|"
    r"外商独资企业|外商独资|中外合资|合资企业|合资|股份制企业|股份制|事业单位|上市公司|"
    r"互联网|独角兽|其他企业)(?:[（(][^()（）]{0,60}[）)])?$"
)
# 无效 position: 提示文字 / 占位符
_PROMPT_POSITIONS = {"\\", "选择岗位", "点击链接", "请点击", "更多岗位", "详见", "查看详情", "见链接", "/"}


def _cell_text(cell):
    """从 grid 单元格(可能是 {value,link,merged} 或纯字符串)取文本。"""
    if isinstance(cell, dict):
        return (cell.get("value") or "").strip()
    return (str(cell) or "").strip()


def _cell_link(cell):
    """从 grid 单元格取超链接(投递链接常以 link 承载, value 为空)。"""
    if isinstance(cell, dict):
        lnk = (cell.get("link") or "").strip()
        return lnk
    return ""


def _match_field(key):
    """根据列名/字段名推断语义字段(带排除表, 防串列污染)。"""
    k = (key or "").strip().lower()
    if not k:
        return None
    if "jd名称" in k or "jd name" in k:
        return "position"
    structured_fields = (
        ("position_direction", ("招聘方向", "岗位方向", "职能方向", "业务方向",
                                "position_direction", "position direction")),
        ("education", ("学历要求", "最低学历", "学历", "学位要求", "学位", "education", "degree")),
        ("major", ("专业要求", "所需专业", "专业", "major")),
        ("experience", ("经验要求", "工作经验", "实习经验", "经验", "experience")),
        ("salary", ("薪资范围", "薪酬范围", "薪资", "薪酬", "工资", "年薪", "月薪", "待遇", "salary")),
        ("headcount", ("招聘人数", "需求人数", "计划人数", "人数", "名额", "headcount", "openings")),
    )
    for field, aliases in structured_fields:
        if any(alias in k for alias in aliases):
            return field
    if any(alias in k for alias in ("网申状态", "招聘状态", "投递状态", "岗位状态",
                                    "recruit_status", "recruit status")):
        return "recruit_status"
    # 性质/类型列必须在通用的「公司」关键字前识别，避免再次串列。
    if any(alias in k for alias in ("企业性质", "公司性质", "单位性质", "公司类型", "企业类型", "单位类型", "company_nature", "nature")):
        return "company_nature"
    # 精确排除: 企业性质/公司类型/更新时间 等绝不当 company/deadline
    if (key or "").strip() in _EXCLUDE_FIELD_NAMES:
        return None
    for field, kws in FIELD_KEYS.items():
        for kw in kws:
            if kw.lower() in k:
                return field
    return None


def _clean_deadline(s):
    """截止文本清洗: 纯长数字串(如腾讯文档记录 ID '4676584142501052416')不是日期 → 置空。"""
    s = (s or "").strip()
    if s and s.isdigit() and len(s) >= 8:
        return ""   # 长数字 ID 不是可信截止日期
    return s


def _is_valid_job(company, position):
    """Keep a valid opening even when its company identity needs review."""
    company = (company or "").strip()
    position = (position or "").strip()
    if not position:
        return False
    if _is_category_company_name(company):
        return False
    if position in _PROMPT_POSITIONS:
        return False
    # position 仅含标点/反斜杠/空白 → 无效
    if not re.sub(r"[\s\\/,，、（）()【】\[\]|／]", "", position):
        return False
    return True


def _is_category_company_name(value):
    value = (value or "").strip()
    return bool(value in _CLASSIFICATION_COMPANIES or _CATEGORY_NAME_RE.fullmatch(value))


def _prepare_company_identity(company, company_nature):
    """Keep category-only rows traceable without exposing a category as identity."""
    company = (company or "").strip()
    company_nature = (company_nature or "").strip()
    reasons = []
    if _is_category_company_name(company):
        company_nature = company_nature or company
        company = ""
        reasons = ["INVALID_PUBLIC_NAME", "CATEGORY_LABEL_AS_NAME"]
    elif not company:
        reasons = ["INVALID_PUBLIC_NAME"]
        if _is_category_company_name(company_nature):
            reasons.append("CATEGORY_LABEL_AS_NAME")
    return company, company_nature, ("NAME_PENDING" if not company else ""), reasons


def _split_apply(raw):
    """拆分投递字段(验收 #一.1): http/https → apply_url; 否则 → apply_instruction(文末扫码/邮箱投递等说明)。
    返回 (apply_url, apply_instruction)。apply_url 缺失的记录保留为网页线索｜待核验, 不计为完整投递链接。"""
    s = (raw or "").strip()
    if s.lower().startswith("http://") or s.lower().startswith("https://"):
        return s, ""
    return "", s


# 岗位合集/招聘项目探测(验收 #一.4): 宽泛职位不伪装成具体岗位
_COLLECTION_KEYWORDS = ["实习生岗位", "详情见官网", "下属单位", "各岗位", "多个岗位", "详见官网",
                        "招聘项目", "岗位合集", "众多岗位", "各类岗位", "多个职位", "见官网"]


def _is_job_collection(position, company=""):
    """判定是否为岗位合集/招聘项目(宽泛职位, 非具体岗位)。"""
    s = (position or "")
    for kw in _COLLECTION_KEYWORDS:
        if kw in s:
            return True
    # position 过长且含多个「类」/「等」分隔 → 疑似合集(如「研发类产品&市场类运营类视觉类语言类综合类」)
    if len(s) >= 20 and (s.count("类") + s.count("/")) >= 4:
        return True
    return False

class SourceUnavailable(Exception):
    """来源不可读(无登录态/无导入文件)。必须由上层记录状态, 不得被吞掉或伪造。"""
    def __init__(self, source_id, detail=""):
        self.source_id = source_id
        self.detail = detail
        super().__init__(f"来源 {source_id} 不可读: {detail}")

class SourceParseError(Exception):
    """真实导出解析失败(格式不符)。上层应记录 error 状态。"""
    def __init__(self, source_id, detail=""):
        self.source_id = source_id
        self.detail = detail
        super().__init__(f"来源 {source_id} 解析失败: {detail}")


def _xlsx_column_index(cell_ref):
    letters = re.match(r"[A-Z]+", str(cell_ref or "").upper())
    if not letters:
        return 0
    value = 0
    for char in letters.group(0):
        value = value * 26 + ord(char) - 64
    return value - 1


def parse_xlsx_export(source):
    """Read an authorized local XLSX export with Python's standard library.

    Formulas are not executed. Hyperlinks are resolved from the workbook
    relationship files, and an HTTP target is used as the cell value so apply
    links survive table normalization.
    """
    if isinstance(source, (bytes, bytearray)):
        data = source
    else:
        with open(source, "rb") as source_file:
            data = source_file.read()
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except Exception as exc:
        raise ValueError(f"XLSX 压缩包不可读: {exc}")
    namespace = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
                 "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
    package_rel_ns = {"p": "http://schemas.openxmlformats.org/package/2006/relationships"}
    shared = []
    if "xl/sharedStrings.xml" in archive.namelist():
        root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
        for item in root.findall("m:si", namespace):
            shared.append("".join(node.text or "" for node in item.iter()
                                  if node.tag.endswith("}t")))
    workbook = ET.fromstring(archive.read("xl/workbook.xml"))
    workbook_rels = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
    targets = {
        rel.attrib.get("Id"): rel.attrib.get("Target", "")
        for rel in workbook_rels.findall("p:Relationship", package_rel_ns)
    }
    sheets = []
    for sheet in workbook.findall("m:sheets/m:sheet", namespace):
        relation_id = sheet.attrib.get("{%s}id" % namespace["r"])
        target = targets.get(relation_id, "")
        if not target:
            continue
        sheet_path = target.lstrip("/")
        if not sheet_path.startswith("xl/"):
            sheet_path = "xl/" + sheet_path
        if sheet_path not in archive.namelist():
            continue
        hyperlinks = {}
        rel_path = sheet_path.rsplit("/", 1)[0] + "/_rels/" + sheet_path.rsplit("/", 1)[1] + ".rels"
        rel_targets = {}
        if rel_path in archive.namelist():
            rel_root = ET.fromstring(archive.read(rel_path))
            rel_targets = {
                rel.attrib.get("Id"): rel.attrib.get("Target", "")
                for rel in rel_root.findall("p:Relationship", package_rel_ns)
            }
        sheet_root = ET.fromstring(archive.read(sheet_path))
        for link in sheet_root.findall(".//m:hyperlink", namespace):
            ref = link.attrib.get("ref", "")
            rid = link.attrib.get("{%s}id" % namespace["r"])
            target_url = rel_targets.get(rid, "")
            if ref and target_url:
                hyperlinks[ref] = target_url
        rows = []
        for row in sheet_root.findall(".//m:sheetData/m:row", namespace):
            values = {}
            max_col = -1
            for cell in row.findall("m:c", namespace):
                ref = cell.attrib.get("r", "")
                col = _xlsx_column_index(ref)
                max_col = max(max_col, col)
                cell_type = cell.attrib.get("t")
                value_node = cell.find("m:v", namespace)
                inline = cell.find("m:is", namespace)
                value = ""
                if inline is not None:
                    value = "".join(node.text or "" for node in inline.iter() if node.tag.endswith("}t"))
                elif value_node is not None:
                    value = value_node.text or ""
                    if cell_type == "s":
                        try:
                            value = shared[int(value)]
                        except (ValueError, IndexError):
                            value = ""
                    elif cell_type == "b":
                        value = "是" if value == "1" else "否"
                link = hyperlinks.get(ref, "")
                if link.lower().startswith(("http://", "https://")):
                    value = link
                values[col] = value
            if max_col >= 0:
                rows.append([values.get(index, "") for index in range(max_col + 1)])
        if rows:
            sheets.append({"name": sheet.attrib.get("name", ""), "rows": rows})
    if not sheets:
        raise ValueError("XLSX 中没有可读工作表数据")
    return {"sheets": sheets}

class SourceAdapter(abc.ABC):
    id = None
    name = None
    requires_login = True
    capability = "client_sync"   # 默认: 依赖本地 Chrome 登录态, 需客户端同步

    @abc.abstractmethod
    def collect(self, **opts):
        """返回归一化岗位字典列表(每个含 source_job_key); 读取失败抛 SourceUnavailable/SourceParseError。"""
        raise NotImplementedError

    def _load_raw(self, env_var, opts):
        p = opts.get("path") or os.environ.get(env_var) or ""
        if not p or not os.path.isfile(p):
            raise SourceUnavailable(self.id,
                "服务器端无可用的浏览器登录态(CDP)或导入文件; 该登录态来源不可直读, 已记录 unavailable 状态(需要客户端同步)")
        try:
            if p.lower().endswith(".xlsx"):
                return parse_xlsx_export(p)
            with open(p, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            raise SourceUnavailable(self.id, f"导入文件读取失败: {e}")

def _to_v4_job(company, position, location="", industry="", requirements="",
               apply_url="", deadline_at="", jiebie_years=None, batch="", source_job_key="",
               source_id="", official_job_id="", ats_id="", notice_url="", apply_instruction="",
               company_nature="", recruit_status="", position_direction="", education="",
               major="", experience="", salary="", headcount="", source_lineage=None,
               company_name_status="", public_name_status="", public_name_reasons=None):
    """构造 v4 岗位字典(与 pool_job_to_v4 同构), 附带 source_job_key 供出现轨迹使用。

    去重键统一调用 canonical_job_key()(验收 #二): 与基线导入共用同一套标准化
    与优先级, 保证同一真实岗位在两条路径得到相同 job_id。source_job_key 绝不参与
    job_id(只用于 job_source_occurrences 轨迹)。

    截止字段: deadline_at 为来源原始文本(可能是日期或「招满即止」), deadline_raw 原样保留,
    deadline_evidence 由原始文本探测滚动证据; 最终状态由 store.upsert_job 统一重算(验收 #三)。
    apply_url 仅含 http/https 链接; 非链接投递说明(文末扫码/邮箱投递)放入 apply_instruction,
    缺 http 链接的记录由 flag_web_clue_jobs 标记为「网页线索｜待核验」(验收 #一.1/#一.4)。
    """
    company = (company or "").strip()
    position = (position or "").strip()
    location = (location or "").strip()
    batch = (batch or "").strip()
    apply_url = (apply_url or "").strip()
    notice_url = (notice_url or "").strip()
    apply_instruction = (apply_instruction or "").strip()
    deadline_raw = (deadline_at or "").strip()
    deadline_evidence = detect_rolling_evidence(deadline_raw)
    job_id = canonical_job_key(company=company, position=position, location=location,
                               jiebie_years=jiebie_years, batch=batch, apply_url=apply_url,
                               official_job_id=official_job_id, ats_id=ats_id)
    job = {
        "job_id": job_id,
        "job_key": canonical_key_repr(company=company, position=position, location=location,
                                      jiebie_years=jiebie_years, batch=batch, apply_url=apply_url,
                                      official_job_id=official_job_id, ats_id=ats_id),
        "company": company,
        "position": position,
        "location": location,
        "industry": (industry or "").strip(),
        "company_nature": (company_nature or "").strip(),
        "batch": batch,
        "jiebie_years": jiebie_years or [],
        "requirements": (requirements or "").strip(),
        "position_direction": (position_direction or "").strip(),
        "education": (education or "").strip(),
        "major": (major or "").strip(),
        "experience": (experience or "").strip(),
        "salary": (salary or "").strip(),
        "headcount": (headcount or "").strip(),
        "apply_url": apply_url,
        "apply_instruction": apply_instruction,
        "notice_url": notice_url,
        "deadline_status": "OPEN",   # 占位; upsert_job 会按 deadline_at/raw/evidence 重算
        "days_left": None,
        "deadline_at": deadline_raw,
        "deadline_raw": deadline_raw,
        "deadline_evidence": deadline_evidence,
        "recruit_status": (recruit_status or "").strip(),
        "sources": [source_id] if source_id else [],
        "source_job_key": source_job_key,
        "job_collection": 1 if _is_job_collection(position, company) else 0,
    }
    if company_name_status:
        job["company_name_status"] = company_name_status
    if public_name_status:
        job["public_name_status"] = public_name_status
    if public_name_reasons:
        job["public_name_reasons"] = list(public_name_reasons)
    for key, value in (source_lineage or {}).items():
        if value not in (None, ""):
            job[key] = value
    return job

def parse_tencent_grid(records, source_id):
    """解析腾讯文档 grid 解析产物(parse_td_grid.py 输出)。
    记录形状: [{sheet_id, row_index, fields:{col_name:{value,link,merged}}} ...]
    关键修正(v4.2): fields 的【键】就是列名(公司名称/招聘岗位/工作地点/投递方式...),
    直接按列名映射语义字段(不再用「值匹配探测表头」——那会把企业性质的值「民营企业」
    当成公司、把内推码/备注的值「\\」当成岗位)。投递链接取自 投递方式/相关链接 的 link
    (value 常为空); 截止时间清洗掉长数字 ID; 企业性质/公司类型 等列被排除, 不污染 company。
    """
    if not isinstance(records, list) or not records:
        raise SourceParseError(source_id, "grid 记录为空或格式不符")
    jobs = []
    skipped_invalid = 0
    for r in records:
        fields = r.get("fields", {}) or {}
        if not isinstance(fields, dict):
            continue
        sid = r.get("sheet_id", "_")
        vals = {f: "" for f in ("company","position","location","industry","company_nature","requirements",
                                 "apply_url","deadline","jiebie","batch","notice_url","recruit_status",
                                 "position_direction","education","major","experience","salary","headcount")}
        links = {}   # semantic field -> link(投递/公告链接常以 link 承载)
        for col, cell in fields.items():
            f = _match_field(col)
            if not f:
                continue
            txt = _cell_text(cell)
            if txt and not vals[f]:
                vals[f] = txt
            lnk = _cell_link(cell)
            if lnk and f not in links:
                links[f] = lnk
        # 投递链接优先级: apply_url 列 link → apply_url 列 value → notice_url 列 link
        raw_apply = links.get("apply_url") or vals.get("apply_url") or links.get("notice_url") or ""
        apply_url, apply_instruction = _split_apply(raw_apply)
        notice_url = links.get("notice_url") or ""
        company, company_nature, company_name_status, public_name_reasons = _prepare_company_identity(
            vals["company"], vals["company_nature"])
        position = vals["position"]
        # 有效岗位准入(v4.2): company/position 必填且非分类值/提示文字
        if not _is_valid_job(company, position):
            skipped_invalid += 1
            continue
        jb = []
        for y in re.findall(r"(\d{2,4})", vals["jiebie"] or ""):
            yi = int(y)
            if yi < 100: yi += 2000
            if 2020 <= yi <= 2032: jb.append(yi)
        deadline_raw = _clean_deadline(vals["deadline"])
        # Row order is only an audit coordinate and must not define identity.
        # Tencent does not expose a permanent row ID in this grid shape, so
        # use a Sheet-scoped business fingerprint that survives row reordering.
        identity = "\0".join((
            str(sid), company, position, vals["location"], apply_url,
            vals["batch"],
        ))
        sk = f"{source_id}:{sid}:biz:{hashlib.sha256(identity.encode()).hexdigest()[:32]}"
        jobs.append(_to_v4_job(company, position, vals["location"], vals["industry"],
                               vals["requirements"], apply_url, deadline_raw,
                               jb, vals["batch"], source_job_key=sk, source_id=source_id,
                               notice_url=notice_url, apply_instruction=apply_instruction,
                               company_nature=company_nature,
                               recruit_status=vals["recruit_status"],
                               position_direction=vals["position_direction"], education=vals["education"],
                               major=vals["major"], experience=vals["experience"], salary=vals["salary"],
                               headcount=vals["headcount"], source_lineage={
                                   "_provider_sheet_id": sid,
                                   "_source_row_number": r.get("row_index") or r.get("row_number"),
                                   "_source_row_coordinate": r.get("row_coordinate") or r.get("row_index") or r.get("row_number"),
                                   "_provider_record_id": r.get("record_id") or r.get("id"),
                               }, company_name_status=company_name_status,
                               public_name_status=("INVALID_PUBLIC_NAME" if company_name_status else ""),
                               public_name_reasons=public_name_reasons))
    if not jobs:
        raise SourceParseError(source_id, f"未能从 grid 解析出任何有效岗位(无效/空 company-position 跳过 {skipped_invalid} 行)")
    return jobs

def parse_feishu_records(raw, source_id):
    """解析飞书多维表格导出(collect_fs24_v2.py 产物: recordMap by rid)。
    支持: {"records":[{record_id, fields}]} / {"recordMap":{rid:{fields}}} / {rid:{fields}}。
    fields 为 {字段名: 值} 字典, 按中文关键词映射到语义字段。
    """
    if isinstance(raw, list):
        recs = raw
    elif isinstance(raw, dict):
        if "records" in raw and isinstance(raw["records"], list):
            recs = raw["records"]
        elif "recordMap" in raw and isinstance(raw["recordMap"], dict):
            recs = [v for v in raw["recordMap"].values()]
        else:
            # 直接是 {rid: {fields}} 或 {rid: fields}
            recs = list(raw.values())
    else:
        raise SourceParseError(source_id, "飞书记录格式不符")
    jobs = []
    skipped_invalid = 0
    anonymous_occurrences = {}
    for rec in recs:
        if not isinstance(rec, dict):
            continue
        fields = rec.get("fields") if isinstance(rec.get("fields"), dict) else rec
        rid = rec.get("record_id") or rec.get("id") or rec.get("rid") or fields.get("record_id") or fields.get("rid") or ""
        # 收集所有字段名→值(中文关键词 + 英文归一化键 company/pos/loc/dead/apply/grade/type/ind)
        vals = {f: "" for f in ("company","position","location","industry","company_nature","requirements",
                                 "apply_url","deadline","jiebie","batch","notice_url","recruit_status",
                                 "position_direction","education","major","experience","salary","headcount")}
        for k, v in fields.items():
            f = _match_field(k)
            if f and not vals[f]:
                cell = v[0] if isinstance(v, list) and v else v
                vals[f] = _cell_text(cell)
        company, company_nature, company_name_status, public_name_reasons = _prepare_company_identity(
            vals["company"], vals["company_nature"])
        position = vals["position"]
        if not _is_valid_job(company, position):
            skipped_invalid += 1
            continue
        jb = []
        for y in re.findall(r"(\d{2,4})", vals["jiebie"] or ""):
            yi = int(y)
            if yi < 100: yi += 2000
            if 2020 <= yi <= 2032: jb.append(yi)
        apply_url, apply_instruction = _split_apply(vals["apply_url"])
        permanent_rid = rid and not str(rid).startswith("row-")
        sheet_id = str(rec.get("sheet_id") or rec.get("_sheet_id") or "")
        fingerprint = "\0".join((sheet_id, company, position, vals["location"],
                                  vals["batch"], vals["apply_url"]))
        if permanent_rid:
            sk = f"{source_id}:{rid}"
        else:
            business_hash = hashlib.sha256(fingerprint.encode()).hexdigest()[:32]
            anonymous_occurrences[business_hash] = anonymous_occurrences.get(business_hash, 0) + 1
            sk = (f"{source_id}:{sheet_id}:biz:{business_hash}:"
                  f"occ:{anonymous_occurrences[business_hash]}")
        jobs.append(_to_v4_job(company, position, vals["location"], vals["industry"],
                               vals["requirements"], apply_url, _clean_deadline(vals["deadline"]),
                               jb, vals["batch"], source_job_key=sk, source_id=source_id,
                               notice_url=vals.get("notice_url",""), apply_instruction=apply_instruction,
                               company_nature=company_nature,
                               recruit_status=vals["recruit_status"],
                               position_direction=vals["position_direction"], education=vals["education"],
                               major=vals["major"], experience=vals["experience"], salary=vals["salary"],
                               headcount=vals["headcount"], source_lineage={
                                   "_provider_sheet_id": sheet_id,
                                   "_source_row_number": rec.get("row_number") or rec.get("_source_row_number"),
                                   "_source_row_coordinate": rec.get("row_coordinate") or rec.get("row_number") or rec.get("_source_row_number"),
                                   "_provider_record_id": rid if permanent_rid else "",
                               }, company_name_status=company_name_status,
                               public_name_status=("INVALID_PUBLIC_NAME" if company_name_status else ""),
                               public_name_reasons=public_name_reasons))
    if not jobs:
        raise SourceParseError(source_id, f"未能从飞书记录解析出任何有效岗位(无效/空 company-position 跳过 {skipped_invalid} 行)")
    return jobs


def parse_tabular_export(raw, source_id):
    """Parse a bounded JSON export from WPS/Tencent/Feishu tables.

    Supported shapes:
      * Tencent grid records with ``fields`` cells;
      * semantic records (company/position or Chinese column names);
      * ``{"rows": [[header...], [value...]]}``;
      * ``{"sheets": [{"rows": ...}|{"records": ...}]}``.

    The browser session is responsible only for producing an authorized local
    export.  This parser never reads cookies or calls private document APIs.
    """
    chunks = []
    if isinstance(raw, dict) and isinstance(raw.get("sheets"), list):
        chunks = raw["sheets"]
    else:
        chunks = [raw]
    jobs = []
    errors = []
    for chunk in chunks:
        if isinstance(chunk, dict):
            records = chunk.get("records") or chunk.get("jobs")
            rows = chunk.get("rows") or chunk.get("values")
            chunk_sheet_id = str(chunk.get("sheetId") or chunk.get("sheet_id") or chunk.get("id") or chunk.get("name") or "")
        else:
            records, rows = chunk, None
        try:
            if isinstance(records, list) and records:
                first = records[0] if isinstance(records[0], dict) else {}
                if isinstance(first, dict) and isinstance(first.get("fields"), dict):
                    jobs.extend(parse_tencent_grid(records, source_id))
                else:
                    jobs.extend(parse_feishu_records(records, source_id))
                continue
            if isinstance(rows, list) and rows:
                scored_headers = []
                for idx, row in enumerate(rows[:30]):
                    if not isinstance(row, list):
                        continue
                    recognized = [_match_field(str(cell or "")) for cell in row]
                    score = len({field for field in recognized if field})
                    has_identity = "company" in recognized and "position" in recognized
                    scored_headers.append((1 if has_identity else 0, score, -idx, idx))
                header_index = max(scored_headers)[-1] if scored_headers else None
                if header_index is not None:
                    row = rows[header_index]
                    if len({_match_field(str(cell or "")) for cell in row if _match_field(str(cell or ""))}) < 2:
                        header_index = None
                if header_index is None:
                    raise SourceParseError(source_id, "二维表缺少可识别表头")
                headers = [str(cell or "").strip() for cell in rows[header_index]]
                semantic = []
                for row_index, row in enumerate(rows[header_index + 1:], start=header_index + 2):
                    if not isinstance(row, list):
                        continue
                    fields = {}
                    for i in range(min(len(headers), len(row))):
                        if not headers[i]:
                            continue
                        value = row[i]
                        if _match_field(headers[i]) == "deadline" and re.fullmatch(r"\d{5}(?:\.\d+)?", str(value or "")):
                            try:
                                value = (datetime.date(1899, 12, 30) + datetime.timedelta(days=int(float(value)))).isoformat()
                            except (TypeError, ValueError, OverflowError):
                                pass
                        fields[headers[i]] = value
                    semantic.append({"record_id": f"row-{row_index}", "row_number": row_index,
                                     "sheet_id": chunk_sheet_id, "fields": fields})
                jobs.extend(parse_feishu_records(semantic, source_id))
        except SourceParseError as exc:
            errors.append(str(exc))
    if not jobs:
        raise SourceParseError(source_id, "; ".join(errors[:3]) or "未能解析任何有效岗位")
    # Preserve every physical valid occurrence until source-record persistence.
    # Canonical deduplication happens later and must not erase row-level evidence.
    return jobs


def parse_company_leads(raw, source_id):
    """Parse company-level recruitment rows that do not claim a job title."""
    chunks = raw.get("sheets") if isinstance(raw, dict) else None
    chunks = chunks if isinstance(chunks, list) else [raw]
    leads = {}
    for chunk in chunks:
        rows = (
            chunk.get("rows") or chunk.get("values")
            if isinstance(chunk, dict) else None
        )
        if not isinstance(rows, list) or not rows:
            continue
        scored_headers = []
        for index, row in enumerate(rows[:30]):
            if not isinstance(row, list):
                continue
            recognized = {_match_field(_cell_text(cell)) for cell in row}
            recognized.discard(None)
            scored_headers.append((
                1 if "company" in recognized else 0,
                len(recognized), -index, index,
            ))
        header_index = max(scored_headers)[-1] if scored_headers else None
        if header_index is None:
            continue
        headers = [_cell_text(cell) for cell in rows[header_index]]
        if "company" not in {_match_field(header) for header in headers}:
            continue
        for row_index, row in enumerate(
                rows[header_index + 1:], start=header_index + 2
        ):
            if not isinstance(row, list):
                continue
            values = {
                field: "" for field in (
                    "company", "industry", "company_nature", "batch", "jiebie",
                    "apply_url", "recruit_status",
                )
            }
            for column in range(min(len(headers), len(row))):
                semantic = _match_field(headers[column])
                if not semantic or semantic not in values or values[semantic]:
                    continue
                text = _cell_link(row[column]) or _cell_text(row[column])
                if text:
                    values[semantic] = text
            company = values["company"].strip()
            batch = values["batch"].strip()
            if not re.search(
                r"校招|社招|实习|春招|秋招|夏招|暑期|提前批|正式批|补录|招聘",
                batch,
            ):
                batch = ""
            jiebie = "、".join(dict.fromkeys(
                re.findall(r"(?:20)?\d{2}届", values["jiebie"])
            ))
            if (
                len(company) < 2
                or company in _CLASSIFICATION_COMPANIES
                or company in {"企业名称", "公司名称", "公司"}
                or company in {
                    values["industry"], values["company_nature"], batch, jiebie,
                    "更新时间", "网申地址", "内推码", "备注",
                }
            ):
                continue
            apply_url, apply_instruction = _split_apply(values["apply_url"])
            if apply_instruction and not re.search(
                r"投递|扫码|邮箱|邮件|文中|文末", apply_instruction
            ):
                apply_instruction = ""
            identity = "\0".join((
                company, values["industry"], values["company_nature"],
                batch, jiebie, apply_url or apply_instruction,
            ))
            lead_key = (
                f"{source_id}:lead:"
                + hashlib.sha1(identity.encode("utf-8")).hexdigest()[:20]
            )
            leads[lead_key] = {
                "source_id": source_id,
                "lead_key": lead_key,
                "company": company,
                "industry": values["industry"],
                "company_nature": values["company_nature"],
                "batch": batch,
                "jiebie": jiebie,
                "apply_url": apply_url,
                "apply_instruction": apply_instruction,
                "recruit_status": values["recruit_status"],
            }
    if not leads:
        raise SourceParseError(source_id, "未能解析公司级招聘线索")
    return list(leads.values())


def parse_xiaolin(raw, source_id):
    """解析飞书·小林多附表归一化产物(xiaolin_normalized.json)。
    产物为 {per_table, all_rows, unique, inpool, cls_*, total_valid, ...}:
      - inpool: 已过滤为 IN_POOL(活跃岗位池)的行列表(优先使用);
      - all_rows: 全部行(含已移除/历史), 需按 table_role=='IN_POOL' 过滤。
    每行已归一化: {company,position,location,deadline,apply_url,jiebie[list],industry,nature,batch,rec_id,...}。
    """
    if isinstance(raw, dict):
        rows = raw.get("inpool")
        if not isinstance(rows, list) or not rows:
            rows = raw.get("all_rows") or raw.get("rows") or raw.get("jobs") or raw.get("records") or []
    elif isinstance(raw, list):
        rows = raw
    else:
        raise SourceParseError(source_id, "小林归一化格式不符")
    if not isinstance(rows, list) or not rows:
        raise SourceParseError(source_id, "小林归一化记录为空")
    jobs = []
    skipped_invalid = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        # 仅 IN_POOL 行进入活跃池(all_rows 含已移除/历史, 需过滤)
        role = row.get("table_role") or row.get("inpool")
        if role is False or role == "REMOVED":
            continue
        if isinstance(role, str) and role not in ("IN_POOL", "") and role != "True":
            # all_rows 中非 IN_POOL 的行跳过(历史/已移除)
            if role not in ("IN_POOL",):
                continue
        company = str(row.get("company") or "").strip()
        company_nature = str(row.get("company_nature") or row.get("nature") or "").strip()
        position = str(row.get("position") or "").strip()
        if not company and not position:
            # 退而求其次: 组合文本 "公司·岗位"
            combo = str(row.get("title") or row.get("name") or "")
            if "·" in combo:
                company, position = [x.strip() for x in combo.split("·", 1)]
        company, company_nature, company_name_status, public_name_reasons = _prepare_company_identity(
            company, company_nature)
        if not _is_valid_job(company, position):
            skipped_invalid += 1
            continue
        # jiebie 可能是 list[str](如 ["2027届"]) 或 str
        jb_raw = row.get("jiebie_years") or row.get("jiebie")
        jb = []
        if isinstance(jb_raw, list):
            for el in jb_raw:
                for y in re.findall(r"(\d{2,4})", str(el)):
                    yi = int(y)
                    if yi < 100: yi += 2000
                    if 2020 <= yi <= 2032: jb.append(yi)
        elif isinstance(jb_raw, str):
            for y in re.findall(r"(\d{2,4})", jb_raw):
                yi = int(y)
                if yi < 100: yi += 2000
                if 2020 <= yi <= 2032: jb.append(yi)
        rid = row.get("rec_id") or row.get("rid") or ""
        sk = row.get("key_str") or (f"{source_id}:{rid}" if rid else f"{source_id}:{hashlib.sha1((company+position).encode()).hexdigest()[:12]}")
        apply_url, apply_instruction = _split_apply(row.get("apply_url") or row.get("url") or "")
        jobs.append(_to_v4_job(
            company, position,
            str(row.get("location") or ""),
            str(row.get("industry") or ""),
            str(row.get("requirements") or ""),
            apply_url,
            _clean_deadline(row.get("deadline_at") or row.get("deadline") or ""),
            jb,
            str(row.get("batch") or ""),
            source_job_key=sk, source_id=source_id,
            notice_url=str(row.get("notice_url") or row.get("notice") or ""),
            apply_instruction=apply_instruction,
            company_nature=company_nature,
            company_name_status=company_name_status,
            public_name_status=("INVALID_PUBLIC_NAME" if company_name_status else ""),
            public_name_reasons=public_name_reasons))
    if not jobs:
        raise SourceParseError(source_id, f"未能从小林归一化解析出任何活跃有效岗位(无效/空 company-position 跳过 {skipped_invalid} 行)")
    return jobs

def get_adapter(source_id):
    from . import td1, td4, fs24, xiaolin, document_feeds
    m = {"td1": td1.TD1Adapter, "td4": td4.TD4Adapter,
         "fs24": fs24.FS24Adapter, "xiaolin": xiaolin.XiaolinAdapter}
    cls = m.get(source_id)
    if cls is None and source_id in document_feeds.DOCUMENT_FEEDS:
        return document_feeds.DocumentFeedAdapter(source_id)
    if cls is None:
        raise KeyError(f"未知来源: {source_id}")
    return cls()
