import { defineConfig } from 'vite'; import vue from '@vitejs/plugin-vue';
// JOBRADAR_API_TARGET 允许 integration 预览指向独立后端端口（默认保持 38080 不变）
const apiTarget = process.env.JOBRADAR_API_TARGET || 'http://127.0.0.1:38080';
export default defineConfig({base:'/static/next/',plugins:[vue()],build:{outDir:'../app/static/next',emptyOutDir:true},server:{proxy:{
  '/api': apiTarget,
  // 本地验收（--base / 启动）时，登录页与后端静态资源也走后端；排除 /static/next/ 以免影响旧 base 流程
  '/login': apiTarget,
  '/logout': apiTarget,
  '^/static/(?!next/)': apiTarget,
}}});
