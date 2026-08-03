import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import LocationMultiSelect from './LocationMultiSelect.vue'
import { splitLocations } from './locations'

describe('LocationMultiSelect', () => {
  it('uses one visible control and summarizes cross-province selections', () => {
    const wrapper = mount(LocationMultiSelect, { props: { modelValue: '上海,杭州' } })
    expect(wrapper.findAll('summary')).toHaveLength(1)
    expect(wrapper.get('summary').text()).toContain('上海、杭州')
    expect(wrapper.find('.selected-locations').exists()).toBe(false)
  })

  it('selects cities across provinces without discarding existing values', async () => {
    const wrapper = mount(LocationMultiSelect, { props: { modelValue: '上海' } })
    await wrapper.get('select').setValue('浙江省')
    const hangzhou = wrapper.findAll('.city-options label').find(item => item.text() === '杭州')
    expect(hangzhou).toBeDefined()
    await hangzhou!.get('input').setValue(true)
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['上海,杭州'])
  })

  it('can select a whole province and keep the selection in the shared token contract', async () => {
    const wrapper = mount(LocationMultiSelect, { props: { modelValue: '杭州,宁波,上海' } })
    await wrapper.get('select').setValue('浙江省')
    const provinceButton = wrapper.findAll('.special-locations button').find(item => item.text() === '全省')
    expect(provinceButton).toBeDefined()
    await provinceButton!.trigger('click')
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['上海,浙江省'])
    await wrapper.setProps({ modelValue: '浙江省' })
    await provinceButton!.trigger('click')
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([''])
  })

  it('switches from whole-province selection to explicit cities without duplicate tokens', async () => {
    const wrapper = mount(LocationMultiSelect, { props: { modelValue: '浙江省,上海' } })
    await wrapper.get('select').setValue('浙江省')
    const hangzhou = wrapper.findAll('.city-options label').find(item => item.text() === '杭州')
    expect(hangzhou).toBeDefined()
    await hangzhou!.get('input').setValue(true)
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['上海,杭州'])
  })

  it('allows city selection after cancelling a whole province and preserves other provinces', async () => {
    const wrapper = mount(LocationMultiSelect, { props: { modelValue: '广东省' } })
    await wrapper.get('select').setValue('浙江省')
    const provinceButton = wrapper.findAll('.special-locations button').find(item => item.text() === '全省')
    expect(provinceButton).toBeDefined()
    await provinceButton!.trigger('click')
    await wrapper.setProps({ modelValue: '广东省,浙江省' })
    await provinceButton!.trigger('click')
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['广东省'])
    await wrapper.setProps({ modelValue: '广东省' })
    const ningbo = wrapper.findAll('.city-options label').find(item => item.text() === '宁波')
    expect(ningbo).toBeDefined()
    await ningbo!.get('input').setValue(true)
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['广东省,宁波'])
  })

  it('keeps nationwide and remote inside the location popup and clears both', async () => {
    const wrapper = mount(LocationMultiSelect, {
      props: { modelValue: '', allowNationwide: true, allowRemote: true, remoteSelected: false },
    })
    const special = wrapper.findAll('.special-locations button')
    expect(special.map(button => button.text())).toEqual(['全国', '远程'])
    await special[0].trigger('click')
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['全国'])
    await special[1].trigger('click')
    expect(wrapper.emitted('update:remote')?.at(-1)).toEqual([true])
    await wrapper.setProps({ modelValue: '全国', remoteSelected: true })
    await wrapper.get('.picker-head button').trigger('click')
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([''])
    expect(wrapper.emitted('update:remote')?.at(-1)).toEqual([false])
  })

  it('normalizes Chinese whitespace-delimited regions without splitting English place names', () => {
    expect(splitLocations('上海, 北京 上海 杭州 深圳 成都 成都, New York')).toEqual([
      '上海', '北京', '杭州', '深圳', '成都', 'New York',
    ])
  })
})
