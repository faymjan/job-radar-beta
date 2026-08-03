import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import RecruitmentTargetMultiSelect from './RecruitmentTargetMultiSelect.vue'

const options = [
  { value: 'student' as const, label: '在校生', count: 12 },
  { value: 'fresh' as const, label: '应届毕业生', count: 80 },
  { value: 'previous' as const, label: '往届毕业生', count: 9 },
  { value: 'unknown' as const, label: '招聘对象待确认', count: 30 },
]

describe('RecruitmentTargetMultiSelect', () => {
  it('uses API options and emits a stable comma-delimited OR selection', async () => {
    const wrapper = mount(RecruitmentTargetMultiSelect, { props: { modelValue: '', options } })
    expect(wrapper.findAll('.audience-options label').map(item => item.text())).toEqual([
      '在校生12', '应届毕业生80', '往届毕业生9', '招聘对象待确认30',
    ])
    await wrapper.get('input[value="fresh"]').setValue(true)
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['fresh'])
    await wrapper.setProps({ modelValue: 'fresh' })
    await wrapper.get('input[value="previous"]').setValue(true)
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['fresh,previous'])
    await wrapper.setProps({ modelValue: 'fresh,previous' })
    expect(wrapper.get('summary').text()).toContain('应届毕业生、往届毕业生')
  })

  it('clears all targets and has an explicit close action', async () => {
    const wrapper = mount(RecruitmentTargetMultiSelect, {
      props: { modelValue: 'student,fresh', options },
    })
    const details = wrapper.get('details')
    details.element.open = true
    await wrapper.get('.picker-actions button').trigger('click')
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([''])
    await wrapper.get('button[aria-label="关闭招聘对象选项"]').trigger('click')
    expect(details.element.open).toBe(false)
  })
})
