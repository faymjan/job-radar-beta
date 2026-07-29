import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import { ApiError } from '../../api/client'
import ErrorState from './ErrorState.vue'

describe('job error states', () => {
  it('renders a VIP access explanation only for the foreign-enterprise lock code', () => {
    const wrapper = mount(ErrorState, { props: { error: new ApiError(403, 'foreign_enterprise_vip_required', 'locked') } })
    expect(wrapper.text()).toContain('外企岗位 · VIP 专享')
    expect(wrapper.text()).toContain('查看 VIP 方案')
    expect(wrapper.text()).toContain('继续浏览岗位')
    expect(wrapper.text()).not.toContain('岗位加载失败')
  })

  it.each([
    [new ApiError(403, 'admin_required', 'forbidden'), 'forbidden', '没有访问权限'],
    [new ApiError(401, 'authentication_required', 'login'), 'authentication_required', '请先登录'],
    [new ApiError(401, 'session_invalid', 'expired'), 'session_invalid', '登录会话已失效'],
    [new TypeError('network failed'), 'network', '网络连接异常'],
  ])('keeps non-VIP failure states distinct', (error, state, text) => {
    const wrapper = mount(ErrorState, { props: { error } })
    expect(wrapper.get('.state').attributes('data-state')).toBe(state)
    expect(wrapper.text()).toContain(text)
    expect(wrapper.text()).not.toContain('查看 VIP 方案')
  })
})
