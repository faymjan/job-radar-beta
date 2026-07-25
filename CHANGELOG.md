# job-radar-beta 变更清单

## v4.3.0-next (2026-07-24) — 登录型文档云端授权与中英文阅读层

- 超级管理员来源中心按 WPS、腾讯文档、飞书三个授权域管理 9 张登录型表格，并单列 1 张
  免授权公开采集表；普通管理员和用户不可读取来源地址、授权状态或二维码。
- 新增完整公司来源资产池：9,865 个来源公司名称规范化为 9,771 个实体全部保留；8,499 家
  已挂接网页/投递证据，1,272 家明确标为仅文档证据。只有核实后的官网/ATS 才进入调度表。
- 腾讯公开投递表已结构化保存 2,703 条公司级招聘线索，归并为 2,145 家公司；由于上游没有
  可靠岗位标题，这些线索进入 `source_company_leads` 治理层而不伪造岗位。
- 新增 `company_source_evidence` 多对多关联，修复多个子公司共用招聘入口时 URL 去重导致
  后续公司失去来源证据的问题；上游清空时资产改为历史保留，不删除数据库记录。
- 飞书授权增加二维码优先、手机号验证码回退；验证码以 90 秒一次性加密命令转发给隔离
  浏览器，读取后立即删除，不进入数据库或日志。
- 10 张表新增逐表访问检查，来源中心分开展示“已登记 / 访问通过 / 结构化快照通过”，
  平台会话存在不再等同于该平台全部表格已经监控。
- 新增 10 分钟短时扫码会话。系统不接收第三方密码；授权浏览器关闭后将完整隔离浏览器
  档案整体加密，复验时临时解密并用后即删，支持撤销和审计。
- 新增 `cloud-source-monitor` 定时验证 9 张登录型表格的访问权限，公开表由
  `monitor-public-documents` 匿名采集；授权有效与结构化快照同步成功分开记录，登录成功
  不会冒充岗位更新，失败也不会批量关岗。
- 来源地址按提供商与文档标识规范化去重，忽略追踪参数并保留飞书表格/视图标识。
- 英文岗位名、公司和工作地点增加独立中文阅读/检索字段，不覆盖英文原文。
- Vue 来源中心增加平台分组、扫码状态轮询、授权撤销、来源设置和移动端布局。
- 部署镜像固定安装 Playwright Chromium 与 Fernet 加密库；生产启用时必须配置独立
  `SOURCE_AUTH_KEY`。

## v4.2.1-mvp (2026-07-21) — Codex 复核 4 项安全阻断修复

在 v4.2.0-mvp 基础上修复 Codex 复核发现的 4 项小型安全阻断。不增加会员/支付/邮件/监控功能, 不触达腾讯云, 不自动部署。

### 1. 修复读取限流真实计数
- `_rate` 方法改为"检查+消费"一体化: 允许后立即 `rate_record` 消费一次计数, 修复读取端点(/api/jobs /api/job/* /api/today /api/sources /api/recommend 及对应 HTML 页面)计数长期为0。
- 登录/注册/写接口成功路径不再手动 `rate_record`(已被 `_rate` 消费); 失败路径保留额外计数(防爆破)。
- 为缺失限流的 HTML 端点补齐: /today /sources /job/* 现均走 `_rate` 检查+消费。
- /api/sync/upload 限流也由 `_rate` 自动消费。

### 2. 实现标准根路径 robots.txt
- 新增 `GET /robots.txt` 返回 `User-agent: *\nDisallow: /`, 未登录返回 200, 不跳转 /login。
- /api/robots.txt 保留但不替代根路径。

### 3. 修复 X-Forwarded-For 信任链
- `_client_ip`: 仅当 TCP 对端为 127.0.0.1/::1 时信任 X-Forwarded-For, 否则使用 `client_address[0]`。
- Nginx 配置: `$proxy_add_x_forwarded_for` → `$remote_addr`(覆盖而非拼接客户端 XFF)。
- 伪造 XFF 不能改变限流身份(读取端点 key=uid, 非 IP)。

### 4. 添加隐私缓存响应头 + 最小化 health/meta
- `_send_json` / `_send_html` 统一增加 `Cache-Control: private, no-store` + `Pragma: no-cache`。
- `_send_html` 增加 `X-Robots-Tag: noindex, nofollow, noarchive, nosnippet`。
- 静态 CSS/JS 保留普通缓存(无 no-store)。
- /api/health 最小化: 只返回 ok/mode/version(移除 sqlite_rw/deepseek_configured/deploy_kind/db 路径)。
- /api/meta 最小化: 移除 deepseek_configured/allowed_origin。

### 新增真实 HTTP 安全回归测试
- `tests/test_security_regression.py`: 27 项全绿。
  - /api/jobs 连续读取超限 → 429(40/60s)
  - /api/job/* 连续读取超限 → 429(60/60s)
  - HTML /jobs /job/* 共用 bucket 触发 429
  - 修改 page/page_size 不能绕过限流
  - 伪造 XFF 不能改变限流身份
  - /robots.txt 未登录 200
  - 隐私缓存响应头验证
  - /api/health /api/meta 最小化验证

## v4.2.0-mvp (2026-07-21) — MVP 候选版(四来源同步闭环 P0 冻结 + MVP 功能收尾)

在 v4.1.3 基础上完成四来源每日更新闭环 P0 并冻结, 进入 MVP 候选版。不收费、不接支付、不区分 Free/Trial/VIP、不发送真实邮件、不触达腾讯云、不自动部署。

### P0 四来源每日更新闭环(冻结)
- **reconcile/establish-live-baseline**: 首次真实快照只对齐+审计, push_new=0/push_changed=0, 不写今日新增/不通知; 4095 新增五分类(truly_new/field_parse_improvement/canonical_id_drift/historical/duplicate); 连续稳定后才开启新增推送。
- **upsert_job 全字段监控 + sources 集合并集**: company/position/location/industry/batch/jiebie_years/requirements/apply_url/apply_instruction/notice_url/deadline/recruit_status 全字段变更审计(old+new); sources 只合并不被最后来源覆盖; job_source_records 保留各来源原始字段; _norm_ws 去空白比对避免空格差异误判 changed。
- **链接/投递说明分离**: apply_url 仅允许 http/https; 扫码/邮箱/公众号等保存到 apply_instruction; 页面不把普通文字伪装成可点击链接。
- **信息质量诚实标记**: 网页线索待核验/岗位合集/信息充分度低/JD缺失降低置信度(不显示高置信度精准推荐)。
- **失败来源不关岗**: unavailable/error 仅记录状态, 不 deactivate 出现轨迹, 不关闭岗位。
- 新增 CLI: `baseline-status` / `establish-baseline` / `shadow-run [N]`。
- 真实快照三次序列回归全绿: ① push=0 ② new=0/changed=0/gone=0/occurrence不翻倍 ③ 受控回归样本 push_new=1。

### MVP 功能(10 项已实现)
1. 随机一次性邀请码注册(invites 表 + /api/register + redeem_invite_atomic 原子赎回)
2. 登录/退出/密码验证(sessions + pbkdf2_hmac 200000 轮 + /api/login + /api/logout)
3. 用户填写/修改个人画像(user_profiles + /profile + /api/profile PUT + 画像草稿确认)
4. 同一岗位按用户画像独立排序(user_job_matches + scoring.rescore_user + overall_score DESC)
5. 今日新增/为我推荐/全部岗位(/today + /for_me + /jobs + 对应 API)
6. 投递状态(intended/applied/written/interview/offer/rejected/ignored 七态 + /api/applications)
7. 公司/城市/届别/方向/截止状态筛选(search_jobs + search_matches + _filter_form)
8. 手机和电脑响应式(viewport + @media max-width:560px + grid auto-fill + flex-wrap)
9. 用户画像/收藏/投递记录严格隔离(所有查询 WHERE user_id=?)
10. 第一批 10 个邀请用户统一开放完整功能(无 plans/subscriptions 表, 不区分角色权限)

### 最小反爬(8 项已实现)
A. 所有岗位页面和 API 强制登录(_require_session_or_redirect + _require_session)
B. 无痕打开复制链接读取不到岗位(未登录跳转 /login / API 返回 401)
C. API 分页上限 50(ABUSE_PAGE_SIZE=50, 超限审计 abnormal_paging)
D. 禁止完整岗位池导出(无 /api/export / /api/dump 端点)
E. 前端不嵌入完整数据池(服务端渲染分页, app.js 仅 fetch 逐页)
F. noindex/noarchive/robots(X-Robots-Tag 响应头 + <meta name='robots'> + /api/robots.txt Disallow)
G. 高频访问触发 429(rate_allowed + rate_note_failure + FREEZE_THRESHOLD)
H. 用户专属不可逆短水印(sha1(uid)[:8] + 显示名, 固定右下角)

### HTML meta robots 补齐
- pages.py _layout 新增 `<meta name='robots' content='noindex,nofollow,noarchive,nosnippet'>`

## v4.1.3 (2026-07-21) — Codex 复核 P0 修复版(7 类阻断项)

Codex 独立复核 v4.1.2 后判定**禁止部署**, 列出 7 类 P0 阻断项。本版本逐项修复并补真实回归证据, 不得仅改报告文字。仍需 Codex 复核通过后才能进入服务器静态验收。

### 一、修复岗位 ID 大规模误合并(P0, 验收 #一)
- `app/canonical.py` 重写 `extract_url_job_id()`: 新增 `_GENERIC_URL_TAILS` 集合, **严禁**把 `jobs/campus/list/index` 等通用栏目路径段当作岗位 ID; `_looks_like_job_id()` 仅接受 ATS 参数 / 路径末段具体 ID / UUID / 长整型。`canonical_job_key()` 在 url/ats 键中并入 host+company+position+location, 避免不同岗位因共享具体 URL 被合并。
- 新增 `app/collision_audit.py`(CLI): 同一 job_id → 不同公司/岗位必须 FAIL(exit 2)。**重生成基线**: unique job_id 9,376 → **13,732**; 重复行 4,422 → 66; 跨公司合并 430 → **0**; 最大碰撞组 1,142 → 2; problems 829 → **0**。
- `store.upsert_job` 文本字段(company/position/location/requirements)变化比对改用「去空白」归一化(与 canonical 去重键口径一致), 避免同一岗位跨来源仅有空格差异被误判 changed(支持首同步同真实快照 changed=0)。

### 二、客户端采集诚实定位(P0, 验收 #二)
- `client_sync/sync_client.py` 明确为「本地快照上传器」: **不**声称自动驱动 Chrome/CDP 抓取登录态来源; 读取用户本机已导出的真实快照文件, 缺失/不可读则诚实标记 `unavailable`(绝不以合成数据伪造成功)。四来源全部失败时退出码 3, 不上传「成功快照」。

### 三、失败来源不污染状态(P0, 验收 #三)
- 快照结构改为**状态承载**: `{"sources":{td1:{status:"ok",jobs:[...]}, td4:{status:"unavailable",error_code:"login_required"}}}}`。
- `tasks._process_source_snapshot`: `unavailable`/`error` **仅记录状态**, 绝不更新出现轨迹/不 deactivate/不标记 live_ok/不改变活跃状态; `ok` 但岗位为空(基线曾有)→ `empty_suspicious` 隔离; `ok` 但数量骤降(≥10 且 <基线 50%)→ `quarantine` 隔离; 均不当作岗位消失。
- `process_client_snapshot` 全失败 → 返回事件 `processed_all_failed`; `sync_cron` 据此返回 `processed_all_failed`(不再一律 `processed`)。
- **新增真实回归**: 上传四来源 unavailable 快照 → 各来源 active 出现轨迹前后完全不变(td1=1567/td4=562/fs24=3304/xiaolin=10000), 状态为 `unavailable` 而非 `live_ok`, 事件=`processed_all_failed`。

### 四、统一来源 occurrence trail key(P0, 验收 #四)
- 基线导入与实时快照共用同一稳定 key `f"{source_id}:{job_id}"`(`canonical.source_job_key`), 不再用 row/record id。
- **新增真实回归**: 首同步同真实快照(从 baseline_jobs.json 取每来源 30 条真实岗位) → new=0、changed=0、occurrence 不翻倍(前后计数完全相等)。

### 五、容器启动配置(P0, 验收 #五)
- `deploy/docker-compose.yml` 注入 `SYNC_SECRET: ${SYNC_SECRET}` + `SYNC_MAX_BODY_MB`/`SYNC_TS_TOLERANCE`/`SYNC_NONCE_TTL`/`SYNC_CLIENT_ID`(均 `${VAR}` 引用, 非硬编码)。
- `deploy/static-accept.sh` 新增第 18/20 节断言: 五个 SYNC_* 必须以 `${VAR}` 注入; `docker compose config` 可解析(本机无 docker 则文本结构断言 + 提示在 Docker 主机复跑)。

### 六、安全加固(P0, 验收 #六)
- `server.py` `_handle_sync_upload`: `client_id` 严格字符集/长度(`^[A-Za-z0-9_\-]{1,40}$`)、`nonce` 严格(`^[A-Za-z0-9]{16,64}$`)、来源白名单(仅 td1/td4/fs24/xiaolin)、Content-Length 预检(超限 413 前不读 body)、非 JSON 415、nonce 过期用显式 +08:00 时区感知 datetime。
- `config.py` `TEST_MODE` 开关; 生产环境(`TEST_MODE=0`)拒绝携带 demo 标记(示例科技/example.com/job/)的快照进入。
- `client_sync/launchd/com.job-radar.client-sync.plist` **不再内嵌 `SYNC_SECRET`**, 改由新增的 `client_sync/run_sync.sh` 从用户私有 chmod 600 keystore(`client_sync/config/keystore.example` 模板)读取; 日志从 `/tmp` 改到 `~/Library/Logs/job-radar/`。Windows 侧新增 `run_sync.ps1` + keystore, 任务 XML 不内嵌密钥。
- `static-accept.sh` 第 19 节断言: plist 无 `<key>SYNC_SECRET</key>`、无 `/tmp` 日志、wrapper 与 keystore 模板存在。

### 七、验收与发布纪律(P0, 验收 #七)
- `deploy/package.sh`: 浏览器 E2E 缺 Playwright/Chromium(rc=3)**同样视为 FAIL**, 正式包不得跳过(原 SKIP 行为移除); 产物更名 `job-radar-beta-v4.1.3-bootstrap.tar.gz`。解释器支持 `JOBRADAR_PYBIN` 指向带 Playwright 的隔离 venv。
- `validation_report-v4.1.3.txt`: 顶层 SHA-256 与第 八 节 SHA-256 **统一为同一真实值**(v4.1.2 报告曾出现 9e707f… 与 006c138… 不一致); 「总岗位数」改用 SQLite `COUNT(DISTINCT job_id)` = **13,732**(原报告误用总行数 13,798)。
- `tests/test_accept.py`: **86 项断言全绿**(v4.1.2 为 78), 新增 #三/#四 真实回归 + 状态承载快照结构。
- `tests/test_browser_e2e.py`: 12 项断言全绿(Playwright + headless Chromium 真跑)。

### 八、上线纪律(未越界)
- 未上传腾讯云、未 `compose up`、未改动现网 Nginx、未签发证书、未启用任何定时任务。
- v4.1.3 仍需 Codex 复核通过后才能进入服务器静态验收。

## v4.1.2 (2026-07-21) — 客户端同步闭环(nonce 防重放修复 + sync-cron)

在 v4.1.1 已验收架构基础上, 新增客户端同步闭环并修复本轮发现的 nonce 防重放真实缺陷。不重构架构、不引回 PostgreSQL/Redis/Caddy。

### 一、客户端同步闭环(验收 #一)
- **客户端工具** `client_sync/sync_client.py`: 在用户本机运行, 复用 `app/collectors/` 中已验证的 td1/td4/fs24/xiaolin 采集器, 通过本机 Chrome 登录态(CDP)读取四来源快照, 用 `SYNC_SECRET` 做 HMAC-SHA256 签名(时间戳 + nonce 防重放)后安全上传到服务端 `/api/sync/upload`。支持 `generate`(仅生成快照) / `upload`(上传已有快照) / `run`(采集+签名+上传) 三种子命令。
- **服务端端点** `/api/sync/upload`(server.py): HMAC 签名校验 + 时间戳新鲜度窗口(`SYNC_TS_TOLERANCE`, 默认 300s) + nonce 防重放(`sync_nonces` 表 PRIMARY KEY) + 请求体大小限制(`SYNC_MAX_BODY_MB`, 默认 20MB) + Content-Type 强制 JSON + 限速(每 IP 每小时 20 次) + 原子暂存(临时文件→`os.replace` 原子重命名, 绝不让半截快照以已完成面貌出现)。签名通过后仅记录元数据审计, 严禁记录 SYNC_SECRET / Cookie / 快照全文。
- **定时处理** `sync-cron` 命令(job_radar.py + tasks.py): 处理最近一次成功上传的快照(导入岗位/差异检测/多用户重算/影子推送), 处理后移入 `processed/` 子目录避免重复处理; 无新快照时仅记录 `no_new_snapshot` 事件, 绝不把旧快照当作今日实时成功重放。
- **定时任务候选**: `client_sync/launchd/com.job-radar.client-sync.plist`(macOS, `Disabled=true`) + `client_sync/taskscheduler/job-radar-client-sync.xml`(Windows, `<Enabled>false</Enabled>`)。发布包不自动启用任何定时任务。
- **第四密钥**: `SYNC_SECRET` 加入 `REQUIRED_SECRETS`(原三密钥 SESSION/SIGN/CSRF + SYNC), 缺失/空/占位/过短 → `sys.exit(2)` 拒绝启动。
- **诚实声明**: PC 关机或 Chrome 登录态过期时对应来源无法同步, 产出空快照并诚实提示; 服务端不能独立读取登录型来源, 所有真实采集来自客户端同步导出。

### 二、修复 nonce 防重放真实缺陷(本轮发现)
- `server.py` `/api/sync/upload`: 原 `exp_at = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())` 将过期时间设为**当前时刻**, 而 `use_nonce` 中的清理 `DELETE FROM sync_nonces WHERE exp_at < now_iso()` 立即将其删除(当前 < 当前+微秒), 导致 nonce 写入后即被清除, **重放检测完全失效**(同一 nonce 可无限重复使用)。
- 修复: `exp_at` 改为 `time.localtime(time.time() + config.SYNC_NONCE_TTL)`(默认 +86400s = 24h), 并补 `+08:00` 时区后缀与 `now_iso()` 格式一致。修复后重放同一 nonce → `INSERT` 触发 PRIMARY KEY 冲突 → `use_nonce` 返回 `False` → 服务端返回 `409 replay_detected`。

### 三、验收测试修正与新增(全部真跑通过)
- `tests/test_accept.py`: **78 项断言全绿(0 失败)**, 较 v4.1.1 的 59 项新增 19 项 sync 闭环断言:
  - 四来源能力均为 `client_sync`(登录型, 需客户端同步, 未夸大可直读)
  - 合法签名快照上传成功(200) + 原子暂存(staged 文件名返回)
  - 非法签名被拒(403)
  - 重放 nonce 被拒(409) — 修复后真实验证
  - 非 JSON 上传被拒(415)
  - sync-cron 处理快照导入新岗位(new=4, 4 条 demo 岗位)
  - 无新快照仅记录 `no_new_snapshot`(不重放旧快照)
  - 同快照重同步真实新增=0(去重稳定)
- 修正 sync-cron 输出正则: 原正则 `event'=(\w+)` 不匹配 Python dict repr `'event': 'processed'`, 改为 `'event':\s*'(\w+)'`; `new'=(\d+)` 同理改为 `'new':\s*(\d+)`。

### 四、打包与静态验收
- `deploy/package.sh`: 产物更名 `job-radar-beta-v4.1.2-bootstrap.tar.gz`; 新增 `client_sync/` 目录纳入打包; 任一核心测试失败即退出非 0 且不生成 tar。
- `deploy/static-accept.sh`: 新增 `SYNC_SECRET` 在 `REQUIRED_SECRETS` 中的断言(第四密钥); 验证 `client_sync/sync_client.py` 存在且不含硬编码密钥。

### 五、上线纪律(未越界)
- 未上传腾讯云、未 `compose up`、未改动现网 Nginx(仅生成候选文件)、未签发证书、未启用 systemd / launchd / Task Scheduler。
- 结论固定为「等待 Codex 复核与服务器静态验收」。

## v4.1.1 (2026-07-20) — 上线前修复版(测试打通 + 三处真实缺陷修复)

在 v4.1.0 已验收架构(SQLite 单容器、127.0.0.1:38080、`../data:/app/data` bind 挂载、资源限制、3 秘密强制校验)基础上, 仅修复上线前发现的阻断项, 不重构、不引回 PostgreSQL/Redis/Caddy/demo/合成数据。

### 一、修复三处真实应用缺陷
- `store.classify_deadline`: 原按 `da[:len(fmt)]` 截断日期(`"%Y-%m-%d"` 长度 8 → 把 `2026-07-01` 截成 `2026-07-`), 导致**所有带日期岗位一律落入 URGENT_UNKNOWN**。改为对完整字符串按多格式解析(`%Y-%m-%d %H:%M:%S` / `%Y-%m-%dT%H:%M:%S` / `%Y-%m-%d`, 兜底 `da[:10]`)。已验证: 过期/今日截止/临近/滚动/未知分类均正确。
- `pages.render_profile`: f-string 内字面量 `{"英语":"雅思7.0"}` 被 Python 解析为格式表达式 → 画像页 500(Invalid format specifier)。改为转义 `{{...}}`, 10 个页面渲染函数全部通过。
- `server._norm_profile_fields`: 缺省 `languages` 时强制写 `{}`, 覆盖了 `upsert_profile` 的自我介绍语言自动抽取(使 `extract_languages_from_text` 变死代码)。改为缺省时 `pop("languages")`, 交由自我介绍兜底抽取。

### 二、验收测试改为有效断言(全部真跑通过)
- `tests/test_accept.py`: 59 项断言全绿(0 失败)。新增/修正: 四来源导入后即为 `baseline_loaded` 且无假 `last_success_at`; `job_source_occurrences` > 100; 二次采集 new=0; 单来源失败不关闭岗位; 完整率为真实区间(不虚报 100%); 截止日期按日期真实推导; CSRF 走 `<meta>`; 引用外部 `/static/app.js` 且无内联脚本; 画像草稿 4 分类且无密钥时 `mode=rule`; A 可见/ B 不可见投递(按用户隔离); 状态流转想投→已投递; 不可逆短 ID 水印; 异常分页写审计。
- `tests/test_browser_e2e.py`(新增): 真实 Playwright + headless Chromium, 12 项断言全绿。E1 注册→登录→画像表单(app.js PUT)→保存写库→重评→推荐岗位卡(移动端视口 390×840); E2 A 改画像不影响 B 推荐(A-change-B-unchanged); E3 A 标记想投写库、B 投递记录为 0(A-apply-B-blind); E4 内联脚本被 CSP 拦截; E5 登录页含显示名 + 不可逆短 ID 水印。
- 断言改为轮询 DB 落库(`profile_version`/`user_job_matches`/`applications`), 不再依赖 `location.reload()` 后消失的瞬时 `#msg`。

### 三、打包与静态验收纪律
- `deploy/package.sh`: 产物更名 `job-radar-beta-v4.1.1-bootstrap.tar.gz` + `.sha256`(仅含文件名, 无 Mac/绝对路径); 新增浏览器 E2E 门禁(rc=0 通过、rc=3 缺浏览器则 SKIP 不阻断、其它非 0 阻断打包); 任一核心测试失败即退出非 0 且不生成 tar。
- `deploy/static-accept.sh`: 新增 Nginx 限速区结构断言 —— `http-zones.conf.example` 存在且 `limit_req_zone` 位于 http 上下文(无 `server{}`/`location{}` 包裹); `job-radar-beta.https.conf` 只用 `limit_req` 引用 zone、绝不在 server 内定义 `limit_req_zone`(否则 `nginx -t` 报 not allowed here)。

### 四、上线纪律(未越界)
- 未上传腾讯云、未 `compose up`、未改动现网 Nginx(仅生成候选文件)、未签发证书、未启用 systemd。
- 结论固定为「等待 Codex 复核与服务器静态验收」。

## v4.1.0 (2026-07-20) — 真实岗位数据 + 采集/授权加固

在 v4.0.0 架构(仍是 SQLite 单容器, 不重构)基础上, 仅修复已确认的阻断项。

### 一、真实岗位数据
- 删除 24 条合成 `seed_jobs.json` 作为正式数据源; 正式池一律来自已验收的真实四来源合并去重池。
- 复用工作区已验收的四来源真实采集器与去重结果(腾讯文档 td1/td4、飞书 fs24、飞书小林多附表 xiaolin)。
- 首次导入 `app/baseline_jobs.json`(13,798 条真实岗位, 过滤已移除/历史岗位): 保留来源、投递链接、届别、地点、截止时间、去重键(sha1(key_str))。
- 首次导入只建立基线, 不计入今日新增; 后续采集产生 new/changed/deadline-changes。
- 登录型来源服务器不可直读时如实显示 unavailable 状态, 绝不回填合成数据、绝不上传 cookie。

### 二、每日自动监控
- 新增每日采集入口: 四来源真实读取 + 变化检测 + 多用户重评 + shadow 推送。
- 提供 systemd 候选单元(collect.service/timer, 经 `docker exec` 每日定时), 默认不启用, 待服务器人工复核。
- 单来源失败不关闭岗位; 连续失败记录来源故障(source_status)。
- 页面展示最近采集时间、各来源成功/失败状态、今日真实新增/变更数。

### 三、授权与反爬
- `/jobs` `/today` `/profile` `/applications` 及所有岗位详情强制登录; 未登录页面跳 /login, API 返回 401; 未授权拿不到岗位数据/apply_url/来源。
- 登录/注册/邀请赎回/分页读取加入 SQLite 限流与连续失败冻结(无 Redis)。
- 岗位列表强制分页(默认 20、上限 50), 不一次性返回全量池。
- 登录用户页面带可见水印; 异常分页/批量访问/连续失败写审计。
- 一次性邀请赎回(校验+建用户+标记已用)在同一 DB 事务内完成, 防并发重复赎回。

### 四、共享服务器隔离
- 数据卷改为真实 bind 挂载 `../data:/app/data`(→ 宿主机 /opt/job-radar-beta/data), 弃用 Docker 命名卷。
- 资源限制: cpus≤1.0 / mem_limit≤768m / pids_limit≤256 / 日志 10m×5。
- 运行时数据/备份/日志/上传/报告均在 /opt/job-radar-beta 下。
- 所有 compose 命令统一经 `deploy/compose.sh` 显式带 `--env-file deploy/.env`, 不污染其他服务。
- 不占用 80/443, 不改已有 Nginx, 不影响 rice 项目容器。

### 五、测试改为有效断言
- Bob 推荐断言: 真实推荐 ≥1; 北京交通大学/KTH/2026/雅思6.5 来自 DB; 纯技术岗排在至少一条非技术/产品/分析岗之后。
- 双账号隔离: 先断言双方 API 200, 再验证画像/匹配/投递互不可见。
- 新增: 未授权 /jobs /today 被拒; 限流; 邀请复用; 分页上限; 未授权岗位详情。
- 真实数据验收: 岗位数 != 24、来源 ≥4、真实 apply_url 非空率报告。
- 二次导入同一岗位池不重复计为新增(去重键稳定)。

### 六、交付纪律
- `.sha256` 仅一行 `<sha256>  job-radar-beta-v4.1-bootstrap.tar.gz`(无 Mac/绝对路径)。
- 包内含 data/backups/logs/uploads/reports 占位目录; 排除真实 DB/日志/密钥。
- HTTP 阶段仅放行 ACME 质询, 无明文登录。
- `package.sh` 运行本地功能验收, 任一测试失败立即退出非 0 且不生成 tar。
- 最终产物命名 `job-radar-beta-v4.1-bootstrap.tar.gz` + `.sha256`。
- 唯一结论: **等待 Codex 源文件复核与服务器静态验收**(非“已可上线”)。

## v4.0.0 (2026-07-20) — SQLite 单容器灰度内测版

真实源代码审计发现 v3 原型仍为 SQLite 测试原型, PostgreSQL / Redis / DeepSeek / 网页均未形成运行闭环。
v4 目标: 先安全、真实、可用地上线临时 5 人内测。

### 架构
- **单容器**: 仅 `app` 服务, 移除未使用的 postgres / redis; 不再宣称 PostgreSQL RLS。
- **SQLite 单文件库**: 固定 `/app/data/job-radar-beta.sqlite3`, 宿主机绑定 `/opt/job-radar-beta/data`(卷挂载, 不落容器临时层)。
- **纯标准库**: 无 pip 依赖, `python:3.11-slim` 直接运行, Dockerfile 可真实构建。
- **域名/CORS**: 统一 `https://jobradar.rice.vin`。

### 安全纪律
- 删除 `MVP_DEMO_SECRET` 兜底; `SESSION_SECRET` / `SIGN_SECRET` / `CSRF_SECRET` 缺失/为空/演示值/过短(<16) → 应用拒绝启动(退出非 0)。
- 登录**真实校验密码**(PBKDF2-HMAC-SHA256 + 随机盐); 删除“只校验用户名”、`demo123`、固定邀请码。
- 首批账号经**一次性邀请**创建, 用户首次设置独立密码; 不硬编码 Alice/Bob/Carol 账号。
- Cookie: `Secure; HttpOnly; SameSite=Lax; Max-Age`; **登录响应体不含 session_id**(仅经 HttpOnly Cookie 下发)。
- 写操作校验 CSRF(会话绑定 token)。

### 功能
- 真实响应式网页: 首页 / 今日更新 / 全部岗位 / 我的画像 / 投递记录 / 登录-注册; `/` 不再 404。
- 用户可提交个人介绍与画像; **推荐从数据库动态读取用户画像**, 不再读取 Python 固定 PROFILES。
- 脱敏初始岗位池 `app/seed_jobs.json`(24 条公开校招, 无个人/内部数据/本地路径) + 服务器导入流程(`collect --seed`)。
- **DeepSeek 真实调用或规则降级**: 无 `DEEPSEEK_API_KEY` → 明确进入 `mode=rule` 并在 `/api/meta`、健康检查展示; 不伪称 AI 评分成功。
- 每日采集/差异/评分任务(`collect`): 与现有岗位比对生成今日更新; 推送保持 **shadow**(仅审计日志, 不真实发送); 网页展示真实今日更新。

### 运维
- SQLite 备份采用原生 `VACUUM INTO`(在线一致快照, 不在写入期间直接 cp); 提供备份→恢复→行数校验。
- Nginx 拆分: `http.conf`(仅放行 `/.well-known/acme-challenge/`, 其余明文 404, 禁明文登录) 与 `https.conf`(证书签发后启用, 含证书守卫 + 安全头 + 限速 + **仅信任 127.0.0.1 的真实 IP**, EdgeOne 接入前不信任客户端 X-Forwarded-For)。
- 打包脚本 `package.sh`: 路径穿越 / 秘密扫描 / 静态验收任一 FAIL 立即退出非 0; 生成 tar.gz + SHA-256。
- 运行验收 `verify.sh`(Docker 主机): 镜像构建 / 仅 127.0.0.1:38080 / health 读写 / 无密码登录失败 / 双账号隔离 / 画像隔离 / 重启持久 / 备份恢复 / DeepSeek 降级可验证。

### 已知限制(交付时)
- 本环境无 Docker, 镜像构建与容器运行验收由 `verify.sh` 在装有 Docker 的主机执行; 本地已用 Python 真实跑通全部功能项。
- 仍未接触腾讯云、未启动任何部署。
