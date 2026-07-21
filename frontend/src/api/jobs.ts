import {api,toQuery} from './client'; import type{JobsResponse,JobDetailResponse,JobFilters,Application,ApplicationStatus}from'../types';
export const getJobs=(filters:JobFilters,signal?:AbortSignal)=>api<JobsResponse>(`/api/v2/jobs?${toQuery({...filters})}`,{signal});
export const getJob=(id:string,signal?:AbortSignal)=>api<JobDetailResponse>(`/api/v2/jobs/${encodeURIComponent(id)}`,{signal});
export const createApplication=(jobId:string,status:ApplicationStatus='intended')=>api<{application:Application}>('/api/v2/applications',{method:'POST',body:JSON.stringify({jobId,status})});
export const updateApplication=(jobId:string,patch:{status?:ApplicationStatus;note?:string})=>api<{application:Application}>(`/api/v2/applications/${encodeURIComponent(jobId)}`,{method:'PUT',body:JSON.stringify(patch)});
