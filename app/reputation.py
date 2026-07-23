# -*- coding: utf-8 -*-
"""公司风评信息(v4.3)。

为「岗位精选」提供福利待遇/加班强度/团队氛围维度的参考信号。

诚实纪律(与项目既有原则一致):
- 风评是「公开网络讨论的整理」, 不是官方声明, 一律带 source 与免责声明;
- AI 补齐(DeepSeek)生成的内容标注 source='ai_summary', 前端须注明「AI 整理, 仅供参考」;
- 种子数据仅收录广为人知、公开讨论充分的公司, 宁缺毋滥。

字段: benefits(福利 1-5) / overtime(加班强度 1-5, 越大越狠) / culture(氛围 1-5) /
      summary(一句话) / tags(特征标签) / source / updated_at
"""
import json, time, urllib.request

import config, store

DISCLAIMER = "风评整理自公开网络讨论, 仅供参考, 不代表官方立场"

# 种子风评(公开讨论广泛的知名公司; 评分为公开舆论的大致档位, 非精确测量)
SEED = {
    "拼多多":   {"benefits": 4, "overtime": 5, "culture": 3, "tags": ["高薪", "强度大", "扁平"],
                 "summary": "薪资在业内有竞争力, 但公开讨论中加班强度普遍偏高, 适合抗压能力强、追求短期高回报的同学。"},
    "字节跳动": {"benefits": 5, "overtime": 4, "culture": 4, "tags": ["福利好", "三餐免费", "节奏快"],
                 "summary": "福利体系完善(三餐、房补等), 节奏快, 不同部门强度差异较大。"},
    "腾讯":     {"benefits": 5, "overtime": 3, "culture": 4, "tags": ["福利好", "相对稳定", "大厂平台"],
                 "summary": "福利与稳定性兼顾, 事业群之间强度差异明显, 普遍反馈比一线大厂温和。"},
    "阿里巴巴": {"benefits": 5, "overtime": 4, "culture": 3, "tags": ["体系完善", "结果导向"],
                 "summary": "薪酬福利体系成熟, 业务线强度差异大, 公开讨论中对价值观文化评价两极。"},
    "美团":     {"benefits": 4, "overtime": 4, "culture": 3, "tags": ["务实", "强度偏高"],
                 "summary": "业务实战机会多, 公开讨论普遍反映工作强度偏高, 福利中等偏上。"},
    "京东":     {"benefits": 4, "overtime": 4, "culture": 3, "tags": ["物流体系", "大平台"],
                 "summary": "福利保障齐全, 大促期间强度明显上升, 日常强度视部门而定。"},
    "百度":     {"benefits": 4, "overtime": 3, "culture": 4, "tags": ["技术氛围", "节奏温和"],
                 "summary": "技术氛围浓, 公开反馈节奏相对温和, 适合看重 WLB 的技术同学。"},
    "小米":     {"benefits": 4, "overtime": 4, "culture": 4, "tags": ["硬件生态", "工程师文化"],
                 "summary": "工程师文化浓, 新品周期加班较多, 福利中上, 年轻人占比高。"},
    "华为":     {"benefits": 4, "overtime": 5, "culture": 3, "tags": ["高薪", "奋斗者文化", "强度大"],
                 "summary": "薪酬回报高, 奋斗者文化下强度普遍偏大, 适合目标明确、抗压强的同学。"},
    "网易":     {"benefits": 4, "overtime": 3, "culture": 4, "tags": ["猪厂福利", "氛围轻松"],
                 "summary": "食堂等福利出圈, 游戏等核心业务节奏快, 整体氛围反馈偏温和。"},
    "蔚来":     {"benefits": 4, "overtime": 4, "culture": 4, "tags": ["用户企业", "新势力"],
                 "summary": "用户社区文化鲜明, 创业节奏强度不低, 福利在新势力中口碑较好。"},
    "理想汽车": {"benefits": 4, "overtime": 4, "culture": 3, "tags": ["新势力", "产品导向"],
                 "summary": "产品驱动、节奏快, 公开讨论中对管理风格评价不一, 薪酬有竞争力。"},
    "小鹏汽车": {"benefits": 3, "overtime": 4, "culture": 4, "tags": ["智能驾驶", "技术导向"],
                 "summary": "智能驾驶技术投入大, 研发节奏快, 适合想深耕智驾的同学。"},
    "比亚迪":   {"benefits": 3, "overtime": 3, "culture": 3, "tags": ["制造业龙头", "规模大", "稳定"],
                 "summary": "体量与稳定性突出, 薪酬福利在业内中等, 城市选择多(深圳/西安/长沙等)。"},
    "宁德时代": {"benefits": 4, "overtime": 4, "culture": 3, "tags": ["新能源龙头", "工程师红利"],
                 "summary": "新能源电池龙头, 薪酬在制造业有竞争力, 产研节奏快。"},
    "米哈游":   {"benefits": 5, "overtime": 3, "culture": 5, "tags": ["游戏头部", "氛围好", "福利好"],
                 "summary": "公开反馈中福利与氛围均属游戏行业头部, 版本节点有冲刺, 日常强度可控。"},
    "叠纸游戏": {"benefits": 4, "overtime": 3, "culture": 4, "tags": ["女性向头部", "氛围温和"],
                 "summary": "女性向游戏头部, 公开反馈团队氛围温和, 上线节点有加班。"},
    "鹰角网络": {"benefits": 4, "overtime": 3, "culture": 4, "tags": ["二次元", "小而美"],
                 "summary": "《明日方舟》厂商, 公开反馈创作氛围好, 节奏相对温和。"},
    "莉莉丝":   {"benefits": 4, "overtime": 3, "culture": 4, "tags": ["出海", "氛围好"],
                 "summary": "游戏出海头部, 公开讨论中福利与 WLB 口碑较好。"},
    "蚂蚁集团": {"benefits": 5, "overtime": 4, "culture": 3, "tags": ["金融科技", "体系完善"],
                 "summary": "金融科技头部, 薪酬福利体系成熟, 强度视条线差异较大。"},
    "招商银行": {"benefits": 4, "overtime": 3, "culture": 3, "tags": ["股份行头部", "稳定"],
                 "summary": "零售银行标杆, 稳定性好, 总行/卡中心科技岗反馈优于网点条线。"},
    "华泰证券": {"benefits": 4, "overtime": 3, "culture": 3, "tags": ["头部券商", "科技投入大"],
                 "summary": "头部券商中科技投入领先, 稳定性好, 强度低于互联网。"},
    "中金公司": {"benefits": 5, "overtime": 4, "culture": 3, "tags": ["头部投行", "高薪高压"],
                 "summary": "投行薪酬天花板之一, 项目期强度大, 适合目标金融核心的同学。"},
    "九坤投资": {"benefits": 5, "overtime": 3, "culture": 4, "tags": ["量化头部", "高薪", "研究氛围"],
                 "summary": "头部量化私募, 薪酬高、研究氛围浓, 对学历与数理能力要求高。"},
    "卓识基金": {"benefits": 4, "overtime": 3, "culture": 4, "tags": ["量化私募", "年轻化"],
                 "summary": "新锐量化私募, 团队年轻, 公开反馈强度可控、成长空间大。"},
    "海康威视": {"benefits": 4, "overtime": 3, "culture": 3, "tags": ["安防龙头", "杭州", "稳定"],
                 "summary": "安防/AIoT 龙头, 杭州总部反馈稳定, 强度低于一线互联网。"},
    "大华股份": {"benefits": 3, "overtime": 3, "culture": 3, "tags": ["安防", "稳定"],
                 "summary": "安防第二梯队, 节奏平稳, 薪酬中等。"},
    "中兴通讯": {"benefits": 3, "overtime": 3, "culture": 3, "tags": ["通信设备", "平台大"],
                 "summary": "通信设备头部, 平台大、节奏中等, 薪酬在 ICT 行业居中。"},
    "科大讯飞": {"benefits": 3, "overtime": 3, "culture": 3, "tags": ["AI 老牌", "合肥"],
                 "summary": "AI 老牌企业, 合肥生活成本低, 节奏中等, 适合看重安稳的同学。"},
    "商汤科技": {"benefits": 3, "overtime": 3, "culture": 3, "tags": ["AI 四小龙", "研究氛围"],
                 "summary": "计算机视觉头部, 研究氛围仍在, 近年业务调整需关注部门情况。"},
    "深信服":   {"benefits": 3, "overtime": 4, "culture": 3, "tags": ["网络安全", "销售强"],
                 "summary": "安全与云计算厂商, 公开讨论中工作强度偏高, 成长速度快。"},
    "汇川技术": {"benefits": 4, "overtime": 3, "culture": 3, "tags": ["工控龙头", "深圳"],
                 "summary": "工控自动化龙头, 制造业中薪酬靠前, 节奏适中。"},
    "迈瑞医疗": {"benefits": 4, "overtime": 3, "culture": 3, "tags": ["医疗器械龙头", "稳定"],
                 "summary": "医疗器械国内龙头, 福利规范、稳定性好, 研发节奏中等。"},
    "隆基绿能": {"benefits": 3, "overtime": 3, "culture": 3, "tags": ["光伏龙头", "西安"],
                 "summary": "光伏龙头, 行业周期波动较大, 西安岗位多, 节奏适中。"},
    "中国一汽": {"benefits": 4, "overtime": 2, "culture": 3, "tags": ["央企", "长春", "稳定", "福利好"],
                 "summary": "央企主机厂, 福利保障完善、强度低, 薪酬在东北有竞争力, 适合求稳的同学。"},
    "格力电器": {"benefits": 3, "overtime": 3, "culture": 3, "tags": ["家电龙头", "珠海"],
                 "summary": "家电龙头, 制造业节奏, 珠海生活成本适中, 福利规范。"},
    "春秋航空": {"benefits": 3, "overtime": 3, "culture": 3, "tags": ["民营航司", "上海"],
                 "summary": "低成本航司代表, IT 岗节奏中等, 民航业福利(机票优惠)有特色。"},
    "毕马威":   {"benefits": 3, "overtime": 4, "culture": 3, "tags": ["四大", "审计忙季"],
                 "summary": "四大之一, 忙季(1-4月)强度大、OT 规范度因组而异, 平台跳板价值高。"},
    "安永":     {"benefits": 3, "overtime": 4, "culture": 3, "tags": ["四大", "培训体系"],
                 "summary": "四大之一, 培训体系成熟, 忙季加班多, 适合作为职业起点。"},
    "宝洁":     {"benefits": 5, "overtime": 2, "culture": 4, "tags": ["快消黄埔", "WLB", "福利好"],
                 "summary": "快消黄埔军校, 公开反馈 WLB 与福利均属头部, 管培体系成熟。"},
    "联合利华": {"benefits": 4, "overtime": 2, "culture": 4, "tags": ["外企快消", "WLB"],
                 "summary": "外企快消, 节奏温和, 管培生培养体系口碑好。"},
    "欧莱雅":   {"benefits": 4, "overtime": 3, "culture": 4, "tags": ["美妆头部", "外企"],
                 "summary": "美妆头部外企, 节奏适中, 内部美妆福利丰富。"},
    "拜耳":     {"benefits": 4, "overtime": 2, "culture": 4, "tags": ["德企药企", "WLB", "规范"],
                 "summary": "德资药企, 合规规范、WLB 好, 适合看重长期稳定发展的同学。"},
    "新东方":   {"benefits": 3, "overtime": 3, "culture": 4, "tags": ["教培转型", "氛围开放"],
                 "summary": "转型期企业, 氛围开放, 强度因业务线差异大。"},
    "小红书":   {"benefits": 4, "overtime": 4, "culture": 4, "tags": ["社区", "年轻", "福利好"],
                 "summary": "年轻化的社区公司, 福利不错, 业务扩张期节奏偏快。"},
    "B站":      {"benefits": 3, "overtime": 3, "culture": 4, "tags": ["二次元", "氛围年轻"],
                 "summary": "社区氛围年轻, 强度在互联网中偏温和, 薪酬中等。"},
    "快手":     {"benefits": 4, "overtime": 4, "culture": 3, "tags": ["短视频", "节奏快"],
                 "summary": "短视频双雄之一, 节奏快, 福利中上。"},
    "vivo":     {"benefits": 4, "overtime": 3, "culture": 3, "tags": ["手机大厂", "东莞/深圳"],
                 "summary": "手机头部厂商, 硬件节奏、稳定性好, 薪酬在制造业靠前。"},
    "OPPO":     {"benefits": 4, "overtime": 3, "culture": 3, "tags": ["手机大厂", "东莞/深圳"],
                 "summary": "与 vivo 类似, 稳定性好, 研发强度适中。"},
    "传音控股": {"benefits": 4, "overtime": 3, "culture": 3, "tags": ["出海龙头", "深圳"],
                 "summary": "新兴市场手机龙头, 出海业务红利期, 薪酬有竞争力。"},
    "韶音科技": {"benefits": 4, "overtime": 3, "culture": 4, "tags": ["消费电子", "深圳", "细分冠军"],
                 "summary": "骨传导耳机细分冠军, 体量不大但盈利好, 公开反馈强度适中。"},
    "安克创新": {"benefits": 4, "overtime": 3, "culture": 4, "tags": ["出海消费电子", "长沙/深圳"],
                 "summary": "出海消费电子标杆, 长沙总部性价比高, 公开反馈氛围务实。"},
    "搜狐畅游": {"benefits": 3, "overtime": 2, "culture": 3, "tags": ["老牌游戏", "WLB"],
                 "summary": "老牌游戏厂, 节奏温和, 适合看重安稳的游戏行业同学。"},
    "FunPlus":  {"benefits": 4, "overtime": 3, "culture": 3, "tags": ["游戏出海", "SLG"],
                 "summary": "SLG 出海头部, 薪酬有竞争力, 项目节奏中等。"},
    "万兴科技": {"benefits": 3, "overtime": 3, "culture": 3, "tags": ["创意软件", "长沙"],
                 "summary": "创意软件出海, 长沙岗位多, 节奏适中。"},
    "同花顺":   {"benefits": 3, "overtime": 3, "culture": 3, "tags": ["金融信息", "杭州"],
                 "summary": "金融信息服务头部, 杭州节奏适中, 行情好时奖金弹性大。"},
    "零跑汽车": {"benefits": 3, "overtime": 4, "culture": 3, "tags": ["新势力", "杭州"],
                 "summary": "新势力中性价比路线, 上量期节奏快。"},
    "岚图汽车": {"benefits": 4, "overtime": 3, "culture": 3, "tags": ["央企新能源", "武汉"],
                 "summary": "东风旗下新能源, 央企背景稳定性好, 武汉岗位多。"},
}

# 别名 → 种子键(模糊归并, 覆盖池内常见变体)
ALIASES = {
    "拼多多集团": "拼多多", "拼多多(上海)": "拼多多", "字节": "字节跳动", "抖音": "字节跳动",
    "腾讯科技": "腾讯", "阿里": "阿里巴巴", "蚂蚁": "蚂蚁集团", "京东集团": "京东",
    "小米集团": "小米", "小米科技": "小米", "华为技术": "华为", "网易游戏": "网易",
    "网易游戏雷火": "网易", "哔哩哔哩": "B站", "bilibili": "B站", "新东方华南区": "新东方",
    "新东方": "新东方", "招商银行信用卡中心": "招商银行",
}


def _canon(name):
    name = (name or "").strip()
    if name in SEED:
        return name
    if name in ALIASES:
        return ALIASES[name]
    for key in SEED:
        if key and key in name:
            return key
    for alias, key in ALIASES.items():
        if alias in name:
            return key
    return None


def get_reputation(company_name):
    """取公司风评: 优先库内, 其次种子。返回 dict 或 None。"""
    row = store.get_company(company_name)
    if row and row.get("reputation"):
        rep = dict(row["reputation"])
        rep.setdefault("disclaimer", DISCLAIMER)
        return rep
    key = _canon(company_name)
    if key:
        rep = dict(SEED[key])
        rep.update({"source": "seed", "matched": key, "disclaimer": DISCLAIMER})
        return rep
    return None


def seed_all_reputations():
    """把种子风评写入 companies 表(仅当该公司还没有风评)。返回写入数。"""
    n = 0
    c = store.conn()
    names = [r["name"] for r in c.execute("SELECT name FROM companies").fetchall()]
    c.close()
    for name in names:
        row = store.get_company(name)
        if row and not row.get("reputation"):
            key = _canon(name)
            if key:
                rep = dict(SEED[key])
                rep.update({"source": "seed", "matched": key, "updated_at": store.now_iso(),
                            "disclaimer": DISCLAIMER})
                store.set_company_reputation(name, rep)
                n += 1
    return n


def _deepseek_rep_prompt(company):
    return (
        f"请基于公开网络讨论, 用中文简要整理中国公司「{company}」的雇主口碑, 面向应届生求职参考。\n"
        "要求:\n"
        "1. 只输出 JSON, 不要任何额外文字;\n"
        '2. 字段: benefits(福利 1-5 整数) / overtime(加班强度 1-5 整数, 越大越狠) / culture(团队氛围 1-5 整数) / '
        'tags(3-5 个特征标签的数组) / summary(60 字内一句话, 客观中性, 用「公开反馈」口吻);\n'
        "3. 如果没有足够的公开信息, 输出 {\"unknown\": true}。\n"
        "注意: 你是在整理公开讨论的普遍印象, 不是官方声明, 不要编造具体数字。"
    )


def enrich_via_deepseek(limit=10, min_jobs=3):
    """用 DeepSeek 为岗位数靠前的公司补齐风评(标注 source='ai_summary')。
    返回 {'ok': n, 'skip': m, 'fail': k, 'mode': 'deepseek'|'unavailable'}。"""
    if not config.DEEPSEEK_API_KEY:
        return {"ok": 0, "skip": 0, "fail": 0, "mode": "unavailable"}
    stats = {"ok": 0, "skip": 0, "fail": 0, "mode": "deepseek"}
    for row in store.companies_without_reputation(limit * 2):
        if stats["ok"] >= limit:
            break
        name = row["name"]
        if (row.get("job_count") or 0) < min_jobs:
            stats["skip"] += 1
            continue
        if _canon(name):  # 种子能覆盖的交给 seed_all, 不花 token
            continue
        try:
            req = urllib.request.Request(
                f"{config.DEEPSEEK_BASE}/chat/completions",
                data=json.dumps({
                    "model": config.DEEPSEEK_MODEL,
                    "messages": [{"role": "user", "content": _deepseek_rep_prompt(name)}],
                    "temperature": 0.3, "max_tokens": 400,
                }).encode("utf-8"),
                headers={"Content-Type": "application/json",
                         "Authorization": f"Bearer {config.DEEPSEEK_API_KEY}"},
                method="POST")
            with urllib.request.urlopen(req, timeout=30) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            text = payload["choices"][0]["message"]["content"].strip()
            text = text.strip("`").removeprefix("json").strip()
            data = json.loads(text)
            if data.get("unknown"):
                stats["skip"] += 1
                continue
            rep = {
                "benefits": int(data.get("benefits", 3)),
                "overtime": int(data.get("overtime", 3)),
                "culture": int(data.get("culture", 3)),
                "tags": [str(t)[:12] for t in (data.get("tags") or [])][:5],
                "summary": str(data.get("summary", ""))[:120],
                "source": "ai_summary",
                "updated_at": store.now_iso(),
                "disclaimer": DISCLAIMER,
            }
            store.set_company_reputation(name, rep)
            stats["ok"] += 1
            time.sleep(0.4)  # 温和限速
        except Exception:
            stats["fail"] += 1
    return stats
