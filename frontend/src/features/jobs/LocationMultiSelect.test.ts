import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import LocationMultiSelect from './LocationMultiSelect.vue'

describe('LocationMultiSelect', () => {
  it('keeps cross-province selections and removes one city at a time', async () => {
    const wrapper = mount(LocationMultiSelect, { props: { modelValue: '上海,杭州' } })
    expect(wrapper.findAll('.selected-locations button').map(item => item.text())).toEqual([
      '上海', '杭州', '重置',
    ])
    await wrapper.get('button[aria-label="移除上海"]').trigger('click')
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['杭州'])
  })

  it('selects a city without discarding another province and supports reset', async () => {
    const wrapper = mount(LocationMultiSelect, { props: { modelValue: '上海' } })
    await wrapper.get('select').setValue('浙江省')
    const hangzhou = wrapper.findAll('.city-options label').find(item => item.text() === '杭州')
    expect(hangzhou).toBeDefined()
    await hangzhou!.get('input').setValue(true)
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['上海,杭州'])
    await wrapper.get('.selected-locations .reset').trigger('click')
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([''])
  })

  it('supports nationwide, remote and unrestricted choices', async () => {
    const wrapper = mount(LocationMultiSelect, { props: { modelValue: '' } })
    const special = wrapper.findAll('.special-locations button')
    await special[0].trigger('click')
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['全国'])
    await wrapper.setProps({ modelValue: '全国' })
    await special[1].trigger('click')
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['全国,远程'])
    await special[2].trigger('click')
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([''])
  })
})
