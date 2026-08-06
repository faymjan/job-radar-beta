import { describe, expect, it } from 'vitest'
import type { Job, JobsResponse } from '../../types'
import { isForeignEnterpriseLocked, isVerifiedForeignEnterprise, sanitizeCompanyJobsResponse, sanitizeJobDetailResponse, sanitizeJobsResponse } from './access'

const lockedJob = (): Job => ({
  job_id: 'foreign-1',
  company: 'Verified Company',
  position: 'Engineer',
  enterprise_nature: 'FOREIGN_ENTERPRISE',
  content_access: {
    policyVersion: 'foreign-enterprise-access-v1',
    fullContent: false,
    reason: 'foreign_enterprise_vip_required',
  },
  basic_summary: '公开摘要',
  requirements: 'PROTECTED_DUTIES',
  requirements_zh: 'PROTECTED_REQUIREMENTS',
  apply_url: 'https://protected.example/apply',
  apply_urls: ['https://protected.example/apply', 'https://protected.example/apply-two'],
  apply_instruction: 'PROTECTED_APPLY_INSTRUCTION',
  notice_url: 'https://protected.example/notice',
  match: { decision_summary: 'PROTECTED_AI_ANALYSIS', resume_focus: ['PROTECTED_RESUME_ADVICE'] },
})

describe('foreign enterprise access contract', () => {
  it('uses only the explicit v1 classification and access fields', () => {
    expect(isVerifiedForeignEnterprise(lockedJob())).toBe(true)
    expect(isForeignEnterpriseLocked(lockedJob())).toBe(true)
    expect(isVerifiedForeignEnterprise({ job_id: 'name', company: 'International 海外公司', position: '出海运营' })).toBe(false)
    expect(isForeignEnterpriseLocked({ ...lockedJob(), enterprise_nature: 'UNKNOWN' })).toBe(false)
    expect(isForeignEnterpriseLocked({ ...lockedJob(), content_access: undefined })).toBe(false)
  })

  it('removes protected detail fields before data can enter query state', () => {
    const result = sanitizeJobDetailResponse({
      job: lockedJob(),
      match: { decision_summary: 'PROTECTED_TOP_LEVEL_MATCH' },
      verifiedOpenings: [{
        opening_id: 'opening-1', parent_job_id: 'foreign-1', company: 'Verified Company',
        position: 'Engineer', review_status: 'verified', apply_url: 'https://protected.example/child',
      }],
    })
    expect(result.job).not.toHaveProperty('requirements')
    expect(result.job).not.toHaveProperty('requirements_zh')
    expect(result.job).not.toHaveProperty('apply_url')
    expect(result.job).not.toHaveProperty('apply_urls')
    expect(result.job).not.toHaveProperty('apply_instruction')
    expect(result.job).not.toHaveProperty('notice_url')
    expect(result.job).not.toHaveProperty('match')
    expect(result).not.toHaveProperty('match')
    expect(result).not.toHaveProperty('verifiedOpenings')
    expect(JSON.stringify(result)).not.toContain('PROTECTED_')
  })

  it('preserves every job and all pagination totals while sanitizing locked items', () => {
    const response: JobsResponse = {
      items: [lockedJob(), { job_id: 'public-1', company: 'Public Company', position: 'Analyst', requirements: '公开职责' }],
      page: 2, pageSize: 40, total: 81, totalPages: 3,
    }
    const result = sanitizeJobsResponse(response)
    expect(result.items.map(job => job.job_id)).toEqual(['foreign-1', 'public-1'])
    expect(result).toMatchObject({ page: 2, pageSize: 40, total: 81, totalPages: 3 })
    expect(result.items[1].requirements).toBe('公开职责')
  })

  it('rejects a company detail item without a stable public job ID', () => {
    expect(() => sanitizeCompanyJobsResponse({
      company: {
        company_key: 'co-1', company: 'Company', industry: '', company_nature: null,
        public_job_count: 1, job_count: 1, active_job_count: 1, visible_job_count: 1, historical_job_count: 0,
        urgent_count: 0, locations: [], is_watched: false,
      },
      items: [{ ...lockedJob(), job_id: '' }],
      page: 1,
      pageSize: 20,
      total: 1,
      totalPages: 1,
    })).toThrow(/job_id is required/)
  })
})
