import { describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { bootstrapSession, getSessionDisplayName } from '../../api/client'
import AccountMenu from '../../components/layout/AccountMenu.vue'
import AccountSettingsPage from './AccountSettingsPage.vue'

const sessionResponse = () => new Response(JSON.stringify({
  csrfToken: 'csrf-account',
  user: {
    displayName: '原昵称',
    email: 'member@example.test',
    role: 'user',
    membershipTier: 'free',
  },
}), { status: 200 })

describe('account settings', () => {
  it('shows the real identity and refreshes all mounted account displays after saving', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(sessionResponse())
      .mockResolvedValueOnce(new Response(JSON.stringify({
        account: { displayName: '新昵称', email: 'member@example.test' },
      }), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    await bootstrapSession()

    const wrapper = mount({
      components: { AccountMenu, AccountSettingsPage },
      template: '<AccountMenu /><AccountSettingsPage />',
    })
    await wrapper.get('[data-testid="account-menu-trigger"]').trigger('click')
    expect(wrapper.text()).toContain('原昵称')
    expect(wrapper.text()).toContain('member@example.test')
    expect(wrapper.get('#account-email').attributes('readonly')).toBeDefined()

    await wrapper.get('#account-display-name').setValue(' 新昵称 ')
    await wrapper.get('form').trigger('submit')
    await vi.waitFor(() => expect(wrapper.text()).toContain('昵称已保存'))

    expect(getSessionDisplayName()).toBe('新昵称')
    expect(wrapper.get('[data-testid="account-menu-trigger"]').text()).toContain('新昵称')
    expect(fetchMock).toHaveBeenLastCalledWith('/api/v2/account/profile', expect.objectContaining({
      method: 'PUT',
      body: JSON.stringify({ displayName: '新昵称' }),
    }))
  })

  it('rejects an empty nickname without sending a request', async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(sessionResponse())
    vi.stubGlobal('fetch', fetchMock)
    await bootstrapSession()
    const wrapper = mount(AccountSettingsPage)

    await wrapper.get('#account-display-name').setValue('   ')
    await wrapper.get('form').trigger('submit')

    expect(wrapper.get('[role="alert"]').text()).toBe('昵称不能为空')
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('offers settings, switch account and logout without account deletion', async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(sessionResponse())
    vi.stubGlobal('fetch', fetchMock)
    await bootstrapSession()
    const wrapper = mount(AccountMenu)

    await wrapper.get('[data-testid="account-menu-trigger"]').trigger('click')

    expect(wrapper.get('[data-testid="account-settings-link"]').text()).toContain('账号设置')
    expect(wrapper.get('[data-testid="switch-account-button"]').text()).toContain('切换账号')
    expect(wrapper.get('[data-testid="logout-button"]').text()).toContain('退出登录')
    expect(wrapper.text()).not.toContain('注销账号')
    expect(wrapper.text()).not.toContain('删除账号')
  })
})
