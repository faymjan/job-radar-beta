import { api, updateSessionIdentity } from './client'
import type {
  AccountPrivacyResponse,
  AccountSecurityResponse,
  PrivacyPreferences,
} from '../types'

export const getAccountSecurity = (signal?: AbortSignal) =>
  api<AccountSecurityResponse>('/api/v2/account/security', { signal })

export const updateAccountProfile = async (displayName: string) => {
  const response = await api<{ account: { email: string; displayName: string } }>('/api/v2/account/profile', {
    method: 'PUT',
    body: JSON.stringify({ displayName }),
  })
  updateSessionIdentity(response.account.displayName, response.account.email)
  return response.account
}

export const changeAccountPassword = (currentPassword: string, newPassword: string) =>
  api<{ ok: boolean }>('/api/v2/account/password', {
    method: 'PUT',
    body: JSON.stringify({ currentPassword, newPassword }),
  })

export const revokeAccountSession = (sessionId: string) =>
  api<{ ok: boolean }>(`/api/v2/account/sessions/${encodeURIComponent(sessionId)}`, {
    method: 'PUT',
    body: '{}',
  })

export const getAccountExport = (signal?: AbortSignal) =>
  api<{ export: Record<string, unknown> }>('/api/v2/account/export', { signal })

export const getAccountPrivacy = (signal?: AbortSignal) =>
  api<AccountPrivacyResponse>('/api/v2/account/privacy', { signal })

export const saveAccountPrivacy = (
  preferences: Pick<PrivacyPreferences, 'recommendationLearning' | 'usageAnalytics'>,
) =>
  api<{ preferences: PrivacyPreferences }>('/api/v2/account/privacy', {
    method: 'PUT',
    body: JSON.stringify(preferences),
  })
