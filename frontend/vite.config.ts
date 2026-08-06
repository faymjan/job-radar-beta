import { defineConfig } from 'vite'; import vue from '@vitejs/plugin-vue';
// 本地唯一验收后端；仅在显式传入环境变量时覆盖。
const apiTarget = process.env.JOBRADAR_API_TARGET || 'http://127.0.0.1:38081';
const proxy = {
  '/api': apiTarget,
  '/jobs-next': apiTarget,
  // 本地验收（--base / 启动）时，登录页与后端静态资源也走后端；排除 /static/next/ 以免影响旧 base 流程
  '/login': apiTarget,
  '/logout': apiTarget,
  '^/static/(?!next/)': apiTarget,
}
export default defineConfig({
  base: '/static/next/',
  plugins: [vue()],
  build: { outDir: '../app/static/next', emptyOutDir: true },
  server: { proxy },
  preview: { proxy },
})
