import { readonly, reactive } from 'vue'

export class ApiError extends Error{constructor(public status:number,public code:string,message:string){super(message)}}
const session=reactive({authenticated:false,csrf:'',role:'user',membershipTier:'free' as 'free'|'vip',membershipExpiresAt:'',displayName:'',email:''});const csrf=()=>session.csrf||document.querySelector<HTMLMetaElement>('meta[name="csrf-token"]')?.content||'';
let loginRedirect=(path:string)=>location.replace(path);export const setLoginRedirectForTest=(fn:(path:string)=>void)=>{loginRedirect=fn};
export const loginPathForTarget=(target:string)=>{const safe=target!=='/'&&target.startsWith('/')&&!target.startsWith('//')&&!target.startsWith('/login')?target:'/jobs-next';return `/login?next=${encodeURIComponent(safe)}`}
export const redirectToLogin=(target:string)=>loginRedirect(loginPathForTarget(target))
const currentTarget=()=>`${location.pathname}${location.search}${location.hash}`
export async function api<T>(path:string,init:RequestInit={}):Promise<T>{const response=await fetch(path,{...init,credentials:'include',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf(),...init.headers}});const data=await response.json().catch(()=>({}));if(response.status===401){const e=typeof data.error==='object'?data.error:{};const serverCode=e.code||data.error;const sessionInvalid=serverCode==='session_invalid';session.authenticated=false;redirectToLogin(currentTarget());throw new ApiError(401,sessionInvalid?'session_invalid':'authentication_required',sessionInvalid?(e.message||'登录会话已失效'):(e.message||'请先登录'))}if(response.status===403){const e=data.error||{};throw new ApiError(403,e.code||data.error||'forbidden',e.message||'当前账号没有权限执行此操作')}if(!response.ok){const e=data.error||{};throw new ApiError(response.status,e.code||data.error||'request_failed',e.message||'请求失败')}return data as T}
export const logout=()=>api<{ok:boolean}>('/api/logout',{method:'POST',body:'{}'});
export const switchAccount=()=>api<{ok:boolean;redirect:string;accountHint?:{displayName?:string;email?:string}}>('/api/v2/account/switch',{method:'POST',body:'{}'});
const clearSession=()=>{session.authenticated=false;session.csrf='';session.role='user';session.membershipTier='free';session.membershipExpiresAt='';session.displayName='';session.email=''}
export async function endSession(switching=false){let redirect='/login';if(switching){const result=await switchAccount();redirect=result.redirect||'/login?switch=1'}else{await logout()}clearSession();loginRedirect(redirect)}
export async function bootstrapSession(){const data=await api<{authenticated?:boolean;csrfToken:string;user?:{role?:string;membershipTier?:'free'|'vip';membershipExpiresAt?:string|null;displayName?:string;email?:string}}>('/api/v2/session');session.authenticated=data.authenticated??Boolean(data.user?.email);session.csrf=data.csrfToken;session.role=data.user?.role||'user';session.membershipTier=data.user?.membershipTier||(['admin','superadmin'].includes(session.role)?'vip':'free');session.membershipExpiresAt=data.user?.membershipExpiresAt||'';session.displayName=data.user?.displayName||'';session.email=data.user?.email||''}
export const updateSessionIdentity=(displayName:string,email?:string)=>{session.displayName=displayName;if(email!==undefined)session.email=email}
export const useSession=()=>readonly(session);
export const getSessionRole=()=>session.role;
export const getSessionMembershipTier=()=>session.membershipTier;
export const getSessionMembershipExpiresAt=()=>session.membershipExpiresAt;
export const getSessionDisplayName=()=>session.displayName;
export const getSessionEmail=()=>session.email;
export const isSessionAuthenticated=()=>session.authenticated;
export const isVipSession=()=>session.membershipTier==='vip'||['admin','superadmin'].includes(session.role);
export const toQuery=(v:Record<string,unknown>)=>{const q=new URLSearchParams();Object.entries(v).forEach(([k,x])=>{if(x!==''&&x!=null)q.set(k,String(x))});return q.toString()};
