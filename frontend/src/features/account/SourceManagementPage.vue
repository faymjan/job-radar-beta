<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref } from 'vue'
import {
  CheckCircle2,
  CircleAlert,
  CloudCog,
  KeyRound,
  LoaderCircle,
  QrCode,
  RefreshCw,
  Save,
  ShieldCheck,
  ShieldOff,
  X,
} from 'lucide-vue-next'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { getSessionRole } from '../../api/client'
import {
  cancelSourceAuthorization,
  getManagedSources,
  getSourceAuthorization,
  revokeSourceAuthorization,
  sourceAuthorizationScreenshot,
  startSourceAuthorization,
  updateManagedSource,
} from '../../api/admin'
import type { ManagedSource, SourceAuthorization } from '../../types'
import ErrorState from '../../components/ui/ErrorState.vue'
import SkeletonList from '../jobs/SkeletonList.vue'
import { useUiStore } from '../../stores/ui'

const isSuperadmin = getSessionRole() === 'superadmin'
const drafts = reactive<Record<string, {
  sourceUrl: string
  operatorNote: string
  authState: ManagedSource['authState']
  enabled: boolean
}>>({})
const ui = useUiStore()
const queryClient = useQueryClient()
const query = useQuery({
  queryKey: ['managed-sources'],
  queryFn: getManagedSources,
  enabled: isSuperadmin,
})
const activeAuthorization = ref<SourceAuthorization | null>(null)
const screenshotVersion = ref(0)
let pollTimer: number | undefined

const draft = (source: ManagedSource) => drafts[source.sourceId] || (
  drafts[source.sourceId] = {
    sourceUrl: source.sourceUrl,
    operatorNote: source.operatorNote,
    authState: source.authState,
    enabled: source.enabled,
  }
)

const groups = computed(() => {
  const items = query.data.value?.items.filter((item) => item.requiresLogin) || []
  const grouped = new Map<string, ManagedSource[]>()
  for (const source of items) {
    grouped.set(source.provider, [...(grouped.get(source.provider) || []), source])
  }
  return [...grouped.entries()].map(([provider, sources]) => ({ provider, sources }))
})

const directSources = computed(() =>
  query.data.value?.items.filter((item) => !item.requiresLogin) || [])
const needsAction = computed(() =>
  query.data.value?.items.filter((item) =>
    item.providerCredentialState === 'reauth_required'
    || item.authState === 'reauth_required'
    || item.state === 'error',
  ).length || 0)

const providerLabel = (provider: string) => ({
  wps: 'WPS 金山文档',
  tencent_docs: '腾讯文档',
  feishu: '飞书云文档',
}[provider] || provider)

const stateLabel = (source: ManagedSource) => {
  if (source.providerCredentialState === 'healthy') return '云端授权有效'
  if (source.providerCredentialState === 'reauth_required') return '需要重新授权'
  if (source.providerCredentialState === 'revoked') return '授权已撤销'
  if (source.authState === 'reauth_required') return '需要重新授权'
  if (source.state === 'live_ok') return '快照同步正常'
  if (source.state === 'error') return '采集异常'
  if (source.state === 'unavailable') return '等待授权'
  return '尚未运行'
}

const formatTime = (value?: string | null) =>
  value?.slice(0, 16).replace('T', ' ') || '暂无'

const saveMutation = useMutation({
  mutationFn: (source: ManagedSource) => updateManagedSource(source.sourceId, draft(source)),
  onSuccess: () => {
    queryClient.invalidateQueries({ queryKey: ['managed-sources'] })
    ui.toast('来源设置已保存并写入审计日志')
  },
  onError: (error) => ui.toast(error instanceof Error ? error.message : '保存失败'),
})

const stopPolling = () => {
  if (pollTimer) window.clearTimeout(pollTimer)
  pollTimer = undefined
}

const pollAuthorization = async () => {
  const current = activeAuthorization.value
  if (!current || !['starting', 'awaiting_scan'].includes(current.status)) return
  try {
    const response = await getSourceAuthorization(current.sessionId)
    activeAuthorization.value = response.authorization
    screenshotVersion.value = Date.now()
    if (response.authorization.status === 'authorized') {
      stopPolling()
      await queryClient.invalidateQueries({ queryKey: ['managed-sources'] })
      ui.toast(`${providerLabel(response.authorization.provider)}授权成功，服务器将继续验证 8 个来源`)
      return
    }
    if (['failed', 'expired', 'cancelled'].includes(response.authorization.status)) {
      stopPolling()
      await queryClient.invalidateQueries({ queryKey: ['managed-sources'] })
      return
    }
  } catch (error) {
    ui.toast(error instanceof Error ? error.message : '授权状态刷新失败')
  }
  pollTimer = window.setTimeout(pollAuthorization, 1800)
}

const startMutation = useMutation({
  mutationFn: (source: ManagedSource) => startSourceAuthorization(source.sourceId),
  onSuccess: ({ authorization }) => {
    activeAuthorization.value = authorization
    screenshotVersion.value = Date.now()
    stopPolling()
    pollTimer = window.setTimeout(pollAuthorization, 800)
  },
  onError: (error) => ui.toast(error instanceof Error ? error.message : '无法启动授权'),
})

const cancelMutation = useMutation({
  mutationFn: (sessionId: string) => cancelSourceAuthorization(sessionId),
  onSuccess: ({ authorization }) => {
    activeAuthorization.value = authorization
    stopPolling()
    queryClient.invalidateQueries({ queryKey: ['managed-sources'] })
  },
  onError: (error) => ui.toast(error instanceof Error ? error.message : '取消失败'),
})

const revokeMutation = useMutation({
  mutationFn: (sourceId: string) => revokeSourceAuthorization(sourceId),
  onSuccess: () => {
    queryClient.invalidateQueries({ queryKey: ['managed-sources'] })
    ui.toast('该平台的云端授权已撤销')
  },
  onError: (error) => ui.toast(error instanceof Error ? error.message : '撤销失败'),
})

const closeAuthorization = () => {
  stopPolling()
  activeAuthorization.value = null
}

const toggleDraft = (source: ManagedSource) => {
  if (drafts[source.sourceId]) {
    delete drafts[source.sourceId]
  } else {
    draft(source)
  }
}

onBeforeUnmount(stopPolling)
</script>

<template>
  <main class="sources-page">
    <section v-if="!isSuperadmin" class="forbidden">
      <ShieldCheck />
      <h1>仅超级管理员可访问</h1>
      <p>来源链接、授权会话和更新状态不会向普通管理员或用户公开。</p>
    </section>

    <template v-else>
      <header class="source-head">
        <div>
          <span>SUPERADMIN · SOURCE OPERATIONS</span>
          <h1>来源与授权中心</h1>
          <p>8 个去重表格已全部登记。一个平台授权一次，即覆盖该平台下的全部表格。</p>
        </div>
        <aside>
          <CircleAlert />
          <strong>{{ needsAction }}</strong>
          <small>项需要处理</small>
        </aside>
      </header>

      <section class="security-note">
        <KeyRound />
        <div>
          <strong>扫码登录，不提交第三方密码</strong>
          <p>{{ query.data.value?.security.message }}</p>
        </div>
      </section>

      <section class="monitoring-path" aria-label="来源监控方式">
        <article>
          <span>01</span>
          <strong>发起平台授权</strong>
          <p>点击 WPS、腾讯文档或飞书的授权按钮，服务器生成 10 分钟临时登录页。</p>
        </article>
        <article>
          <span>02</span>
          <strong>手机扫码确认</strong>
          <p>只在平台自己的登录页扫码。授权浏览器关闭后整体加密，不接收账号密码。</p>
        </article>
        <article>
          <span>03</span>
          <strong>定时验证与增量同步</strong>
          <p>授权失效会明确告警；失败时保留历史岗位，不把空结果误判成岗位下线。</p>
        </article>
      </section>

      <section
        v-if="query.data.value && !query.data.value.authorizationRuntime.available"
        class="runtime-warning"
      >
        <ShieldOff />
        <div>
          <strong>当前预览服务尚未启用云端授权运行时</strong>
          <p>生产环境配置独立加密密钥并安装 Chromium 后，下面的“扫码重新授权”按钮才会启用。本机授权桥仍可继续上传快照。</p>
        </div>
      </section>

      <SkeletonList v-if="query.isPending.value" />
      <ErrorState
        v-else-if="query.isError.value"
        :error="query.error.value"
        @retry="query.refetch()"
      />

      <section v-else class="provider-list">
        <article v-for="group in groups" :key="group.provider" class="provider-card">
          <header class="provider-head">
            <span class="source-icon"><CloudCog /></span>
            <div>
              <small>授权范围 · {{ group.sources.length }} 个表格</small>
              <h2>{{ providerLabel(group.provider) }}</h2>
              <p>
                最近验证 {{ formatTime(group.sources[0]?.providerLastVerifiedAt) }}
                · 最近成功快照 {{ formatTime(group.sources[0]?.lastSuccessAt) }}
              </p>
            </div>
            <em :class="group.sources[0]?.providerCredentialState">
              {{ stateLabel(group.sources[0]) }}
            </em>
            <div class="provider-actions">
              <button
                class="authorize"
                type="button"
                :disabled="!query.data.value?.authorizationRuntime.available || startMutation.isPending.value"
                @click="startMutation.mutate(group.sources[0])"
              >
                <LoaderCircle v-if="startMutation.isPending.value" class="spin" />
                <QrCode v-else />
                {{ group.sources[0]?.providerCredentialState === 'healthy' ? '重新授权' : '扫码授权' }}
              </button>
              <button
                v-if="group.sources[0]?.providerCredentialState === 'healthy'"
                class="revoke"
                type="button"
                :disabled="revokeMutation.isPending.value"
                @click="revokeMutation.mutate(group.sources[0].sourceId)"
              >
                撤销
              </button>
            </div>
          </header>

          <div class="source-table" role="table" :aria-label="`${providerLabel(group.provider)}来源`">
            <div class="source-row source-row-head" role="row">
              <span role="columnheader">来源</span>
              <span role="columnheader">岗位快照</span>
              <span role="columnheader">最近同步</span>
              <span role="columnheader">状态</span>
              <span role="columnheader">操作</span>
            </div>
            <div v-for="source in group.sources" :key="source.sourceId" class="source-row" role="row">
              <div role="cell">
                <strong>{{ source.name }}</strong>
                <small>{{ source.sourceUrl }}</small>
              </div>
              <span role="cell">{{ source.jobCount.toLocaleString() }}</span>
              <span role="cell">{{ formatTime(source.lastSuccessAt) }}</span>
              <span role="cell" class="row-state">{{ stateLabel(source) }}</span>
              <button type="button" @click="toggleDraft(source)">
                {{ drafts[source.sourceId] ? '收起' : '设置' }}
              </button>
              <div v-if="drafts[source.sourceId]" class="source-settings">
                <label>
                  来源地址
                  <input v-model="draft(source).sourceUrl" type="url" />
                </label>
                <label>
                  授权状态
                  <select v-model="draft(source).authState">
                    <option value="healthy">正常</option>
                    <option value="reauth_required">需要重新授权</option>
                    <option value="invalid">链接失效</option>
                    <option value="unknown">待确认</option>
                  </select>
                </label>
                <label>
                  处理备注
                  <input v-model="draft(source).operatorNote" placeholder="记录链接更换或异常原因" />
                </label>
                <button
                  class="save"
                  type="button"
                  :disabled="saveMutation.isPending.value"
                  @click="saveMutation.mutate(source)"
                >
                  <Save />保存
                </button>
              </div>
            </div>
          </div>
        </article>

        <article class="provider-card direct-card">
          <header class="provider-head">
            <span class="source-icon"><RefreshCw /></span>
            <div>
              <small>无需登录</small>
              <h2>公开官网与 ATS</h2>
              <p>服务器按计划直接读取，来源失败时不影响登录型表格和历史岗位。</p>
            </div>
            <em class="healthy">{{ directSources.length }} 个来源</em>
          </header>
        </article>
      </section>
    </template>

    <div
      v-if="activeAuthorization"
      class="authorization-layer"
      role="dialog"
      aria-modal="true"
      aria-labelledby="authorization-title"
    >
      <section class="authorization-dialog">
        <button class="dialog-close" type="button" aria-label="关闭授权窗口" @click="closeAuthorization">
          <X />
        </button>
        <span class="dialog-kicker">SECURE AUTHORIZATION</span>
        <h2 id="authorization-title">{{ providerLabel(activeAuthorization.provider) }}扫码授权</h2>
        <p>请只在下方平台官方页面扫码或确认登录。二维码约 10 分钟后失效。</p>

        <div v-if="activeAuthorization.status === 'authorized'" class="authorization-success">
          <CheckCircle2 />
          <strong>授权完成</strong>
          <span>加密会话已保存，服务器会在下一轮验证全部同平台表格。</span>
        </div>
        <div v-else-if="['failed', 'expired', 'cancelled'].includes(activeAuthorization.status)" class="authorization-failed">
          <CircleAlert />
          <strong>{{ activeAuthorization.status === 'expired' ? '授权已过期' : '授权未完成' }}</strong>
          <span>{{ activeAuthorization.lastError || '请关闭后重新发起授权' }}</span>
        </div>
        <div v-else class="qr-stage">
          <img
            v-if="activeAuthorization.screenshotAvailable"
            :src="sourceAuthorizationScreenshot(activeAuthorization.sessionId, screenshotVersion)"
            alt="第三方文档平台登录二维码"
          />
          <div v-else class="qr-loading">
            <LoaderCircle class="spin" />
            <span>正在打开平台官方登录页…</span>
          </div>
          <small>状态：{{ activeAuthorization.status === 'starting' ? '正在启动' : '等待扫码确认' }}</small>
        </div>

        <footer>
          <span>不会保存密码 · 会话独立加密 · 全程写入审计日志</span>
          <button
            v-if="['starting', 'awaiting_scan'].includes(activeAuthorization.status)"
            type="button"
            :disabled="cancelMutation.isPending.value"
            @click="cancelMutation.mutate(activeAuthorization.sessionId)"
          >
            取消授权
          </button>
          <button v-else type="button" @click="closeAuthorization">完成</button>
        </footer>
      </section>
    </div>
  </main>
</template>

<style scoped>
.sources-page{width:min(1320px,100%);margin:auto;padding:20px 24px 90px}.source-head{display:flex;align-items:center;justify-content:space-between;gap:20px;padding:25px 27px;border:1px solid var(--border);border-radius:17px;background:linear-gradient(125deg,var(--primary-soft),var(--surface) 52%,var(--orange-soft));box-shadow:var(--shadow)}.source-head span,.dialog-kicker{color:var(--primary);font-size:10px;font-weight:900;letter-spacing:.14em}.source-head h1{margin:4px 0;font-size:27px}.source-head p{margin:0;color:var(--text-secondary)}.source-head aside{min-width:145px;display:grid;grid-template-columns:auto 1fr;align-items:center;gap:2px 9px;padding:14px;border-radius:13px;background:var(--glass-bg-strong);color:var(--warning);box-shadow:var(--glass-shadow)}.source-head aside svg{grid-row:1/3}.source-head aside strong{font-size:25px}.source-head aside small{color:var(--text-muted)}.security-note,.runtime-warning{display:flex;gap:10px;margin:12px 0;padding:14px 16px;border:1px solid color-mix(in srgb,var(--teal) 25%,var(--border));border-radius:12px;background:var(--teal-soft);color:var(--teal)}.security-note p,.runtime-warning p{margin:2px 0 0;color:var(--text-secondary);font-size:11px}.runtime-warning{border-color:color-mix(in srgb,var(--warning) 30%,var(--border));background:var(--warning-soft);color:var(--warning)}.monitoring-path{display:grid;grid-template-columns:repeat(3,1fr);gap:9px;margin:0 0 12px}.monitoring-path article{padding:14px 15px;border:1px solid var(--border);border-radius:12px;background:var(--surface);box-shadow:var(--shadow-sm)}.monitoring-path span{display:block;color:var(--orange);font-size:10px;font-weight:850;letter-spacing:.08em}.monitoring-path strong{display:block;margin-top:3px;color:var(--text-primary);font-size:13px}.monitoring-path p{margin:4px 0 0;color:var(--text-muted);font-size:11px;line-height:1.55}.provider-list{display:grid;gap:12px}.provider-card{overflow:hidden;border:1px solid var(--border);border-radius:14px;background:var(--surface);box-shadow:var(--shadow-sm)}.provider-head{display:grid;grid-template-columns:44px minmax(0,1fr) auto auto;align-items:center;gap:12px;padding:17px 18px;border-bottom:1px solid var(--border);background:linear-gradient(110deg,var(--surface),var(--surface-subtle))}.source-icon{width:44px;height:44px;display:grid;place-items:center;border-radius:11px;background:var(--primary-soft);color:var(--primary)}.provider-head h2{margin:1px 0;font-size:17px}.provider-head small{color:var(--orange);font-size:9px;font-weight:800;letter-spacing:.06em}.provider-head p{margin:0;color:var(--text-muted);font-size:10px}.provider-head>em{padding:6px 9px;border-radius:7px;background:var(--surface-subtle);color:var(--text-secondary);font-size:10px;font-style:normal;font-weight:800}.provider-head>em.healthy{background:var(--success-soft);color:var(--success)}.provider-head>em.reauth_required{background:var(--warning-soft);color:var(--warning)}.provider-actions{display:flex;gap:6px}.provider-actions button,.source-row>button,.authorization-dialog footer button{min-height:42px;border:1px solid var(--border);border-radius:8px;background:var(--surface);color:var(--text-secondary);font-size:10px;font-weight:800}.provider-actions .authorize{display:flex;align-items:center;gap:6px;padding:0 13px;border-color:color-mix(in srgb,var(--primary) 30%,var(--border));background:var(--primary);color:var(--on-primary)}.provider-actions .authorize svg{width:16px}.provider-actions button:disabled{cursor:not-allowed;opacity:.45}.provider-actions .revoke{padding:0 10px;color:var(--danger)}.source-table{display:grid}.source-row{display:grid;grid-template-columns:minmax(260px,2fr) 100px 150px 120px 64px;align-items:center;gap:10px;min-height:58px;padding:8px 18px;border-top:1px solid var(--border)}.source-row-head{min-height:34px;border-top:0;background:var(--surface-subtle);color:var(--text-muted);font-size:9px;font-weight:800}.source-row>div:first-child{min-width:0;display:grid}.source-row strong{font-size:11px}.source-row small{overflow:hidden;color:var(--text-muted);font-size:9px;text-overflow:ellipsis;white-space:nowrap}.source-row>span{color:var(--text-secondary);font-size:10px}.source-row .row-state{color:var(--primary);font-weight:750}.source-row>button{min-width:58px}.source-settings{grid-column:1/-1;display:grid!important;grid-template-columns:minmax(240px,1.5fr) 170px minmax(220px,1fr) auto;gap:9px;padding:12px 0 5px;border-top:1px dashed var(--border)}label{display:grid;gap:5px;color:var(--text-muted);font-size:9px}input,select{min-height:42px;padding:0 10px;border:1px solid var(--border);border-radius:8px;background:var(--surface-subtle);color:var(--text-primary)}.source-settings .save{min-height:42px;align-self:end;display:flex;align-items:center;gap:5px;padding:0 13px;border:0;border-radius:8px;background:var(--primary);color:var(--on-primary);font-weight:800}.source-settings .save svg{width:15px}.direct-card .provider-head{border-bottom:0}.authorization-layer{position:fixed;z-index:120;inset:0;display:grid;place-items:center;padding:18px;background:rgba(18,22,32,.55);backdrop-filter:blur(8px)}.authorization-dialog{position:relative;width:min(620px,100%);padding:28px;border:1px solid var(--border);border-radius:18px;background:var(--surface);box-shadow:var(--shadow-lg)}.dialog-close{position:absolute;top:12px;right:12px;width:44px;height:44px;display:grid;place-items:center;border:0;border-radius:9px;background:var(--surface-subtle);color:var(--text-muted)}.authorization-dialog h2{margin:5px 0 3px;font-size:24px}.authorization-dialog>p{margin:0 0 16px;color:var(--text-secondary);font-size:11px}.qr-stage{display:grid;justify-items:center;gap:8px;min-height:390px;padding:14px;border:1px solid var(--border);border-radius:13px;background:var(--surface-subtle)}.qr-stage img{width:100%;height:340px;object-fit:contain;border-radius:9px;background:white}.qr-stage small{color:var(--text-muted)}.qr-loading{display:grid;place-content:center;justify-items:center;gap:12px;min-height:330px;color:var(--primary)}.qr-loading svg{width:34px;height:34px}.authorization-success,.authorization-failed{min-height:260px;display:grid;place-content:center;justify-items:center;gap:7px;border-radius:13px;background:var(--success-soft);color:var(--success);text-align:center}.authorization-success svg,.authorization-failed svg{width:52px;height:52px}.authorization-success span,.authorization-failed span{max-width:360px;color:var(--text-secondary);font-size:11px}.authorization-failed{background:var(--warning-soft);color:var(--warning)}.authorization-dialog footer{display:flex;align-items:center;justify-content:space-between;gap:15px;margin-top:15px}.authorization-dialog footer span{color:var(--text-muted);font-size:9px}.authorization-dialog footer button{padding:0 14px;background:var(--primary);color:var(--on-primary)}.spin{animation:spin 1s linear infinite}.forbidden{min-height:55vh;display:grid;place-content:center;justify-items:center;text-align:center}.forbidden svg{color:var(--primary)}.forbidden h1{margin:10px 0 0}.forbidden p{color:var(--text-muted)}@keyframes spin{to{transform:rotate(360deg)}}@media(prefers-reduced-motion:reduce){.spin{animation:none}}
@media(max-width:850px){.provider-head{grid-template-columns:44px minmax(0,1fr) auto}.provider-actions{grid-column:1/-1}.source-row-head{display:none}.source-row{grid-template-columns:minmax(0,1fr) auto}.source-row>span{display:none}.source-settings{grid-template-columns:1fr}.source-row>button{grid-column:2}.monitoring-path{grid-template-columns:1fr}}
@media(max-width:700px){.sources-page{padding:12px 12px 84px}.source-head{align-items:flex-start;flex-direction:column;padding:19px}.source-head aside{width:100%}.provider-head{grid-template-columns:42px minmax(0,1fr)}.provider-head>em{grid-column:1/-1;width:max-content}.provider-actions{width:100%}.provider-actions .authorize{flex:1;justify-content:center}.authorization-dialog{padding:23px 17px}.authorization-dialog footer{align-items:stretch;flex-direction:column}.authorization-dialog footer button{width:100%}.qr-stage{min-height:330px}.qr-stage img{height:280px}}
</style>
