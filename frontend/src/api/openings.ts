import { api, toQuery } from './client'
import type { OpeningListResponse, OpeningReviewStatus, OpeningStats } from '../types'

export const getOpeningCandidates = (params: { status?: OpeningReviewStatus; keyword?: string; page?: number; pageSize?: number; duplicatesOnly?: boolean }) =>
  api<OpeningListResponse>(`/api/v2/admin/openings?${toQuery(params)}`)

export const generateOpeningCandidates = (limit = 200, parentJobId?: string) =>
  api<{ result: { processedRecords: number; parentsWithCandidates: number; newCandidates: number; preservedReviewed: number; extractionVersion: string }; stats: OpeningStats }>(
    '/api/v2/admin/openings/extract',
    { method: 'POST', body: JSON.stringify({ limit, parentJobId }) },
  )

export const generateAiOpeningCandidates = (limit = 30, parentJobId?: string) =>
  api<{ result: { mode: string; processedRecords: number; validResponses: number; newCandidates: number; rejectedOutputs: number; preservedReviewed: number; extractionVersion: string }; stats: OpeningStats }>(
    '/api/v2/admin/openings/ai-extract',
    { method: 'POST', body: JSON.stringify({ limit, parentJobId }) },
  )

export const reviewOpening = (openingId: string, reviewStatus: OpeningReviewStatus, fields: Record<string, string>) =>
  api<{ stats: OpeningStats }>(`/api/v2/admin/openings/${encodeURIComponent(openingId)}`, {
    method: 'PUT',
    body: JSON.stringify({ reviewStatus, fields }),
  })
