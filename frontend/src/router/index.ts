import{createRouter,createWebHistory,type RouteRecordRaw}from'vue-router'; import JobsPage from'../features/jobs/JobsPage.vue'; import JobDetailPage from'../features/jobs/JobDetailPage.vue';
export const routes:RouteRecordRaw[]=[{path:'/jobs-next',component:JobsPage},{path:'/jobs-next/job/:id',component:JobDetailPage},{path:'/:pathMatch(.*)*',redirect:'/jobs-next'}];
export default createRouter({history:createWebHistory(),routes,scrollBehavior(to,from,saved){return saved||{top:0}}});
