import { describe, expect, it, vi } from 'vitest'
import {
  api,
  bootstrapSession,
  endSession,
  getSessionDisplayName,
  getSessionEmail,
  getSessionMembershipTier,
  getSessionRole,
  isSessionAuthenticated,
  isVipSession,
  loginPathForTarget,
  setLoginRedirectForTest,
  toQuery,
} from './client'

describe('api client', () => {
  it('serializes non-empty query values', () => {
    expect(toQuery({ keyword: 'Vue', empty: '', page: 2, none: null })).toBe('keyword=Vue&page=2')
  })

  it('builds a login URL that preserves only safe internal targets', () => {
    expect(loginPathForTarget('/jobs-next/recommendations?sort=match')).toBe('/login?next=%2Fjobs-next%2Frecommendations%3Fsort%3Dmatch')
    expect(loginPathForTarget('https://example.com')).toBe('/login?next=%2Fjobs-next')
    expect(loginPathForTarget('//example.com')).toBe('/login?next=%2Fjobs-next')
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
    expect(isSessionAuthenticated()).toBe(true)
    expect(isVipSession()).toBe(true)
  })

  it('keeps an anonymous public session mounted without treating it as signed in', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({
      authenticated: false,
      csrfToken: '',
      user: { displayName: '', email: '', role: 'user', membershipTier: 'free' },
    }), { status: 200 })))
    await bootstrapSession()
    expect(isSessionAuthenticated()).toBe(false)
  })

  it.each(['admin', 'superadmin'])('treats an active %s as entitled independently of membership tier', async role => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({
      csrfToken: 'csrf', user: { role, membershipTier: 'free' },
    }), { status: 200 })))
    await bootstrapSession()
    expect(isVipSession()).toBe(true)
  })

  it('redirects an unauthenticated 401 without mislabeling it as an expired session', async () => {
    const redirect = vi.fn()
    setLoginRedirectForTest(redirect)
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ error: 'no_session' }), { status: 401 })))
    await expect(api('/api/v2/jobs')).rejects.toMatchObject({ status: 401, code: 'authentication_required' })
    expect(redirect).toHaveBeenCalledWith('/login?next=%2Fjobs-next')
  })

  it('preserves an explicit session_invalid response', async () => {
    const redirect = vi.fn()
    setLoginRedirectForTest(redirect)
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ error: { code: 'session_invalid', message: '会话已失效' } }), { status: 401 })))
    await expect(api('/api/v2/jobs')).rejects.toMatchObject({ status: 401, code: 'session_invalid', message: '会话已失效' })
    expect(redirect).toHaveBeenCalledOnce()
    expect(redirect).toHaveBeenCalledWith('/login?next=%2Fjobs-next')
  })

  it('reports a 403 as a permission problem without redirecting', async () => {
    const redirect = vi.fn()
    setLoginRedirectForTest(redirect)
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ error: { code: 'admin_required', message: '仅管理员可访问' } }), { status: 403 })))
    await expect(api('/api/sources')).rejects.toMatchObject({ status: 403, code: 'admin_required', message: '仅管理员可访问' })
    expect(redirect).not.toHaveBeenCalled()
  })

  it('preserves the foreign-enterprise VIP lock without redirecting', async () => {
    const redirect = vi.fn()
    setLoginRedirectForTest(redirect)
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ error: { code: 'foreign_enterprise_vip_required', message: 'VIP required' } }), { status: 403 })))
    await expect(api('/api/v2/jobs/foreign-1')).rejects.toMatchObject({ status: 403, code: 'foreign_enterprise_vip_required' })
    expect(redirect).not.toHaveBeenCalled()
  })

  it('keeps network failures separate from HTTP authorization errors', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('network failed')))
    await expect(api('/api/v2/jobs')).rejects.toMatchObject({ message: 'network failed' })
  })

  it('preserves structured server errors', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ error: { code: 'rate_limited', message: '请求过于频繁' } }), { status: 429 })))
    await expect(api('/api/v2/jobs')).rejects.toMatchObject({ status: 429, code: 'rate_limited', message: '请求过于频繁' })
  })

  it('ends the current session before switching accounts', async () => {
    const redirect = vi.fn()
    setLoginRedirectForTest(redirect)
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ ok: true, redirect: '/login?switch=1' }), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)

    await endSession(true)

    expect(fetchMock).toHaveBeenCalledWith('/api/v2/account/switch', expect.objectContaining({ method: 'POST', credentials: 'include' }))
    expect(redirect).toHaveBeenCalledWith('/login?switch=1')
  })

  it('invalidates the session and replaces browser history on logout', async () => {
    const redirect = vi.fn()
    setLoginRedirectForTest(redirect)
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ ok: true }), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)

    await endSession()

    expect(fetchMock).toHaveBeenCalledWith('/api/logout', expect.objectContaining({ method: 'POST', credentials: 'include' }))
    expect(getSessionDisplayName()).toBe('')
    expect(getSessionEmail()).toBe('')
    expect(redirect).toHaveBeenCalledWith('/login')
  })
})
