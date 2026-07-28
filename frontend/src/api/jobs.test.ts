import { describe, expect, it, vi } from 'vitest'
import { updateRecommendationMode } from './jobs'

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
