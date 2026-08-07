import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

const session = vi.hoisted(() => ({ role: 'user', email: 'user@example.test', authenticated: true }))
const redirect = vi.hoisted(() => vi.fn())
vi.mock('../api/client', async importOriginal => ({
  ...await importOriginal<typeof import('../api/client')>(),
  getSessionRole: () => session.role,
  getSessionEmail: () => session.email,
  isSessionAuthenticated: () => session.authenticated,
  redirectToLogin: redirect,
}))

import { authenticationGuard, routes } from './index'

const makeRouter = () => {
  const router = createRouter({ history: createMemoryHistory(), routes })
  router.beforeEach(authenticationGuard)
  return router
}

describe('router', () => {
  beforeEach(() => {
    session.role = 'user'
    session.email = 'user@example.test'
    session.authenticated = true
    redirect.mockClear()
  })

  it('keeps the public landing page available without a session', async () => {
    session.authenticated = false
    const router = makeRouter()
    await router.push('/')
    expect(router.currentRoute.value.path).toBe('/')
    expect(redirect).not.toHaveBeenCalled()
    session.authenticated = true
  })

  it('sends a protected route to login and preserves the full target', async () => {
    session.authenticated = false
    const router = makeRouter()
    await router.push('/jobs-next/recommendations?sort=match#results')
    expect(redirect).toHaveBeenCalledWith('/jobs-next/recommendations?sort=match#results')
    expect(router.currentRoute.value.path).toBe('/')
    session.authenticated = true
  })

  it('opens the jobs workspace directly', async () => {
    const router = makeRouter()
    await router.push('/jobs-next')
    expect(router.currentRoute.value.path).toBe('/jobs-next')
  }, 30000)

  it('opens account on application management by default', async () => {
    const router = makeRouter()
    await router.push('/jobs-next/account')
    expect(router.currentRoute.value.path).toBe('/jobs-next/account/applications')
    expect(router.currentRoute.value.matched[0].path).toBe('/jobs-next/account')
  })

  it('opens account settings inside the personal workspace', async () => {
    const router = makeRouter()
    await router.push('/jobs-next/account/settings')
    expect(router.currentRoute.value.path).toBe('/jobs-next/account/settings')
    expect(router.currentRoute.value.matched[0].path).toBe('/jobs-next/account')
  })

  it('moves company monitoring into personal account', async () => {
    const router = makeRouter()
    await router.push('/jobs-next/companies/watch?sort=updated#watching')
    expect(router.currentRoute.value.path).toBe('/jobs-next/account/companies')
    expect(router.currentRoute.value.query.sort).toBe('updated')
    expect(router.currentRoute.value.hash).toBe('#watching')
  })

  it('opens the standalone resume center and preserves a target job', async () => {
    const router = makeRouter()
    await router.push('/jobs-next/resumes?jobId=j_123')
    expect(router.currentRoute.value.path).toBe('/jobs-next/resumes')
    expect(router.currentRoute.value.query.jobId).toBe('j_123')
  })

  it('moves old personal profile links to the standalone VIP page', async () => {
    const router = makeRouter()
    await router.push('/jobs-next/account/profile')
    expect(router.currentRoute.value.path).toBe('/jobs-next/profile')
    expect(router.currentRoute.value.matched[0].path).toBe('/jobs-next/profile')
  })

  it('keeps old career-tool links working without the wrapper', async () => {
    const router = makeRouter()
    await router.push('/jobs-next/tools/resumes?jobId=j_456')
    expect(router.currentRoute.value.path).toBe('/jobs-next/resumes')
    expect(router.currentRoute.value.query.jobId).toBe('j_456')
  })

  it('redirects old membership anchors to the membership page', async () => {
    const router = makeRouter()
    await router.push('/jobs-next/account#membership-plans')
    expect(router.currentRoute.value.path).toBe('/jobs-next/account/membership')
    expect(router.currentRoute.value.hash).toBe('#membership-plans')
  })

  it('does not let a standard session open the superadmin workspace', async () => {
    const router = makeRouter()
    await router.push('/jobs-next/admin/users')
    expect(router.currentRoute.value.path).toBe('/jobs-next/account/applications')
    await router.push('/jobs-next/account/sources')
    expect(router.currentRoute.value.path).toBe('/jobs-next/account/applications')
    await router.push('/jobs-next/review')
    expect(router.currentRoute.value.path).toBe('/jobs-next/account/applications')
    await router.push('/jobs-next/admin/company-governance')
    expect(router.currentRoute.value.path).toBe('/jobs-next/account/applications')
  })

  it('moves the old application tracker URL into personal account', async () => {
    const router = makeRouter()
    await router.push('/jobs-next/applications?stage=interview#current')
    expect(router.currentRoute.value.path).toBe('/jobs-next/account/applications')
    expect(router.currentRoute.value.query.stage).toBe('interview')
    expect(router.currentRoute.value.hash).toBe('#current')
  })

  it('lets only faymeg open company governance while retaining superadmin administration', async () => {
    session.role = 'superadmin'
    const router = makeRouter()
    await router.push('/jobs-next/admin/users?keyword=test')
    expect(router.currentRoute.value.path).toBe('/jobs-next/account/users')
    expect(router.currentRoute.value.query.keyword).toBe('test')
    await router.push('/jobs-next/account/sources')
    expect(router.currentRoute.value.path).toBe('/jobs-next/account/applications')
    await router.push('/jobs-next/admin/company-governance')
    expect(router.currentRoute.value.path).toBe('/jobs-next/account/applications')
    session.email = 'faymeg@qq.com'
    await router.push('/jobs-next/admin/company-governance')
    expect(router.currentRoute.value.path).toBe('/jobs-next/admin/company-governance')
    expect(router.currentRoute.value.matched[0].path).toBe('/jobs-next/admin/company-governance')
    await router.push('/jobs-next/account/sources')
    expect(router.currentRoute.value.path).toBe('/jobs-next/account/sources')
    await router.push('/jobs-next/review')
    expect(router.currentRoute.value.matched[0].path).toBe('/jobs-next/review')
    session.role = 'user'
    session.email = 'user@example.test'
  })

  it('opens the VIP recommendation decision list', async () => {
    const router = makeRouter()
    await router.push('/jobs-next/recommendations')
    expect(router.currentRoute.value.matched[0].path).toBe('/jobs-next/recommendations')
  })

  it('opens a job detail directly on desktop or mobile', async () => {
    const router = makeRouter()
    await router.push('/jobs-next/job/j_123')
    expect(router.currentRoute.value.params.id).toBe('j_123')
    expect(router.currentRoute.value.matched[0].path).toBe('/jobs-next/job/:id')
  })

  it('does not expose opening review to an ordinary session', async () => {
    const router = makeRouter()
    await router.push('/jobs-next/review')
    expect(router.currentRoute.value.path).toBe('/jobs-next/account/applications')
  })
})
