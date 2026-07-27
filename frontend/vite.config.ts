import { defineConfig } from 'vite'; import vue from '@vitejs/plugin-vue';
// JOBRADAR_API_TARGET 允许 integration 预览指向独立后端端口（默认保持 38080 不变）
export default defineConfig({base:'/static/next/',plugins:[vue()],build:{outDir:'../app/static/next',emptyOutDir:true},server:{proxy:{'/api':process.env.JOBRADAR_API_TARGET||'http://127.0.0.1:38080'}}});
