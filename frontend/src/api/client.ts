export class ApiError extends Error{constructor(public status:number,public code:string,message:string){super(message)}}
let runtimeCsrf='';const csrf=()=>runtimeCsrf||document.querySelector<HTMLMetaElement>('meta[name="csrf-token"]')?.content||'';
let loginRedirect=()=>location.assign('/login');export const setLoginRedirectForTest=(fn:()=>void)=>{loginRedirect=fn};
export async function api<T>(path:string,init:RequestInit={}):Promise<T>{const response=await fetch(path,{...init,credentials:'include',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf(),...init.headers}});if(response.status===401||response.status===403){if(response.status===401)loginRedirect();throw new ApiError(response.status,'session_invalid','登录已失效')}const data=await response.json().catch(()=>({}));if(!response.ok){const e=data.error||{};throw new ApiError(response.status,e.code||data.error||'request_failed',e.message||'请求失败')}return data as T}
export const logout=()=>api<{ok:boolean}>('/api/logout',{method:'POST',body:'{}'});
export async function bootstrapSession(){const data=await api<{csrfToken:string}>('/api/v2/session');runtimeCsrf=data.csrfToken}
export const toQuery=(v:Record<string,unknown>)=>{const q=new URLSearchParams();Object.entries(v).forEach(([k,x])=>{if(x!==''&&x!=null)q.set(k,String(x))});return q.toString()};
