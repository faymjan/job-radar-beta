<script setup lang="ts">
import { computed, ref } from 'vue'
import { ChevronDown, Crown, LogOut, Settings, ShieldCheck, UserRoundCog } from 'lucide-vue-next'
import { endSession, getSessionRole, isVipSession, useSession } from '../../api/client'

const open = ref(false)
const isAdmin = ['admin', 'superadmin'].includes(getSessionRole())
const isVip = isVipSession()
const session = useSession()
const displayName = computed(() => session.displayName || '我的账户')
const signOut = () => endSession(false)
const switchAccount = () => endSession(true)
</script>

<template>
  <div class="account">
    <button type="button" data-testid="account-menu-trigger" :aria-label="`账户菜单：${displayName}`" :aria-expanded="open" aria-controls="account-popover" @click="open = !open">
      <span class="account-avatar" aria-hidden="true">{{ displayName.slice(0, 1) }}</span>
      <span class="account-name">{{ displayName }}</span>
      <span v-if="isVip" class="tier">VIP</span>
      <ChevronDown :size="16" />
    </button>
    <div v-if="open" id="account-popover" class="menu">
      <header>
        <strong>{{ displayName }}</strong>
        <small>{{ session.email }}</small>
        <span v-if="isAdmin"><ShieldCheck :size="14" />管理员</span>
        <span v-if="isVip"><Crown :size="14" />VIP 个性化匹配</span>
        <span v-else class="free">普通账号 · 基础功能</span>
      </header>
      <RouterLink data-testid="account-settings-link" to="/jobs-next/account/settings" @click="open = false"><Settings :size="16" />账号设置</RouterLink>
      <button type="button" data-testid="switch-account-button" @click="switchAccount"><UserRoundCog :size="16" />切换账号</button>
      <button type="button" data-testid="logout-button" @click="signOut"><LogOut :size="16" />退出登录</button>
    </div>
  </div>
</template>

<style scoped>
.account { position: relative; }
.account > button { min-height: 40px; max-width: 250px; display: flex; align-items: center; gap: 7px; padding: 0 10px 0 12px; border: 1px solid rgb(255 255 255 / 6%); border-radius: 8px; background: rgb(255 255 255 / 4%); color: var(--jr-nav-muted); transition: color var(--motion-fast), background var(--motion-fast), border-color var(--motion-fast); }
.account > button:hover,.account > button[aria-expanded='true']{border-color:var(--jr-nav-border);background:rgb(255 255 255 / 9%);color:var(--jr-nav-text)}
.account-avatar{display:none}
.account-name { overflow: hidden; color:var(--jr-nav-text);font-weight:700;text-overflow: ellipsis; white-space: nowrap; }
.tier { padding: 2px 5px; border-radius: 4px; background: color-mix(in srgb,var(--jr-brand) 78%,white); color: #123c3a; font-size: 9px; font-weight: 900; letter-spacing: .06em; }
.menu { position: absolute; z-index: 60; right: 0; top: 48px; width: 230px; padding: 7px; background: var(--surface); border: 1px solid var(--border); border-radius: 9px; box-shadow: var(--shadow); }
.menu header { display: grid; gap: 5px; padding: 10px 9px 12px; border-bottom: 1px solid var(--border); }
.menu header strong { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--text-primary); }
.menu header small { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--text-muted); font-size: 10px; }
.menu header span { display: flex; align-items: center; gap: 5px; color: var(--violet); font-size: 11px; font-weight: 700; }
.menu header span.free { color: var(--text-muted); }
.menu a, .menu > button { min-height: 44px; display: flex; align-items: center; gap: 8px; width: 100%; padding: 8px 9px; border: 0; background: transparent; color: var(--text-primary); text-decoration: none; text-align: left; border-radius: 6px; }
.menu a:hover, .menu > button:hover { background: var(--surface-subtle); }
@media(max-width:768px){.account-name,.tier{display:none}.account>button{width:40px;padding:0;justify-content:center}.account-avatar{width:28px;height:28px;display:grid;place-items:center;border-radius:7px;background:var(--primary-soft);color:var(--primary);font-size:10px;font-weight:900}.account>button>svg{display:none}.menu{position:fixed;top:54px;right:8px;width:min(280px,calc(100vw - 16px))}}
</style>
