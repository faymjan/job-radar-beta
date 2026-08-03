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
})
