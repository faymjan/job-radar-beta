import type{ApplicationStatus,JobFilters,JobsResponse,RecruitingOrganizationOption}from'../../types';
export const clearFilters=(filters:JobFilters):JobFilters=>({page:1,pageSize:filters.pageSize,sort:'quality',scope:'opportunities'});
export const normalizeSubjectFilters=(current:JobFilters,next:JobFilters,organizations:RecruitingOrganizationOption[]=[]):JobFilters=>{
  const value={...next};
  if(current.canonical_employer_id!==value.canonical_employer_id){
    const organization=organizations.find(item=>item.value===value.recruiting_organization_id);
    if(!value.canonical_employer_id||organization?.canonical_employer_id!==value.canonical_employer_id)value.recruiting_organization_id='';
  }
  return value;
};
export const patchJobStatus=(data:JobsResponse|undefined,jobId:string,status:ApplicationStatus)=>data?{...data,items:data.items.map(job=>job.job_id===jobId?{...job,applicationStatus:status}:job)}:data;
export const jobTarget=(jobId:string,isMobile:boolean)=>isMobile?`/jobs-next/job/${encodeURIComponent(jobId)}`:jobId;
export const currentJobsResponse=(data:JobsResponse|undefined,error:unknown,page:number)=>!error&&data?.page===page?data:undefined;
