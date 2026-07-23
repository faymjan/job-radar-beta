# -*- coding: utf-8 -*-
"""幂等创建本地权限验收账号；密码只从环境变量读取，不写入代码库。"""
import os

import auth
import store


ACCOUNTS = (
    {
        "email": "faymeg.admin@local.test",
        "display_name": "Faymeg · 超级管理员",
        "role": "superadmin",
        "membership_tier": "vip",
        "password_env": "JOBRADAR_FAYMEG_ADMIN_PASSWORD",
        "profile": {
            "grad_year": 2027,
            "degree": "硕士",
            "school_ug": "武汉华夏理工学院",
            "major_ug": "计算机",
            "school_grad": "南京农业大学",
            "major_grad": "农业工程与信息技术",
            "experiences": [
                "大模型智能体项目：RAG 检索增强、工具调用与工作流设计",
                "AI 求职产品需求分析：招聘信息结构化、筛选与用户体验设计",
            ],
            "languages": {"英语": "雅思6.0"},
            "intent_positions": ["AI产品经理", "AI解决方案", "海外产品经理", "产品经理", "商业分析"],
            "intent_industries": ["人工智能", "互联网", "企业服务", "科技"],
            "intent_cities": ["上海", "深圳", "北京", "杭州", "海外"],
            "salary_floor": 0,
            "tech_tolerance": "mid",
            "accept_sales": 0,
            "accept_travel": 1,
            "accept_onsite": 1,
            "accept_shift": 0,
            "excluded_positions": ["纯销售", "电话客服"],
            "career_direction": "AI 海外产品、AI 解决方案、产品策略与商业分析",
            "self_intro": "计算机本科，南京农业大学农业工程与信息技术硕士，2027届。做过大模型智能体、RAG 与工具调用，雅思6.0，目标为 AI 产品、解决方案与海外产品方向。",
        },
    },
    {
        "email": "partner.admin@local.test",
        "display_name": "伴侣 · 管理员测试",
        "role": "admin",
        "membership_tier": "vip",
        "password_env": "JOBRADAR_PARTNER_ADMIN_PASSWORD",
        "profile": {
            "grad_year": 2027,
            "degree": "本科（测试字段）",
            "experiences": ["测试画像：Python 服务开发、数据处理与系统可靠性实践"],
            "languages": {},
            "intent_positions": ["后端工程师", "数据工程师", "数据分析师"],
            "intent_industries": ["软件服务", "人工智能", "金融科技"],
            "intent_cities": ["深圳", "广州", "上海"],
            "salary_floor": 0,
            "tech_tolerance": "high",
            "accept_sales": 0,
            "accept_travel": 0,
            "accept_onsite": 1,
            "accept_shift": 0,
            "excluded_positions": ["销售", "客服"],
            "career_direction": "后端开发、数据工程与平台研发（测试）",
            "self_intro": "第二名管理员与 VIP 权限隔离验收用测试画像。真实教育和项目经历待本人修改。",
        },
    },
    {
        "email": "standard.user@local.test",
        "display_name": "普通用户 · 非VIP",
        "role": "user",
        "membership_tier": "free",
        "password_env": "JOBRADAR_STANDARD_USER_PASSWORD",
        "profile": {
            "grad_year": 2027,
            "degree": "本科（测试字段）",
            "experiences": [],
            "languages": {},
            "intent_positions": ["运营实习生"],
            "intent_industries": ["互联网"],
            "intent_cities": ["成都"],
            "salary_floor": 0,
            "tech_tolerance": "low",
            "accept_sales": 0,
            "accept_travel": 0,
            "accept_onsite": 1,
            "accept_shift": 0,
            "excluded_positions": [],
            "career_direction": "运营方向（普通账号权限测试）",
            "self_intro": "普通非 VIP 功能验收账号的测试画像。",
        },
    },
)


def main():
    missing = [item["password_env"] for item in ACCOUNTS if not os.environ.get(item["password_env"])]
    if missing:
        raise SystemExit("缺少密码环境变量：" + ", ".join(missing))
    store.init_db()
    for item in ACCOUNTS:
        password = os.environ[item["password_env"]]
        if len(password) < 12:
            raise SystemExit(f"{item['password_env']} 至少需要 12 位")
        pwd_hash, pwd_salt = auth.hash_password(password)
        uid = store.uid_of(item["email"])
        c = store.conn()
        c.execute(
            """INSERT INTO users(user_id,email,display_name,role,membership_tier,account_status,pwd_hash,pwd_salt,created_at)
               VALUES(?,?,?,?,?,?,?,?,?)
               ON CONFLICT(email) DO UPDATE SET display_name=excluded.display_name, role=excluded.role,
                 membership_tier=excluded.membership_tier, account_status='active', pwd_hash=excluded.pwd_hash,
                 pwd_salt=excluded.pwd_salt, deleted_at=NULL""",
            (uid, item["email"], item["display_name"], item["role"], item["membership_tier"],
             "active", pwd_hash, pwd_salt, store.now_iso()),
        )
        c.execute("UPDATE sessions SET revoked=1 WHERE user_id=?", (uid,))
        c.commit()
        c.close()
        store.upsert_profile(uid, item["profile"])
        print(f"provisioned {item['email']} role={item['role']} tier={item['membership_tier']}")


if __name__ == "__main__":
    main()
