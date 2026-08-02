import type{ApplicationStatus,JobFilters,JobsResponse}from'../../types';
export const clearFilters=(filters:JobFilters):JobFilters=>({page:1,pageSize:filters.pageSize,sort:'quality',scope:'opportunities'});
export const patchJobStatus=(data:JobsResponse|undefined,jobId:string,status:ApplicationStatus)=>data?{...data,items:data.items.map(job=>job.job_id===jobId?{...job,applicationStatus:status}:job)}:data;
export const jobTarget=(jobId:string,isMobile:boolean)=>isMobile?`/jobs-next/job/${encodeURIComponent(jobId)}`:jobId;
export const currentJobsResponse=(data:JobsResponse|undefined,error:unknown,page:number)=>!error&&data?.page===page?data:undefined;
