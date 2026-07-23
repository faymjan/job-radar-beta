import { describe, expect, it, vi } from 'vitest'
import {
  api,
  bootstrapSession,
  getSessionDisplayName,
  getSessionEmail,
  getSessionMembershipTier,
  getSessionRole,
  isVipSession,
  setLoginRedirectForTest,
  toQuery,
} from './client'

describe('api client', () => {
  it('serializes non-empty query values', () => {
    expect(toQuery({ keyword: 'Vue', empty: '', page: 2, none: null })).toBe('keyword=Vue&page=2')
  })

  it('bootstraps independent role and membership capabilities', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({
      csrfToken: 'csrf',
      user: { displayName: '测试管理员', email: 'admin@example.test', role: 'admin', membershipTier: 'vip' },
    }), { status: 200 })))
    await bootstrapSession()
    expect(getSessionDisplayName()).toBe('测试管理员')
    expect(getSessionEmail()).toBe('admin@example.test')
    expect(getSessionRole()).toBe('admin')
    expect(getSessionMembershipTier()).toBe('vip')
    expect(isVipSession()).toBe(true)
  })

  it('redirects a 401 and exposes a readable error', async () => {
    const redirect = vi.fn()
    setLoginRedirectForTest(redirect)
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ error: 'no_session' }), { status: 401 })))
    await expect(api('/api/v2/jobs')).rejects.toMatchObject({ status: 401, code: 'session_invalid' })
    expect(redirect).toHaveBeenCalledOnce()
  })

  it('reports a 403 as a permission problem without redirecting', async () => {
    const redirect = vi.fn()
    setLoginRedirectForTest(redirect)
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ error: { code: 'admin_required', message: '仅管理员可访问' } }), { status: 403 })))
    await expect(api('/api/sources')).rejects.toMatchObject({ status: 403, code: 'admin_required', message: '仅管理员可访问' })
    expect(redirect).not.toHaveBeenCalled()
  })

  it('preserves structured server errors', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ error: { code: 'rate_limited', message: '请求过于频繁' } }), { status: 429 })))
    await expect(api('/api/v2/jobs')).rejects.toMatchObject({ status: 429, code: 'rate_limited', message: '请求过于频繁' })
  })
})
