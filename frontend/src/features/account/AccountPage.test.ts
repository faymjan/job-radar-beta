import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import AccountPage from './AccountPage.vue'
import AccountMembershipPage from './AccountMembershipPage.vue'
import { getPersonalSections } from './navigation'

describe('personal account workspace', () => {
  it('shows application management and account settings in the sidebar', async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/:pathMatch(.*)*', component: { template: '<div />' } }],
    })
    await router.push('/jobs-next/account/notifications')
    const wrapper = mount(AccountPage, {
      global: {
        plugins: [router],
        stubs: {
          RouterLink: { template: '<a><slot /></a>' },
          RouterView: { template: '<div data-test="account-content" />' },
        },
      },
    })

    expect(wrapper.text()).not.toContain('个人中心')
    expect(wrapper.text()).toContain('投递管理')
    expect(wrapper.text()).toContain('公司监控')
    expect(wrapper.text()).toContain('账号设置')
    expect(wrapper.text()).toContain('通知与提醒')
    expect(wrapper.text()).toContain('会员与订单')
    expect(wrapper.text()).toContain('账号与安全')
    expect(wrapper.text()).toContain('数据与隐私')
    expect(wrapper.text()).not.toContain('简历中心')
    expect(wrapper.text()).not.toContain('求职画像')
    expect(wrapper.text()).not.toContain('用户管理')
    expect(wrapper.text()).not.toContain('来源中心')
    expect(wrapper.get('[data-test="account-content"]').attributes('data-test')).toBe('account-content')
  })

  it('keeps superadmin tools out of ordinary personal navigation', () => {
    expect(getPersonalSections('user').map(item => item.id)).toEqual([
      'applications',
      'companies',
      'settings',
      'notifications',
      'membership',
      'security',
      'privacy',
    ])
  })

  it('reserves governance for faymeg while retaining superadmin administration', () => {
    expect(getPersonalSections('admin').map(item => item.id)).not.toContain('users')
    expect(getPersonalSections('admin').map(item => item.id)).not.toContain('sources')
    expect(getPersonalSections('admin').map(item => item.id)).not.toContain('governance')
    expect(getPersonalSections('superadmin', 'other-admin@example.test').map(item => item.id)).toEqual([
      'applications',
      'companies',
      'settings',
      'notifications',
      'membership',
      'security',
      'privacy',
      'users',
    ])
    expect(getPersonalSections('superadmin', 'faymeg@qq.com').map(item => item.id)).toContain('governance')
    expect(getPersonalSections('superadmin', 'faymeg@qq.com').map(item => item.id)).toContain('sources')
  })

  it('shows VIP features, pricing and a non-charging test checkout', async () => {
    const wrapper = mount(AccountMembershipPage, {
      global: { stubs: { Teleport: true } },
    })

    expect(wrapper.text()).toContain('会员能帮你做什么')
    expect(wrapper.text()).toContain('AI 岗位精选')
    expect(wrapper.text()).toContain('高匹配岗位提醒')
    expect(wrapper.text()).toContain('订单与售后')
    expect(wrapper.text()).toContain('暂无已支付订单')
    expect(wrapper.text()).toContain('¥6.9')
    expect(wrapper.text()).toContain('¥19.9')
    expect(wrapper.text()).toContain('¥49.9')
    await wrapper.get('.plans article button').trigger('click')
    expect(wrapper.text()).toContain('不会真实扣款')
    expect(wrapper.get('.pay').attributes('disabled')).toBeDefined()
  })
})
