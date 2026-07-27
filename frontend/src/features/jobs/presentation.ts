import type { Job } from '../../types'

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
  const normalized = (value?: string) => (value || '').replace(/[\s/·｜|、，,（）()\-]/g, '').toLowerCase()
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

export const displayCompanyName = (job: Pick<Job, 'company' | 'position'>) => {
  const company = (job.company || '').trim()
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
