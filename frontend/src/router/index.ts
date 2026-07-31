import { createRouter, createWebHistory, type NavigationGuard, type RouteRecordRedirectOption, type RouteRecordRaw } from 'vue-router'
import { getSessionRole, isSessionAuthenticated, redirectToLogin } from '../api/client'
import JobsPage from '../features/jobs/JobsPage.vue'
import JobDetailPage from '../features/jobs/JobDetailPage.vue'
import OpeningReviewPage from '../features/jobs/OpeningReviewPage.vue'
import RecommendationsPage from '../features/jobs/RecommendationsPage.vue'
import ApplicationsPage from '../features/applications/ApplicationsPage.vue'
import ProfilePage from '../features/profile/ProfilePage.vue'
import ResumesPage from '../features/resumes/ResumesPage.vue'
import AccountPage from '../features/account/AccountPage.vue'
import AccountSettingsPage from '../features/account/AccountSettingsPage.vue'
import AccountNotificationsPage from '../features/account/AccountNotificationsPage.vue'
import AccountMembershipPage from '../features/account/AccountMembershipPage.vue'
import AccountSecurityPage from '../features/account/AccountSecurityPage.vue'
import AccountPrivacyPage from '../features/account/AccountPrivacyPage.vue'
import AdminUsersPage from '../features/account/AdminUsersPage.vue'
import SourceManagementPage from '../features/account/SourceManagementPage.vue'
import CompanyGovernancePage from '../features/account/CompanyGovernancePage.vue'
import CompaniesPage from '../features/companies/CompaniesPage.vue'
import CompanyDetailPage from '../features/companies/CompanyDetailPage.vue'
import WatchPage from '../features/companies/WatchPage.vue'
import LandingPage from '../features/landing/LandingPage.vue'

const redirectWithState = (path: string): RouteRecordRedirectOption => to => ({
  path,
  query: to.query,
  hash: to.hash,
})

const requireSuperadmin = () =>
  getSessionRole() === 'superadmin' ? true : '/jobs-next/account/applications'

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
      { path: 'sources', component: SourceManagementPage, beforeEnter: requireSuperadmin },
    ],
  },
  { path: '/jobs-next/admin/company-governance', component: CompanyGovernancePage, beforeEnter: requireSuperadmin },
  { path: '/jobs-next/applications', redirect: redirectWithState('/jobs-next/account/applications') },
  { path: '/jobs-next/admin', beforeEnter: requireSuperadmin, redirect: redirectWithState('/jobs-next/account/users') },
  { path: '/jobs-next/admin/users', beforeEnter: requireSuperadmin, redirect: redirectWithState('/jobs-next/account/users') },
  { path: '/jobs-next/admin/sources', beforeEnter: requireSuperadmin, redirect: redirectWithState('/jobs-next/account/sources') },
  { path: '/jobs-next/admin/company-governance', component: CompanyGovernancePage, beforeEnter: requireSuperadmin },
  { path: '/jobs-next/account/profile', redirect: redirectWithState('/jobs-next/profile') },
  { path: '/jobs-next/account/resumes', redirect: redirectWithState('/jobs-next/resumes') },
  { path: '/jobs-next/tools', redirect: redirectWithState('/jobs-next/profile') },
  { path: '/jobs-next/tools/profile', redirect: redirectWithState('/jobs-next/profile') },
  { path: '/jobs-next/tools/resumes', redirect: redirectWithState('/jobs-next/resumes') },
  { path: '/jobs-next/job/:id', component: JobDetailPage, meta: { requiresAuth: true } },
  { path: '/jobs-next/review', component: OpeningReviewPage, meta: { requiresAuth: true } },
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
