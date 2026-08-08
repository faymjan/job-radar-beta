export type AccountSectionId = 'settings' | 'notifications' | 'membership' | 'security' | 'privacy'
export type PersonalSectionId = 'applications' | 'companies' | AccountSectionId | 'governance' | 'users' | 'sources'

export type AccountSection = {
  id: AccountSectionId
  label: string
  description: string
  path: string
}

export const getAccountSections = (): AccountSection[] => [
  {
    id: 'settings',
    label: '账号设置',
    description: '昵称与登录邮箱',
    path: '/jobs-next/account/settings',
  },
  {
    id: 'notifications',
    label: '通知与提醒',
    description: '邮件、发送频率与免打扰',
    path: '/jobs-next/account/notifications',
  },
  {
    id: 'membership',
    label: 'JobRadar VIP',
    description: 'Beta 高级权益预览',
    path: '/jobs-next/account/membership',
  },
  {
    id: 'security',
    label: '账号与安全',
    description: '邮箱、密码与登录设备',
    path: '/jobs-next/account/security',
  },
  {
    id: 'privacy',
    label: '数据与隐私',
    description: '导出、授权与隐私偏好',
    path: '/jobs-next/account/privacy',
  },
]

export type PersonalSection = Omit<AccountSection, 'id'> & { id: PersonalSectionId }

export const getPersonalSections = (role = 'user', email = ''): PersonalSection[] => [
  {
    id: 'applications',
    label: '投递管理',
    description: '投递阶段、备注与进度',
    path: '/jobs-next/account/applications',
  },
  {
    id: 'companies',
    label: '公司监控',
    description: '关注公司与岗位更新',
    path: '/jobs-next/account/companies',
  },
  ...getAccountSections(),
  ...(role === 'superadmin' && email.trim().toLowerCase() === 'faymeg@qq.com' ? [
    {
      id: 'governance' as const,
      label: '公司治理',
      description: '企业性质待核实与来源证据',
      path: '/jobs-next/admin/company-governance',
    },
    {
      id: 'sources' as const,
      label: '来源中心',
      description: '数据接入、授权与健康状态',
      path: '/jobs-next/account/sources',
    },
  ] : []),
  ...(role === 'superadmin' ? [
    {
      id: 'users' as const,
      label: '用户管理',
      description: '账号、角色与会员权限',
      path: '/jobs-next/account/users',
    },
  ] : []),
]
