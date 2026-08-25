import type { Job, UserDisplayStatus } from '../../types'

// Public subject fields are backend-owned, but keep a defensive presentation
// guard so a stale response cannot render provider IDs as company names.
const EXPLICIT_INTERNAL_SUBJECT_PATTERN = /(?:^|[\s/|,，、;；])(?:opt(?:[_:-][A-Za-z0-9][A-Za-z0-9._:-]*|[A-Z0-9][A-Za-z0-9._:-]{2,})|(?:co|org|j|job|root|op|cj|srcjob|source_record|source|opening|company_key|employer_entity_id|canonical_employer_id|source_id|opening_id)[_:-][A-Za-z0-9][A-Za-z0-9._:-]*)(?=$|[\s/|,，、;；])/i
const INTERNAL_FIELD_NAME_SET = new Set([
  'company_key', 'employer_id', 'employer_entity_id', 'canonical_employer_id',
  'source_id', 'source_record_id', 'source_record_key', 'opening_id',
  'canonical_job_id', 'job_id', 'record_id', 'row_id', 'option_id', 'hash',
])
const UUID_SUBJECT_PATTERN = /^\$?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const HASH_SUBJECT_PATTERN = /^(?:[0-9a-f]{24,128}|(?:sha1|sha256|md5):[0-9a-f]+)$/i
const PROVIDER_SUBJECT_PATTERN = /(?:^|[\s/|,，、;；])((?:rec|tbl|fld|view|app|doc)[A-Za-z0-9]{8,})(?=$|[\s/|,，、;；])/g
const PUBLIC_SUBJECT_PENDING_VALUES = new Set([
  '规范主体待确认', '公司名称待确认', '岗位展示主体待确认',
  '来源主体待确认', '招聘组织待确认', '招聘组织未标注',
])

const hasOpaqueProviderId = (text: string) => [...text.matchAll(PROVIDER_SUBJECT_PATTERN)]
  .some(match => {
    const token = match[1]
    const prefixLength = token.startsWith('view') ? 4 : 3
    return !/^[a-z]+$/.test(token.slice(prefixLength))
  })

export const displayPublicSubject = (value?: string | null, fallback = '') => {
  const text = (value || '').trim()
  const folded = text.toLowerCase()
  const unsafe = INTERNAL_FIELD_NAME_SET.has(folded)
    || EXPLICIT_INTERNAL_SUBJECT_PATTERN.test(text)
    || UUID_SUBJECT_PATTERN.test(text)
    || HASH_SUBJECT_PATTERN.test(text)
    || hasOpaqueProviderId(text)
    || PUBLIC_SUBJECT_PENDING_VALUES.has(text)
  return text && !unsafe ? text : fallback
}

type PublicCoreFields = {
  location?: string | null
  job_work_location_status?: string | null
  industry?: string | null
  industry_status?: string | null
  enterprise_nature?: string | null
  enterprise_nature_status?: string | null
  enterprise_nature_display?: string | null
  company_nature?: string | null
  ownership_type?: string | null
}

const DISPLAY_PENDING = {
  location: '工作地点待确认',
  industry: '所属行业待确认',
  enterpriseNature: '企业性质待确认',
} as const

const safeCoreValue = (value?: string | null) => displayPublicSubject(value, '')

export const displayJobLocation = (record: PublicCoreFields) => {
  const value = safeCoreValue(record.location)
  const status = (record.job_work_location_status || '').trim().toUpperCase()
  if (status && status !== 'CONFIRMED') return DISPLAY_PENDING.location
  return value || DISPLAY_PENDING.location
}

export const displayIndustry = (record: PublicCoreFields) => {
  const value = safeCoreValue(record.industry)
  const status = (record.industry_status || '').trim().toUpperCase()
  if (status && status !== 'CONFIRMED') return DISPLAY_PENDING.industry
  return value || DISPLAY_PENDING.industry
}

export const displayEnterpriseNature = (record: PublicCoreFields) => {
  const projected = safeCoreValue(record.enterprise_nature_display)
  if (projected) return projected
  const status = (record.enterprise_nature_status || '').trim().toUpperCase()
  const explicit = new Set([
    'CONFIRMED', 'MANUAL_CONFIRMED', 'SAFE_NORMALIZED',
    'CONDITIONAL_NORMALIZED',
  ])
  const value = safeCoreValue(
    record.enterprise_nature || record.company_nature || record.ownership_type)
  return explicit.has(status) && value
    ? value
    : DISPLAY_PENDING.enterpriseNature
}

// Beta 公共契约：user_display_status 是唯一主显示状态；旧布尔字段仅作兼容回退。
export type DisplayStatusInfo = { text: string; tone: string }
const USER_DISPLAY_STATUS_TEXT: Record<UserDisplayStatus, DisplayStatusInfo | null> = {
  CLOSED: { text: '官方已关闭', tone: 'closed' },
  EXPIRED: { text: '已过截止时间', tone: 'expired' },
  STATUS_UNKNOWN: { text: '招聘状态以官网为准', tone: 'status-unknown' },
  NEEDS_INFORMATION: { text: '部分信息待官方公开', tone: 'needs-information' },
  QUALIFICATION_UNKNOWN: { text: '报名资格以官网为准', tone: 'qualification-unknown' },
  CLOSING_SOON: { text: '即将截止', tone: 'closing-soon' },
  OPEN: null, // 正常在招不额外打标，避免噪音
}

export const displayStatusInfo = (job: Job): DisplayStatusInfo | null => {
  const status = job.user_display_status
  if (status && status in USER_DISPLAY_STATUS_TEXT) return USER_DISPLAY_STATUS_TEXT[status]
  // 兼容回退：老响应没有 user_display_status 时沿用旧布尔字段
  if (job.needs_information) return USER_DISPLAY_STATUS_TEXT.NEEDS_INFORMATION
  if (job.qualification_unknown) return USER_DISPLAY_STATUS_TEXT.QUALIFICATION_UNKNOWN
  if (job.status_unknown) return USER_DISPLAY_STATUS_TEXT.STATUS_UNKNOWN
  return null
}

// Graduate Eligibility V2 展示词表
const COHORT_LABEL_TEXT: Record<string, string> = {
  CURRENT_STUDENT: '在校生',
  FRESH_GRADUATE: '应届毕业生',
  PAST_GRADUATE: '往届毕业生',
  GRADUATED_0_5_YEARS: '毕业 5 年内',
  GRADUATED_OVER_5_YEARS: '毕业超过 5 年',
}
export const cohortLabelText = (label: string) => {
  const cohort = /^(\d{4})_COHORT$/.exec(label)
  if (cohort) return `${cohort[1]} 届`
  return COHORT_LABEL_TEXT[label] || label
}

export const displayCohorts = (job: Job) => {
  const labels = (job.recruitment_cohort_labels || []).map(cohortLabelText)
  if (labels.length) return labels.join(' / ')
  if (job.graduation_cohort_year) return `${job.graduation_cohort_year} 届`
  // 兼容回退：旧字段 jiebie_years 不再是主显示来源
  return job.jiebie_years?.length ? `${job.jiebie_years.join(' / ')} 届` : ''
}

const AUDIENCE_LABEL_TEXT: Record<string, string[]> = {
  CURRENT_STUDENT_ONLY: ['在校生'],
  FRESH_GRADUATE_ONLY: ['应届毕业生'],
  PREVIOUS_GRADUATE_ONLY: ['往届毕业生'],
  FRESH_AND_PREVIOUS: ['应届毕业生', '往届毕业生'],
  GRADUATE_YEAR_RANGE: ['应届毕业生', '往届毕业生'],
  EARLY_CAREER: ['职场新人'],
  NON_TARGET_SOCIAL_RECRUITMENT: ['社会招聘'],
}

export const displayRecruitmentTargets = (job: Job) => {
  const labels: string[] = []
  if (job.accepts_current_students) labels.push('在校生')
  if (job.accepts_fresh_graduates) labels.push('应届毕业生')
  if (job.accepts_past_graduates) labels.push('往届毕业生')
  for (const label of job.recruitment_cohort_labels || []) {
    if (label === 'CURRENT_STUDENT') labels.push('在校生')
    if (label === 'FRESH_GRADUATE') labels.push('应届毕业生')
    if (label === 'PAST_GRADUATE') labels.push('往届毕业生')
  }
  if (!labels.length) labels.push(...(AUDIENCE_LABEL_TEXT[job.qualification_status || ''] || []))
  return [...new Set(labels)].join(' / ') || '招聘对象待确认'
}

export const displayRecruitmentTarget = (job: Job) => {
  const years = (job.recruitment_cohort_labels || [])
    .filter(label => /^\d{4}_COHORT$/.test(label))
    .map(cohortLabelText)
  if (!years.length && job.graduation_cohort_year) years.push(`${job.graduation_cohort_year} 届`)
  if (!years.length && job.jiebie_years?.length) years.push(`${job.jiebie_years.join(' / ')} 届`)
  return [...new Set([displayRecruitmentTargets(job), ...years])].join(' / ')
}

export const eligibilityResultText = (value?: string | null) => ({
  ELIGIBLE: '符合报名条件',
  NOT_ELIGIBLE: '不符合报名条件',
  UNKNOWN: '资格待确认',
}[value || ''] || '')

export const eligibilityReasonText = (value?: string | null) => ({
  GRADUATION_COHORT_MATCH: '毕业届别与岗位要求匹配',
  RULE_SIGNAL_MATCH: '命中官方要求中的资格信号',
  GRADUATION_OUTSIDE_ACCEPTED_WINDOW: '毕业时间超出岗位接受窗口',
  NO_DECISIVE_GRADUATION_EVIDENCE: '暂无可判定的毕业信息证据',
}[value || ''] || value || '')

export const graduationStatusText = (value?: string | null) => ({
  CURRENT_STUDENT: '在校',
  EXPECTED: '预计毕业',
  GRADUATED: '已毕业',
  UNKNOWN: '未知',
}[value || ''] || '')

export const hasEligibilityV2 = (job: Job) => Boolean(
  job.eligibility_result
  || job.recruitment_cohort_labels?.length
  || job.graduation_cohort_year != null
  || job.months_since_graduation != null
  || job.actual_graduation_date
  || job.expected_graduation_date
  || job.accepted_graduation_date_from
  || job.accepted_graduation_date_to,
)

export const isPlaceholderPosition = (position?: string) => !position
  || /具体岗位未公开|具体参见官网|详见官网|岗位详见|职位详见|具体看官网/.test(position)

export const displayPositionTitle = (job: Job) => {
  if (job.record_kind === 'collection') return '招聘岗位范围（待细分）'
  if (isPlaceholderPosition(job.position)) return (job.position_scope || job.direction || '').trim() || '在招岗位'
  return job.position
}

export const displayPositionSummary = (job: Job) => {
  if (job.record_kind === 'collection') {
    const roles = positionFragments(job.position)
    if (roles.length > 1) return `包含 ${roles.length} 个岗位方向 · ${roles.slice(0, 2).join('、')}`
    return job.direction || '包含多个岗位，请进入详情查看'
  }
  // Placeholder positions surface position_scope/direction as the title itself,
  // so the summary stays empty to avoid duplicated text (and never renders "未公开").
  if (isPlaceholderPosition(job.position)) return ''
  const direction = (job.direction || '').trim()
  if (!direction || /^(招聘中|开放中|在招|公开招聘)$/.test(direction)) return ''
  const normalized = (value?: string | null) => (value || '').replace(/[\s/·｜|、，,（）()\-]/g, '').toLowerCase()
  const candidate = normalized(direction)
  const duplicatedCompanyFact = [job.industry, job.company_nature]
    .map(normalized)
    .filter(Boolean)
    .some(value => candidate === value || (candidate.length >= 4 && value.includes(candidate)) || (value.length >= 4 && candidate.includes(value)))
  return duplicatedCompanyFact ? '' : direction
}

export const canTrackApplication = (job: Job) => job.opening_quality !== 'unpublished'
  && job.opening_quality !== 'pending_split'
  && (!job.record_kind || job.record_kind === 'atomic' || job.recommendation_target === 'opening')

export const displayCompanyName = (job: Pick<Job, 'company' | 'position' | 'job_display_subject' | 'recruiting_organization_name'>) => {
  const rawCompany = job.job_display_subject || job.recruiting_organization_name || job.company
  const company = rawCompany ? displayPublicSubject(rawCompany, '公司名称待确认') : ''
  if (!company) return ''
  const position = (job.position || '').trim()
  if (position.length >= 3) {
    const overlap = company.indexOf(position)
    const prefix = overlap >= 2 ? company.slice(0, overlap).replace(/[-–—|｜·\s]+$/, '') : ''
    if (prefix.length >= 2) return prefix
  }
  return company.replace(/[-–—|｜·]\s*(?:岗位上新|新增岗位|补录|第[一二三四五六七八九十\d]+批(?:次)?|管培生项目)\s*$/, '') || company
}

export const positionFragments = (position?: string) => {
  if (!position) return []
  const punctuated = position
    .replace(/\\+/g, '、')
    .split(/[\n\r，,、；;|｜]+/)
    .map(item => item.trim().replace(/^[·•\-]+|[·•\-；;]+$/g, ''))
    .filter(Boolean)
  if (punctuated.length > 1) return [...new Set(punctuated)]
  const spaced = position.split(/\s{1,}/).map(item => item.trim()).filter(Boolean)
  return spaced.length >= 3 && spaced.every(item => item.length <= 24) ? [...new Set(spaced)] : punctuated
}

export const evidenceItems = (value?: string) => {
  if (!value) return []
  const concise = value.replace(/^[^:：]{1,12}[:：]\s*/, '')
  const pieces = concise.split(/[，,、；;]+/).map(item => item.trim()).filter(Boolean)
  return pieces.length ? pieces : [concise]
}

export const displayAnalysisText = (value?: string, fallback = '信息不足，暂不推荐') => {
  if (!value?.trim()) return fallback
  return value
    .replace(/网页线索[|｜]待核验/g, '信息不足')
    .replace(/待核验/g, '信息不足')
}

export type RecommendationGroupInfo = { text: string; tone: string }

const RECOMMENDATION_GROUP_TEXT: Record<string, RecommendationGroupInfo> = {
  high_match: { text: '高匹配', tone: 'high-match' },
  worth_trying: { text: '值得尝试', tone: 'worth-trying' },
  insufficient_information: { text: '信息不足但可能适合', tone: 'insufficient-information' },
  saved: { text: '已收藏', tone: 'saved' },
  today_new: { text: '今日新增', tone: 'today-new' },
}

export const recommendationGroupInfo = (job: Job): RecommendationGroupInfo => {
  const group = job.match?.recommendation_group
  if (group && RECOMMENDATION_GROUP_TEXT[group]) return RECOMMENDATION_GROUP_TEXT[group]
  const fallback = displayAnalysisText(job.match?.action_suggestion)
  return { text: fallback, tone: fallback.includes('信息不足') ? 'insufficient-information' : 'unclassified' }
}

export type DescriptionBlock = { title: string; items: string[] }

export const descriptionBlocks = (value?: string): DescriptionBlock[] => {
  if (!value?.trim()) return []
  const marker = /(岗位职责|工作职责|工作内容|任职要求|岗位要求|职位要求|优先条件|我们希望|岗位亮点)[：:]?/g
  const normalized = value
    .replace(/\r/g, '')
    .replace(marker, '\n$1\n')
    .replace(/[\u2022●○]\s*/g, '\n')
  const lines = normalized.split(/\n+/).map(item => item.trim()).filter(Boolean)
  const blocks: DescriptionBlock[] = []
  let current: DescriptionBlock = { title: '', items: [] }
  const push = () => {
    if (current.items.length) blocks.push(current)
    current = { title: '', items: [] }
  }
  for (const line of lines) {
    if (/^(岗位职责|工作职责|工作内容|任职要求|岗位要求|职位要求|优先条件|我们希望|岗位亮点)$/.test(line)) {
      push()
      current.title = line
      continue
    }
    const items = line
      // A numbered item needs a real boundary before it. Without the whitespace
      // guard, years such as “2025、2026届” are incorrectly split at “25、”.
      .split(/(?:；|;)\s*|\s+(?=\d{1,2}[.、）)])|\s[-–—]\s/)
      .map(item => item.replace(/^\d{1,2}[.、）)]\s*/, '').trim())
      .filter(Boolean)
    current.items.push(...items)
  }
  push()
  return blocks.length ? blocks : [{ title: '', items: [value.trim()] }]
}
