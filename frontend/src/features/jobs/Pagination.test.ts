import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import Pagination from './Pagination.vue'

const props = {
  page: 2,
  pageSize: 40,
  total: 120,
  totalPages: 3,
}

describe('Pagination', () => {
  it('emits one-based page transitions and a bounded jump', async () => {
    const wrapper = mount(Pagination, { props })
    await wrapper.get('button:first-of-type').trigger('click')
    expect(wrapper.emitted('page')).toEqual([[1]])
    await wrapper.get('button:last-of-type').trigger('click')
    expect(wrapper.emitted('page')).toEqual([[1], [3]])

    const input = wrapper.get('input.jump')
    await input.setValue(99)
    await input.trigger('change')
    expect(wrapper.emitted('page')?.at(-1)).toEqual([3])
  })

  it('keeps the target page visible while a request is in flight and blocks duplicate navigation', async () => {
    const wrapper = mount(Pagination, { props: { ...props, loading: true, loadingPage: 3 } })
    expect(wrapper.attributes('aria-busy')).toBe('true')
    expect(wrapper.text()).toContain('正在加载第 3 页')
    expect(wrapper.text()).toContain('2 / 3')
    expect(wrapper.get('button:first-of-type').attributes('disabled')).toBeDefined()
    expect(wrapper.get('button:last-of-type').attributes('disabled')).toBeDefined()
    expect(wrapper.get('input.jump').attributes('disabled')).toBeDefined()

    await wrapper.get('button:first-of-type').trigger('click')
    expect(wrapper.emitted('page')).toBeUndefined()
  })
})
