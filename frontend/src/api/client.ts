export class ApiError extends Error{constructor(public status:number,public code:string,message:string){super(message)}}
let runtimeCsrf='';let runtimeRole='user';let runtimeMembershipTier:'free'|'vip'='free';let runtimeMembershipExpiresAt='';let runtimeDisplayName='';let runtimeEmail='';const csrf=()=>runtimeCsrf||document.querySelector<HTMLMetaElement>('meta[name="csrf-token"]')?.content||'';
let loginRedirect=()=>location.assign('/login');export const setLoginRedirectForTest=(fn:()=>void)=>{loginRedirect=fn};
export async function api<T>(path:string,init:RequestInit={}):Promise<T>{const response=await fetch(path,{...init,credentials:'include',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf(),...init.headers}});const data=await response.json().catch(()=>({}));if(response.status===401){const e=typeof data.error==='object'?data.error:{};const serverCode=e.code||data.error;const sessionInvalid=serverCode==='session_invalid';loginRedirect();throw new ApiError(401,sessionInvalid?'session_invalid':'authentication_required',sessionInvalid?(e.message||'登录会话已失效'):(e.message||'请先登录'))}if(response.status===403){const e=data.error||{};throw new ApiError(403,e.code||data.error||'forbidden',e.message||'当前账号没有权限执行此操作')}if(!response.ok){const e=data.error||{};throw new ApiError(response.status,e.code||data.error||'request_failed',e.message||'请求失败')}return data as T}
export const logout=()=>api<{ok:boolean}>('/api/logout',{method:'POST',body:'{}'});
export async function bootstrapSession(){const data=await api<{csrfToken:string;user?:{role?:string;membershipTier?:'free'|'vip';membershipExpiresAt?:string|null;displayName?:string;email?:string}}>('/api/v2/session');runtimeCsrf=data.csrfToken;runtimeRole=data.user?.role||'user';runtimeMembershipTier=data.user?.membershipTier||(['admin','superadmin'].includes(runtimeRole)?'vip':'free');runtimeMembershipExpiresAt=data.user?.membershipExpiresAt||'';runtimeDisplayName=data.user?.displayName||'';runtimeEmail=data.user?.email||''}
export const getSessionRole=()=>runtimeRole;
export const getSessionMembershipTier=()=>runtimeMembershipTier;
export const getSessionMembershipExpiresAt=()=>runtimeMembershipExpiresAt;
export const getSessionDisplayName=()=>runtimeDisplayName;
export const getSessionEmail=()=>runtimeEmail;
export const isVipSession=()=>runtimeMembershipTier==='vip'||['admin','superadmin'].includes(runtimeRole);
export const toQuery=(v:Record<string,unknown>)=>{const q=new URLSearchParams();Object.entries(v).forEach(([k,x])=>{if(x!==''&&x!=null)q.set(k,String(x))});return q.toString()};
