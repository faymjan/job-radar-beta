<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { Check, KeyRound, LogOut, MonitorSmartphone, ShieldCheck } from 'lucide-vue-next'
import { ApiError } from '../../api/client'
import {
  changeAccountPassword,
  getAccountSecurity,
  revokeAccountSession,
} from '../../api/account'
import type { AccountSecurityResponse, AccountSession } from '../../types'

const loading = ref(true)
const data = ref<AccountSecurityResponse | null>(null)
const error = ref('')
const passwordMessage = ref('')
const passwordError = ref('')
const passwordSaving = ref(false)
const revoking = ref('')
const password = reactive({ current: '', next: '', confirm: '' })
const otherSessions = computed(() => data.value?.sessions.filter(item => !item.current) || [])
const roleLabel = computed(() => {
  const role = data.value?.account.role
  if (role === 'superadmin') return '超级管理员'
  if (role === 'admin') return '管理员'
  if (role === 'operator') return '运营人员'
  return '普通用户'
})

const formatTime = (value?: string | null) => {
  if (!value) return '暂无记录'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value.slice(0, 16).replace('T', ' ') : date.toLocaleString('zh-CN', { hour12: false })
}

const load = async () => {
  loading.value = true
  error.value = ''
  try {
    data.value = await getAccountSecurity()
  } catch (cause) {
    error.value = cause instanceof ApiError ? cause.message : '安全信息载入失败'
  } finally {
    loading.value = false
  }
}

onMounted(load)

const changePassword = async () => {
  passwordMessage.value = ''
  passwordError.value = ''
  if (password.next.length < 8) {
    passwordError.value = '新密码至少需要 8 个字符'
    return
  }
  if (password.next !== password.confirm) {
    passwordError.value = '两次输入的新密码不一致'
    return
  }
  passwordSaving.value = true
  try {
    await changeAccountPassword(password.current, password.next)
    password.current = ''
    password.next = ''
    password.confirm = ''
    passwordMessage.value = '密码已更新，其他设备已退出'
    await load()
  } catch (cause) {
    passwordError.value = cause instanceof ApiError ? cause.message : '密码修改失败'
  } finally {
    passwordSaving.value = false
  }
}

const revokeSession = async (session: AccountSession) => {
  revoking.value = session.sessionId
  error.value = ''
  try {
    await revokeAccountSession(session.sessionId)
    await load()
  } catch (cause) {
    error.value = cause instanceof ApiError ? cause.message : '设备退出失败'
  } finally {
    revoking.value = ''
  }
}
</script>

<template>
  <main class="account-settings-page">
    <header class="account-settings-head">
      <span class="head-icon warning"><ShieldCheck :size="21" /></span>
      <div><h1>账号与安全</h1><p>注册邮箱、密码与当前登录设备</p></div>
      <small>安全设置</small>
    </header>

    <div v-if="loading" class="account-loading">正在载入账号安全信息...</div>
    <div v-else-if="!data" class="account-notice"><ShieldCheck :size="18" /><p>{{ error }}</p></div>
    <div v-else class="account-settings-grid">
      <div class="account-settings-stack">
        <section class="account-settings-section">
          <header><div><h2>账号信息</h2><p>用于登录和接收账号通知</p></div><ShieldCheck :size="18" /></header>
          <div class="account-settings-body">
            <div class="account-setting-row"><span><strong>注册邮箱</strong><small>{{ data.account.email }}</small></span><span class="account-status">已绑定</span></div>
            <div class="account-setting-row"><span><strong>账号名称</strong><small>{{ data.account.displayName || '未设置' }}</small></span><span>{{ roleLabel }}</span></div>
            <div class="account-setting-row"><span><strong>注册时间</strong><small>{{ formatTime(data.account.createdAt) }}</small></span></div>
          </div>
        </section>

        <section class="account-settings-section">
          <header><div><h2>登录设备</h2><p>{{ data.sessions.length }} 个有效会话</p></div><MonitorSmartphone :size="18" /></header>
          <div class="account-settings-body">
            <div v-for="session in data.sessions" :key="session.sessionId" class="account-setting-row">
              <span><strong>{{ session.deviceName }}</strong><small>{{ session.ipAddress || 'IP 未记录' }} · 最近活跃 {{ formatTime(session.lastSeenAt) }}</small></span>
              <span v-if="session.current" class="account-status current">当前设备</span>
              <button v-else class="account-secondary" type="button" :disabled="revoking === session.sessionId" @click="revokeSession(session)">
                <LogOut :size="15" />{{ revoking === session.sessionId ? '退出中' : '退出设备' }}
              </button>
            </div>
            <div v-if="!otherSessions.length && data.sessions.length === 1" class="account-empty">
              <MonitorSmartphone :size="24" /><strong>只有当前设备在线</strong>
            </div>
          </div>
        </section>
      </div>

      <section class="account-settings-section">
        <header><div><h2>修改密码</h2><p>修改后保留当前设备登录</p></div><KeyRound :size="18" /></header>
        <form class="account-form" @submit.prevent="changePassword">
          <label>当前密码<input v-model="password.current" class="field" type="password" autocomplete="current-password" required></label>
          <label>新密码<input v-model="password.next" class="field" type="password" autocomplete="new-password" minlength="8" required></label>
          <label>确认新密码<input v-model="password.confirm" class="field" type="password" autocomplete="new-password" minlength="8" required></label>
          <footer>
            <span v-if="passwordMessage"><Check :size="14" />{{ passwordMessage }}</span>
            <span v-else-if="passwordError" class="error">{{ passwordError }}</span>
            <button class="account-primary" type="submit" :disabled="passwordSaving">
              <KeyRound :size="15" />{{ passwordSaving ? '更新中...' : '更新密码' }}
            </button>
          </footer>
        </form>
      </section>
    </div>
  </main>
</template>

<style src="./account-settings.css"></style>
