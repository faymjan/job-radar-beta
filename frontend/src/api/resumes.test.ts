import { describe, expect, it, vi } from 'vitest'
import { bootstrapSession } from './client'
import { analyzeResume, confirmResumeProfile, createResumeVariant, extractResumeProfile, fileToBase64, updateResume, uploadResume } from './resumes'

describe('resume api', () => {
  it('encodes a local resume without sending its filesystem path', async () => {
    const encoded = await fileToBase64(new File(['我的简历'], '产品版.txt', { type: 'text/plain' }))
    const bytes = Uint8Array.from(atob(encoded), character => character.charCodeAt(0))
    expect(new TextDecoder().decode(bytes)).toBe('我的简历')
  })

  it('uploads and updates only through same-origin JSON APIs', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ csrfToken: 'resume-csrf', user: { role: 'user', membershipTier: 'vip' } }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ resume: { resume_id: 'cv_1' } }), { status: 201 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ resume: { resume_id: 'cv_1', is_primary: true } }), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    await bootstrapSession()
    await uploadResume({ name: '产品版', fileName: 'resume.txt', fileBase64: 'YWJj' })
    await updateResume('cv_1', { isPrimary: true })
    expect(fetchMock.mock.calls[1][0]).toBe('/api/v2/resumes')
    expect(fetchMock.mock.calls[1][1]).toMatchObject({ method: 'POST', credentials: 'include' })
    expect(fetchMock.mock.calls[1][1].headers['X-CSRF-Token']).toBe('resume-csrf')
    expect(fetchMock.mock.calls[2][0]).toBe('/api/v2/resumes/cv_1')
  })

  it('targets one concrete job when requesting resume advice', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ analysis: { analysisId: 'ra_1' } }), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    await analyzeResume('cv special', 'op_123')
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v2/resumes/cv%20special/analyze')
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ jobId: 'op_123' })
  })

  it('creates a separate company-job resume variant', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ resume: { resume_id: 'cv_targeted' } }), { status: 201 }))
    vi.stubGlobal('fetch', fetchMock)
    await createResumeVariant('cv base', { jobId: 'job-1', selectedTemplateId: 'product' })
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v2/resumes/cv%20base/variants')
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ jobId: 'job-1', selectedTemplateId: 'product' })
  })

  it('extracts a reviewable profile draft and confirms only selected fields', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ proposal: { draftId: 'pd_1', items: [] } }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ profile: {}, analysisStatus: { status: 'queued' } }), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    await extractResumeProfile('cv private')
    await confirmResumeProfile('cv private', 'pd_1', { intent_cities: ['上海', '杭州'] })
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v2/resumes/cv%20private/profile-extraction')
    expect(fetchMock.mock.calls[1][0]).toBe('/api/v2/resumes/cv%20private/profile-extraction/confirm')
    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({
      draftId: 'pd_1',
      confirmedFields: { intent_cities: ['上海', '杭州'] },
    })
  })
})
