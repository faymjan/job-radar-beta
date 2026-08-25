import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { readFileSync } from 'node:fs'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const jobsApi = vi.hoisted(() => ({ getCompany: vi.fn(), setCompanyWatch: vi.fn() }))
vi.mock('../../api/jobs', () => jobsApi)

import CompanyDetailPage from './CompanyDetailPage.vue'
import CompanyJobCard from './CompanyJobCard.vue'

const response = (overrides: Record<string, any> = {}) => {
  const {
    company: nestedCompany = {},
    items,
    page = 1,
    pageSize = 20,
    total = 1,
    totalPages = 1,
    recruitingOrganizations = [],
    ...companyOverrides
  } = overrides
  return {
  company: {
    company_key: 'co_public', company: '示例科技', industry: '', company_nature: '',
    public_job_count: 1, job_count: 1, active_job_count: 1, visible_job_count: 1, historical_job_count: 0,
    urgent_count: 0, locations: ['上海'], recruitment_regions: ['上海'], job_locations: ['上海'],
    company_location: '', location_type: '', official_sources: [], last_verified_at: '',
    summary_text: '目前有 1 个公开招聘岗位，招聘地区覆盖上海。',
    summary_source: 'verified_catalog_facts', summary_generated_by_ai: false,
    is_watched: false, ...companyOverrides, ...nestedCompany,
  },
  recruitingOrganizations,
  items: items || [{
    job_id: 'job-1', company: '示例科技', position: '产品经理', location: '上海',
    batch: '校招', jiebie_years: [2027], last_change_at: '2026-07-27T10:00:00Z',
    needs_information: true, qualification_unknown: true, status_unknown: true,
  }],
  page, pageSize, total, totalPages,
  }
}

async function mountPage(path = '/jobs-next/companies/co_public') {
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/jobs-next', component: { template: '<div>jobs</div>' } },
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
    expect(wrapper.find('.company-information').text()).toContain('所属行业待确认')
    expect(wrapper.find('.company-information').text()).toContain('企业性质待确认')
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
    expect(wrapper.text()).toContain('示例科技')
    expect(wrapper.text()).toContain('企业性质待确认')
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
      company: { ...response().company, public_job_count: 0, job_count: 0, active_job_count: 0, recruitment_regions: [], locations: [] } })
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

  it('renders recruiting organizations as children with exact job filter links', async () => {
    jobsApi.getCompany.mockResolvedValue({
      ...response({ canonical_employer_name: '南方财经', enterprise_nature_display: '事业单位' }),
      recruitingOrganizations: [{
        recruiting_organization_id: 'org_media', recruiting_organization_name: '21世纪经济报道',
        recruiting_organization_type: 'MEDIA', current_job_count: 1,
      }],
    })
    const { wrapper } = await mountPage()
    expect(wrapper.find('.recruiting-organizations').text()).toContain('21世纪经济报道')
    expect(wrapper.find('.recruiting-organizations').text()).toContain('1 个岗位')
    expect(wrapper.get('.organization-list a').attributes('href')).toContain('recruiting_organization_id=org_media')
    expect(wrapper.findAll('[data-testid="company-card"]')).toHaveLength(0)
  })

  it('shows a real pending-split state instead of a false zero count', async () => {
    jobsApi.getCompany.mockResolvedValue(response({
      recruitingOrganizations: [{
        recruiting_organization_id: 'org_pending', recruiting_organization_name: '研究院招聘中心',
        recruiting_organization_type: 'RESEARCH_INSTITUTE', current_job_count: 0,
        confirmed_assignment_count: 1, unresolved_assignment_count: 1,
        current_job_count_status: 'PENDING_SPLIT', current_job_count_display: '岗位数据整理中',
      }],
    }))
    const { wrapper } = await mountPage()
    const organization = wrapper.find('.organization-list')
    expect(organization.text()).toContain('岗位数据整理中')
    expect(organization.text()).not.toContain('0 个岗位')
  })

  it('uses public job IDs for sibling cards even when display groups are shared', async () => {
    const sharedGroup = {
      ...response().items[0],
      display_group_id: 'root-shared',
      job_id: 'opening-a',
      position: '系统工程师',
      position_scope: '系统工程师、后端工程师',
    }
    const secondOpening = {
      ...response().items[0],
      display_group_id: 'root-shared',
      job_id: 'opening-b',
      position: '后端工程师',
      position_scope: '系统工程师、后端工程师',
    }
    jobsApi.getCompany.mockResolvedValue(response({
      public_job_count: 2,
      job_count: 2,
      active_job_count: 2,
      visible_job_count: 2,
      summary_text: '目前有 2 个公开招聘岗位',
      items: [sharedGroup, secondOpening],
      total: 2,
      totalPages: 1,
    }))
    const { wrapper } = await mountPage()
    expect(wrapper.findAll('.company-job-card')).toHaveLength(2)
    expect(wrapper.findAll('h3').map(node => node.text())).toEqual(['系统工程师', '后端工程师'])
    expect(wrapper.find('a[href*="opening-a"]').exists()).toBe(true)
    expect(wrapper.find('a[href*="opening-b"]').exists()).toBe(true)
    expect(wrapper.findAllComponents(CompanyJobCard).map(card => card.vm.$.vnode.key)).toEqual(['opening-a', 'opening-b'])
  })

  it('keeps sibling content isolated when one opening updates or the list order changes', async () => {
    const jobs = [
      { ...response().items[0], job_id: 'opening-a', display_group_id: 'root-shared', position: '系统工程师' },
      { ...response().items[0], job_id: 'opening-b', display_group_id: 'root-shared', position: '后端工程师' },
    ]
    const wrapper = mount({
      components: { CompanyJobCard },
      data: () => ({ jobs }),
      template: '<div><CompanyJobCard v-for="job in jobs" :key="job.job_id" :job="job" /></div>',
    })
    expect(wrapper.findAll('h3').map(node => node.text())).toEqual(['系统工程师', '后端工程师'])
    await wrapper.setData({ jobs: [
      { ...jobs[0], position: '平台工程师' },
      jobs[1],
    ] })
    expect(wrapper.findAll('h3').map(node => node.text())).toEqual(['平台工程师', '后端工程师'])
    await wrapper.setData({ jobs: [jobs[1], { ...jobs[0], position: '平台工程师' }] })
    expect(wrapper.findAll('h3').map(node => node.text())).toEqual(['后端工程师', '平台工程师'])
    expect(wrapper.findAllComponents(CompanyJobCard).map(card => card.vm.$.vnode.key)).toEqual(['opening-b', 'opening-a'])
  })

  it('keeps same-root openings when a page append adds another job', async () => {
    const first = { ...response().items[0], job_id: 'opening-a', display_group_id: 'root-shared', position: '系统工程师' }
    const second = { ...response().items[0], job_id: 'opening-b', display_group_id: 'root-shared', position: '后端工程师' }
    const wrapper = mount({
      components: { CompanyJobCard },
      data: () => ({ jobs: [first] }),
      template: '<div><CompanyJobCard v-for="job in jobs" :key="job.job_id" :job="job" /></div>',
    })
    await wrapper.setData({ jobs: [first, second] })
    expect(wrapper.findAll('.company-job-card')).toHaveLength(2)
    expect(wrapper.findAll('h3').map(node => node.text())).toEqual(['系统工程师', '后端工程师'])
  })

  it('does not emit duplicate-key warnings for shared display groups', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    try {
      jobsApi.getCompany.mockResolvedValue(response({
        items: [
          { ...response().items[0], job_id: 'opening-a', display_group_id: 'root-shared', position: '系统工程师' },
          { ...response().items[0], job_id: 'opening-b', display_group_id: 'root-shared', position: '后端工程师' },
        ],
        total: 2,
        totalPages: 1,
      }))
      const { wrapper } = await mountPage()
      expect(wrapper.findAll('.company-job-card')).toHaveLength(2)
      expect(warn.mock.calls.flat().join(' ')).not.toMatch(/duplicate key/i)
    } finally {
      warn.mockRestore()
    }
  })

  it('locks the source contract to job_id and never falls back to display_group_id', () => {
    const source = readFileSync('src/features/companies/CompanyDetailPage.vue', 'utf8')
    expect(source).toContain(':key="job.job_id"')
    expect(source).not.toContain(':key="job.display_group_id || job.job_id"')
    expect(source).not.toContain(':key="job.display_group_id"')
  })

  it('does not retain a prior opening title when the company route changes', async () => {
    const first = response({ items: [{ ...response().items[0], job_id: 'opening-old', position: '旧岗位' }] })
    const second = response({ items: [{ ...response().items[0], job_id: 'opening-new', position: '新岗位' }] })
    jobsApi.getCompany.mockResolvedValueOnce(first).mockResolvedValueOnce(second)
    const { wrapper, router } = await mountPage('/jobs-next/companies/co_old')
    expect(wrapper.find('h3').text()).toBe('旧岗位')
    await router.push('/jobs-next/companies/co_new')
    await flushPromises()
    expect(wrapper.find('h3').text()).toBe('新岗位')
    expect(wrapper.text()).not.toContain('旧岗位')
  })

  it('renders distinct OPPO opening titles even when the root scope is shared', async () => {
    const positionScope = '应用开发工程师、后端工程师、系统工程师'
    jobsApi.getCompany.mockResolvedValue(response({
      items: [
        { ...response().items[0], job_id: 'op-oppo-app', position: '应用开发工程师', position_scope: positionScope },
        { ...response().items[0], job_id: 'op-oppo-backend', position: '后端工程师', position_scope: positionScope },
        { ...response().items[0], job_id: 'op-oppo-system', position: '系统工程师', position_scope: positionScope },
      ],
      total: 3,
      totalPages: 1,
      company: { ...response().company, public_job_count: 3, job_count: 3, active_job_count: 3, visible_job_count: 3,
        summary_text: '目前有 3 条公开招聘信息。' },
    }))
    const { wrapper } = await mountPage('/jobs-next/companies/co_oppo')
    expect(wrapper.findAll('.company-job-card h3').map(node => node.text())).toEqual([
      '应用开发工程师', '后端工程师', '系统工程师',
    ])
    expect(wrapper.findAll('.company-job-card h3').map(node => node.text())).not.toContain(positionScope)
    expect(wrapper.findAll('.company-job-card .job-footer a').map(link => link.attributes('href'))).toEqual([
      '/jobs-next/job/op-oppo-app',
      '/jobs-next/job/op-oppo-backend',
      '/jobs-next/job/op-oppo-system',
    ])
    expect(wrapper.find('.job-count').text()).toContain('3')
    expect(wrapper.find('.opportunity-total').text()).toContain('3')
    expect(wrapper.find('.company-description').text()).toContain('目前有 3 条公开招聘信息')
  })
})
