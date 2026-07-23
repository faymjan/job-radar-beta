# -*- coding: utf-8 -*-
"""岗位信息完整度评分(v4.3)。

用途:
- 岗位库默认排序优先「信息全面」的岗位, 专业感优先;
- 完整度低于阈值的岗位默认不对外展示(避免「数据不全显得不专业」);
- 分数本身不展示给用户, 仅作为排序/过滤信号。

评分口径(满分 100, 全部基于 jobs 表现有字段, 诚实可复算):
  company          10  公司名
  position         10  岗位名(且非「岗位合集」宽泛项目另加分)
  location          8  工作地点
  industry          6  行业
  batch             6  招聘批次(秋招/春招等)
  jiebie_years      8  届别
  requirements     20  岗位描述(按有效长度分档: >=120 字满分, 60-119 得 12, 1-59 得 6)
  apply_url        15  可投递链接(http/https)
  deadline         15  明确截止时间 或 有滚动招聘证据
  信息质量扣分      -10  data_quality 命中「待核验/信息充分度低」等标记时扣分(下限 0)
"""
import json


def _has(v):
    return v is not None and str(v).strip() != ""


def score_job(job):
    """job: dict 或 sqlite Row。返回 0-100 整数。"""
    score = 0
    if _has(job.get("company")):
        score += 10
    if _has(job.get("position")):
        score += 10
    if _has(job.get("location")):
        score += 8
    if _has(job.get("industry")):
        score += 6
    if _has(job.get("batch")):
        score += 6
    jb = job.get("jiebie_years")
    if jb:
        try:
            years = json.loads(jb) if isinstance(jb, str) else jb
            if years:
                score += 8
        except Exception:
            pass
    req = (job.get("requirements") or "").strip()
    if len(req) >= 120:
        score += 20
    elif len(req) >= 60:
        score += 12
    elif req:
        score += 6
    au = (job.get("apply_url") or "").strip()
    if au.startswith("http://") or au.startswith("https://"):
        score += 15
    if _has(job.get("deadline_at")) or _has(job.get("deadline_evidence")):
        score += 15
    elif (job.get("deadline_status") or "") in ("ROLLING",):
        score += 15
    dq = job.get("data_quality") or ""
    if any(k in dq for k in ("待核验", "信息充分度低", "网页线索")):
        score -= 10
    return max(0, min(100, score))


def visible_where(alias=""):
    """默认可见性 SQL 片段: 完整度达阈值且不是合集项目。
    合集(招聘项目)保留可见——它们通常是官方入口, 但排序靠后由 ORDER BY 处理。"""
    import config
    p = f"{alias}." if alias else ""
    return f"{p}completeness >= {int(config.COMPLETENESS_MIN)}"
