<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { Check, Database, Download, FileKey, ShieldAlert, Trash2 } from 'lucide-vue-next'
import { ApiError, getSessionRole } from '../../api/client'
import {
  deleteAccount,
  getAccountExport,
  getAccountPrivacy,
  saveAccountPrivacy,
} from '../../api/account'
import type { AccountAuthorization } from '../../types'

const loading = ref(true)
const saving = ref(false)
const exporting = ref(false)
const deleting = ref(false)
const message = ref('')
const error = ref('')
const authorizations = ref<AccountAuthorization[]>([])
const isSuperadmin = getSessionRole() === 'superadmin'
const preferences = reactive({ recommendationLearning: true, usageAnalytics: false })
const deletion = reactive({ password: '', confirmation: '' })

onMounted(async () => {
  try {
    const response = await getAccountPrivacy()
    Object.assign(preferences, response.preferences)
    authorizations.value = response.authorizations
  } catch (cause) {
    error.value = cause instanceof ApiError ? cause.message : '隐私设置载入失败'
  } finally {
    loading.value = false
  }
})

const savePrivacy = async () => {
  saving.value = true
  message.value = ''
  error.value = ''
  try {
    const response = await saveAccountPrivacy(preferences)
    Object.assign(preferences, response.preferences)
    message.value = '隐私设置已保存'
  } catch (cause) {
    error.value = cause instanceof ApiError ? cause.message : '隐私设置保存失败'
  } finally {
    saving.value = false
  }
}

const exportData = async () => {
  exporting.value = true
  error.value = ''
  try {
    const response = await getAccountExport()
    const blob = new Blob([JSON.stringify(response.export, null, 2)], { type: 'application/json;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = `suoxiangyouxin-account-${new Date().toISOString().slice(0, 10)}.json`
    anchor.click()
    URL.revokeObjectURL(url)
    message.value = '数据文件已生成'
  } catch (cause) {
    error.value = cause instanceof ApiError ? cause.message : '数据导出失败'
  } finally {
    exporting.value = false
  }
}

const removeAccount = async () => {
  if (deletion.confirmation !== '注销账号') {
    error.value = '请输入“注销账号”确认操作'
    return
  }
  deleting.value = true
  error.value = ''
  try {
    await deleteAccount(deletion.password)
    location.href = '/login'
  } catch (cause) {
    error.value = cause instanceof ApiError ? cause.message : '账号注销失败'
  } finally {
    deleting.value = false
  }
}
</script>

<template>
  <main class="account-settings-page">
    <header class="account-settings-head">
      <span class="head-icon ink"><Database :size="21" /></span>
      <div><h1>数据与隐私</h1><p>数据导出、授权记录、隐私设置与账号注销</p></div>
      <small>个人数据</small>
    </header>

    <div v-if="loading" class="account-loading">正在载入隐私设置...</div>
    <div v-else class="account-settings-stack">
      <section class="account-settings-section">
        <header><div><h2>隐私设置</h2><p>非必要数据使用可随时调整</p></div><FileKey :size="18" /></header>
        <div class="account-settings-body">
          <div class="account-setting-row">
            <span><strong>使用求职结果反馈持续学习</strong><small>关闭后，未成功、兴趣较低等反馈不再参与后续岗位排序</small></span>
            <label class="account-switch" aria-label="使用求职结果反馈持续学习">
              <input v-model="preferences.recommendationLearning" type="checkbox">
              <i aria-hidden="true" />
            </label>
          </div>
        </div>
        <form class="account-form" @submit.prevent="savePrivacy">
          <footer>
            <span v-if="message"><Check :size="14" />{{ message }}</span>
            <span v-else-if="error" class="error">{{ error }}</span>
            <button class="account-primary" type="submit" :disabled="saving">{{ saving ? '保存中...' : '保存隐私设置' }}</button>
          </footer>
        </form>
      </section>

      <div class="account-settings-grid">
        <section class="account-settings-section">
          <header><div><h2>数据导出</h2><p>生成当前账号拥有的数据副本</p></div><Download :size="18" /></header>
          <div class="account-settings-body">
            <div class="account-setting-row">
              <span><strong>JSON 数据副本</strong><small>包含画像、简历、投递、公司监控、推荐偏好与提醒记录</small></span>
              <button class="account-secondary" type="button" :disabled="exporting" @click="exportData">
                <Download :size="15" />{{ exporting ? '生成中' : '导出数据' }}
              </button>
            </div>
          </div>
        </section>

        <section class="account-settings-section">
          <header><div><h2>授权记录</h2><p>{{ authorizations.length }} 项有效范围</p></div><FileKey :size="18" /></header>
          <div class="account-settings-body">
            <div v-for="item in authorizations" :key="item.id" class="account-setting-row">
              <span><strong>{{ item.name }}</strong><small>{{ item.scope }}</small></span>
              <span class="account-status">有效</span>
            </div>
          </div>
        </section>
      </div>

      <section class="account-settings-section account-danger-zone">
        <header><div><h2>注销账号</h2><p>删除个人求职数据并立即退出全部设备</p></div><ShieldAlert :size="18" /></header>
        <form class="account-form" @submit.prevent="removeAccount">
          <template v-if="!isSuperadmin">
            <label>当前密码<input v-model="deletion.password" class="field" type="password" autocomplete="current-password" required></label>
            <label>输入“注销账号”确认<input v-model="deletion.confirmation" class="field" type="text" autocomplete="off" required></label>
          </template>
          <div v-else class="account-notice"><ShieldAlert :size="18" /><p>超级管理员账号受保护，不能在个人中心自助注销。</p></div>
          <footer v-if="!isSuperadmin">
            <span v-if="error" class="error">{{ error }}</span>
            <button class="account-danger" type="submit" :disabled="deleting">
              <Trash2 :size="15" />{{ deleting ? '注销中...' : '永久注销账号' }}
            </button>
          </footer>
        </form>
      </section>
    </div>
  </main>
</template>

<style src="./account-settings.css"></style>
