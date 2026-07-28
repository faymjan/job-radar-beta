# Company public gap audit - 2026-07-29

> Read-only audit. No mutation, migration, enrichment, or production action was performed.

## Baseline

- Database: `jobradar_local@127.0.0.1/32:55441` (read-only transaction)
- Git branch / HEAD: `codex/product-closeout-20260729` / `df322ce879c531f8fc7557b8f76257bb5c4c58ab`
- Canonical companies: **9,771**
- Current public companies: **3,084**
- Current hidden companies: **6,687**
- Hybrid public jobs: **16,656**

The public total is computed with the live production CTE and public gate, not inferred from the summary cache.

## Decision totals

- Immediately deterministic repair candidates: **2,125**
- Restorable without factual repair (tier/state backfill only): **6,537**
- Require later enrichment/review but may publish with natural missing-data copy: **6,537**
- Confirmed quarantine candidates: **150**
- Evidence-derived projected public total: **9,621**

## Mutually exclusive primary blocker

| Code | Primary blocker | Count |
|---|---|---:|
| 2 | 有招聘记录和地区，但没有可公开独立岗位 | 5,422 |
| 4 | 当前没有岗位记录 | 994 |
| 1 | 真实名称但缺公司所在地及公开岗位 | 121 |
| 7 | 名称是 UUID、company_key、entity_id、source key 或内部标识 | 55 |
| 8 | 名称明显无效、乱码、占位或过短 | 83 |
| 9 | confirmed duplicate、别名或可合并实体 | 12 |

Codes 1-6 describe observed gaps/evidence and overlap. Codes 7-13 also express governance outcomes. The primary blocker above uses precedence 7, 9, 8, 2, 4, 1 and sums exactly to the hidden total.

## Category counts

| Code | Category | Count |
|---|---|---:|
| 1 | 名称真实可读但缺公司所在地 | 6,537 |
| 2 | 有真实岗位和招聘地区但缺公司所在地 | 5,422 |
| 3 | 缺简介 | 6,687 |
| 4 | 当前 0 岗位 | 1,158 |
| 5 | 有官网、官方招聘页或 ATS | 5,443 |
| 6 | 只有原始表格或岗位来源证据 | 1,244 |
| 7 | 名称是 UUID、company_key、entity_id、source key 或内部标识 | 55 |
| 8 | 名称明显无效、乱码、占位或过短 | 83 |
| 9 | confirmed duplicate、别名或可合并实体 | 12 |
| 10 | 可完全依靠现有证据确定性修复 | 2,125 |
| 11 | 真实但资料不全，可直接公开并自然提示 | 6,537 |
| 12 | 需要未来联网 enrichment 或人工复核 | 6,537 |
| 13 | 确认应该隔离的脏数据 | 150 |

## Cross matrix

Each cell is the intersection count for the two category flags.

| |1|2|3|4|5|6|7|8|9|10|11|12|13|
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 |6537|5422|6537|1022|5431|1106|0|0|0|2118|6537|6537|0|
| 2 |5422|5422|5422|0|5314|108|0|0|0|2077|5422|5422|0|
| 3 |6537|5422|6687|1158|5443|1244|55|83|12|2125|6537|6537|150|
| 4 |1022|0|1158|1158|28|1130|53|78|5|22|1022|1022|136|
| 5 |5431|5314|5443|28|5443|0|1|4|7|2121|5431|5431|12|
| 6 |1106|108|1244|1130|0|1244|54|79|5|4|1106|1106|138|
| 7 |0|0|55|53|1|54|55|0|0|2|0|0|55|
| 8 |0|0|83|78|4|79|0|83|0|2|0|0|83|
| 9 |0|0|12|5|7|5|0|0|12|3|0|0|12|
| 10 |2118|2077|2125|22|2121|4|2|2|3|2125|2118|2118|7|
| 11 |6537|5422|6537|1022|5431|1106|0|0|0|2118|6537|6537|0|
| 12 |6537|5422|6537|1022|5431|1106|0|0|0|2118|6537|6537|0|
| 13 |0|0|150|136|12|138|55|83|12|7|0|0|150|

## Proposed tiers

| Tier | Evidence rule | Count |
|---|---|---:|
| A | Reliable identity, active public jobs, verified location and sourced company introduction | 0 |
| B | Reliable identity with current recruitment/job evidence; profile may be incomplete | 8,599 |
| C | Reliable identity, currently no public job or sparse profile | 1,022 |
| Q | Technical identifier, invalid placeholder, confirmed identity conflict, or no identity evidence | 150 |

No recruitment region is promoted to a company headquarters/registered-office field. Unknown location and introduction remain explicit missing facts.

## Hidden company sample (top 100)

Ranked by quarantine safety, raw active-job evidence, source evidence and recency. Internal IDs are included only in this governance report.

| # | Company | Public jobs | Raw active | Tier | Primary blocker | Source evidence |
|---:|---|---:|---:|---|---|---:|
| 1 | 中兴通讯 | 0 | 14 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 9 |
| 2 | 小米集团 | 0 | 10 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 9 |
| 3 | 理想汽车 | 0 | 10 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 7 |
| 4 | 叠纸游戏 | 0 | 10 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 9 |
| 5 | 安克创新 | 0 | 10 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 5 |
| 6 | 鹰角网络 | 0 | 9 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 7 |
| 7 | 美团 | 0 | 7 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 6 |
| 8 | 宁德时代 | 0 | 7 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 5 |
| 9 | 智元机器人 | 0 | 7 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 7 |
| 10 | 华润置地 | 0 | 7 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 5 |
| 11 | 360集团 | 0 | 7 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 12 | 亿联网络 | 0 | 7 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 5 |
| 13 | 阿里国际 | 0 | 7 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 7 |
| 14 | 作业帮 | 0 | 7 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 6 |
| 15 | 小鹏汽车 | 0 | 7 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 6 |
| 16 | 先临三维 | 0 | 7 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 5 |
| 17 | 祖龙娱乐 | 0 | 7 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 18 | 苏商银行 | 0 | 7 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 19 | 平行线教育 | 0 | 7 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 7 |
| 20 | 拓竹科技 | 0 | 7 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 6 |
| 21 | 许昌智能 | 0 | 7 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 6 |
| 22 | 中国航发商发 | 0 | 7 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 23 | 好未来学而思 | 0 | 7 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 24 | 腾讯 | 0 | 6 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 6 |
| 25 | OPPO | 0 | 6 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 5 |
| 26 | 德勤 | 0 | 6 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 6 |
| 27 | 海大集团 | 0 | 6 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 6 |
| 28 | 阿里巴巴 | 0 | 6 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 5 |
| 29 | 滴滴 | 0 | 6 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 30 | 凯捷中国 | 0 | 6 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 31 | 太阳纸业 | 0 | 6 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 6 |
| 32 | 奇瑞捷豹路虎 | 0 | 6 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 5 |
| 33 | 完美世界 | 0 | 6 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 5 |
| 34 | 思特奇 | 0 | 6 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 5 |
| 35 | 新浪微博 | 0 | 6 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 5 |
| 36 | 上汽大众 | 0 | 6 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 37 | 中国平安 | 0 | 6 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 38 | 天康生物 | 0 | 6 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 39 | 奇瑞汽车 | 0 | 6 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 40 | 西山居 | 0 | 6 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 41 | 奥特维 | 0 | 6 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 5 |
| 42 | 9377游戏 | 0 | 6 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 43 | 万物云 | 0 | 6 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 44 | 仲利国际 | 0 | 6 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 45 | 申能集团 | 0 | 6 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 46 | 中国电信 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 47 | 双胞胎集团 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 48 | 江淮汽车 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 49 | 长鑫存储 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 50 | 路易威登 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 2 |
| 51 | 灵犀互娱 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 5 |
| 52 | 网易 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 5 |
| 53 | 方太集团 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 54 | 百度 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 55 | 多益网络 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 56 | 兆易创新 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 2 |
| 57 | 建邦集团 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 5 |
| 58 | 热联集团 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 5 |
| 59 | 中国电科34所 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 60 | 盛趣游戏 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 61 | 联通数科 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 62 | 先导智能 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 63 | 大众汽车集团(中国) | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 64 | 奥马冰箱 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 65 | 无忧传媒 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 66 | 虹软科技 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 67 | 兴业银行 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 2 |
| 68 | 英特尔中国 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 2 |
| 69 | 中国航信 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 1 |
| 70 | 歌尔股份 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 5 |
| 71 | 虹科 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 5 |
| 72 | 上海人工智能实验室 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 73 | 奥比中光 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 74 | 拼多多集团-PDD | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 75 | 泰康人寿 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 76 | 舜宇集团 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 77 | 英科医疗 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 78 | 金斯瑞 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 79 | ZURU | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 80 | 上海国资国企 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 81 | 中国大地保险 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 82 | 中国电科27所 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 83 | 中汇 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 84 | 京东方 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 85 | 北京国望光学 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 86 | 北京城建集团 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 87 | 国泰汉帛 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 88 | 杰瑞股份 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 89 | 联想集团 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 90 | 德赛西威 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 2 |
| 91 | 本源量子 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 2 |
| 92 | 游卡 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 2 |
| 93 | 顺丰科技 | 0 | 5 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 2 |
| 94 | 华为 | 0 | 4 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 95 | 牧原 | 0 | 4 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 96 | 网易有道 | 0 | 4 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 97 | 迪卡侬 | 0 | 4 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 4 |
| 98 | 名创优品 | 0 | 4 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 99 | 普华永道 | 0 | 4 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 3 |
| 100 | 青岛啤酒 | 0 | 4 | B | 2: 有招聘记录和地区，但没有可公开独立岗位 | 2 |

## Current public anomalies

These are review candidates, not automatically confirmed duplicates.

| Company | Reasons | Active jobs | Official-domain field |
|---|---|---:|---|
| 佛山市顺德区容桂兴华初级中学 | non_domain_official_domain | 1 | 文末邮箱投递 |
| 世纪证券 | non_domain_official_domain | 1 | 文末邮箱投递 |
| 泽恒医药 | non_domain_official_domain | 7 | 文末邮箱投递 |
| 朗道科技-留学生招聘 | recruitment_label_in_company_name | 7 | jobs.langdaotech.com |
| 科泰电源 | non_domain_official_domain | 2 | 文末邮箱投递 |
| 四川世纪爱华教育科技 | non_domain_official_domain | 2 | 文末邮箱投递 |
| 兴耀房产集团 | non_domain_official_domain | 3 | 文末邮箱投递 |
| 江苏龙蟠科技集团 | non_domain_official_domain | 13 | 文末扫码投递 |
| 里隽建筑设计 | non_domain_official_domain | 11 | 文末扫码投递 |
| 通惠康养旅股份公司 | non_domain_official_domain | 1 | 文末邮箱投递 |
| 宝姿 | name_too_short_review | 1 | ports2026.zhaopin.com |
| 安费诺医疗科技 | non_domain_official_domain | 1 | 文末邮箱投递 |
| 中微 | name_too_short_review, non_domain_official_domain | 17 | 👈文中扫码投递 |
| 青岛和瑞祥农业科技 | non_domain_official_domain | 1 | 文末扫码投递 |
| 聚铭(Juminc) | non_domain_official_domain | 1 | 文末邮箱投递 |
| 北森 | name_too_short_review | 15 | beisen.zhiye.com |
| 先飞智慧物流(ES GROUP) | non_domain_official_domain | 1 | 文末电话联系 |
| 朴朴 | name_too_short_review | 2 | jobs.pupumall.net |
| 九华华源药业 | non_domain_official_domain | 15 | 文末邮箱投递 |
| 惠普 | name_too_short_review | 3 | apply.hp.com |
| 中通服软件 | non_domain_official_domain | 2 | 文末邮箱投递 |
| 玫瑰岛家居 | non_domain_official_domain | 1 | 文末邮箱投递 |
| 南京箭穿石工贸 | non_domain_official_domain | 2 | 文中查看投递方式 |
| 快手 | name_too_short_review | 2 | campus.kuaishou.cn |
| 上海玄信资产管理中心 | non_domain_official_domain | 1 | 文末邮箱投递 |
| 轩田科技 | non_domain_official_domain | 9 | 文末邮箱投递 |
| 保利上海城市剧院 | non_domain_official_domain | 1 | 文末邮箱投递 |
| 上海怡星机电 | non_domain_official_domain | 6 | 邮箱邮箱投递 |
| 澳森特钢集团 | non_domain_official_domain | 1 | 文末邮箱投递 |
| 青莲食品 | non_domain_official_domain | 6 | 文末扫码投递 |
| 溢达集团 | non_domain_official_domain | 20 | 文末扫码投递 |
| 九米设计 | non_domain_official_domain | 3 | 文末邮箱投递 |
| 绵阳大葱科技 | non_domain_official_domain | 3 | 文末邮箱投递 |
| 安永 | name_too_short_review | 5 | wecruit.hotjob.cn |
| IQVIA 艾昆纬 | non_domain_official_domain | 5 | 文末扫码投递 |
| 潮宏基集团 | non_domain_official_domain | 2 | 文末扫码投递 |
| 扬帆半导体集团 | non_domain_official_domain | 12 | 文末邮箱投递 |
| 新大陆软件 | non_domain_official_domain | 9 | 👈文中邮箱投递 |
| 北京升宇科技 | non_domain_official_domain | 6 | 文末邮箱投递 |
| 中迅农科 | non_domain_official_domain | 2 | 文末扫码投递 |
| 瑞恩电气 | non_domain_official_domain | 2 | 文末邮箱投递 |
| 中国电科第四十七研究所 | non_domain_official_domain | 2 | 👈文中邮箱投递 |
| 兴牛资本 | non_domain_official_domain | 2 | 文末邮箱投递 |
| 深台帏翔 | non_domain_official_domain | 4 | 文末邮箱投递 |
| 《中华商标》 | non_domain_official_domain | 1 | 文末邮箱投递 |
| 科华集团-研发类岗位专场 | recruitment_label_in_company_name | 7 | app.mokahr.com |
| 航空工业惠阳 | non_domain_official_domain | 1 | 文末邮箱投递 |
| 华硕 | name_too_short_review | 5 | asustek.zhiye.com |
| 广州白云山中一、奇星药业 | non_domain_official_domain | 5 | 文末扫码投递 |
| 武重集团 | non_domain_official_domain | 10 | 文末邮箱投递 |
| 现代出版社招聘财务部 | recruitment_label_in_company_name | 1 | mp.weixin.qq.com |
| 百迈客生物科技 | non_domain_official_domain | 1 | 文末邮箱投递 |
| 明世伙伴基金 | non_domain_official_domain | 3 | 文末邮箱投递 |
| 倍漾量化 | non_domain_official_domain | 17 | 文末邮箱投递 |
| 兆芯 | name_too_short_review | 6 | campus.51job.com |
| 合富辉煌集团 | non_domain_official_domain | 6 | 文末邮箱投递 |
| 百胜-沈阳 | non_domain_official_domain | 2 | 文末扫码投递 |
| 世贸通 | non_domain_official_domain | 8 | 文中扫码投递 |
| 信丰金信诺 | non_domain_official_domain | 6 | 文末邮箱投递 |
| 中联物产 | non_domain_official_domain | 1 | 文末扫码投递 |
| 龙兴钛业 | non_domain_official_domain | 4 | 文末邮箱投递 |
| 驭鉴数字科技 | non_domain_official_domain | 1 | 文末邮箱投递 |
| 抖音 | name_too_short_review | 3 | jobs.bytedance.com |
| 爱尔眼科 | non_domain_official_domain | 8 | 文末查看投递方式 |
| 大疆 | name_too_short_review | 1 | account.dji.com |
| 吉利 | name_too_short_review | 2 | app.mokahr.com |
| 嘉立创集团 | non_domain_official_domain | 3 | 文末扫码投递 |
| 我乐家居 | non_domain_official_domain | 3 | 文末查看投递方式 |
| 太原师范学院附属中学 | non_domain_official_domain | 1 | 文末邮箱投递 |
| 中国启源工程设计研究院 | non_domain_official_domain | 13 | 文末邮箱投递 |
| 铁骑力士食品 | non_domain_official_domain | 6 | 文末邮箱投递 |
| 中宠股份 | non_domain_official_domain | 1 | 文末邮箱投递 |
| 奥浦迈/OPM | non_domain_official_domain | 7 | 文末邮箱投递 |
| 丽彩医药集团 | non_domain_official_domain | 15 | 文末扫码投递 |
| 钛虎机器人 | non_domain_official_domain | 6 | 文末查看投递方式 |
| 恒玄科技-剩余岗位 | recruitment_label_in_company_name | 3 | bestechnic.zhiye.com |
| 铂韬新材 | non_domain_official_domain | 4 | 文中查看投递方式 |
| 安泰电子 | non_domain_official_domain | 3 | 文末邮箱投递 |
| 积成电子-电力系统研发类岗位专项 | recruitment_label_in_company_name | 3 | ieslab.zhaopin.com |
| 中国电科33所 | non_domain_official_domain | 24 | 文末扫码投递 |
| 湖南机场集团 | non_domain_official_domain | 6 | 文末邮箱投递 |
| 诺瓦星云营销深圳校招专题 | recruitment_label_in_company_name | 3 | novastar.zhiye.com |
| 坚米智能 | non_domain_official_domain | 8 | 文末邮箱投递 |
| 维塔士 | non_domain_official_domain | 5 | 文末邮箱投递 |
| 视客眼镜APP | non_domain_official_domain | 3 | 文末扫码投递 |
| 劲牌 | name_too_short_review | 6 | jingpai.com |
| 中国电子科技集团公司第八研究所 | non_domain_official_domain | 7 | 文末邮箱投递 |
| 顺德区容桂瑞英小学 | non_domain_official_domain | 1 | 文末邮箱投递 |
| 苏州中材非金属矿工业设计研究院 | non_domain_official_domain | 8 | 文末邮箱投递 |
| 阿科思迈 | non_domain_official_domain | 5 | 文末扫码投递 |
| 拼多多集团(星澄计划)岗位急招! | recruitment_label_in_company_name | 1 | careers.pddglobalhr.com |
| ComeFor | non_domain_official_domain | 2 | 文末邮箱投递 |
| 湖南师大附中双语实验学校 | non_domain_official_domain | 4 | 文末邮箱投递 |
| 佛山市南海区狮山镇联表小学 | non_domain_official_domain | 1 | 文末邮箱投递 |
| 泉州市西隅中心小学 | non_domain_official_domain | 3 | 文末邮箱投递 |
| 瑞银 | name_too_short_review | 3 | mp.weixin.qq.com |
| 寅成智能 | non_domain_official_domain | 3 | 文末邮箱投递 |
| 九阳 | name_too_short_review | 3 | zhaopin.joyoung.com |
| 正浩EcoFlow(校招&社招) | recruitment_label_in_company_name | 9 | jobs.ecoflow.com |
| 索迪龙 | non_domain_official_domain | 5 | 文末扫码投递 |

## Current company top 50

Current default basis: canonical company name ascending, then company key. This is deterministic but not product-quality ordering.

| # | Company | Active jobs | Location |
|---:|---|---:|---|
| 1 | 21世纪数字传媒 | 2 | unverified |
| 2 | 21世纪经济报道 | 1 | unverified |
| 3 | 3M中国 | 1 | unverified |
| 4 | 3Rivers Trading | 7 | unverified |
| 5 | 4399游戏 | 16 | unverified |
| 6 | 58同城 | 6 | unverified |
| 7 | ABB中国 | 1 | unverified |
| 8 | ABeam Recruitment(德硕管理咨询) | 1 | unverified |
| 9 | ALDI奥乐齐 | 2 | unverified |
| 10 | ALL GAMERS | 1 | unverified |
| 11 | ASIL阿斯麦光刻 | 2 | unverified |
| 12 | ASML 阿斯麦 | 4 | unverified |
| 13 | ASML阿斯麦光刻 | 4 | unverified |
| 14 | ASTER星图国际集团 | 2 | unverified |
| 15 | AUMOVIO欧席威 | 6 | unverified |
| 16 | AUMOVIO欧摩威 | 17 | unverified |
| 17 | AUMOVIO欧摩威中国 | 6 | unverified |
| 18 | AXEB(中国) | 2 | unverified |
| 19 | AlphaGrep | 5 | unverified |
| 20 | AlphaSights | 2 | unverified |
| 21 | AlphaSights 奥法赛 | 1 | unverified |
| 22 | Appian | 154 | unverified |
| 23 | Artefact | 3 | unverified |
| 24 | Ashby | 58 | unverified |
| 25 | BAC中国 | 3 | unverified |
| 26 | BASSETTI巴施帝集团 | 1 | unverified |
| 27 | BCG中国区 | 1 | unverified |
| 28 | BCG波士顿咨询 | 1 | unverified |
| 29 | BHI 星空投资 | 2 | unverified |
| 30 | BHS博凯机械 | 9 | unverified |
| 31 | BottleDream | 2 | unverified |
| 32 | BraneMatrix | 5 | unverified |
| 33 | BraneMatrix(布兰矩阵) | 4 | unverified |
| 34 | Branellatrix(布兰矩阵) | 4 | unverified |
| 35 | Bright Valley | 1 | unverified |
| 36 | CARIAD | 3 | unverified |
| 37 | CASETiFY | 3 | unverified |
| 38 | CCD郑中设计 | 17 | unverified |
| 39 | CIC灼识咨询 | 5 | unverified |
| 40 | CSA集团 | 1 | unverified |
| 41 | CVTE | 5 | unverified |
| 42 | CVTE-人力资源 | 1 | unverified |
| 43 | CVTE视源 | 1 | unverified |
| 44 | CVTE视源股份 | 7 | unverified |
| 45 | CWHI | 1 | unverified |
| 46 | CWHI施璐德文 | 1 | unverified |
| 47 | Canonical | 286 | unverified |
| 48 | Chili's奇利斯 | 1 | unverified |
| 49 | Coinbase | 144 | unverified |
| 50 | ComeFor | 2 | unverified |

## Current job top 50

Current default basis: information completeness, verified opening, last change time, apply-link presence, job id. It does not diversify companies and does not include explicit company-profile quality.

| # | Company | Position | Completeness | Source | Status |
|---:|---|---|---:|---|---|
| 1 | 上海易质谱科技有限公司 | 销售助理 | 100 | verified_source | UNKNOWN |
| 2 | 北京凯明信达科技有限公司 | 前台 | 100 | verified_source | UNKNOWN |
| 3 | 北京凯明信达科技有限公司 | 行政秘书 | 100 | verified_source | UNKNOWN |
| 4 | Shield AI | Senior Staff Software Engineer, C++ Software Integration (R4018) | 100 | verified_source | UNKNOWN |
| 5 | Shield AI | Structural Test Stand Design Engineer (R4413) | 100 | verified_source | UNKNOWN |
| 6 | Shield AI | Staff Aerostructures Design Engineer (R5160) | 100 | verified_source | UNKNOWN |
| 7 | Shield AI | Staff Technical Program Manager, Propulsion (R4727) | 100 | verified_source | UNKNOWN |
| 8 | Shield AI | Sustainment Project Manager (R5302) | 100 | verified_source | UNKNOWN |
| 9 | Shield AI | Senior Staff Technical Program Manager (R5215) | 100 | verified_source | UNKNOWN |
| 10 | Shield AI | Senior Quality Technical Program Manager (R4957) | 100 | verified_source | UNKNOWN |
| 11 | Shield AI | Staff Hardware Recruiter | 100 | verified_source | UNKNOWN |
| 12 | Shield AI | Staff Software Engineer, Autonomous Pilot Integration – Emerging Domains (R5401) | 100 | verified_source | UNKNOWN |
| 13 | Shield AI | Software Engineer II, Autonomy Behaviors (R5202) | 100 | verified_source | UNKNOWN |
| 14 | Shield AI | Senior Staff Field Solutions Engineer (R5321) | 100 | verified_source | UNKNOWN |
| 15 | Shield AI | Senior Software Engineer, Autonomous Pilot Integration – Weapons (R5427) | 100 | verified_source | UNKNOWN |
| 16 | Shield AI | Senior Software Engineer, Hardware Test (R4978) | 100 | verified_source | UNKNOWN |
| 17 | Shield AI | Staff Software Engineer, Autonomous Pilot Integration (R5208) | 100 | verified_source | UNKNOWN |
| 18 | Shield AI | V-BAT Internal Training Instructor (R5023) | 100 | verified_source | UNKNOWN |
| 19 | Shield AI | Senior Staff Solutions Engineer (R5320) | 100 | verified_source | UNKNOWN |
| 20 | Shield AI | Staff Software Engineer, Autonomous Pilot Integration – Weapons (R5400) | 100 | verified_source | UNKNOWN |
| 21 | Shield AI | Senior Software Engineer, Autonomous Pilot Integration (R5200) | 100 | verified_source | UNKNOWN |
| 22 | Shield AI | Senior Staff Cybersecurity Engineer, Platform Security (R5219) | 100 | verified_source | UNKNOWN |
| 23 | Shield AI | Technical Program Manager, Mission Autonomy (R5052) | 100 | verified_source | UNKNOWN |
| 24 | Shield AI | X-BAT Business Development Director, Middle East (R4949) | 100 | verified_source | UNKNOWN |
| 25 | Shield AI | Senior Staff Software Engineer, Autonomous Pilot Integration – Weapons (R5398) | 100 | verified_source | UNKNOWN |
| 26 | Shield AI | Senior Software Engineer, Autonomous Pilot Integration – Emerging Domains (R5423) | 100 | verified_source | UNKNOWN |
| 27 | Shield AI | Staff BD Account Executive, Autonomy Specialist - Australia (R5135) | 100 | verified_source | UNKNOWN |
| 28 | Shield AI | Senior Software Engineer, Autonomy Applications Engineering | 100 | verified_source | UNKNOWN |
| 29 | Shield AI | Senior Staff Software Engineer, Autonomous Pilot Integration – Expeditionary (R5193) | 100 | verified_source | UNKNOWN |
| 30 | Shield AI | Staff Software Engineer, GCS - Full Stack (R5192) | 100 | verified_source | UNKNOWN |
| 31 | Shield AI | Senior Program Manager (R5370) | 100 | verified_source | UNKNOWN |
| 32 | Shield AI | Sr. Staff BD Account Executive - Autonomy Specialist, Japan (R5096) | 100 | verified_source | UNKNOWN |
| 33 | Shield AI | Staff Field Solutions Engineer (R5343) | 100 | verified_source | UNKNOWN |
| 34 | Shield AI | Senior Staff BD Account Executive - Autonomy Specialist (R5001) | 100 | verified_source | UNKNOWN |
| 35 | Shield AI | Staff International Security Specialist (R5221) | 100 | verified_source | UNKNOWN |
| 36 | Shield AI | Senior Staff BD Account Executive, Autonomy Specialist (R5123) | 100 | verified_source | UNKNOWN |
| 37 | Shield AI | Senior Propulsion Design Engineer (R4642) | 100 | verified_source | UNKNOWN |
| 38 | Shield AI | Senior Product Designer (R4854) | 100 | verified_source | UNKNOWN |
| 39 | Shield AI | Senior Software Engineer, Autonomous Pilot Integration – Expeditionary (R5208) | 100 | verified_source | UNKNOWN |
| 40 | Shield AI | Senior Staff Aerostructures Design Engineer (R5072) | 100 | verified_source | UNKNOWN |
| 41 | Shield AI | Staff Software Engineer, Autonomy Behaviors (R4588) | 100 | verified_source | UNKNOWN |
| 42 | Shield AI | Staff Software Engineer, Autonomous Pilot Integration – Expeditionary (R5208) | 100 | verified_source | UNKNOWN |
| 43 | Shield AI | Technical Program Manager, Manufacturing (R4741) | 100 | verified_source | UNKNOWN |
| 44 | Shield AI | Sr. Staff BD Account Executive - Autonomy Specialist, Taiwan (R5097) | 100 | verified_source | UNKNOWN |
| 45 | Shield AI | Senior Software Engineer, Autonomy Behaviors (R4588) | 100 | verified_source | UNKNOWN |
| 46 | Shield AI | Sr. Program Manager - People Experience (R5452) | 100 | verified_source | UNKNOWN |
| 47 | Shield AI | Business Development Lead, Central Europe (DACH, Czech Republic, Slovakia) (R5054) | 100 | verified_source | UNKNOWN |
| 48 | Shield AI | Head of Business Development, Middle East (R5057) | 100 | verified_source | UNKNOWN |
| 49 | Shield AI | Project Manager, Fleet Asset Management (R5118) | 100 | verified_source | UNKNOWN |
| 50 | Shield AI | Senior Business Development Lead - Hivemind - UK | 100 | verified_source | UNKNOWN |

## Implementation decision

Publish A/B/C through one shared predicate for list, detail, search, watch, filters and totals; quarantine Q without deleting canonical rows. Backfill only deterministic, source-recorded fields. Missing company location, introduction, industry, ownership and size remain visibly unknown until stronger evidence exists.
