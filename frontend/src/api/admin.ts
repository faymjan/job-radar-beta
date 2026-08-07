import { api, toQuery } from './client'
import type { AdminUser, AdminUsersResponse, AssignableUserRole, CompanyMigrationState, CompanyPublicQualityResponse, CompanySourceAssetsResponse, CompanySourceMigration, CompanySourceMonitorResult, CompanySourceRegistryRow, CompanyVisibilityAudit, DataFusionDashboard, EnterpriseNaturePendingDetail, EnterpriseNaturePendingItem, ManagedSource, SourceAuthorization, SourceAuthorizationRuntime, SourceConsistencyAudit, SourceDiscoveryCandidate, SourceIngestionAudit, SourceMonitoringCoverage, SourceOrchestrationSummary, SourceOwnershipMigration } from '../types'

export const getAdminUsers = (params: { keyword?: string; page?: number; pageSize?: number } = {}) =>
  api<AdminUsersResponse>(`/api/v2/admin/users?${toQuery({ page: 1, pageSize: 30, ...params })}`)

export const getCompanyPublicQuality = (params: {
  status?: string
  reason?: string
  page?: number
  pageSize?: number
} = {}) => api<CompanyPublicQualityResponse>(
  `/api/v2/admin/company-public-quality?${toQuery({ page: 1, pageSize: 50, ...params })}`,
)

export const getEnterpriseNaturePending = () =>
  api<{ items: EnterpriseNaturePendingItem[]; total: number }>(
    '/api/v2/admin/enterprise-nature-pending',
  )

export const getEnterpriseNaturePendingDetail = (
  employerId: string,
  params: { page?: number; pageSize?: number } = {},
) => api<EnterpriseNaturePendingDetail>(
  `/api/v2/admin/enterprise-nature-pending/${encodeURIComponent(employerId)}?${toQuery({ page: 1, pageSize: 50, ...params })}`,
)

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
  api<{ items: ManagedSource[]; companySources: CompanySourceRegistryRow[]; sourceDiscovery: { pending: SourceDiscoveryCandidate[]; pendingCount: number; pendingCompanyCount: number; catalog: Array<{ type: string; label: string; mode: string }> }; consistencyAudit: SourceConsistencyAudit; companyVisibilityAudit: CompanyVisibilityAudit; ingestionAudit: SourceIngestionAudit; orchestrationSummary: SourceOrchestrationSummary; ownershipMigration: SourceOwnershipMigration; monitoringCoverage: SourceMonitoringCoverage; authorizationRuntime: SourceAuthorizationRuntime; security: { passwordsStored: boolean; encryptedSessionStored: boolean; message: string } }>('/api/v2/admin/sources')

export const transitionCompanySourceMigration = (
  company: CompanySourceMigration,
  action: 'shadow' | 'ready' | 'switch' | 'pause' | 'legacy' | 'rollback',
  options: {
    targetState?: Extract<CompanyMigrationState, 'LEGACY_ONLY' | 'FALLBACK_ACTIVE'>
    reason?: string
    confirmation?: string
  } = {},
) => api<{
  migration: CompanySourceMigration
  metrics: SourceOwnershipMigration['metrics']
  batch: SourceOwnershipMigration['batch']
}>(`/api/v2/admin/source-migrations/${encodeURIComponent(company.company_id)}/transition`, {
  method: 'POST',
  body: JSON.stringify({
    action,
    expectedVersion: company.state_version,
    ...options,
  }),
})

export const getCompanySourceAssets = (params: {
  keyword?: string
  status?: string
  page?: number
  pageSize?: number
} = {}) => api<CompanySourceAssetsResponse>(
  `/api/v2/admin/company-source-assets?${toQuery({ page: 1, pageSize: 100, ...params })}`,
)

export const monitorCompanySources = (options: {
  sourceIds?: string[]
  dueOnly?: boolean
  limit?: number
  workers?: number
  attempts?: number
  normalize?: boolean
} = {}) => api<{ result: CompanySourceMonitorResult }>('/api/v2/admin/company-sources/monitor', {
  method: 'POST',
  body: JSON.stringify({ workers: 4, attempts: 2, normalize: true, ...options }),
})

export const getCatalogConsistency = () =>
  api<SourceConsistencyAudit>('/api/v2/admin/catalog-consistency')

export const getDataFusionDashboard = () =>
  api<{ dashboard: DataFusionDashboard; scope: { mode: string; productionReadsChanged: boolean; sourceImportContinues: boolean; qualityDefault: string[]; message: string } }>('/api/v2/admin/data-fusion')

export const runCatalogConsistency = () =>
  api<SourceConsistencyAudit>('/api/v2/admin/catalog-consistency', { method: 'POST', body: '{}' })

export const runSourceDiscovery = () =>
  api<{ examined: number; seenUrls: number; coveredCompanies: number; newCandidates: number; byAdapter: Record<string, number>; assets: { total: number; current_assets: number; verified: number; ats_candidates: number; link_candidates: number; document_only: number; historical_preserved: number } }>('/api/v2/admin/source-discovery/run', { method: 'POST', body: '{}' })

export const reviewSourceDiscovery = (candidateId: string, decision: 'approved' | 'rejected' | 'duplicate') =>
  api<{ source: CompanySourceRegistryRow | SourceDiscoveryCandidate }>(
    `/api/v2/admin/source-discovery/${encodeURIComponent(candidateId)}`,
    { method: 'PUT', body: JSON.stringify({ decision }) },
  )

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

export const submitSourceAuthorizationInput = (
  sessionId: string,
  kind: 'phone' | 'sms_code',
  value: string,
) => api<{ authorization: SourceAuthorization }>(
  `/api/v2/admin/source-authorizations/${encodeURIComponent(sessionId)}/input`,
  { method: 'POST', body: JSON.stringify({ kind, value }) },
)

export const revokeSourceAuthorization = (sourceId: string) =>
  api<{ ok: boolean; revoked: boolean; provider: string }>(
    `/api/v2/admin/sources/${encodeURIComponent(sourceId)}/revoke-authorization`,
    { method: 'POST', body: '{}' },
  )

export const importManagedSourceExport = (sourceId: string, fileName: string, fileBase64: string) =>
  api<{ result: { sourceId: string; rows: number; new: number; changed: number; state: string; snapshotTag: string } }>(
    `/api/v2/admin/sources/${encodeURIComponent(sourceId)}/import`,
    { method: 'POST', body: JSON.stringify({ fileName, fileBase64 }) },
  )

export const capturePublicManagedSource = (sourceId: string) =>
  api<{ result: { ok: boolean; checked: number; imported: Array<{ sourceId: string; rows: number; new: number; changed: number; state: string }>; failed: Array<{ sourceId: string; error: string }> } }>(
    `/api/v2/admin/sources/${encodeURIComponent(sourceId)}/capture-public`,
    { method: 'POST', body: '{}' },
  )

export const sourceAuthorizationScreenshot = (sessionId: string, version = 0) =>
  `/api/v2/admin/source-authorizations/${encodeURIComponent(sessionId)}/screenshot?v=${version}`
