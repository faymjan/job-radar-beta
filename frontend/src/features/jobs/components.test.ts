import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import JobCard from './JobCard.vue'
import JobBrowseList from './JobBrowseList.vue'
import JobDetailPanel from './JobDetailPanel.vue'
import FilterSidebar from './FilterSidebar.vue'

describe('job components', () => {
  it('does not render raw empty optional values', () => {
    const wrapper = mount(JobCard, { props: { job: { job_id: 'j1', company: '3M', position: 'Engineer' }, selected: false } })
    expect(wrapper.text()).not.toContain('undefined')
    expect(wrapper.text()).not.toContain('null')
    // 公开核心字段使用明确 pending 文案，其他可选字段仍保持隐藏。
    expect(wrapper.text()).not.toContain('未公开')
    expect(wrapper.text()).not.toContain('未注明')
    expect(wrapper.find('.location-cell').text()).toContain('工作地点待确认')
    expect(wrapper.find('.company-facts').text()).toContain('所属行业待确认')
    expect(wrapper.find('.company-facts').text()).toContain('企业性质待确认')
    expect(wrapper.text()).toContain('岗位详情')
    expect(wrapper.find('.match').exists()).toBe(false)
  })

  it('keeps company and job title visually separate without exposing sources', () => {
    const wrapper = mount(JobCard, { props: { job: { job_id: 'j1', company: '示例公司', position: '产品经理', sources: ['internal-source'] }, selected: false } })
    expect(wrapper.find('.company-line').text()).toContain('示例公司')
    expect(wrapper.find('h3').text()).toBe('产品经理')
    expect(wrapper.text()).not.toContain('internal-source')
    expect(wrapper.text()).not.toContain('信息源')
  })

  it('shows English role and location translations on separate secondary lines', () => {
    const wrapper = mount(JobCard, {
      props: {
        job: {
          job_id: 'j-translated',
          company: 'Canonical',
          company_zh: 'Canonical（Ubuntu 母公司）',
          position: 'Senior Software Engineer, Backend',
          position_zh: '高级后端软件工程师',
          location: 'London, United Kingdom',
          location_zh: '伦敦 / 英国',
        },
        selected: false,
      },
    })
    expect(wrapper.find('.role-heading small').text()).toBe('高级后端软件工程师')
    expect(wrapper.find('.location-cell p').text()).toBe('伦敦 / 英国')
    expect(wrapper.text()).toContain('London, United Kingdom')
  })

  it('shows industry, company nature, batch and recruitment target as separate facts', () => {
    const wrapper = mount(JobCard, { props: { job: { job_id: 'j-facts', company: '示例集团', position: '产品经理', industry: '互联网', enterprise_nature: '民营企业', enterprise_nature_status: 'MANUAL_CONFIRMED', enterprise_nature_display: '民营企业', batch: '秋招', jiebie_years: [2027], accepts_fresh_graduates: true }, selected: false } })
    expect(wrapper.findAll('.company-facts span').map(item => item.text())).toEqual(['所属行业互联网', '企业性质民营企业'])
    expect(wrapper.text()).toContain('秋招')
    expect(wrapper.text()).toContain('应届毕业生')
    expect(wrapper.text()).toContain('2027 届')
  })

  it('shows only the release-approved filters with canonical company dimensions', () => {
    const wrapper = mount(FilterSidebar, { props: {
      modelValue: { page: 1, pageSize: 40 },
      options: { industries: ['互联网'], companyNatures: ['央国企'], enterpriseNatures: [{ value: '央企', label: '央企', count: 3 }, { value: '待确认', label: '待确认', count: 2 }], recruitingOrganizations: [{ value: 'org_1', label: '招聘中心', canonical_employer_id: 'co_1', canonical_employer_name: '示例集团', organization_type: 'CENTER', count: 1 }], batches: ['秋招'], recruitmentTargets: [2027], audienceOptions: [{ value: 'fresh', label: '应届毕业生', count: 10 }], deadlineStatuses: [], applicationStatuses: [], recordKinds: [], pageSizes: [20, 40] },
      isVip: true,
    } })
    for (const label of ['公司文本搜索', '规范公司主体', '招聘组织', '企业性质', '工作地点', '毕业届别', '招聘对象', '更新时间', '截止时间', '投递状态']) {
      expect(wrapper.text()).toContain(label)
    }
    for (const hidden of ['所属行业', '招聘批次', '薪资信息', '学历要求', '经验要求', '用工类型', '远程方式', '多岗位合集']) {
      expect(wrapper.text()).not.toContain(hidden)
    }
    expect(wrapper.text()).toContain('央企')
    expect(wrapper.text()).toContain('待确认')
    expect(wrapper.text()).toContain('招聘中心')
  })

  it('keeps display subject, recruiting organization, canonical employer, nature and source separate', () => {
    const job = {
      job_id: 'subject-layered', company: '来源原名', position: '记者',
      job_display_subject: '21世纪经济报道', recruiting_organization_name: '21世纪经济报道',
      canonical_employer_name: '南方财经', enterprise_nature_display: '事业单位',
      source_display_subject: '来源原名',
    }
    const card = mount(JobCard, { props: { job, selected: false } })
    const detail = mount(JobDetailPanel, { props: { loading: false, detail: { job } } })
    expect(card.find('.company-line strong').text()).toBe('21世纪经济报道')
    expect(card.text()).toContain('所属主体：南方财经')
    expect(card.text()).toContain('企业性质事业单位')
    expect(detail.text()).toContain('所属规范主体南方财经')
    expect(detail.text()).toContain('招聘组织21世纪经济报道')
    expect(detail.text()).toContain('岗位页面展示主体21世纪经济报道')
    expect(detail.text()).toContain('企业性质事业单位')
    expect(detail.text()).toContain('来源主体来源原名')
  })

  it('renders a disabled external action when URL is absent', () => {
    const wrapper = mount(JobDetailPanel, { props: { loading: false, detail: { job: { job_id: 'j1', company: '3M', position: 'Engineer' } } } })
    const disabled = wrapper.findAll('button').find(button => button.text().includes('暂无公开链接'))
    expect(disabled?.attributes('disabled')).toBeDefined()
  })

  it('shows an explicit pending recruitment target when evidence is insufficient', () => {
    const card = mount(JobCard, { props: {
      job: { job_id: 'pending-target', company: '本地科技', position: '产品经理', qualification_status: 'UNCERTAIN' },
      selected: false,
    } })
    const detail = mount(JobDetailPanel, { props: {
      loading: false,
      detail: { job: { job_id: 'pending-target', company: '本地科技', position: '产品经理', qualification_status: 'UNCERTAIN' } },
    } })
    expect(card.text()).toContain('招聘对象待确认')
    expect(detail.text()).toContain('招聘对象待确认')
  })

  it('shows a clear VIP boundary without exposing match data to a free account', () => {
    const wrapper = mount(JobDetailPanel, {
      props: {
        loading: false,
        isVip: false,
        detail: { job: { job_id: 'j-free', company: '示例公司', position: '产品经理' } },
      },
    })
    expect(wrapper.text()).toContain('个性化匹配为 VIP 功能')
    expect(wrapper.text()).toContain('普通账号仍可查看完整岗位库')
    expect(wrapper.find('.score-board').exists()).toBe(false)
  })

  it('keeps an ordinary job fully readable for a free account', () => {
    const wrapper = mount(JobDetailPanel, { props: {
      loading: false,
      isVip: false,
      detail: { job: { job_id: 'public', company: '本地科技', position: '产品经理', requirements: '岗位职责：负责公开产品规划', apply_url: 'https://public.example/apply' } },
    } })
    expect(wrapper.text()).toContain('负责公开产品规划')
    expect(wrapper.find('a[href="https://public.example/apply"]').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('外企岗位 · VIP 专享')
  })

  it('keeps a locked foreign job visible in the list with its public summary', () => {
    const wrapper = mount(JobBrowseList, { props: { jobs: [{
      job_id: 'foreign-summary', company: 'Verified Company', position: 'Engineer', location: '上海',
      last_change_at: '2026-07-29T10:00:00Z', basic_summary: '负责公开产品方向与跨团队协作。',
      enterprise_nature: 'FOREIGN_ENTERPRISE',
      content_access: { policyVersion: 'foreign-enterprise-access-v1', fullContent: false, reason: 'foreign_enterprise_vip_required' },
    }] } })
    for (const text of ['Engineer', 'Verified Company', '上海', '更新于 2026-07-29', '负责公开产品方向与跨团队协作。', '外企', 'VIP 专享']) {
      expect(wrapper.text()).toContain(text)
    }
    expect(wrapper.text()).toContain('查看 VIP 权益')
  })

  it('renders one restrained access boundary and no protected detail content', () => {
    const wrapper = mount(JobDetailPanel, { props: {
      loading: false,
      isVip: false,
      detail: { job: {
        job_id: 'foreign-locked', company: 'Verified Company', position: 'Engineer', location: '北京', basic_summary: '公开摘要',
        enterprise_nature: 'FOREIGN_ENTERPRISE',
        content_access: { policyVersion: 'foreign-enterprise-access-v1', fullContent: false, reason: 'foreign_enterprise_vip_required' },
        requirements: 'PROTECTED_DUTIES', apply_url: 'https://protected.example/apply', skills: ['PROTECTED_SKILL'],
      }, match: { decision_summary: 'PROTECTED_AI' } },
    } })
    expect(wrapper.text()).toContain('公开摘要')
    expect(wrapper.text()).toContain('外企岗位 · VIP 专享')
    expect(wrapper.findAll('.vip-access')).toHaveLength(1)
    expect(wrapper.html()).not.toContain('PROTECTED_')
    expect(wrapper.html()).not.toContain('protected.example')
  })

  it.each(['vip', 'admin', 'superadmin'])('shows complete foreign content for an entitled %s response', () => {
    const wrapper = mount(JobDetailPanel, { props: {
      loading: false,
      isVip: true,
      detail: { job: {
        job_id: 'foreign-full', company: 'Verified Company', position: 'Engineer',
        enterprise_nature: 'FOREIGN_ENTERPRISE',
        content_access: { policyVersion: 'foreign-enterprise-access-v1', fullContent: true },
        requirements: '岗位职责：负责完整产品交付', apply_url: 'https://official.example/apply',
      }, match: { overall_score: 91, decision_summary: '完整 AI 分析' } },
    } })
    expect(wrapper.text()).toContain('负责完整产品交付')
    expect(wrapper.text()).toContain('完整 AI 分析')
    expect(wrapper.find('a[href="https://official.example/apply"]').exists()).toBe(true)
    expect(wrapper.find('.vip-access').exists()).toBe(false)
  })

  it.each([
    ['UNKNOWN', 'International 海外集团', '新加坡', '出海业务'],
    [undefined, 'Global Example', 'London', '国际化产品'],
    ['PRIVATE_ENTERPRISE', '国际科技有限公司', '纽约', '海外运营'],
  ])('does not infer foreign access from names, locations, or directions', (enterpriseNature, company, location, direction) => {
    const wrapper = mount(JobDetailPanel, { props: { loading: false, detail: { job: {
      job_id: 'not-foreign', company, position: 'Engineer', location, direction, requirements: '公开职责',
      enterprise_nature: enterpriseNature,
      content_access: { policyVersion: 'foreign-enterprise-access-v1', fullContent: false, reason: 'foreign_enterprise_vip_required' },
    } } } })
    expect(wrapper.text()).toContain('公开职责')
    expect(wrapper.find('.vip-access').exists()).toBe(false)
    expect(wrapper.find('.foreign').exists()).toBe(false)
  })

  it('renders matching analysis for a VIP account when the API supplies it', () => {
    const wrapper = mount(JobDetailPanel, {
      props: {
        loading: false,
        isVip: true,
        detail: {
          job: { job_id: 'j-vip', company: '示例公司', position: 'AI 产品经理' },
          match: {
            overall_score: 88,
            action_suggestion: '优先投递',
            decision_summary: '优先投递：岗位方向精准命中，能力仍需补证。',
            next_actions: ['按岗位关键词定制简历后优先投递'],
            confidence_reasons: ['岗位职责不完整，当前结论仅用于初筛'],
            fit_dimensions: {
              direction: { score: 92, label: '精准命中' },
              capability: { score: 68, label: '仍需补证' },
              preference: { score: 82, label: '偏好契合' },
            },
            capability_evidence: { ai_inferred: ['方向契合:AI 产品', '岗位要求不足，能力判断置信度低'] },
          },
        },
      },
    })
    expect(wrapper.text()).toContain('88%')
    expect(wrapper.text()).toContain('优先投递')
    expect(wrapper.text()).toContain('岗位决策分析')
    expect(wrapper.text()).toContain('建议按这个顺序行动')
    expect(wrapper.text()).toContain('按岗位关键词定制简历后优先投递')
    expect(wrapper.find('.positive').text()).toContain('方向契合:AI 产品')
    expect(wrapper.find('.negative').text()).not.toContain('方向契合:AI 产品')
    expect(wrapper.find('.negative').text()).toContain('岗位要求不足')
    expect(wrapper.find('.vip-locked').exists()).toBe(false)
  })

  it('renders verified enriched job facts without inventing missing fields', () => {
    const wrapper = mount(JobDetailPanel, {
      props: {
        loading: false,
        detail: {
          job: {
            job_id: 'j-enriched',
            company: '示例科技',
            position: 'AI 产品经理',
            salary_text: 'CNY 200–300 DAY',
            education_text: '本科及以上',
            experience_text: '经验不限',
            employment_type: '实习',
            skills: ['产品规划', '数据分析'],
            requirements: '岗位职责：负责 AI 产品规划。',
          },
        },
      },
    })
    expect(wrapper.text()).toContain('CNY 200–300 DAY')
    expect(wrapper.text()).toContain('本科及以上')
    expect(wrapper.text()).toContain('产品规划')
    expect(wrapper.find('.description-group h4').text()).toBe('岗位职责')
    expect(wrapper.find('.description-group p').text()).toBe('负责 AI 产品规划。')
    expect(wrapper.text()).not.toContain('官网可能写了')
  })

  it('hides source metadata from normal detail views', () => {
    const wrapper = mount(JobDetailPanel, { props: { loading: false, detail: { job: { job_id: 'j1', company: '3M', position: 'Engineer', sources: ['internal-source'], requirements: '负责产品规划' } } } })
    expect(wrapper.text()).toContain('职位描述与任职要求')
    expect(wrapper.text()).not.toContain('internal-source')
    expect(wrapper.text()).not.toContain('来源归并')
  })

  it('never renders governance metadata or internal ids in the job detail for any role', () => {
    const wrapper = mount(JobDetailPanel, {
      props: {
        loading: false,
        detail: {
          job: {
            job_id: 'internal-job-id-99',
            company: '示例公司',
            position: '产品经理',
            sources: ['internal-source'],
            information_reason: 'mapping pending',
          },
        },
      },
    })
    expect(wrapper.text()).not.toContain('管理员数据治理信息')
    expect(wrapper.text()).not.toContain('岗位 ID')
    expect(wrapper.text()).not.toContain('internal-job-id-99')
    expect(wrapper.text()).not.toContain('mapping pending')
    expect(wrapper.text()).not.toContain('信息置信度')
  })

  it('shows at most one user-readable pending summary per job', () => {
    const wrapper = mount(JobCard, {
      props: {
        job: {
          job_id: 'j-pending',
          company: '示例公司',
          position: '产品经理',
          needs_information: true,
          qualification_unknown: true,
          status_unknown: true,
        },
        selected: false,
      },
    })
    expect(wrapper.findAll('.visibility-badges span')).toHaveLength(1)
    expect(wrapper.find('.visibility-badges').text()).toBe('部分信息待官方公开')
  })

  it('keeps internal collection governance copy out of the public job detail', () => {
    const wrapper = mount(JobDetailPanel, {
      props: {
        loading: false,
        detail: {
          job: {
            job_id: 'j2',
            company: '示例公司',
            position: '产品经理、算法工程师',
            record_kind: 'collection',
          },
        },
      },
    })
    expect(wrapper.text()).toContain('多岗位招聘合集')
    expect(wrapper.text()).not.toContain('当前按一条招聘信息展示')
    expect(wrapper.text()).not.toContain('数据治理')
  })

  it('shows only explicitly verified child openings as independent jobs', () => {
    const wrapper = mount(JobDetailPanel, {
      props: {
        loading: false,
        detail: {
          job: { job_id: 'j3', company: '示例公司', position: '产品经理、算法工程师', record_kind: 'collection' },
          verifiedOpenings: [{ opening_id: 'op1', parent_job_id: 'j3', company: '示例公司', position: '产品经理', review_status: 'verified' }],
        },
      },
    })
    expect(wrapper.text()).toContain('已核验独立岗位')
    expect(wrapper.text()).toContain('以下子岗位已经拆分和人工核验')
  })

  it('explains a VIP opening target without exposing its parent source record', () => {
    const wrapper = mount(JobDetailPanel, {
      props: {
        loading: false,
        isVip: true,
        detail: {
          job: {
            job_id: 'op-1',
            parent_job_id: 'private-parent-id',
            company: '示例公司',
            position: 'AI 产品经理',
            record_kind: 'atomic',
            recommendation_target: 'opening',
            opening_quality: 'source_extracted',
          },
        },
      },
    })
    expect(wrapper.text()).toContain('用我的简历匹配并优化这个岗位')
    expect(wrapper.text()).not.toContain('原招聘主题')
    expect(wrapper.text()).not.toContain('private-parent-id')
    expect(wrapper.text()).not.toContain('多岗位合集')
  })

  it('keeps browse results scannable without exposing internal sources or fake scores', () => {
    const wrapper = mount(JobBrowseList, {
      props: {
        jobs: [{
          job_id: 'j4',
          company: '示例科技',
          position: '产品经理',
          direction: 'AI 产品',
          location: '上海',
          sources: ['private-feed'],
        }],
      },
    })
    expect(wrapper.find('.company-row').text()).toContain('示例科技')
    expect(wrapper.find('h2').text()).toBe('产品经理')
    expect(wrapper.text()).toContain('AI 产品')
    expect(wrapper.text()).toContain('企业性质待确认')
    expect(wrapper.text()).not.toContain('private-feed')
    expect(wrapper.find('.score').exists()).toBe(false)
  })

  it('keeps the display subject, recruiting organization, canonical employer, and nature separate', () => {
    const wrapper = mount(JobBrowseList, {
      props: {
        jobs: [{
          job_id: 'j-south-finance',
          company: '来源记录主体',
          position: '记者',
          job_display_subject: '21世纪经济报道',
          recruiting_organization_name: '21世纪经济报道',
          canonical_employer_name: '南方财经',
          enterprise_nature_status: 'PENDING_REVIEW',
          enterprise_nature: null,
          enterprise_nature_display: '企业性质待确认',
        }],
      },
    })
    expect(wrapper.find('.company-copy strong').text()).toBe('21世纪经济报道')
    expect(wrapper.find('.subject-facts').text()).toContain('企业性质企业性质待确认')
    expect(wrapper.find('.subject-facts').text()).toContain('招聘组织21世纪经济报道')
    expect(wrapper.find('.subject-facts').text()).toContain('规范主体南方财经')
    expect(wrapper.find('.company-row').text()).not.toContain('来源记录主体')
  })

  it('compacts long recruitment regions without changing the underlying job', () => {
    const wrapper = mount(JobBrowseList, {
      props: {
        jobs: [{
          job_id: 'j-regions',
          company: '示例科技',
          position: '产品经理',
          location: '北京;上海;深圳;杭州;北京',
        }],
      },
    })
    expect(wrapper.find('.location-copy').text()).toBe('北京 · 上海 · 深圳 · 等 1 地')
    expect(wrapper.props('jobs')[0].location).toBe('北京;上海;深圳;杭州;北京')
  })

  it('uses a compact structured skeleton while job details are loading', () => {
    const wrapper = mount(JobDetailPanel, { props: { loading: true } })
    expect(wrapper.find('.detail-skeleton').exists()).toBe(true)
    expect(wrapper.find('.skeleton-title').exists()).toBe(true)
    expect(wrapper.findAll('.skeleton-pills i')).toHaveLength(3)
    expect(wrapper.text()).not.toContain('正在整理岗位详情')
  })

  it('renders an extracted opening as one independent job instead of its parent collection', () => {
    const wrapper = mount(JobBrowseList, {
      props: {
        jobs: [{
          job_id: 'opening-j5-product',
          parent_job_id: 'j5',
          company: '示例集团',
          position: '产品经理',
          record_kind: 'atomic',
          recommendation_target: 'opening',
          opening_quality: 'verified',
        }],
      },
    })
    expect(wrapper.find('h2').text()).toBe('产品经理')
    expect(wrapper.text()).not.toContain('算法工程师')
    expect(wrapper.find('.record').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('部分字段未公开')
  })

  it('keeps an unpublished recruitment record visible but disables job-level tracking', () => {
    const wrapper = mount(JobDetailPanel, {
      props: {
        loading: false,
        isVip: true,
        detail: { job: { job_id: 'j-unpublished', company: '示例企业', position: '具体岗位未公开', position_scope: '2027 届校园招聘', opening_quality: 'unpublished' } },
      },
    })
    expect(wrapper.text()).toContain('2027 届校园招聘')
    expect(wrapper.text()).not.toContain('未公开')
    expect(wrapper.text()).toContain('暂不支持投递跟踪')
    expect(wrapper.text()).toContain('这条招聘信息没有被删除')
    expect(wrapper.find('.resume-optimize').exists()).toBe(false)
    expect(wrapper.find('textarea').exists()).toBe(false)
  })
})
