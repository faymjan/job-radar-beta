<script setup lang="ts">
import { computed, type Component } from 'vue'
import {
  BellRing,
  BriefcaseBusiness,
  Building2,
  ClipboardCheck,
  Crown,
  Database,
  ShieldCheck,
  Settings,
  UserCog,
  Waypoints,
} from 'lucide-vue-next'
import {
  getSessionMembershipTier,
  getSessionRole,
  useSession,
} from '../../api/client'
import WorkspaceNavShell from '../../components/layout/WorkspaceNavShell.vue'
import type { WorkspaceNavGroup } from '../../components/layout/workspace-navigation'
import { getPersonalSections, type PersonalSectionId } from './navigation'

const session = useSession()
const displayName = computed(() => session.displayName || '我的账户')
const role = getSessionRole()
const tier = getSessionMembershipTier()
const isAdmin = computed(() => ['admin', 'superadmin'].includes(role))
const isVip = computed(() => tier === 'vip' || isAdmin.value)
const sectionIcons: Record<PersonalSectionId, Component> = {
  settings: Settings,
  applications: BriefcaseBusiness,
  companies: Building2,
  governance: ClipboardCheck,
  notifications: BellRing,
  membership: Crown,
  security: ShieldCheck,
  privacy: Database,
  users: UserCog,
  sources: Waypoints,
}
const tones: Record<PersonalSectionId, string> = {
  settings: 'teal',
  applications: 'orange',
  companies: 'teal',
  governance: 'warning',
  notifications: 'teal',
  membership: 'violet',
  security: 'warning',
  privacy: 'ink',
  users: 'warning',
  sources: 'success',
}
const groups: WorkspaceNavGroup[] = [{
  label: '个人菜单',
  items: getPersonalSections(role, session.email).map(item => ({
    ...item,
    icon: sectionIcons[item.id],
    tone: tones[item.id],
  })),
}]
const roleLabel = computed(() => {
  if (role === 'superadmin') return '超级管理员'
  if (role === 'admin') return '管理员'
  if (role === 'operator') return '运营人员'
  return '普通用户'
})
</script>

<template>
  <WorkspaceNavShell :groups="groups" navigation-label="个人中心导航" :show-group-labels="false">
    <RouterView />
    <template #footer>
      <div class="account-identity">
        <span class="avatar" aria-hidden="true">{{ displayName.slice(0, 1) }}</span>
        <span>
          <strong>{{ displayName }}</strong>
          <small>{{ session.email || '当前登录账户' }}</small>
        </span>
      </div>
      <div class="account-badges">
        <span><ShieldCheck :size="13" />{{ roleLabel }}</span>
        <span :class="{ vip: isVip }"><Crown :size="13" />{{ isVip ? 'VIP' : '普通会员' }}</span>
      </div>
    </template>
  </WorkspaceNavShell>
</template>

<style scoped>
.account-identity{display:grid;grid-template-columns:36px minmax(0,1fr);gap:9px;align-items:center}.avatar{width:36px;height:36px;display:grid;place-items:center;border-radius:8px;background:var(--surface);color:var(--primary);font-size:12px;font-weight:900;box-shadow:inset 0 0 0 1px var(--border)}
.account-identity>span:last-child{min-width:0;display:grid}.account-identity strong,.account-identity small{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.account-identity strong{font-size:10px}.account-identity small{margin-top:1px;color:var(--text-muted);font-size:8px}
.account-badges{display:flex;gap:5px;margin-top:10px}.account-badges span{min-height:24px;display:flex;align-items:center;gap:4px;padding:0 7px;border-radius:5px;background:var(--surface);color:var(--text-secondary);font-size:8px;font-weight:750;box-shadow:inset 0 0 0 1px var(--border)}.account-badges span.vip{background:var(--violet-soft);color:var(--violet);box-shadow:none}
</style>
