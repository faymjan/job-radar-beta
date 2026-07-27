import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { describe, expect, it, vi } from 'vitest'

const adminApi = vi.hoisted(() => ({ getCompanyPublicQuality: vi.fn() }))
vi.mock('../../api/admin', () => adminApi)
vi.mock('../../api/client', () => ({ getSessionRole: () => 'superadmin' }))

import CompanyGovernancePage from './CompanyGovernancePage.vue'

describe('company governance workspace', () => {
  it('keeps canonical identities and quality reasons in a dedicated superadmin view', async () => {
    adminApi.getCompanyPublicQuality.mockResolvedValue({
      items: [{
        employer_id: 'co_internal_123456789abc',
        company_key: 'co_internal_123456789abc',
        canonical_name: '$12345678-1234-1234-1234-123456789abc',
        original_name: '$12345678-1234-1234-1234-123456789abc',
        source_names: ['$12345678-1234-1234-1234-123456789abc'],
        country: '', province: '', city: '', employer_status: 'ACTIVE',
        mapping_status: 'MAPPED', entity_type: 'OTHER',
        public_quality_status: 'INVALID_PLACEHOLDER',
        public_quality_reasons: ['NAME_UUID', 'NAME_DOLLAR_PREFIX'],
        public_quality_rule_version: 'company-public-v2',
        public_quality_evidence: {}, public_quality_updated_at: '2026-07-27T12:00:00Z',
      }],
      page: 1, pageSize: 50, total: 9771, totalPages: 196,
      summary: {
        canonical_total: 9771, public_total: 9621, public_ready_total: 0,
        name_pending: 0, location_pending: 9621, name_and_location_pending: 0,
        invalid_placeholder: 138, identity_conflict: 12, disabled: 0,
        rule_version: 'company-public-v2', strict_public_gate: false,
      },
    })
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const wrapper = mount(CompanyGovernancePage, {
      global: { plugins: [[VueQueryPlugin, { queryClient }]] },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('9,771')
    expect(wrapper.text()).toContain('9,621')
    expect(wrapper.text()).toContain('无效占位实体')
    expect(wrapper.text()).toContain('$12345678-1234-1234-1234-123456789abc')
    expect(wrapper.text()).toContain('NAME_UUID')
    expect(wrapper.text()).toContain('co_internal_123456789abc')
  })
})
