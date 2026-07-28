# Company top 50 sort comparison - 2026-07-29

> Read-only comparison on the isolated PostgreSQL test database.

- Database: `jobradar_closeout_20260729_test@127.0.0.1/32:55441`
- Public company total: **9,621** (unchanged before/after)

## Ordering

After: `has_verified_active_openings DESC` → `brand_priority DESC` → `company_quality_score DESC` → `active_opening_count DESC` → `official_source_reliability DESC` → `last_verified_at DESC`.
Brand priority is read only from the maintained, auditable company brand configuration; absent configuration is 0.

## Before

Basis: canonical company name and key.

| # | Company | Brand | Verified active | Active openings | Quality | Source reliability | Last verified | Final reason |
|---:|---|---:|---:|---:|---:|---:|---|---|
| 1 | 21世纪数字传媒 | 0 | yes | 2 | 50 | 80 | 2026-07-24 16:14:59+08 | company_name ASC (previous default) |
| 2 | 21世纪经济报道 | 0 | yes | 1 | 50 | 80 | 2026-07-24 16:14:56+08 | company_name ASC (previous default) |
| 3 | 360集团 | 0 | no | 0 | 40 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 4 | 361° | 0 | no | 0 | 40 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 5 | 3M | 0 | no | 0 | 40 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 6 | 3M中国 | 0 | yes | 1 | 60 | 80 | 2026-07-24 16:14:57+08 | company_name ASC (previous default) |
| 7 | 3Rivers Trading | 0 | yes | 5 | 50 | 80 | 2026-07-24 16:15:00+08 | company_name ASC (previous default) |
| 8 | 3Rivers Trading(三河资本) | 0 | no | 0 | 60 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 9 | 4399 | 0 | no | 0 | 40 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 10 | 4399游戏 | 0 | yes | 16 | 40 | 80 | 2026-07-24 16:15:02+08 | company_name ASC (previous default) |
| 11 | 58同城 | 0 | yes | 6 | 50 | 80 | 2026-07-24 16:14:56+08 | company_name ASC (previous default) |
| 12 | 58同城-58A计划 | 0 | no | 0 | 40 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 13 | 89TRILLION | 0 | no | 0 | 40 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 14 | 9377游戏 | 0 | no | 0 | 40 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 15 | A.M.A | 0 | no | 0 | 40 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 16 | AAC Technologies瑞声科技 | 0 | no | 0 | 40 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 17 | AAC瑞声科技 | 0 | no | 0 | 50 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 18 | ABB中国 | 0 | yes | 1 | 50 | 80 | 2026-07-24 16:14:57+08 | company_name ASC (previous default) |
| 19 | ABB机器人 | 0 | no | 0 | 40 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 20 | ABeam Recruitment(德硕管理咨询) | 0 | yes | 1 | 60 | 80 | 2026-07-24 16:14:58+08 | company_name ASC (previous default) |
| 21 | ACROBiosystems百普赛斯 | 0 | no | 0 | 40 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 22 | ACRO百普赛斯 | 0 | no | 0 | 40 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 23 | ADI | 0 | no | 0 | 40 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 24 | ALDI奥乐齐 | 0 | yes | 2 | 40 | 80 | 2026-07-24 16:14:59+08 | company_name ASC (previous default) |
| 25 | ALL GAMERS | 0 | yes | 1 | 40 | 80 | 2026-07-24 16:15:03+08 | company_name ASC (previous default) |
| 26 | AMD | 0 | no | 0 | 40 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 27 | APT集团 | 0 | no | 0 | 40 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 28 | ASIL阿斯麦光刻 | 0 | yes | 2 | 50 | 80 | 2026-07-24 16:14:56+08 | company_name ASC (previous default) |
| 29 | ASML 阿斯麦 | 0 | yes | 4 | 50 | 80 | 2026-07-24 16:14:57+08 | company_name ASC (previous default) |
| 30 | ASML阿斯麦光刻 | 0 | yes | 2 | 40 | 80 | 2026-07-24 16:15:04+08 | company_name ASC (previous default) |
| 31 | ASTER星图国际 | 0 | no | 0 | 50 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 32 | ASTER星图国际集团 | 0 | no | 0 | 40 | 80 | 2026-07-24 16:15:04+08 | company_name ASC (previous default) |
| 33 | ATOMIC岱澳 | 0 | no | 0 | 50 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 34 | ATOMIC岱澳集团 | 0 | no | 0 | 40 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 35 | AUMOVIO欧席威 | 0 | yes | 6 | 40 | 80 | 2026-07-24 16:15:04+08 | company_name ASC (previous default) |
| 36 | AUMOVIO欧摩威 | 0 | yes | 17 | 40 | 80 | 2026-07-24 16:15:04+08 | company_name ASC (previous default) |
| 37 | AUMOVIO欧摩威中国 | 0 | yes | 6 | 60 | 80 | 2026-07-24 16:14:59+08 | company_name ASC (previous default) |
| 38 | AXEB(中国) | 0 | yes | 2 | 40 | 80 | 2026-07-24 16:15:02+08 | company_name ASC (previous default) |
| 39 | Advancy Asia | 0 | no | 0 | 50 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 40 | Aiper 元鼎智能 | 0 | no | 0 | 50 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 41 | Akuna Capital | 0 | no | 0 | 50 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 42 | AliExpress韩国 | 0 | no | 0 | 40 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 43 | AlphaGrep | 0 | yes | 5 | 50 | 100 | 2026-07-24 16:15:04+08 | company_name ASC (previous default) |
| 44 | AlphaSights | 0 | yes | 2 | 60 | 80 | 2026-07-24 16:15:01+08 | company_name ASC (previous default) |
| 45 | AlphaSights 奥法赛 | 0 | yes | 1 | 60 | 80 | 2026-07-24 16:15:04+08 | company_name ASC (previous default) |
| 46 | Ampace新能安 | 0 | no | 0 | 50 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 47 | Appian | 0 | no | 0 | 60 | 100 | 2026-07-24 23:02:16+08 | company_name ASC (previous default) |
| 48 | Apple | 90 | no | 0 | 50 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 49 | Apple Store | 0 | no | 0 | 25 | 60 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |
| 50 | Apple苹果 | 0 | no | 0 | 40 | 80 | 2026-07-29 02:48:03+08 | company_name ASC (previous default) |

## After

Basis: recruitment-first quality ordering.

| # | Company | Brand | Verified active | Active openings | Quality | Source reliability | Last verified | Final reason |
|---:|---|---:|---:|---:|---:|---:|---|---|
| 1 | 字节跳动 | 100 | yes | 3 | 40 | 80 | 2026-07-24 16:15:01+08 | verified active Hybrid public openings first; brand_priority=100; company_quality_score=40; active_opening_count=3; official_source_reliability=80; last_verified_at=2026-07-24 16:15:01+08 |
| 2 | 京东 | 98 | yes | 8 | 40 | 80 | 2026-07-24 16:15:00+08 | verified active Hybrid public openings first; brand_priority=98; company_quality_score=40; active_opening_count=8; official_source_reliability=80; last_verified_at=2026-07-24 16:15:00+08 |
| 3 | 蚂蚁集团 | 95 | yes | 1 | 40 | 80 | 2026-07-24 16:15:04+08 | verified active Hybrid public openings first; brand_priority=95; company_quality_score=40; active_opening_count=1; official_source_reliability=80; last_verified_at=2026-07-24 16:15:04+08 |
| 4 | vivo | 94 | yes | 9 | 40 | 80 | 2026-07-24 16:15:02+08 | verified active Hybrid public openings first; brand_priority=94; company_quality_score=40; active_opening_count=9; official_source_reliability=80; last_verified_at=2026-07-24 16:15:02+08 |
| 5 | 比亚迪 | 93 | yes | 3 | 40 | 80 | 2026-07-24 16:14:57+08 | verified active Hybrid public openings first; brand_priority=93; company_quality_score=40; active_opening_count=3; official_source_reliability=80; last_verified_at=2026-07-24 16:14:57+08 |
| 6 | 蔚来 | 92 | yes | 4 | 40 | 80 | 2026-07-24 16:15:01+08 | verified active Hybrid public openings first; brand_priority=92; company_quality_score=40; active_opening_count=4; official_source_reliability=80; last_verified_at=2026-07-24 16:15:01+08 |
| 7 | 大疆 | 92 | yes | 1 | 40 | 80 | 2026-07-24 16:14:56+08 | verified active Hybrid public openings first; brand_priority=92; company_quality_score=40; active_opening_count=1; official_source_reliability=80; last_verified_at=2026-07-24 16:14:56+08 |
| 8 | 中国联通 | 91 | yes | 12 | 50 | 80 | 2026-07-24 16:15:03+08 | verified active Hybrid public openings first; brand_priority=91; company_quality_score=50; active_opening_count=12; official_source_reliability=80; last_verified_at=2026-07-24 16:15:03+08 |
| 9 | 中国移动 | 91 | yes | 1 | 50 | 80 | 2026-07-24 16:14:55+08 | verified active Hybrid public openings first; brand_priority=91; company_quality_score=50; active_opening_count=1; official_source_reliability=80; last_verified_at=2026-07-24 16:14:55+08 |
| 10 | 招商银行 | 90 | yes | 6 | 50 | 80 | 2026-07-24 16:15:01+08 | verified active Hybrid public openings first; brand_priority=90; company_quality_score=50; active_opening_count=6; official_source_reliability=80; last_verified_at=2026-07-24 16:15:01+08 |
| 11 | 安永 | 88 | yes | 5 | 50 | 80 | 2026-07-24 16:14:56+08 | verified active Hybrid public openings first; brand_priority=88; company_quality_score=50; active_opening_count=5; official_source_reliability=80; last_verified_at=2026-07-24 16:14:56+08 |
| 12 | 毕马威 | 88 | yes | 2 | 50 | 80 | 2026-07-24 16:14:56+08 | verified active Hybrid public openings first; brand_priority=88; company_quality_score=50; active_opening_count=2; official_source_reliability=80; last_verified_at=2026-07-24 16:14:56+08 |
| 13 | 爱立信 | 0 | yes | 26 | 60 | 80 | 2026-07-24 16:15:03+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=26; official_source_reliability=80; last_verified_at=2026-07-24 16:15:03+08 |
| 14 | 福清核电 | 0 | yes | 23 | 60 | 80 | 2026-07-24 16:14:58+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=23; official_source_reliability=80; last_verified_at=2026-07-24 16:14:58+08 |
| 15 | 上海华力微电子 | 0 | yes | 21 | 60 | 80 | 2026-07-24 16:14:58+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=21; official_source_reliability=80; last_verified_at=2026-07-24 16:14:58+08 |
| 16 | 中车株机 | 0 | yes | 19 | 60 | 80 | 2026-07-24 16:14:59+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=19; official_source_reliability=80; last_verified_at=2026-07-24 16:14:59+08 |
| 17 | 信得科技 | 0 | yes | 18 | 60 | 80 | 2026-07-24 16:15:02+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=18; official_source_reliability=80; last_verified_at=2026-07-24 16:15:02+08 |
| 18 | 中国电子云 | 0 | yes | 17 | 60 | 80 | 2026-07-24 16:15:03+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=17; official_source_reliability=80; last_verified_at=2026-07-24 16:15:03+08 |
| 19 | 中国电科55所 | 0 | yes | 16 | 60 | 80 | 2026-07-24 16:15:04+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=16; official_source_reliability=80; last_verified_at=2026-07-24 16:15:04+08 |
| 20 | 上海成套院 | 0 | yes | 16 | 60 | 80 | 2026-07-24 16:14:59+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=16; official_source_reliability=80; last_verified_at=2026-07-24 16:14:59+08 |
| 21 | 山东核电有限公司 | 0 | yes | 15 | 60 | 80 | 2026-07-24 16:14:58+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=15; official_source_reliability=80; last_verified_at=2026-07-24 16:14:58+08 |
| 22 | 当纳利亚洲 | 0 | yes | 15 | 60 | 80 | 2026-07-24 16:14:58+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=15; official_source_reliability=80; last_verified_at=2026-07-24 16:14:58+08 |
| 23 | 中国启源工程设计研究院 | 0 | yes | 13 | 60 | 80 | 2026-07-24 16:14:57+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=13; official_source_reliability=80; last_verified_at=2026-07-24 16:14:57+08 |
| 24 | 爱立信(中国) | 0 | yes | 13 | 60 | 80 | 2026-07-24 16:14:57+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=13; official_source_reliability=80; last_verified_at=2026-07-24 16:14:57+08 |
| 25 | 财通集团 | 0 | yes | 12 | 60 | 80 | 2026-07-24 16:14:58+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=12; official_source_reliability=80; last_verified_at=2026-07-24 16:14:58+08 |
| 26 | 费森尤斯卡比(中国) | 0 | yes | 12 | 60 | 80 | 2026-07-24 16:14:58+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=12; official_source_reliability=80; last_verified_at=2026-07-24 16:14:58+08 |
| 27 | 中国兵器二〇六所 | 0 | yes | 12 | 60 | 80 | 2026-07-24 16:14:57+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=12; official_source_reliability=80; last_verified_at=2026-07-24 16:14:57+08 |
| 28 | 航天三江 | 0 | yes | 12 | 60 | 80 | 2026-07-24 16:14:57+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=12; official_source_reliability=80; last_verified_at=2026-07-24 16:14:57+08 |
| 29 | 中国民航信息 | 0 | yes | 11 | 60 | 80 | 2026-07-24 16:14:58+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=11; official_source_reliability=80; last_verified_at=2026-07-24 16:14:58+08 |
| 30 | 中国水电五局 | 0 | yes | 11 | 60 | 80 | 2026-07-24 16:14:58+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=11; official_source_reliability=80; last_verified_at=2026-07-24 16:14:58+08 |
| 31 | 深水规院 | 0 | yes | 11 | 60 | 80 | 2026-07-24 16:14:58+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=11; official_source_reliability=80; last_verified_at=2026-07-24 16:14:58+08 |
| 32 | 德州仪器-TI | 0 | yes | 11 | 60 | 80 | 2026-07-24 16:14:57+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=11; official_source_reliability=80; last_verified_at=2026-07-24 16:14:57+08 |
| 33 | 里隽建筑设计 | 0 | yes | 11 | 60 | 80 | 2026-07-24 16:14:57+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=11; official_source_reliability=80; last_verified_at=2026-07-24 16:14:57+08 |
| 34 | 长江电子 | 0 | yes | 11 | 60 | 80 | 2026-07-24 16:14:57+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=11; official_source_reliability=80; last_verified_at=2026-07-24 16:14:57+08 |
| 35 | 上海建工设计总院 | 0 | yes | 10 | 60 | 80 | 2026-07-24 16:14:58+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=10; official_source_reliability=80; last_verified_at=2026-07-24 16:14:58+08 |
| 36 | 中国国标检验 | 0 | yes | 10 | 60 | 80 | 2026-07-24 16:14:58+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=10; official_source_reliability=80; last_verified_at=2026-07-24 16:14:58+08 |
| 37 | 飞控新星 | 0 | yes | 10 | 60 | 80 | 2026-07-24 16:14:58+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=10; official_source_reliability=80; last_verified_at=2026-07-24 16:14:58+08 |
| 38 | 佛吉亚(FORVIA佛瑞亚旗下) | 0 | yes | 10 | 60 | 80 | 2026-07-24 16:14:57+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=10; official_source_reliability=80; last_verified_at=2026-07-24 16:14:57+08 |
| 39 | 中国兵器夜视院集团 | 0 | yes | 9 | 60 | 80 | 2026-07-24 16:14:59+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=9; official_source_reliability=80; last_verified_at=2026-07-24 16:14:59+08 |
| 40 | 新乡航空工业(集团)有限公司 | 0 | yes | 9 | 60 | 80 | 2026-07-24 16:14:59+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=9; official_source_reliability=80; last_verified_at=2026-07-24 16:14:59+08 |
| 41 | 贝朗医疗 | 0 | yes | 9 | 60 | 80 | 2026-07-24 16:14:59+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=9; official_source_reliability=80; last_verified_at=2026-07-24 16:14:59+08 |
| 42 | EA中国 | 0 | yes | 9 | 60 | 80 | 2026-07-24 16:14:58+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=9; official_source_reliability=80; last_verified_at=2026-07-24 16:14:58+08 |
| 43 | 中国空间技术研究院504所 | 0 | yes | 9 | 60 | 80 | 2026-07-24 16:14:58+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=9; official_source_reliability=80; last_verified_at=2026-07-24 16:14:58+08 |
| 44 | 中建绿创 | 0 | yes | 9 | 60 | 80 | 2026-07-24 16:14:58+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=9; official_source_reliability=80; last_verified_at=2026-07-24 16:14:58+08 |
| 45 | 中船动力 | 0 | yes | 9 | 60 | 80 | 2026-07-24 16:14:58+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=9; official_source_reliability=80; last_verified_at=2026-07-24 16:14:58+08 |
| 46 | 中国网安 | 0 | yes | 8 | 60 | 80 | 2026-07-24 16:15:01+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=8; official_source_reliability=80; last_verified_at=2026-07-24 16:15:01+08 |
| 47 | 中国电科15所 | 0 | yes | 8 | 60 | 80 | 2026-07-24 16:14:58+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=8; official_source_reliability=80; last_verified_at=2026-07-24 16:14:58+08 |
| 48 | 南方泵业 | 0 | yes | 8 | 60 | 80 | 2026-07-24 16:14:58+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=8; official_source_reliability=80; last_verified_at=2026-07-24 16:14:58+08 |
| 49 | 工业和信息化部电子第五研究所 | 0 | yes | 8 | 60 | 80 | 2026-07-24 16:14:58+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=8; official_source_reliability=80; last_verified_at=2026-07-24 16:14:58+08 |
| 50 | 中电太极 | 0 | yes | 8 | 60 | 80 | 2026-07-24 16:14:57+08 | verified active Hybrid public openings first; brand_priority=0; company_quality_score=60; active_opening_count=8; official_source_reliability=80; last_verified_at=2026-07-24 16:14:57+08 |
