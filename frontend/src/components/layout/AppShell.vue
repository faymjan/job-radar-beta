<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import AppHeader from './AppHeader.vue'
import MobileBottomNav from './MobileBottomNav.vue'
import PublicHeader from './PublicHeader.vue'

const route = useRoute()
const isPublicLanding = computed(() => route.path === '/')
</script>

<template>
  <PublicHeader v-if="isPublicLanding" />
  <AppHeader v-else />
  <main><slot /></main>
  <MobileBottomNav v-if="!isPublicLanding" />
</template>
