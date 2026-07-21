export type ApplicationStatus='intended'|'applied'|'written'|'interview'|'offer'|'rejected'|'ignored';
export interface Job{job_id:string;company:string;position:string;location?:string;industry?:string;batch?:string;jiebie_years?:number[];requirements?:string;apply_url?:string;apply_instruction?:string;deadline_status?:string;days_left?:number|null;deadline_at?:string;sources?:string[];data_quality?:string;applicationStatus?:ApplicationStatus|''}
export interface JobsResponse{items:Job[];page:number;pageSize:number;total:number;totalPages:number}
export interface Application{job_id:string;status:ApplicationStatus;note?:string;company:string;position:string;location?:string;updated_at:string}
export interface JobDetailResponse{job:Job;match?:Record<string,unknown>;application?:Application|null}
export interface JobFilters{keyword?:string;company?:string;location?:string;position?:string;jiebie?:string;rec_level?:string;deadline_status?:string;app_status?:string;source?:string;sort?:string;page:number;pageSize:number;selected?:string}
