import { createRouter, createWebHistory, type NavigationGuard, type RouteRecordRedirectOption, type RouteRecordRaw } from 'vue-router'
import { getSessionEmail, getSessionRole, isSessionAuthenticated, redirectToLogin } from '../api/client'

const JobsPage = () => import('../features/jobs/JobsPage.vue')
const JobDetailPage = () => import('../features/jobs/JobDetailPage.vue')
const OpeningReviewPage = () => import('../features/jobs/OpeningReviewPage.vue')
const RecommendationsPage = () => import('../features/jobs/RecommendationsPage.vue')
const ApplicationsPage = () => import('../features/applications/ApplicationsPage.vue')
const ProfilePage = () => import('../features/profile/ProfilePage.vue')
const ResumesPage = () => import('../features/resumes/ResumesPage.vue')
const AccountPage = () => import('../features/account/AccountPage.vue')
const AccountSettingsPage = () => import('../features/account/AccountSettingsPage.vue')
const AccountNotificationsPage = () => import('../features/account/AccountNotificationsPage.vue')
const AccountMembershipPage = () => import('../features/account/AccountMembershipPage.vue')
const AccountSecurityPage = () => import('../features/account/AccountSecurityPage.vue')
const AccountPrivacyPage = () => import('../features/account/AccountPrivacyPage.vue')
const AdminUsersPage = () => import('../features/account/AdminUsersPage.vue')
const SourceManagementPage = () => import('../features/account/SourceManagementPage.vue')
const CompanyGovernancePage = () => import('../features/account/CompanyGovernancePage.vue')
const CompaniesPage = () => import('../features/companies/CompaniesPage.vue')
const CompanyDetailPage = () => import('../features/companies/CompanyDetailPage.vue')
const WatchPage = () => import('../features/companies/WatchPage.vue')
const LandingPage = () => import('../features/landing/LandingPage.vue')

const redirectWithState = (path: string): RouteRecordRedirectOption => to => ({
  path,
  query: to.query,
  hash: to.hash,
})

const requireSuperadmin = () =>
  getSessionRole() === 'superadmin' ? true : '/jobs-next/account/applications'
const requireFaymegGovernance = () =>
  getSessionRole() === 'superadmin' && getSessionEmail().trim().toLowerCase() === 'faymeg@qq.com'
    ? true
    : '/jobs-next/account/applications'

export const routes: RouteRecordRaw[] = [
  { path: '/', component: LandingPage },
  { path: '/jobs-next', component: JobsPage, meta: { requiresAuth: true } },
  { path: '/jobs-next/companies', component: CompaniesPage, meta: { requiresAuth: true } },
  { path: '/jobs-next/companies/watch', redirect: redirectWithState('/jobs-next/account/companies') },
  { path: '/jobs-next/companies/:key', component: CompanyDetailPage, meta: { requiresAuth: true } },
  { path: '/jobs-next/recommendations', component: RecommendationsPage, meta: { requiresAuth: true } },
  { path: '/jobs-next/profile', component: ProfilePage, meta: { requiresAuth: true } },
  { path: '/jobs-next/resumes', component: ResumesPage, meta: { requiresAuth: true } },
  {
    path: '/jobs-next/account',
    component: AccountPage,
    meta: { requiresAuth: true },
    redirect: to => ({
      path: to.hash === '#membership-plans'
        ? '/jobs-next/account/membership'
        : '/jobs-next/account/applications',
      query: to.query,
      hash: to.hash,
    }),
    children: [
      { path: 'applications', component: ApplicationsPage },
      { path: 'companies', component: WatchPage },
      { path: 'settings', component: AccountSettingsPage },
      { path: 'notifications', component: AccountNotificationsPage },
      { path: 'membership', component: AccountMembershipPage },
      { path: 'security', component: AccountSecurityPage },
      { path: 'privacy', component: AccountPrivacyPage },
      { path: 'users', component: AdminUsersPage, beforeEnter: requireSuperadmin },
      { path: 'sources', component: SourceManagementPage, beforeEnter: requireFaymegGovernance },
    ],
  },
  { path: '/jobs-next/admin/company-governance', component: CompanyGovernancePage, beforeEnter: requireFaymegGovernance },
  { path: '/jobs-next/applications', redirect: redirectWithState('/jobs-next/account/applications') },
  { path: '/jobs-next/admin', beforeEnter: requireSuperadmin, redirect: redirectWithState('/jobs-next/account/users') },
  { path: '/jobs-next/admin/users', beforeEnter: requireSuperadmin, redirect: redirectWithState('/jobs-next/account/users') },
  { path: '/jobs-next/admin/sources', beforeEnter: requireFaymegGovernance, redirect: redirectWithState('/jobs-next/account/sources') },
  { path: '/jobs-next/admin/company-governance', component: CompanyGovernancePage, beforeEnter: requireFaymegGovernance },
  { path: '/jobs-next/account/profile', redirect: redirectWithState('/jobs-next/profile') },
  { path: '/jobs-next/account/resumes', redirect: redirectWithState('/jobs-next/resumes') },
  { path: '/jobs-next/tools', redirect: redirectWithState('/jobs-next/profile') },
  { path: '/jobs-next/tools/profile', redirect: redirectWithState('/jobs-next/profile') },
  { path: '/jobs-next/tools/resumes', redirect: redirectWithState('/jobs-next/resumes') },
  { path: '/jobs-next/job/:id', component: JobDetailPage, meta: { requiresAuth: true } },
  { path: '/jobs-next/review', component: OpeningReviewPage, beforeEnter: requireFaymegGovernance, meta: { requiresAuth: true } },
  { path: '/:pathMatch(.*)*', redirect: '/jobs-next' },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior(_to, _from, saved) {
    return saved || { top: 0 }
  },
})

export const authenticationGuard: NavigationGuard = to => {
  if (!to.matched.some(record => record.meta.requiresAuth) || isSessionAuthenticated()) return true
  redirectToLogin(to.fullPath)
  return false
}

router.beforeEach(authenticationGuard)

export default router
