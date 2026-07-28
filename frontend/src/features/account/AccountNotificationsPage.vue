<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { BellRing, Check, Clock3, Mail, SlidersHorizontal } from 'lucide-vue-next'
import { ApiError, isVipSession } from '../../api/client'
import { getNotificationPreferences, saveNotificationPreferences } from '../../api/jobs'

const isVip = isVipSession()
const loading = ref(isVip)
const saving = ref(false)
const saved = ref('')
const error = ref('')
const form = reactive({
  emailEnabled: true,
  frequency: 'daily' as 'instant' | 'daily' | 'weekly',
  minScore: 75,
  quietStart: '22:00',
  quietEnd: '08:00',
  dailyRecommendationsEnabled: true,
})

onMounted(async () => {
  if (!isVip) return
  try {
    const { preferences } = await getNotificationPreferences()
    Object.assign(form, preferences)
  } catch (cause) {
    error.value = cause instanceof ApiError ? cause.message : '提醒设置载入失败'
  } finally {
    loading.value = false
  }
})

const submit = async () => {
  saving.value = true
  saved.value = ''
  error.value = ''
  try {
    const { preferences } = await saveNotificationPreferences(form)
    Object.assign(form, preferences)
    saved.value = '设置已保存'
  } catch (cause) {
    error.value = cause instanceof ApiError ? cause.message : '保存失败，请稍后重试'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <main class="account-settings-page">
    <header class="account-settings-head">
      <span class="head-icon"><BellRing :size="21" /></span>
      <div><h1>通知与提醒</h1><p>匹配岗位邮件、发送频率与免打扰时间</p></div>
      <small>{{ isVip ? 'VIP 邮件提醒' : '普通会员' }}</small>
    </header>

    <div v-if="loading" class="account-loading">正在载入提醒设置...</div>
    <template v-else>
      <div v-if="!isVip" class="account-notice">
        <BellRing :size="18" />
        <p>高匹配岗位邮件提醒属于 VIP 权益。当前设置保持只读，开通后可配置发送频率与免打扰时段。</p>
      </div>

      <form class="account-settings-stack" @submit.prevent="submit">
        <section class="account-settings-section">
          <header><div><h2>邮件提醒</h2><p>发送到当前注册邮箱</p></div><Mail :size="18" /></header>
          <div class="account-settings-body">
            <div class="account-setting-row">
              <span><strong>匹配岗位邮件</strong><small>仅发送达到匹配阈值且仍可投递的独立岗位</small></span>
              <label class="account-switch" aria-label="匹配岗位邮件">
                <input v-model="form.emailEnabled" type="checkbox" :disabled="!isVip">
                <i aria-hidden="true" />
              </label>
            </div>
            <div class="account-setting-row">
              <span><strong>发送频率</strong><small>选择提醒到达节奏</small></span>
              <div class="account-segments" aria-label="发送频率">
                <button v-for="item in [
                  { value: 'instant', label: '即时' },
                  { value: 'daily', label: '每日' },
                  { value: 'weekly', label: '每周' },
                ]" :key="item.value" type="button" :class="{ active: form.frequency === item.value }"
                  :disabled="!isVip" @click="form.frequency = item.value as typeof form.frequency">
                  {{ item.label }}
                </button>
              </div>
            </div>
            <div class="account-setting-row">
              <span><strong>最低匹配度</strong><small>当前阈值 {{ form.minScore }} 分</small></span>
              <label class="account-control-label">
                <span class="sr-only">最低匹配度</span>
                <input v-model.number="form.minScore" type="range" min="60" max="95" step="5" :disabled="!isVip">
              </label>
            </div>
          </div>
        </section>

        <section class="account-settings-section">
          <header><div><h2>站内每日推荐</h2><p>今日新增与全部适合岗位分开呈现</p></div><BellRing :size="18" /></header>
          <div class="account-settings-body">
            <div class="account-setting-row">
              <span><strong>每日推荐候选</strong><small>关闭后不生成“今日新增适合我”的站内候选；全部推荐仍可浏览</small></span>
              <label class="account-switch" aria-label="站内每日推荐">
                <input v-model="form.dailyRecommendationsEnabled" type="checkbox" :disabled="!isVip">
                <i aria-hidden="true" />
              </label>
            </div>
          </div>
        </section>

        <section class="account-settings-section">
          <header><div><h2>免打扰时间</h2><p>跨午夜时段会自动顺延到次日</p></div><Clock3 :size="18" /></header>
          <div class="account-settings-body">
            <div class="account-setting-row">
              <span><strong>静默时段</strong><small>静默期间生成的提醒会延后发送</small></span>
              <div class="account-inline-fields">
                <label class="account-control-label">开始
                  <input v-model="form.quietStart" class="field" type="time" :disabled="!isVip">
                </label>
                <span>至</span>
                <label class="account-control-label">结束
                  <input v-model="form.quietEnd" class="field" type="time" :disabled="!isVip">
                </label>
              </div>
            </div>
          </div>
        </section>

        <div class="account-form">
          <footer>
            <span v-if="saved"><Check :size="14" />{{ saved }}</span>
            <span v-else-if="error" class="error">{{ error }}</span>
            <button class="account-primary" type="submit" :disabled="!isVip || saving">
              <SlidersHorizontal :size="16" />{{ saving ? '保存中...' : '保存提醒设置' }}
            </button>
          </footer>
        </div>
      </form>
    </template>
  </main>
</template>

<style src="./account-settings.css"></style>
