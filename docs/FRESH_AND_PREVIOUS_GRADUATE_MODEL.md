# 应届生与往届生并列模型

## 用户资格

`user_profiles` 在原 `grad_year`、学历、专业、地区、行业和岗位意向基础上新增：

- `graduation_status`：`CURRENT_STUDENT / FRESH_GRADUATE / PREVIOUS_GRADUATE / UNKNOWN`
- `work_experience_months`
- `current_employment_status`
- `accepts_internship`
- `accepts_public_sector`
- `accepts_enterprise_roles`
- `accepts_fixed_term_programs`

系统不会只按当前年份判断用户身份。最终资格需结合公告定义、单位定义、工作经历、就业状态、学历和专业。

## 岗位资格

`job_graduate_eligibility` 保存三个独立可空布尔值、毕业年份范围、毕业年限、经验范围、就业状态要求、置信度、正负原文证据、复核标记、输入哈希和规则版本。

支持：

`CURRENT_STUDENT_ONLY`、`FRESH_GRADUATE_ONLY`、`PREVIOUS_GRADUATE_ONLY`、`FRESH_AND_PREVIOUS`、`GRADUATE_YEAR_RANGE`、`GRADUATE_UNRESTRICTED`、`EARLY_CAREER`、`UNCERTAIN`、`NON_TARGET_SOCIAL_RECRUITMENT`。

分类器读取标题、正文、公告、批次、毕业年份、经验和项目名。它保存“往届可报”“应往届不限”“历届毕业生”“离校未就业”“择业期内”“毕业若干年内”“Early Career”等命中证据，也保存“仅限应届”“不接受往届”“高级经理/总监/资深专家”和长经验要求等限制证据。

## 决策纪律

- `FRESH_GRADUATE_ONLY` 与 `PREVIOUS_GRADUATE_ONLY` 并列。
- 同一岗位可以同时适合应届和往届。
- 没写应届不代表适合往届；没写往届也不代表排除往届。
- 多毕业年份单独标记，不压缩成应届。
- 不确定结果进入复核且继续保留线上展示。
- AI 只能辅助提取；无原文证据的模型结论不能批量改变生产展示。
