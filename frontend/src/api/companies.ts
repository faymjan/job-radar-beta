import{api,toQuery}from'./client';
import type{CompaniesResponse,CompanyDetailResponse,WatchItem}from'../types';
export const getCompanies=(keyword:string,page:number,pageSize:number,signal?:AbortSignal)=>api<CompaniesResponse>(`/api/v2/companies?${toQuery({keyword,page,pageSize})}`,{signal});
export const getCompany=(name:string,signal?:AbortSignal)=>api<CompanyDetailResponse>(`/api/v2/companies/${encodeURIComponent(name)}`,{signal});
export const setCompanyWatch=(name:string,watch:boolean)=>api<{ok:boolean;watched:boolean}>(`/api/v2/companies/${encodeURIComponent(name)}/watch`,{method:'POST',body:JSON.stringify({watch})});
export const getWatched=(signal?:AbortSignal)=>api<{items:WatchItem[]}>('/api/v2/watch',{signal});
