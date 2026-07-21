# -*- coding: utf-8 -*-
"""测试用脱敏画像夹具(非登录账号, 仅用于验收「推荐从 DB 动态读取」)。

注: 应用不再硬编码任何 Alice/Bob/Carol 登录账号; 这些仅为验收样例数据。
Bob 资料已按验收要求修正:
  北京交通大学 计算机科学与技术 本科 / KTH皇家理工学院 生物统计与数据科学 硕士 /
  2026 届 / 雅思 6.5 / 偏非技术岗位。
"""
BOB_FIXTURE = {
    "display_name": "Bob",
    "grad_year": 2026,
    "degree": "硕士",
    "school_ug": "北京交通大学",
    "major_ug": "计算机科学与技术",
    "school_grad": "KTH皇家理工学院",
    "major_grad": "生物统计与数据科学",
    "intent_positions": ["生物统计", "数据分析", "海外数据产品"],
    "intent_industries": ["医药", "公共卫生", "数据科学"],
    "intent_cities": ["上海", "北京", "海外"],
    "salary_floor": 18000,
    "tech_tolerance": "low",            # 偏非技术
    "accept_sales": 0, "accept_travel": 1, "accept_onsite": 1, "accept_shift": 0,
    "excluded_positions": ["纯硬件", "机械", "化工工艺", "强销售"],
    "career_direction": "生物统计 / 海外数据产品(偏非技术)",
    "self_intro": "北京交通大学计算机本科 + KTH生物统计与数据科学硕士, 雅思6.5, 倾向非技术的数据产品/分析方向。",
    "languages": {"英语": "雅思6.5"},
}
