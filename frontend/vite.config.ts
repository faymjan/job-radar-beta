import { defineConfig } from 'vite'; import vue from '@vitejs/plugin-vue';
export default defineConfig({base:'/static/next/',plugins:[vue()],build:{outDir:'../app/static/next',emptyOutDir:true},server:{proxy:{'/api':'http://127.0.0.1:38080'}}});
