import { api } from './client'
import type { ProfileAnalysisStatus, ResumeAnalysis, ResumeAsset, ResumeProfileExtraction, ResumeTemplate, UserProfile } from '../types'

export const getResumes = () => api<{ items: ResumeAsset[] }>('/api/v2/resumes')
export const getResume = (id: string) => api<{ resume: ResumeAsset }>(`/api/v2/resumes/${encodeURIComponent(id)}`)
export const getResumeTemplates = () => api<{ items: ResumeTemplate[] }>('/api/v2/resume-templates')
export const uploadResume = (payload: { name: string; fileName: string; fileBase64: string; contentText?: string; selectedTemplateId?: string }) =>
  api<{ resume: ResumeAsset }>('/api/v2/resumes', { method: 'POST', body: JSON.stringify(payload) })
export const updateResume = (id: string, patch: { name?: string; contentText?: string; selectedTemplateId?: string; isPrimary?: boolean; archived?: boolean }) =>
  api<{ resume: ResumeAsset }>(`/api/v2/resumes/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify(patch) })
export const analyzeResume = (id: string, jobId: string) =>
  api<{ analysis: ResumeAnalysis }>(`/api/v2/resumes/${encodeURIComponent(id)}/analyze`, { method: 'POST', body: JSON.stringify({ jobId }) })
export const createResumeVariant = (id: string, payload: { jobId: string; name?: string; selectedTemplateId?: string }) =>
  api<{ resume: ResumeAsset }>(`/api/v2/resumes/${encodeURIComponent(id)}/variants`, { method: 'POST', body: JSON.stringify(payload) })
export const extractResumeProfile = (id: string) =>
  api<{ proposal: ResumeProfileExtraction }>(`/api/v2/resumes/${encodeURIComponent(id)}/profile-extraction`, { method: 'POST', body: '{}' })
export const confirmResumeProfile = (id: string, draftId: string, confirmedFields: Record<string, unknown>) =>
  api<{ profile: UserProfile; analysisStatus: ProfileAnalysisStatus }>(`/api/v2/resumes/${encodeURIComponent(id)}/profile-extraction/confirm`, { method: 'POST', body: JSON.stringify({ draftId, confirmedFields }) })
export const cancelResumeProfileExtraction = (draftId: string) =>
  api<{ ok: boolean }>('/api/profile/draft/cancel', { method: 'POST', body: JSON.stringify({ draft_id: draftId }) })

export const fileToBase64 = (file: File) => new Promise<string>((resolve, reject) => {
  const reader = new FileReader()
  reader.onerror = () => reject(new Error('文件读取失败'))
  reader.onload = () => resolve(String(reader.result || '').split(',', 2)[1] || '')
  reader.readAsDataURL(file)
})
