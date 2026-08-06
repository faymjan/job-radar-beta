import { describe, expect, it } from 'vitest'
import { clearFilters, currentJobsResponse, jobTarget, normalizeSubjectFilters, patchJobStatus } from './model'
import type { JobsResponse } from '../../types'

const response: JobsResponse = {
  page: 1, pageSize: 20, total: 1, totalPages: 1,
  items: [{ job_id: 'j1', company: '3M', position: 'Engineer', applicationStatus: 'intended' }],
}

describe('jobs model', () => {
  it('clears filters into the quality-ranked single-job scope', () => {
    expect(clearFilters({ page: 3, pageSize: 40, keyword: 'Vue', location: '上海', scope: 'records' }))
      .toEqual({ page: 1, pageSize: 40, sort: 'quality', scope: 'opportunities' })
  })

  it('clears an organization when its canonical employer is cleared or changed', () => {
    const organizations = [{
      value: 'org-a', label: '招聘中心', canonical_employer_id: 'co-a',
      canonical_employer_name: '甲公司', organization_type: 'CENTER', count: 1,
    }]
    const current = {
      page: 1, pageSize: 40, canonical_employer_id: 'co-a',
      recruiting_organization_id: 'org-a',
    }
    expect(normalizeSubjectFilters(current, { ...current, canonical_employer_id: '' }, organizations)
      .recruiting_organization_id).toBe('')
    expect(normalizeSubjectFilters(current, { ...current, canonical_employer_id: 'co-b' }, organizations)
      .recruiting_organization_id).toBe('')
    expect(normalizeSubjectFilters(current, { ...current }, organizations)
      .recruiting_organization_id).toBe('org-a')
  })

  it('supports optimistic patch and immutable rollback snapshot', () => {
    const patched = patchJobStatus(response, 'j1', 'applied')!
    expect(patched.items[0].applicationStatus).toBe('applied')
    expect(response.items[0].applicationStatus).toBe('intended')
  })

  it('shows current-page cached data while a background refresh is still running', () => {
    expect(currentJobsResponse(response, undefined, 1)).toBe(response)
    expect(currentJobsResponse(response, undefined, 2)).toBeUndefined()
    expect(currentJobsResponse(response, new Error('failed'), 1)).toBeUndefined()
  })

  it('uses independent mobile detail route while desktop keeps panel selection', () => {
    expect(jobTarget('a/b', true)).toBe('/jobs-next/job/a%2Fb')
    expect(jobTarget('j1', false)).toBe('j1')
  })
})
