import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import ActiveFilterChips from './ActiveFilterChips.vue'

describe('ActiveFilterChips', () => {
  it('renders semantic removable chips for locations and remote state', async () => {
    const wrapper = mount(ActiveFilterChips, {
      props: { filters: { location: '上海,杭州', remote: 'true', audience: 'fresh,previous', page: 1, pageSize: 40 } },
    })
    expect(wrapper.text()).toContain('地点：上海')
    expect(wrapper.text()).toContain('地点：杭州')
    expect(wrapper.text()).toContain('地点：远程')
    expect(wrapper.text()).toContain('招聘对象：应届毕业生')
    expect(wrapper.text()).toContain('招聘对象：往届毕业生')
    await wrapper.get('button[aria-label="移除地点：上海"]').trigger('click')
    expect(wrapper.emitted('remove')?.at(-1)).toEqual(['location', '上海'])
    await wrapper.get('button[aria-label="移除招聘对象：应届毕业生"]').trigger('click')
    expect(wrapper.emitted('remove')?.at(-1)).toEqual(['audience', 'fresh'])
  })

  it('renders canonical subject filters and removes enterprise natures one value at a time', async () => {
    const wrapper = mount(ActiveFilterChips, {
      props: {
        filters: {
          canonical_employer_id: 'co_south', recruiting_organization_id: 'org_media',
          enterprise_nature: '央企,待确认', page: 1, pageSize: 40,
        },
        canonicalEmployerName: '南方财经',
        enterpriseNatureOptions: [
          { value: '央企', label: '央企', count: 10 },
          { value: '待确认', label: '待确认', count: 20 },
        ],
        recruitingOrganizationOptions: [{
          value: 'org_media', label: '21世纪数字传媒', canonical_employer_id: 'co_south',
          canonical_employer_name: '南方财经', organization_type: '媒体', count: 1,
        }],
      },
    })
    expect(wrapper.text()).toContain('规范公司：南方财经')
    expect(wrapper.text()).toContain('招聘组织：21世纪数字传媒')
    expect(wrapper.text()).toContain('企业性质：央企')
    expect(wrapper.text()).toContain('企业性质：待确认')
    await wrapper.get('button[aria-label="移除企业性质：央企"]').trigger('click')
    expect(wrapper.emitted('remove')?.at(-1)).toEqual(['enterprise_nature', '央企'])
  })

  it('does not expose an unresolved recruiting organization ID in the chip', () => {
    const wrapper = mount(ActiveFilterChips, {
      props: {
        filters: { recruiting_organization_id: 'org_8effbe1f73bde8e9ab9b', page: 1, pageSize: 12 },
        recruitingOrganizationOptions: [],
      },
    })
    expect(wrapper.text()).toContain('招聘组织：招聘组织待确认')
    expect(wrapper.text()).not.toContain('org_8effbe1f73bde8e9ab9b')
  })
})
