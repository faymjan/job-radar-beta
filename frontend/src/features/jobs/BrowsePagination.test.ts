import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import CompaniesPage from '../companies/CompaniesPage.vue'
import JobsPage from './JobsPage.vue'

const api = vi.hoisted(() => ({
  getCompanies: vi.fn(),
  getCompany: vi.fn(),
  getJobs: vi.fn(),
  getJobCatalogStats: vi.fn(),
  getJobFilters: vi.fn(),
  getJob: vi.fn(),
  setCompanyWatch: vi.fn(),
  createApplication: vi.fn(),
  updateApplication: vi.fn(),
}))

vi.mock('../../api/jobs', () => api)
vi.mock('../../api/client', () => ({
  getSessionRole: () => 'user',
  isVipSession: () => false,
}))

type Deferred<T> = {
  promise: Promise<T>
  resolve: (value: T) => void
  reject: (error: unknown) => void
}
const deferred = <T>(): Deferred<T> => {
  let resolve!: (value: T) => void
  let reject!: (error: unknown) => void
  const promise = new Promise<T>((ok, fail) => { resolve = ok; reject = fail })
  return { promise, resolve, reject }
}

const companyResponse = (page: number) => ({
  items: [{
    company_key: `company-${page}`, company: `第${page}页公司`, industry: '',
    company_nature: '', public_job_count: 0, job_count: 0, active_job_count: 0,
    visible_job_count: 0, historical_job_count: 0, urgent_count: 0,
    locations: [], is_watched: false,
  }],
  page, pageSize: 40, total: 80, totalPages: 2,
})
const jobResponse = (page: number) => ({
  items: [{ job_id: `job-${page}`, company: `第${page}页公司`, position: `岗位${page}` }],
  page, pageSize: 40, total: 80, totalPages: 2,
})

const mountPage = async (component: typeof CompaniesPage | typeof JobsPage, path: string) => {
  const routePath = path.split('?')[0]
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: routePath, component }],
  })
  await router.push(path)
  await router.isReady()
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity } },
  })
  const wrapper = mount(component, {
    global: {
      plugins: [router, createPinia(), [VueQueryPlugin, { queryClient }]],
      stubs: {
        RouterLink: { template: '<a><slot /></a>' },
        GlobalSearch: true,
        MobileFilterSheet: true,
        ActiveFilterChips: true,
        SortSelect: true,
        JobList: { props: ['jobs'], template: '<div class="job-list-test"><span v-for="job in jobs" :key="job.job_id">{{ job.job_id }}</span></div>' },
        JobBrowseList: true,
        JobDetailPanel: true,
        SkeletonList: { template: '<div>initial loading</div>' },
        EmptyState: true,
        ErrorState: true,
      },
    },
  })
  return { wrapper, router, queryClient }
}

beforeEach(() => {
  vi.clearAllMocks()
  api.getJobFilters.mockResolvedValue({
    industries: [], companyNatures: [],
    enterpriseNatures: [{ value: '央企', label: '央企', count: 20 }, { value: '待确认', label: '待确认', count: 30 }],
    recruitingOrganizations: [{ value: 'org-south', label: '南方财经', canonical_employer_id: 'co-south', canonical_employer_name: '南方财经', organization_type: 'MEDIA', count: 1 }],
    batches: [], recruitmentTargets: [],
    audienceOptions: [
      { value: 'student', label: '在校生', count: 10 },
      { value: 'fresh', label: '应届毕业生', count: 20 },
      { value: 'previous', label: '往届毕业生', count: 5 },
    ],
    deadlineStatuses: [], applicationStatuses: [], recordKinds: [], pageSizes: [40],
  })
  api.getJobCatalogStats.mockResolvedValue({ catalogStats: {
    visibleRows: 80, recruitmentRecords: 80, directJobs: 40, splitJobs: 40,
    pendingSplitRows: 0, verifiedSplitJobs: 20, structuredSplitJobs: 20,
    unpublishedRows: 0, sourceRecords: 80, sourceOccurrences: 80,
    countDefinition: 'test',
  } })
  api.getJob.mockResolvedValue({ job: jobResponse(1).items[0] })
  api.getCompany.mockResolvedValue({
    company: { ...companyResponse(1).items[0], company_key: 'co-south', company: '南方财经', canonical_employer_name: '南方财经' },
    items: [], page: 1, pageSize: 1, total: 0, totalPages: 1,
  })
})

describe('browse page pagination', () => {
  it('keeps facets parallel with the primary response and defers secondary catalog totals', async () => {
    const first = deferred<ReturnType<typeof jobResponse>>()
    api.getJobs.mockReturnValue(first.promise)
    api.getCompanies.mockResolvedValue(companyResponse(1))
    const { wrapper } = await mountPage(JobsPage, '/jobs-next?view=table')
    await flushPromises()
    expect(wrapper.text()).toContain('initial loading')
    expect(api.getJobs).toHaveBeenCalledTimes(1)
    expect(api.getJobFilters).toHaveBeenCalledTimes(1)
    expect(api.getCompanies).not.toHaveBeenCalled()
    expect(api.getJobCatalogStats).not.toHaveBeenCalled()

    first.resolve(jobResponse(1))
    await flushPromises()
    expect(api.getJobCatalogStats).toHaveBeenCalledTimes(1)
    expect(api.getCompanies).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('job-1')
  })

  it('keeps locked foreign jobs in the catalog and preserves API totals', async () => {
    api.getJobs.mockResolvedValue({
      items: [
        { job_id: 'public-job', company: '公开公司', position: '分析师' },
        {
          job_id: 'locked-foreign-job', company: 'Verified Company', position: 'Engineer',
          enterprise_nature: 'FOREIGN_ENTERPRISE',
          content_access: { policyVersion: 'foreign-enterprise-access-v1', fullContent: false, reason: 'foreign_enterprise_vip_required' },
        },
      ],
      page: 1, pageSize: 40, total: 81, totalPages: 3,
    })
    api.getCompanies.mockResolvedValue(companyResponse(1))
    const { wrapper } = await mountPage(JobsPage, '/jobs-next?view=table')
    await flushPromises()
    expect(wrapper.text()).toContain('public-job')
    expect(wrapper.text()).toContain('locked-foreign-job')
    expect(wrapper.get('.result-count').text()).toContain('81')
    expect(wrapper.text()).toContain('1 / 3')
  })

  it('keeps company cards, exposes loading, blocks duplicate clicks, and restores history', async () => {
    const second = deferred<ReturnType<typeof companyResponse>>()
    api.getCompanies.mockImplementation((params: { page: number }) => (
      params.page === 2 ? second.promise : Promise.resolve(companyResponse(1))))
    const { wrapper, router } = await mountPage(CompaniesPage, '/companies')
    await flushPromises()
    expect(wrapper.text()).toContain('第1页公司')
    expect(wrapper.text()).toContain('家公开用人单位')
    expect(wrapper.text()).not.toContain('家有效用人单位')

    const next = wrapper.findAll('button').find(button => button.text() === '下一页')!
    await next.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('正在加载第 2 页')
    expect(wrapper.text()).toContain('第1页公司')
    expect(next.attributes('disabled')).toBeDefined()
    await next.trigger('click')
    expect(api.getCompanies.mock.calls.filter(([params]) => params.page === 2)).toHaveLength(1)

    second.resolve(companyResponse(2))
    await flushPromises()
    expect(wrapper.text()).toContain('第2页公司')
    expect(wrapper.text()).toContain('2 / 2')
    expect(router.currentRoute.value.query.page).toBe('2')
    router.back()
    await flushPromises()
    expect(router.currentRoute.value.query.page).toBeUndefined()
    expect(wrapper.text()).toContain('第1页公司')
  })

  it('renders the public job contract instead of legacy root counts', async () => {
    api.getCompanies.mockResolvedValue({
      ...companyResponse(1),
      total: 3,
      items: [
        { ...companyResponse(1).items[0], company_key: 'oppo', company: 'OPPO', public_job_count: 41, job_count: 1, active_job_count: 1, visible_job_count: 41 },
        { ...companyResponse(1).items[0], company_key: 'zero', company: '零岗位公司', public_job_count: 0, job_count: 9 },
        { ...companyResponse(1).items[0], company_key: 'pending', company: '待整理公司', public_job_count: undefined as unknown as number, job_count: 7 },
      ],
    })
    const { wrapper } = await mountPage(CompaniesPage, '/companies?keyword=OPPO')
    await flushPromises()
    const cards = wrapper.findAll('[data-testid="company-card"]')
    expect(cards).toHaveLength(3)
    expect(cards[0].get('.company-count').text()).toContain('在招岗位41')
    expect(cards[0].get('.company-count').text()).not.toContain('在招岗位1')
    expect(cards[1].get('.company-count').text()).toContain('在招岗位0')
    expect(cards[2].get('.company-count').text()).toContain('岗位数整理中')
    expect(cards[2].get('.company-count').text()).not.toContain('0')
    expect(cards[2].get('.company-count').text()).not.toContain('7')
  })

  it('preserves the company page on failure and retries the failed target', async () => {
    const second = deferred<ReturnType<typeof companyResponse>>()
    api.getCompanies.mockImplementation((params: { page: number }) => (
      params.page === 2 ? second.promise : Promise.resolve(companyResponse(1))))
    const { wrapper, router } = await mountPage(CompaniesPage, '/companies')
    await flushPromises()
    await wrapper.findAll('button').find(button => button.text() === '下一页')!.trigger('click')
    second.reject(new Error('network'))
    await flushPromises()
    expect(wrapper.text()).toContain('目标页加载失败')
    expect(wrapper.text()).toContain('第1页公司')
    expect(router.currentRoute.value.query.page).toBeUndefined()

    api.getCompanies.mockImplementation((params: { page: number }) => Promise.resolve(companyResponse(params.page)))
    await wrapper.get('.page-load-error button').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('第2页公司')
  })

  it('keeps jobs visible during pagination and does not refetch the list for detail selection', async () => {
    const second = deferred<ReturnType<typeof jobResponse>>()
    api.getJobs.mockImplementation((params: { page: number }) => (
      params.page === 2 ? second.promise : Promise.resolve(jobResponse(1))))
    api.getCompanies.mockResolvedValue(companyResponse(1))
    const { wrapper, router } = await mountPage(JobsPage, '/jobs-next?view=table')
    await flushPromises()
    expect(wrapper.text()).toContain('job-1')

    const next = wrapper.findAll('button').find(button => button.text() === '下一页')!
    await next.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('正在加载第 2 页')
    expect(wrapper.text()).toContain('job-1')
    expect(next.attributes('disabled')).toBeDefined()
    expect(wrapper.get('#job-results').attributes('aria-busy')).toBe('true')
    await next.trigger('click')
    expect(api.getJobs.mock.calls.filter(([params]) => params.page === 2)).toHaveLength(1)
    second.resolve(jobResponse(2))
    await flushPromises()
    expect(wrapper.text()).toContain('job-2')
    expect(router.currentRoute.value.query.page).toBe('2')

    const calls = api.getJobs.mock.calls.length
    await router.replace({ query: { ...router.currentRoute.value.query, selected: 'job-2' } })
    await flushPromises()
    expect(api.getJobs).toHaveBeenCalledTimes(calls)
  })

  it('keeps multi-audience URL state across reset and browser back', async () => {
    api.getJobs.mockResolvedValue(jobResponse(1))
    api.getCompanies.mockResolvedValue(companyResponse(1))
    const { wrapper, router } = await mountPage(JobsPage, '/jobs-next?view=table')
    await flushPromises()

    await wrapper.get('input[value="fresh"]').setValue(true)
    await flushPromises()
    expect(router.currentRoute.value.query.audience).toBe('fresh')
    await wrapper.get('input[value="previous"]').setValue(true)
    await flushPromises()
    expect(router.currentRoute.value.query.audience).toBe('fresh,previous')
    expect(api.getJobs.mock.calls.some(([filters]) => filters.audience === 'fresh,previous')).toBe(true)

    await wrapper.get('.reset-filters').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.audience).toBeUndefined()
    router.back()
    await flushPromises()
    expect(router.currentRoute.value.query.audience).toBe('fresh,previous')
  })

  it('restores canonical subject filters from a shared URL and browser history', async () => {
    api.getJobs.mockResolvedValue(jobResponse(1))
    api.getCompanies.mockResolvedValue(companyResponse(1))
    const { wrapper, router } = await mountPage(JobsPage,
      '/jobs-next?view=table&enterprise_nature=央企,待确认&canonical_employer_id=co-south&recruiting_organization_id=org-south')
    await flushPromises()
    expect(api.getJobs.mock.calls.some(([filters]) => filters.enterprise_nature === '央企,待确认'
      && filters.canonical_employer_id === 'co-south'
      && filters.recruiting_organization_id === 'org-south')).toBe(true)
    await wrapper.get('.reset-filters').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.enterprise_nature).toBeUndefined()
    expect(router.currentRoute.value.query.canonical_employer_id).toBeUndefined()
    expect(router.currentRoute.value.query.recruiting_organization_id).toBeUndefined()
    router.back()
    await flushPromises()
    expect(router.currentRoute.value.query.enterprise_nature).toBe('央企,待确认')
    expect(router.currentRoute.value.query.canonical_employer_id).toBe('co-south')
    expect(router.currentRoute.value.query.recruiting_organization_id).toBe('org-south')
  })

  it('normalizes the legacy companyNature job URL into enterprise_nature', async () => {
    api.getJobs.mockResolvedValue(jobResponse(1))
    api.getCompanies.mockResolvedValue(companyResponse(1))
    const { router } = await mountPage(JobsPage, '/jobs-next?view=table&companyNature=央企')
    await flushPromises()
    expect(api.getJobs.mock.calls.some(([filters]) => filters.enterprise_nature === '央企')).toBe(true)
    expect(router.currentRoute.value.query.enterprise_nature).toBe('央企')
    expect(router.currentRoute.value.query.companyNature).toBeUndefined()
  })

  it('normalizes the legacy company catalog nature URL', async () => {
    api.getCompanies.mockResolvedValue(companyResponse(1))
    const { router } = await mountPage(CompaniesPage, '/companies?companyNature=央企')
    await flushPromises()
    expect(api.getCompanies.mock.calls.some(([params]) => params.enterprise_nature === '央企')).toBe(true)
    expect(router.currentRoute.value.query.enterprise_nature).toBe('央企')
    expect(router.currentRoute.value.query.companyNature).toBeUndefined()
  })

  it('preserves jobs on failure and retries the same target page', async () => {
    const second = deferred<ReturnType<typeof jobResponse>>()
    api.getJobs.mockImplementation((params: { page: number }) => (
      params.page === 2 ? second.promise : Promise.resolve(jobResponse(1))))
    api.getCompanies.mockResolvedValue(companyResponse(1))
    const { wrapper, router } = await mountPage(JobsPage, '/jobs-next?view=table')
    await flushPromises()
    await wrapper.findAll('button').find(button => button.text() === '下一页')!.trigger('click')
    second.reject(new Error('network'))
    await flushPromises()
    expect(wrapper.text()).toContain('目标页加载失败')
    expect(wrapper.text()).toContain('job-1')
    expect(router.currentRoute.value.query.page).toBe('1')

    api.getJobs.mockImplementation((params: { page: number }) => Promise.resolve(jobResponse(params.page)))
    await wrapper.get('.page-load-error button').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('job-2')
  })

  it('ignores a late page response after browser history returns to the displayed page', async () => {
    const second = deferred<ReturnType<typeof companyResponse>>()
    api.getCompanies.mockImplementation((params: { page: number }) => (
      params.page === 2 ? second.promise : Promise.resolve(companyResponse(1))))
    const { wrapper, router } = await mountPage(CompaniesPage, '/companies')
    await flushPromises()
    await router.push({ query: { page: '2' } })
    await flushPromises()
    router.back()
    await flushPromises()
    second.resolve(companyResponse(2))
    await flushPromises()
    expect(router.currentRoute.value.query.page).toBeUndefined()
    expect(wrapper.text()).toContain('第1页公司')
    expect(wrapper.text()).not.toContain('第2页公司')
  })

  it('resets company pagination only when a filter changes', async () => {
    api.getCompanies.mockImplementation((params: { page: number }) => Promise.resolve(companyResponse(params.page)))
    const { wrapper, router } = await mountPage(CompaniesPage, '/companies?page=2')
    await flushPromises()
    expect(wrapper.text()).toContain('第2页公司')
    await wrapper.findAll('[role="tab"]').find(tab => tab.text().includes('当前有在招'))!.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.page).toBeUndefined()
    expect(router.currentRoute.value.query.status).toBe('active')
    expect(api.getCompanies.mock.calls.at(-1)?.[0].page).toBe(1)
  })
})
