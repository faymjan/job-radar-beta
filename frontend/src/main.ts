import { createApp } from 'vue'
import { createPinia } from 'pinia'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import App from './app/App.vue'
import StartupErrorPage from './app/StartupErrorPage.vue'
import { startFrontend } from './app/bootstrap'
import router from './router'
import { bootstrapSession } from './api/client'
import './styles/tokens.css'
import './styles/global.css'

void startFrontend({
  bootstrapSession,
  mountApplication: () => {
    const app = createApp(App)
    app.use(createPinia())
    app.use(router)
    app.use(VueQueryPlugin, {
      queryClient: new QueryClient({
        defaultOptions: {
          queries: { staleTime: 30_000, retry: 1, placeholderData: (old: unknown) => old },
        },
      }),
    })
    app.mount('#app')
    ;(window as Window & { __JOBRADAR_MOUNTED_AT?: number }).__JOBRADAR_MOUNTED_AT = performance.now()
  },
  mountFailure: () => createApp(StartupErrorPage).mount('#app'),
})
