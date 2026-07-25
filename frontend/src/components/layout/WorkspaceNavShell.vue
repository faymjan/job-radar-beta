<script setup lang="ts">
import { nextTick, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import type { WorkspaceNavGroup } from './workspace-navigation'

withDefaults(defineProps<{
  groups: WorkspaceNavGroup[]
  navigationLabel: string
  showGroupLabels?: boolean
}>(), {
  showGroupLabels: true,
})

const route = useRoute()
const sectionNav = ref<HTMLElement | null>(null)
const revealActiveSection = () => nextTick(() => {
  sectionNav.value?.querySelector<HTMLElement>('.router-link-active')?.scrollIntoView({
    block: 'nearest',
    inline: 'center',
  })
})
onMounted(revealActiveSection)
watch(() => route.path, revealActiveSection)
</script>

<template>
  <main class="workspace-page">
    <div class="workspace-layout">
      <aside class="workspace-sidebar" :aria-label="navigationLabel">
        <nav ref="sectionNav">
          <section v-for="(group, groupIndex) in groups" :key="group.label" :class="{ divided: groupIndex > 0 }">
            <h2 v-if="showGroupLabels">{{ group.label }}</h2>
            <RouterLink
              v-for="item in group.items"
              :key="item.id"
              :to="item.path"
              :aria-label="`${item.label}：${item.description}`"
              :title="item.description"
            >
              <span :class="['nav-icon', item.tone || item.id]"><component :is="item.icon" :size="17" /></span>
              <strong>{{ item.label }}</strong>
              <i aria-hidden="true" />
            </RouterLink>
          </section>
        </nav>
        <footer v-if="$slots.footer" class="workspace-footer"><slot name="footer" /></footer>
      </aside>

      <section class="workspace-content" :aria-label="`${navigationLabel}内容`">
        <slot />
      </section>
    </div>
  </main>
</template>

<style scoped>
.workspace-page{width:100%;min-height:calc(100dvh - 64px);background:color-mix(in srgb,var(--bg) 88%,var(--surface))}
.workspace-layout{display:grid;grid-template-columns:252px minmax(0,1fr);min-height:calc(100dvh - 64px)}
.workspace-sidebar{position:sticky;top:64px;height:calc(100dvh - 64px);display:flex;flex-direction:column;overflow:hidden;border-right:1px solid var(--border);background:color-mix(in srgb,var(--glass-bg-strong) 94%,var(--surface-subtle));backdrop-filter:saturate(145%) blur(var(--glass-blur))}
.workspace-sidebar nav{flex:1;display:grid;align-content:start;gap:18px;overflow-y:auto;padding:22px 12px 18px}.workspace-sidebar nav section{display:grid;gap:4px}
.workspace-sidebar h2{margin:0;padding:0 9px 7px;color:var(--text-muted);font-size:9px;font-weight:800}
.workspace-sidebar a{position:relative;min-height:46px;display:grid;grid-template-columns:32px minmax(0,1fr) 5px;align-items:center;gap:9px;padding:5px 9px 5px 7px;border-radius:7px;color:var(--text-secondary);text-decoration:none;transition:background var(--motion-fast),color var(--motion-fast)}
.workspace-sidebar a:hover{background:color-mix(in srgb,var(--surface-subtle) 80%,transparent);color:var(--text-primary)}
.workspace-sidebar a.router-link-active{background:var(--surface);color:var(--text-primary);box-shadow:inset 0 0 0 1px var(--border),var(--shadow-sm)}
.workspace-sidebar a strong{overflow:hidden;font-size:11px;font-weight:720;text-overflow:ellipsis;white-space:nowrap}
.workspace-sidebar a>i{width:4px;height:4px;border-radius:50%;background:transparent}.workspace-sidebar a.router-link-active>i{background:var(--primary)}
.nav-icon{width:32px;height:32px;display:grid;place-items:center;border-radius:7px;background:var(--primary-soft);color:var(--primary)}
.nav-icon.teal{background:var(--teal-soft);color:var(--teal)}.nav-icon.orange{background:var(--orange-soft);color:var(--orange)}.nav-icon.violet{background:var(--violet-soft);color:var(--violet)}.nav-icon.warning{background:var(--warning-soft);color:var(--warning)}.nav-icon.success{background:var(--success-soft);color:var(--success)}.nav-icon.ink{background:var(--ink-soft);color:var(--ink)}
.divided{padding-top:17px;border-top:1px solid var(--border)}
.workspace-footer{padding:14px 14px 16px;border-top:1px solid var(--border);background:color-mix(in srgb,var(--surface-subtle) 48%,transparent)}
.workspace-content{min-width:0;padding:22px 24px 90px;background:linear-gradient(180deg,color-mix(in srgb,var(--primary-soft) 20%,transparent),transparent 280px)}
.workspace-content :deep(.watch-page),.workspace-content :deep(.resume-page),.workspace-content :deep(.profile-page),.workspace-content :deep(.applications-page),.workspace-content :deep(.users-page),.workspace-content :deep(.sources-page){width:100%;min-height:auto;padding:0 0 20px}
@media(max-width:980px){.workspace-page,.workspace-layout{min-height:calc(100dvh - 56px)}.workspace-layout{display:block}.workspace-sidebar{position:sticky;z-index:28;top:56px;width:100%;height:auto;display:block;overflow:visible;border-right:0;border-bottom:1px solid var(--border);box-shadow:0 8px 20px color-mix(in srgb,var(--text-primary) 5%,transparent)}.workspace-footer{display:none}.workspace-sidebar nav{display:flex;gap:7px;overflow-x:auto;padding:8px 12px;scrollbar-width:none}.workspace-sidebar nav::-webkit-scrollbar{display:none}.workspace-sidebar nav section{display:flex;gap:5px}.workspace-sidebar nav .divided{padding:0 0 0 8px;border-top:0;border-left:1px solid var(--border)}.workspace-sidebar h2{display:none}.workspace-sidebar a{min-width:max-content;grid-template-columns:30px auto;padding:4px 10px 4px 5px}.workspace-sidebar a>i{display:none}.nav-icon{width:30px;height:30px}.workspace-content{padding:16px 16px 88px}.workspace-content :deep(.watch-page),.workspace-content :deep(.resume-page),.workspace-content :deep(.profile-page),.workspace-content :deep(.applications-page),.workspace-content :deep(.users-page),.workspace-content :deep(.sources-page){padding:0 0 20px}}
@media(max-width:600px){.workspace-sidebar nav{padding:7px 10px}.workspace-sidebar a{min-height:42px}.workspace-sidebar a strong{font-size:10px}.workspace-content{padding:12px 12px 84px}}
</style>
