<script setup lang="ts">
import { computed, ref } from 'vue'
import { CalendarPlus, Crown, Search, ShieldCheck, UserCog, UserRoundCheck, UserRoundX } from 'lucide-vue-next'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { getSessionRole } from '../../api/client'
import { getAdminUsers, updateAdminUser } from '../../api/admin'
import type { AdminUser, AssignableUserRole } from '../../types'
import ErrorState from '../../components/ui/ErrorState.vue'
import SkeletonList from '../jobs/SkeletonList.vue'
import { useUiStore } from '../../stores/ui'

const currentRole = getSessionRole()
const isAdmin = ['admin', 'superadmin'].includes(currentRole)
const isSuperadmin = currentRole === 'superadmin'
const keyword = ref('')
const page = ref(1)
const customDays = ref<Record<string, number>>({})
const ui = useUiStore()
const queryClient = useQueryClient()
const query = useQuery({
  queryKey: computed(() => ['admin-users', keyword.value, page.value]),
  queryFn: () => getAdminUsers({ keyword: keyword.value, page: page.value, pageSize: 30 }),
  enabled: isAdmin,
})
const mutation = useMutation({
  mutationFn: ({ userId, changes }: { userId: string; changes: Parameters<typeof updateAdminUser>[1] }) =>
    updateAdminUser(userId, changes),
  onSuccess: (_data, variables) => {
    queryClient.invalidateQueries({ queryKey: ['admin-users'] })
    const days = variables.changes.grantDays
    ui.toast(days ? `已发放并顺延 ${days} 天 VIP` : variables.changes.revokeVip ? 'VIP 权益已撤销' : '用户权限已更新')
  },
  onError: error => ui.toast(error instanceof Error ? error.message : '权限更新失败'),
})
const date = (value?: string | null) => value ? value.replace('T', ' ').slice(0, 16) : '永久 / 未设置到期'
const grant = (user: AdminUser, days: number) => mutation.mutate({ userId: user.userId, changes: { grantDays: days } })
const changeRole = (user: AdminUser, event: Event) => {
  if (!isSuperadmin || user.role === 'superadmin') return
  const value = (event.target as HTMLSelectElement).value as AssignableUserRole
  mutation.mutate({ userId: user.userId, changes: { role: value } })
}
const canModifyUser = (user: AdminUser) => user.role !== 'superadmin' && isSuperadmin
const canModifyStatus = (user: AdminUser) => user.role !== 'superadmin'
const changeStatus = (user: AdminUser) => {
  if (!canModifyStatus(user)) return
  mutation.mutate({
    userId: user.userId,
    changes: { accountStatus: user.accountStatus === 'active' ? 'disabled' : 'active' },
  })
}
const submitCustom = (user: AdminUser) => grant(user, Math.max(1, Math.min(customDays.value[user.userId] || 1, 3650)))
</script>

<template>
  <main class="users-page">
    <section v-if="!isAdmin" class="forbidden">
      <ShieldCheck :size="34" /><h1>仅管理员可访问</h1><p>用户权限和会员发放记录不向普通账号展示。</p>
    </section>
    <template v-else>
      <header class="page-head">
        <div><span>ADMIN · USERS</span><h1>用户与权限</h1><p>查看所有账号，分配角色，按天发放或顺延 VIP，全部操作记入审计日志。</p></div>
        <div class="summary"><UserCog /><strong>{{ query.data.value?.total || 0 }}</strong><span>个账号</span></div>
      </header>

      <section class="toolbar">
        <label><Search :size="18" /><span class="sr-only">搜索用户</span><input v-model="keyword" placeholder="搜索姓名、邮箱或用户ID" @change="page=1" /></label>
        <p><ShieldCheck :size="16" />不显示密码、简历正文或人物画像隐私内容</p>
      </section>

      <SkeletonList v-if="query.isPending.value" />
      <ErrorState v-else-if="query.isError.value" :error="query.error.value" @retry="query.refetch()" />
      <section v-else class="user-list" aria-label="用户权限列表">
        <article v-for="user in query.data.value?.items" :key="user.userId" :class="{ disabled: user.accountStatus === 'disabled' }">
          <div class="identity">
            <span class="avatar">{{ (user.displayName || user.email).slice(0, 1) }}</span>
            <div><strong>{{ user.displayName || '未设置姓名' }}</strong><small>{{ user.email }}</small><em>{{ user.userId }}</em></div>
          </div>
          <div class="facts">
            <span><b>{{ user.applicationCount }}</b>条投递</span>
            <span><b>{{ user.resumeCount }}</b>份简历</span>
            <span>最近活跃：{{ date(user.lastActiveAt) }}</span>
          </div>
          <div class="role-control">
            <label>账号角色
              <template v-if="user.role === 'superadmin'">
                <input type="text" value="超级管理员" disabled />
              </template>
              <select v-else :value="user.role" :disabled="mutation.isPending.value || !isSuperadmin" @change="changeRole(user, $event)">
                <option value="user">普通用户</option><option value="operator">运营人员</option><option value="admin">管理员</option>
              </select>
            </label>
            <button type="button" :class="['status', user.accountStatus]" :disabled="mutation.isPending.value || !canModifyStatus(user)" @click="changeStatus(user)">
              <UserRoundX v-if="user.accountStatus === 'active'" :size="16" /><UserRoundCheck v-else :size="16" />
              {{ user.accountStatus === 'active' ? '停用账号' : '恢复账号' }}
            </button>
          </div>
          <section class="membership">
            <header><span><Crown :size="16" />{{ user.membershipActive ? 'VIP 已生效' : '普通会员' }}</span><small>到期：{{ date(user.membershipExpiresAt) }}</small></header>
            <div class="quick-days">
              <button v-for="days in [7,30,90,365]" :key="days" type="button" :disabled="mutation.isPending.value" @click="grant(user, days)">+{{ days }}天</button>
              <button type="button" :disabled="mutation.isPending.value" @click="mutation.mutate({userId:user.userId,changes:{permanentVip:true}})">永久VIP</button>
            </div>
            <div class="custom">
              <CalendarPlus :size="16" /><input v-model.number="customDays[user.userId]" type="number" min="1" max="3650" placeholder="自定义天数" />
              <button type="button" :disabled="mutation.isPending.value" @click="submitCustom(user)">发放</button>
              <button v-if="user.membershipActive && user.role !== 'admin' && user.role !== 'superadmin'" type="button" class="revoke" :disabled="mutation.isPending.value" @click="mutation.mutate({userId:user.userId,changes:{revokeVip:true}})">撤销VIP</button>
            </div>
          </section>
        </article>
      </section>
      <nav v-if="(query.data.value?.totalPages || 1) > 1" class="pagination" aria-label="用户分页">
        <button :disabled="page<=1" @click="page--">上一页</button><span>{{ page }} / {{ query.data.value?.totalPages }}</span><button :disabled="page>=(query.data.value?.totalPages||1)" @click="page++">下一页</button>
      </nav>
    </template>
  </main>
</template>

<style scoped>
.users-page{width:min(1380px,100%);margin:auto;padding:22px 24px 90px}.page-head{display:flex;align-items:center;justify-content:space-between;gap:24px;padding:24px 26px;border:1px solid var(--border);border-radius:14px;background:linear-gradient(120deg,var(--primary-soft),var(--surface) 52%,var(--violet-soft));box-shadow:var(--shadow-sm)}.page-head span{color:var(--primary);font-size:10px;font-weight:900;letter-spacing:.12em}.page-head h1{margin:4px 0;font-size:26px}.page-head p{margin:0;color:var(--text-secondary);font-size:12px}.summary{min-width:130px;display:grid;grid-template-columns:auto auto;align-items:center;gap:2px 8px;padding:14px;border-radius:11px;background:color-mix(in srgb,var(--surface) 78%,transparent);color:var(--primary)}.summary svg{grid-row:1/3}.summary strong{font-size:25px}.summary span{color:var(--text-muted);letter-spacing:0}.toolbar{display:flex;align-items:center;justify-content:space-between;gap:16px;margin:14px 0;padding:12px 14px;border:1px solid var(--border);border-radius:11px;background:var(--surface)}.toolbar label{min-height:44px;flex:1;display:flex;align-items:center;gap:8px;padding:0 12px;border:1px solid var(--border);border-radius:8px}.toolbar input{width:100%;border:0;outline:0;background:transparent;color:var(--text-primary)}.toolbar p{display:flex;align-items:center;gap:6px;margin:0;color:var(--text-muted);font-size:10px}.user-list{display:grid;gap:10px}.user-list>article{display:grid;grid-template-columns:minmax(260px,1.2fr) minmax(220px,.8fr) minmax(210px,.7fr) minmax(380px,1.5fr);align-items:center;gap:16px;padding:16px;border:1px solid var(--border);border-left:4px solid var(--primary);border-radius:11px;background:var(--surface);box-shadow:var(--shadow-sm)}.user-list>article.disabled{opacity:.62;border-left-color:var(--danger)}.identity{display:flex;min-width:0;align-items:center;gap:11px}.avatar{width:42px;height:42px;display:grid;flex:0 0 auto;place-items:center;border-radius:11px;background:var(--primary-soft);color:var(--primary);font-weight:900}.identity div{display:grid;min-width:0}.identity strong,.identity small,.identity em{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.identity small{margin-top:3px;color:var(--text-secondary)}.identity em{margin-top:2px;color:var(--text-muted);font-size:9px;font-style:normal}.facts{display:grid;gap:4px;color:var(--text-muted);font-size:10px}.facts b{color:var(--text-primary);font-size:13px}.role-control{display:flex;align-items:end;gap:8px}.role-control label{display:grid;gap:5px;color:var(--text-muted);font-size:10px}.role-control select{height:40px;padding:0 30px 0 9px;border:1px solid var(--border);border-radius:7px;background:var(--surface-subtle);color:var(--text-primary)}button{min-height:40px;border:1px solid var(--border);border-radius:7px;background:var(--surface-subtle);color:var(--text-primary);font-weight:750}.status{display:flex;align-items:center;gap:5px;padding:0 9px;color:var(--danger)}.status.disabled{color:var(--success)}.membership{padding-left:16px;border-left:1px solid var(--border)}.membership header{display:flex;justify-content:space-between;gap:10px}.membership header span{display:flex;align-items:center;gap:5px;color:var(--violet);font-size:11px;font-weight:850}.membership header small{color:var(--text-muted);font-size:9px}.quick-days,.custom{display:flex;gap:5px;margin-top:8px}.quick-days button{flex:1;min-width:54px;padding:0 7px;color:var(--primary);font-size:10px}.custom{align-items:center}.custom svg{color:var(--text-muted)}.custom input{min-width:0;width:110px;height:40px;padding:0 8px;border:1px solid var(--border);border-radius:7px;background:var(--surface-subtle);color:var(--text-primary)}.custom button{padding:0 12px;background:var(--primary);color:var(--on-primary)}.custom .revoke{margin-left:auto;border-color:color-mix(in srgb,var(--danger) 35%,var(--border));background:var(--surface);color:var(--danger)}.pagination{display:flex;justify-content:center;align-items:center;gap:12px;margin-top:16px}.pagination button{padding:0 15px}.forbidden{display:grid;place-items:center;min-height:55vh;text-align:center;color:var(--text-secondary)}.forbidden h1{margin:10px 0 0}.forbidden p{margin:4px}.forbidden svg{color:var(--primary)}
@media(max-width:1180px){.user-list>article{grid-template-columns:1fr 1fr}.membership{padding:14px 0 0;border-left:0;border-top:1px solid var(--border);grid-column:1/-1}.toolbar{align-items:stretch;flex-direction:column}.toolbar p{padding-left:4px}}
@media(max-width:700px){.users-page{padding:12px 12px 86px}.page-head{align-items:flex-start;flex-direction:column;padding:19px}.summary{width:100%}.user-list>article{grid-template-columns:1fr}.membership{grid-column:auto}.role-control{align-items:stretch;flex-direction:column}.role-control select,.status{width:100%;justify-content:center}.quick-days{display:grid;grid-template-columns:repeat(3,1fr)}.custom{flex-wrap:wrap}.custom input{flex:1}.custom .revoke{margin-left:0}.toolbar p{align-items:flex-start}}
</style>
