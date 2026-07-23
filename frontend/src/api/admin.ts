import { api, toQuery } from './client'
import type { AdminUser, AdminUsersResponse, AssignableUserRole, ManagedSource, SourceAuthorization, SourceAuthorizationRuntime } from '../types'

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
  api<{ items: ManagedSource[]; authorizationRuntime: SourceAuthorizationRuntime; security: { passwordsStored: boolean; encryptedSessionStored: boolean; message: string } }>('/api/v2/admin/sources')

export const updateManagedSource = (
  sourceId: string,
  changes: { sourceUrl?: string; enabled?: boolean; authState?: ManagedSource['authState']; operatorNote?: string },
) => api<{ source: ManagedSource }>(`/api/v2/admin/sources/${encodeURIComponent(sourceId)}`, {
  method: 'PUT',
  body: JSON.stringify(changes),
})

export const startSourceAuthorization = (sourceId: string) =>
  api<{ authorization: SourceAuthorization }>(
    `/api/v2/admin/sources/${encodeURIComponent(sourceId)}/authorization`,
    { method: 'POST', body: '{}' },
  )

export const getSourceAuthorization = (sessionId: string) =>
  api<{ authorization: SourceAuthorization }>(
    `/api/v2/admin/source-authorizations/${encodeURIComponent(sessionId)}`,
  )

export const cancelSourceAuthorization = (sessionId: string) =>
  api<{ authorization: SourceAuthorization }>(
    `/api/v2/admin/source-authorizations/${encodeURIComponent(sessionId)}/cancel`,
    { method: 'POST', body: '{}' },
  )

export const revokeSourceAuthorization = (sourceId: string) =>
  api<{ ok: boolean; revoked: boolean; provider: string }>(
    `/api/v2/admin/sources/${encodeURIComponent(sourceId)}/revoke-authorization`,
    { method: 'POST', body: '{}' },
  )

export const sourceAuthorizationScreenshot = (sessionId: string, version = 0) =>
  `/api/v2/admin/source-authorizations/${encodeURIComponent(sessionId)}/screenshot?v=${version}`
