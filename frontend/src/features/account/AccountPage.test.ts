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
    expect(wrapper.text()).toContain('JobRadar VIP')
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

  it('shows the beta VIP page without pricing or checkout controls', async () => {
    const wrapper = mount(AccountMembershipPage, {
      global: { stubs: { Teleport: true } },
    })

    expect(wrapper.text()).toContain('JobRadar VIP')
    expect(wrapper.text()).toContain('Beta 期间部分高级权益限时开放')
    expect(wrapper.text()).toContain('正式会员服务将在后续版本上线')
    expect(wrapper.text()).toContain('AI岗位深度匹配')
    expect(wrapper.text()).toContain('AI面试准备')
    expect(wrapper.text()).not.toMatch(/¥|购买|支付|订单/)
  })
})
