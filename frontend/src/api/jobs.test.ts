import { describe, expect, it, vi } from 'vitest'
import { getJob, getJobs, updateRecommendationMode } from './jobs'

describe('recommendation strategy API', () => {
  it('sends the selected confirmation mode to the backend', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({
      recommendationStrategy: { mode: 'HYBRID', confirmed: true },
    }), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(updateRecommendationMode('HYBRID')).resolves.toEqual({
      recommendationStrategy: { mode: 'HYBRID', confirmed: true },
    })
    expect(fetchMock).toHaveBeenCalledWith('/api/v2/recommendation-mode', expect.objectContaining({
      method: 'PUT',
      body: JSON.stringify({ mode: 'HYBRID' }),
    }))
  })
})

describe('foreign enterprise job API boundary', () => {
  const lockedJob = {
    job_id: 'foreign-1', company: 'Verified Company', position: 'Engineer',
    enterprise_nature: 'FOREIGN_ENTERPRISE',
    content_access: { policyVersion: 'foreign-enterprise-access-v1', fullContent: false, reason: 'foreign_enterprise_vip_required' },
    requirements: 'PROTECTED_DUTIES', apply_url: 'https://protected.example/apply',
    apply_urls: ['https://protected.example/apply', 'https://protected.example/apply-two'],
    match: { decision_summary: 'PROTECTED_AI' },
  }

  it('sanitizes a locked detail response returned by the backend', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ job: lockedJob, match: lockedJob.match }), { status: 200 })))
    const result = await getJob('foreign-1')
    expect(result.job).not.toHaveProperty('requirements')
    expect(result.job).not.toHaveProperty('apply_url')
    expect(result.job).not.toHaveProperty('apply_urls')
    expect(result).not.toHaveProperty('match')
    expect(JSON.stringify(result)).not.toContain('PROTECTED_')
  })

  it('keeps item count and pagination metadata unchanged', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({
      items: [lockedJob, { job_id: 'public-1', company: 'Public', position: 'Analyst' }],
      page: 2, pageSize: 40, total: 81, totalPages: 3,
    }), { status: 200 })))
    const result = await getJobs({ page: 2, pageSize: 40 })
    expect(result.items.map(job => job.job_id)).toEqual(['foreign-1', 'public-1'])
    expect(result).toMatchObject({ page: 2, pageSize: 40, total: 81, totalPages: 3 })
  })
})
