import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../api/client'
import { startFrontend } from './bootstrap'

describe('frontend bootstrap', () => {
  it('mounts the application after session bootstrap succeeds', async () => {
    const mountApplication = vi.fn()
    const mountFailure = vi.fn()
    await startFrontend({ bootstrapSession: vi.fn().mockResolvedValue(undefined), mountApplication, mountFailure })
    expect(mountApplication).toHaveBeenCalledOnce()
    expect(mountFailure).not.toHaveBeenCalled()
  })

  it('leaves an authentication failure to the existing login redirect', async () => {
    const mountApplication = vi.fn()
    const mountFailure = vi.fn()
    await startFrontend({
      bootstrapSession: vi.fn().mockRejectedValue(new ApiError(401, 'session_invalid', 'expired')),
      mountApplication,
      mountFailure,
    })
    expect(mountApplication).not.toHaveBeenCalled()
    expect(mountFailure).not.toHaveBeenCalled()
  })

  it.each([
    new ApiError(500, 'request_failed', 'backend unavailable'),
    new TypeError('network failed'),
  ])('mounts a visible failure page for non-authentication startup errors', async error => {
    const mountApplication = vi.fn()
    const mountFailure = vi.fn()
    await startFrontend({ bootstrapSession: vi.fn().mockRejectedValue(error), mountApplication, mountFailure })
    expect(mountApplication).not.toHaveBeenCalled()
    expect(mountFailure).toHaveBeenCalledWith(error)
  })
})
