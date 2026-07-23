import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import AccountPage from './AccountPage.vue'

describe('personal account center', () => {
  it('shows account actions, membership pricing and a non-charging test checkout', async () => {
    const wrapper = mount(AccountPage, {
      global: { stubs: { RouterLink: { template: '<a><slot /></a>' }, Teleport: true } },
    })
    expect(wrapper.text()).toContain('个人中心')
    expect(wrapper.text()).toContain('求职画像')
    expect(wrapper.text()).toContain('简历中心')
    expect(wrapper.text()).toContain('¥6.9')
    expect(wrapper.text()).toContain('¥19.9')
    expect(wrapper.text()).toContain('¥49.9')
    await wrapper.get('.plans article button').trigger('click')
    expect(wrapper.text()).toContain('不会真实扣款')
    expect(wrapper.get('.pay').attributes('disabled')).toBeDefined()
  })
})
