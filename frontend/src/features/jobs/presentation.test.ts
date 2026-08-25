import { describe, expect, it } from 'vitest'
import { descriptionBlocks, displayCompanyName, displayEnterpriseNature, displayIndustry, displayJobLocation, displayPositionSummary, displayPositionTitle, displayPublicSubject, displayRecruitmentTarget, evidenceItems, positionFragments, recommendationGroupInfo } from './presentation'

describe('job presentation', () => {
  it('never returns a blank public core field', () => {
    const pending = {
      location: '', job_work_location_status: 'PENDING_REVIEW',
      industry: null, industry_status: 'UNRESOLVED',
      enterprise_nature: null, enterprise_nature_status: 'PENDING_REVIEW',
    }
    expect(displayJobLocation(pending)).toBe('工作地点待确认')
    expect(displayIndustry(pending)).toBe('所属行业待确认')
    expect(displayEnterpriseNature(pending)).toBe('企业性质待确认')
  })

  it('preserves confirmed public core values and rejects internal IDs', () => {
    const confirmed = {
      location: '上海', job_work_location_status: 'CONFIRMED',
      industry: '人工智能', industry_status: 'CONFIRMED',
      enterprise_nature: '民营企业', enterprise_nature_status: 'MANUAL_CONFIRMED',
    }
    expect(displayJobLocation(confirmed)).toBe('上海')
    expect(displayIndustry(confirmed)).toBe('人工智能')
    expect(displayEnterpriseNature(confirmed)).toBe('民营企业')
    expect(displayJobLocation({ ...confirmed, location: 'optLocation123' }))
      .toBe('工作地点待确认')
    expect(displayIndustry({ ...confirmed, industry: 'org_internal_industry' }))
      .toBe('所属行业待确认')
    expect(displayEnterpriseNature({
      enterprise_nature: 'co_internal_nature',
      enterprise_nature_status: 'MANUAL_CONFIRMED',
    })).toBe('企业性质待确认')
  })

  it('labels a collection without presenting the whole source row as one job title', () => {
    expect(displayPositionTitle({ job_id: '1', company: 'A', position: '产品经理，算法工程师', record_kind: 'collection' })).toBe('招聘岗位范围（待细分）')
    expect(positionFragments('产品经理，算法工程师；运营实习生')).toEqual(['产品经理', '算法工程师', '运营实习生'])
  })

  it('never renders "未公开/待补充" placeholders for missing public fields', () => {
    expect(displayPositionTitle({ job_id: '1', company: 'A', position: '具体岗位未公开', position_scope: '2027 届校园招聘' })).toBe('2027 届校园招聘')
    expect(displayPositionTitle({ job_id: '2', company: 'A', position: '详见官网', direction: '技术类' })).toBe('技术类')
    expect(displayPositionTitle({ job_id: '3', company: 'A', position: '' })).toBe('在招岗位')
    expect(displayPositionSummary({ job_id: '4', company: 'A', position: '详见官网' })).toBe('')
    expect(displayCompanyName({ company: '', position: '产品经理' })).toBe('')
  })

  it('turns matching evidence into short scan-friendly facts', () => {
    expect(evidenceItems('方向契合关键词: 人工智能、AI、海外产品')).toEqual(['人工智能', 'AI', '海外产品'])
  })

  it('uses the backend recommendation group as the visible filter label', () => {
    expect(recommendationGroupInfo({
      job_id: '1', company: 'A', position: '产品经理',
      match: { recommendation_group: 'insufficient_information', action_suggestion: '值得尝试' },
    })).toEqual({ text: '信息不足但可能适合', tone: 'insufficient-information' })
    expect(recommendationGroupInfo({
      job_id: '2', company: 'B', position: '研发工程师',
      match: { recommendation_group: 'worth_trying', action_suggestion: '待核验' },
    })).toEqual({ text: '值得尝试', tone: 'worth-trying' })
  })

  it('keeps company and position in separate display columns', () => {
    expect(displayCompanyName({ company: '货拉拉管培生GMT', position: '管培生' })).toBe('货拉拉')
    expect(displayCompanyName({ company: '拜耳', position: 'LEAP 管培生' })).toBe('拜耳')
  })

  it.each([
    'optDJ2ojo5', 'optS3C1FDp optU8OXTQL', 'co_1aa3fe2ab7514e388f',
    'org_8effbe1f73bde8e9ab9b', 'job_internal_1234',
    'op_opening1234', 'cj_canonical1234', 'srcjob_record1234',
    'opt_123', 'org_123', 'co_123', 'company_key', 'employer_entity_id',
    'source_record_id', 'opening_id', 'hash',
    '550e8400-e29b-41d4-a716-446655440000',
    '$550e8400-e29b-41d4-a716-446655440000',
    '4c2f1793e8a94ed39efc4a0d', 'recvkSwKdxNhDQ', 'tblA1B2C3D4E5',
  ])('rejects opaque subject identifier %s', value => {
    expect(displayPublicSubject(value, '主体待确认')).toBe('主体待确认')
  })

  it.each([
    'OPPO', '3M', 'IBM', 'AMD', 'SAP', 'SHEIN', '58同城', 'B站',
    'A.O.史密斯', 'Recruitment', 'AppLovin',
  ])('keeps legitimate short or English brand %s', value => {
    expect(displayPublicSubject(value, '主体待确认')).toBe(value)
  })

  it('uses explicit fallbacks for missing subjects', () => {
    expect(displayPublicSubject('', '来源主体待确认')).toBe('来源主体待确认')
    expect(displayCompanyName({ company: 'optDJ2ojo5', position: '产品经理' })).toBe('公司名称待确认')
    expect(displayPublicSubject('来源主体待确认', '岗位展示主体待确认')).toBe('岗位展示主体待确认')
    expect(displayPublicSubject('规范主体待确认', '规范主体待确认')).toBe('规范主体待确认')
    expect(displayPublicSubject('招聘组织待确认', '招聘组织待确认')).toBe('招聘组织待确认')
  })

  it('does not repeat industry or company nature underneath the job title', () => {
    expect(displayPositionSummary({ job_id: '1', company: 'A', position: '产品经理', direction: '互联网', industry: '互联网' })).toBe('')
    expect(displayPositionSummary({ job_id: '2', company: 'A', position: '产品经理', direction: 'AI 产品', industry: '互联网' })).toBe('AI 产品')
  })

  it('keeps source wording while separating responsibilities and requirements', () => {
    expect(descriptionBlocks('岗位职责：\n1. 负责产品规划；2. 推进上线\n任职要求：\n本科及以上')).toEqual([
      { title: '岗位职责', items: ['负责产品规划', '推进上线'] },
      { title: '任职要求', items: ['本科及以上'] },
    ])
  })

  it('does not mistake graduation years for numbered list items', () => {
    expect(descriptionBlocks('补充说明\n面向2025、2026届应届毕业生，专业不限。')).toEqual([
      { title: '', items: ['补充说明', '面向2025、2026届应届毕业生，专业不限。'] },
    ])
  })

  it('renders normalized multi-target values and never invents an unknown target', () => {
    expect(displayRecruitmentTarget({
      job_id: 'target', company: 'A', position: '工程师',
      accepts_fresh_graduates: true, accepts_past_graduates: true,
      recruitment_cohort_labels: ['FRESH_GRADUATE', 'PAST_GRADUATE', '2027_COHORT'],
    })).toBe('应届毕业生 / 往届毕业生 / 2027 届')
    expect(displayRecruitmentTarget({
      job_id: 'unknown', company: 'A', position: '工程师', qualification_status: 'UNCERTAIN',
    })).toBe('招聘对象待确认')
  })
})
