import { api, toQuery } from './client'
import type { AdminUser, AdminUsersResponse, AssignableUserRole, ManagedSource } from '../types'

export const getAdminUsers = (params: { keyword?: string; page?: number; pageSize?: number } = {}) =>
  api<AdminUsersResponse>(`/api/v2/admin/users?${toQuery({ page: 1, pageSize: 30, ...params })}`)

export const updateAdminUser = (
  userId: string,
  changes: {
    role?: AssignableUserRole
    accountStatus?: 'active' | 'disabled'
    grantDays?: number
    revokeVip?: boolean
    permanentVip?: boolean
  },
) => api<{ user: AdminUser }>(`/api/v2/admin/users/${encodeURIComponent(userId)}`, {
  method: 'PUT',
  body: JSON.stringify(changes),
})

export const getManagedSources = () =>
  api<{ items: ManagedSource[]; security: { credentialsStored: boolean; message: string } }>('/api/v2/admin/sources')

export const updateManagedSource = (
  sourceId: string,
  changes: { sourceUrl?: string; enabled?: boolean; authState?: ManagedSource['authState']; operatorNote?: string },
) => api<{ source: ManagedSource }>(`/api/v2/admin/sources/${encodeURIComponent(sourceId)}`, {
  method: 'PUT',
  body: JSON.stringify(changes),
})
