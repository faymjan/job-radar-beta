# $UUID 公司名公开展示 · 生产只读排查（最终结论）

> 日期：2026-07-27（生产已运行 PG 黄金库 jobradar + 3b0a54b，companies total=9771）
> 范围：**只读排查**。未新增公开状态、未改 canonical 模型、未回填、未写过滤、未编名字。
> 后续（数据模型 / 后端公开门禁 / 回填脚本）由 **Codex 在本地实现并测试**，再交回本工作区提交部署。

> **口径修订（2026-07-27）**：
> - **9745 为暂定值，不是最终 public total。** 它仅基于「剔 26 家 UUID 占位」的假设；22 家 `$`+真实名 公司的**所在地（location）仍需逐一核验**，去 `$` 后的真名是否应公开、归属哪个地点尚未定论。
> - 需对**全部 9771 家公司**做统一的公开质量审计（名称规范化 + 所在地核验）；审计完成前**最终 public total 不能提前确定**。
> - 任何「保 9771」或「定 9745」的对外口径均无效，以审计结果为准。

---

## 0. 结论速览

- **定性：数据生成问题，非 API fallback**（代码层 + 生产数据双重确认）。
- **影响面：48 / 9771 家（0.49%）**，全部 `ACTIVE+MAPPED`（公开）、全部 `job_count=0`。
- **构成**：22 家 = `$` + 真实公司名（剥离 `$` 即恢复真名）；26 家 = `$` + UUID（全库无任何真名，应移出公开）。
- **诚实公开公司数修复后（暂定值）= 9745**（9771 − 26）。**9745 非最终 public total**：22 家 `$`+真实名 公司所在地仍需核验，且全部 9771 家需统一公开质量审计（名称+地点），审计前不得定稿。**不得为保 9771 编造名称/地点。**
- 修复**未执行**（本轮回只排查）；规格见 §6，交 Codex。

---

## 1. 量化（Q1–Q2B，生产实测）

| 指标 | 值 |
|---|---|
| employer_entities 总数 | 9771 |
| `canonical_name LIKE '$%'` | 48 |
| `canonical_name ~ E'^\\$'` | 48 |
| `canonical_name ~ E'^\\$[0-9a-fA-F-]{8,}'`（UUID 形状） | 26 |
| 公开展示（$ 且 ACTIVE+MAPPED） | 48 |
| 其中 job_count=0 | 48（100%） |

→ 48 = 22（真名+$） + 26（UUID+$）。

---

## 2. 字段来源与生成路径（Q3A / Q3B / Q3C / Q4B）

- 展示名 = `employer_entities.canonical_name`；公开条件 `employer_status='ACTIVE' AND mapping_status='MAPPED'`。
- `normalized_alias = company_key(真名) = employer_id` → **ID 计算正确**，仅展示串被多打 `$`。
- `$` 同时出现在 `canonical_name` / `alias_name` / `company_source_assets.company_name` → 生成期**系统性前缀**（非某一处）。
- `created_at` 全部 = `2026-07-25T04:23:32+08:00`（与 307M 基线载入同批）→ 根植于基线构建的雇主实体/源资产生成步骤。
- `official_source_status='document_only'`、`evidence_url_count=0`、`candidate_count=0` 全部一致 → 来自「文档/表格证据」来源路径，该路径把名字打了 `$` 标记（内部"未核实"标记）却未在上架前剥离。
- entity_type 分布：OTHER=39、FINANCIAL_INSTITUTION=7、RESEARCH_INSTITUTE=1、UNIVERSITY=1。

---

## 3. 来源证据追踪（Q3D / Q3E / Q4）

- `company_source_assets` 同样 48 条带 `$`（assets_dollar=48），且 `with_real_asset_name=0` → 上游也无干净名。
- `company_source_evidence` 对这 48 家**无任何记录**（Q3E 全 NULL；evidence_dollar=0 因根本无行）。
- `with_real_alias=0`（Q3C2）→ 别名层也无干净名。
- **结论**：真名（对 22 家）只存在于 `$X` 串本身（剥 `$` 即得）；对 26 家全库无任何真名。回填只能"剥 `$`"，不能"从证据恢复"。

---

## 4. data-gen vs API-fallback 判定

- 代码层：`store.list_companies` 用 `e.canonical_name AS company` 直出，无 `$`/COALESCE 兜底（grep 确认 `server.py`/`store.py` 无 `f"$"`、`'$'+` 或 `COALESCE(name,'$…')`）。
- 数据层：48 家的 `$` 同时写进 `canonical_name`/`alias_name`/`asset_name`，且 ID 正确 → 生成期写入，非 API 合成。
- **最终判定：数据生成问题。**

---

## 5. 根因假设（供 Codex 核对）

基线构建的雇主实体/源资产生成步骤，对 `document_only` 来源（文档/表格证据、无官网/ATS）的公司名前置 `$` 作为"未核实"标记；该标记在上架为 `ACTIVE+MAPPED` 公开实体前未被剥离，且泄漏到 alias/asset。UUID 型是源名本就缺失时的合成 id。

---

## 6. 给 Codex 的修复规格（仅输入，本工作区不执行）

- **A. 剥 `$`（22 家真名）**：对 `canonical_name`/`alias_name`/`company_source_assets.company_name` 以 `LIKE '$%'` 且剥除后非 UUID 的子集，去掉前导 `$`。等价 SQL（Codex 实现+测试）：
  ```sql
  UPDATE employer_entities SET canonical_name = substring(canonical_name,2)
   WHERE canonical_name LIKE '$%'
     AND canonical_name !~ E'^\\$[0-9a-fA-F-]{8}-[0-9a-fA-F-]{4}-[0-9a-fA-F-]{4}-[0-9a-fA-F-]{4}-[0-9a-fA-F-]{12}$';
  -- 同名处理 employer_aliases.alias_name / company_source_assets.company_name
  ```
- **B. 隔离 UUID 型（26 家）**：剥 `$` 后 `canonical_name` 为 UUID 的 26 家，置 `mapping_status='PENDING_REVIEW'`（退出 `ACTIVE+MAPPED` 公开过滤），**不编造名称**（canonical_name NOT NULL，保留 UUID 即可）。
- **C. 后端公开门禁**（`store.list_companies` / `get_company_catalog` 的 WHERE，复用现有 `ACTIVE+MAPPED` 位置）追加：
  `AND e.canonical_name IS NOT NULL AND e.canonical_name NOT LIKE '$%' AND e.canonical_name !~ E'^[0-9a-fA-F-]{8}-[0-9a-fA-F-]{4}-[0-9a-fA-F-]{4}-[0-9a-fA-F-]{4}-[0-9a-fA-F-]{12}$'`
  防止未来 `$`/UUID 名再次公开。
- **D. 根因修复（ETL）**：定位基线构建中对 `document_only` 名前置 `$` 的步骤，上架前剥离；或该路径实体默认 `mapping_status='PENDING_REVIEW'` 不公开。
- **E. 口径（暂定）**：修复后 companies total ≈ **9745**（9771 − 26）为**暂定值**，非最终 public total。22 家 `$`+真实名 公司的**所在地（location）仍需逐一核验**；且需对**全部 9771 家**做统一公开质量审计（名称规范化 + 所在地核验），审计完成前最终 public total 不能提前确定。**严禁为保 9771 编造名称/地点**。22 家真名恢复后仍为有效公司（地点待定）。

---

## 7. 只读排查 SQL（已在生产跑通）

完整脚本：`dollar-company-investigation.sql`（Q1–Q5，100% SELECT）。运行（heredoc 用 `'SQL'` 引号防 `$` 展开）：
```bash
cat > /tmp/jr_dollar_invest.sql <<'SQL'
<dollar-company-investigation.sql 全文>
SQL
sudo -u postgres psql -P pager=off -d jobradar -f /tmp/jr_dollar_invest.sql
```
> 教训：psql 长输出会进 less 分页器（显示 `(END)`），用 `-P pager=off`；root shell 用 `> /tmp/x.txt` 重定向偶发 Permission denied，优先直接输出到终端或 `psql -o file`。

---

## 8. 接口样本（可选，验证页面所见即所得）

```bash
read -s PW
curl -s -c /tmp/jr_c.txt -X POST http://127.0.0.1:38080/api/login \
  -H 'Content-Type: application/json' \
  -d "{\"email\":\"faymeg@qq.com\",\"password\":\"$PW\"}"
curl -s -b /tmp/jr_c.txt "http://127.0.0.1:38080/api/v2/companies?pageSize=50&sort=name" \
  -o /tmp/jr_companies.json
grep -o '"company":"\$[^"]*"' /tmp/jr_companies.json | head -20
```

---

## 9. 本轮回已做 / 未做

- **已做**：代码层定位字段来源与无 fallback；生产 Q1–Q5 只读查询；定量（48=22+26）与定性（data-gen）结论；根因假设。
- **未做（按用户门禁）**：未执行任何 UPDATE/门禁/回填；未改模型；未编名。修复交 Codex 实现测试后，由本工作区提交部署。
