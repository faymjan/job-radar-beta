import type { CompanyJobsResponse, Job, JobDetailResponse, JobsResponse, RecommendationsResponse } from '../../types'

export const FOREIGN_ENTERPRISE_POLICY_VERSION = 'foreign-enterprise-access-v1'
export const FOREIGN_ENTERPRISE_VIP_REQUIRED = 'foreign_enterprise_vip_required'

export const isVerifiedForeignEnterprise = (job?: Job) => job?.content_access?.policyVersion === FOREIGN_ENTERPRISE_POLICY_VERSION
  && (job.enterprise_nature === 'FOREIGN_ENTERPRISE'
    || ['外商独资', '中外合资', '其他外资企业'].includes(String(job.enterprise_nature || '')))

export const isForeignEnterpriseLocked = (job?: Job) => isVerifiedForeignEnterprise(job)
  && job?.content_access?.fullContent === false
  && job.content_access.reason === FOREIGN_ENTERPRISE_VIP_REQUIRED

export const sanitizeJobForAccess = (job: Job): Job => {
  if (!isForeignEnterpriseLocked(job)) return job
  const {
    requirements: _requirements,
    requirements_zh: _requirementsZh,
    apply_url: _applyUrl,
    apply_urls: _applyUrls,
    apply_instruction: _applyInstruction,
    notice_url: _noticeUrl,
    match: _match,
    ...publicJob
  } = job
  return publicJob
}

export const sanitizeJobsResponse = (response: JobsResponse): JobsResponse => ({
  ...response,
  items: response.items.map(sanitizeJobForAccess),
})

export const sanitizeRecommendationsResponse = (response: RecommendationsResponse): RecommendationsResponse => ({
  ...response,
  items: response.items.map(sanitizeJobForAccess),
})

export const sanitizeCompanyJobsResponse = (response: CompanyJobsResponse): CompanyJobsResponse => ({
  ...response,
  items: (() => {
    const items = response.items.map(sanitizeJobForAccess)
    const missingJobId = items.findIndex(job => typeof job.job_id !== 'string' || !job.job_id.trim())
    if (missingJobId >= 0) throw new Error(`Company detail contract violation: items[${missingJobId}].job_id is required`)
    return items
  })(),
})

export const sanitizeJobDetailResponse = (response: JobDetailResponse): JobDetailResponse => {
  if (!isForeignEnterpriseLocked(response.job)) return response
  const { match: _match, verifiedOpenings: _verifiedOpenings, ...publicDetail } = response
  return { ...publicDetail, job: sanitizeJobForAccess(response.job) }
}
