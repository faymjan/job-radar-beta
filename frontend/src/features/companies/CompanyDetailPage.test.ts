import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const jobsApi = vi.hoisted(() => ({ getCompany: vi.fn(), setCompanyWatch: vi.fn() }))
vi.mock('../../api/jobs', () => jobsApi)

import CompanyDetailPage from './CompanyDetailPage.vue'
import CompanyJobCard from './CompanyJobCard.vue'

const response = (overrides: Record<string, unknown> = {}) => ({
  company: {
    company_key: 'co_public', company: '示例科技', industry: '', company_nature: '',
    job_count: 1, active_job_count: 1, visible_job_count: 1, historical_job_count: 0,
    urgent_count: 0, locations: ['上海'], recruitment_regions: ['上海'], job_locations: ['上海'],
    company_location: '', location_type: '', official_sources: [], last_verified_at: '',
    summary_text: '目前有 1 个公开招聘岗位，招聘地区覆盖上海。',
    summary_source: 'verified_catalog_facts', summary_generated_by_ai: false,
    is_watched: false, ...overrides,
  },
  items: [{
    job_id: 'job-1', company: '示例科技', position: '产品经理', location: '上海',
    batch: '校招', jiebie_years: [2027], last_change_at: '2026-07-27T10:00:00Z',
    needs_information: true, qualification_unknown: true, status_unknown: true,
  }],
  page: 1, pageSize: 20, total: 1, totalPages: 1,
})

async function mountPage(path = '/jobs-next/companies/co_public') {
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/jobs-next/companies', component: { template: '<div>company list</div>' } },
    { path: '/jobs-next/companies/:key', component: CompanyDetailPage },
    { path: '/jobs-next/job/:id', component: { template: '<div>job detail</div>' } },
  ] })
  await router.push(path)
  await router.isReady()
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = mount(CompanyDetailPage, {
    global: {
      plugins: [router, createPinia(), [VueQueryPlugin, { queryClient }]],
      stubs: { RouterLink: false },
    },
  })
  await flushPromises()
  return { wrapper, router }
}

beforeEach(() => {
  vi.clearAllMocks()
  jobsApi.getCompany.mockResolvedValue(response())
  jobsApi.setCompanyWatch.mockResolvedValue({ ok: true, watched: true })
})

describe('public company detail experience', () => {
  it('uses a styled public information structure without governance or table controls', async () => {
    const { wrapper } = await mountPage()
    expect(wrapper.find('.company-hero').exists()).toBe(true)
    expect(wrapper.find('.company-information').exists()).toBe(true)
    expect(wrapper.find('.company-description').text()).toContain('目前有 1 个公开招聘岗位')
    expect(wrapper.find('.company-description').text()).toContain('基于公开事实整理')
    expect(wrapper.find('.company-job-card').exists()).toBe(true)
    expect(wrapper.find('table').exists()).toBe(false)
    expect(wrapper.find('select').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('COMPANY PROFILE')
    expect(wrapper.text()).not.toContain('OPEN POSITIONS')
    expect(wrapper.text()).not.toContain('展示全部真实岗位')
    expect(wrapper.text()).not.toContain('更新状态')
    expect(wrapper.text()).not.toContain('quality reason')
    expect(wrapper.text()).not.toContain('mapping_status')
  })

  it('labels job-derived locations as recruitment regions, never company location', async () => {
    const { wrapper } = await mountPage()
    expect(wrapper.find('.recruitment-regions').text()).toContain('招聘地区')
    expect(wrapper.find('.recruitment-regions').text()).toContain('上海')
    expect(wrapper.text()).not.toContain('公司所在地：上海')
    expect(wrapper.text()).not.toContain('工作地点未公开')
  })

  it('shows an explicitly verified registered office using the correct label', async () => {
    jobsApi.getCompany.mockResolvedValue(response({
      company_location: '杭州市', location_type: 'REGISTERED_OFFICE',
      official_sources: [{ label: '官方招聘网站', url: 'https://careers.example.com' }],
      last_verified_at: '2026-07-27T10:00:00Z',
    }))
    const { wrapper } = await mountPage()
    expect(wrapper.text()).toContain('注册地：杭州市')
    expect(wrapper.find('.company-information').text()).toContain('官方招聘网站')
    expect(wrapper.find('.company-information').text()).toContain('2026-07-27')
  })

  it('renders at most one readable pending summary and omits repeated company/missing placeholders', () => {
    const wrapper = mount(CompanyJobCard, { props: { job: response().items[0] } })
    expect(wrapper.findAll('.pending')).toHaveLength(1)
    // Beta 公共契约：主状态文案统一走 user_display_status 词表（NEEDS_INFORMATION 优先级最高）
    expect(wrapper.find('.pending').text()).toBe('部分信息待官方公开')
    expect(wrapper.text()).not.toContain('示例科技')
    expect(wrapper.text()).not.toContain('信息待补充')
    expect(wrapper.text()).not.toContain('资格待确认')
    expect(wrapper.text()).not.toContain('状态待确认')
    expect(wrapper.text()).not.toContain('待核实')
    expect(wrapper.text()).not.toContain('—')
  })

  it('renders one root display group with all opening directions and aggregate facts', () => {
    const grouped = {
      ...response().items[0], display_group_id: 'root-design', job_id: 'opening-primary',
      directions: ['UI设计', '交互设计', 'ID设计', 'CMF设计', '影像产品经理实习生'],
      direction_count: 5, opening_count: 5, source_count: 2,
      display_locations: ['东莞', '南京', '深圳'], location: '东莞、南京、深圳',
      recruitment_targets: ['应届毕业生'], graduation_cohorts: ['2027 届'],
      apply_url: 'https://example.test/campus/design',
      apply_urls: ['https://example.test/campus/design'],
    }
    const wrapper = mount(CompanyJobCard, { props: { job: grouped } })
    expect(wrapper.findAll('.company-job-card')).toHaveLength(1)
    expect(wrapper.find('.group-directions').text()).toContain('5 个岗位方向')
    for (const direction of grouped.directions) expect(wrapper.find('.group-directions').text()).toContain(direction)
    expect(wrapper.find('.job-facts').text()).toContain('东莞、南京、深圳')
    expect(wrapper.find('.job-facts').text()).toContain('应届毕业生 / 2027 届')
    expect(wrapper.find('.job-facts').text()).toContain('5 个 opening')
    expect(wrapper.find('.job-facts').text()).toContain('2 个来源')
    expect(wrapper.find('.job-facts').text()).toContain('1 个')
  })

  it('uses the public zero-job empty state', async () => {
    jobsApi.getCompany.mockResolvedValue({ ...response(), items: [], total: 0, totalPages: 1,
      company: { ...response().company, job_count: 0, active_job_count: 0, recruitment_regions: [], locations: [] } })
    const { wrapper } = await mountPage()
    expect(wrapper.text()).toContain('当前暂无在招岗位')
    expect(wrapper.text()).toContain('关注后，新岗位发布时将及时提醒你。')
    expect(wrapper.text()).not.toContain('历史岗位和来源记录不会被删除')
  })

  it('supports follow and unfollow without exposing an admin control', async () => {
    const { wrapper } = await mountPage()
    await wrapper.get('.watch-button').trigger('click')
    await flushPromises()
    expect(jobsApi.setCompanyWatch).toHaveBeenCalledWith('co_public', true)
    expect(wrapper.find('select').exists()).toBe(false)
  })

  it('provides a clear return control to the company catalog', async () => {
    const { wrapper } = await mountPage()
    expect(wrapper.get('.back-link').text()).toContain('返回公司库')
    // 返回控件保留浏览器历史语义（有历史则 back），不再是固定 href 链接。
    expect(wrapper.get('.back-link').element.tagName).toBe('BUTTON')
  })
})
