import{api}from'./client';
import type{CurateChatResponse,CurateMessage,FeedbackKind,NotifySettings}from'../types';
export const sendCurateChat=(message:string)=>api<CurateChatResponse>('/api/v2/curate/chat',{method:'POST',body:JSON.stringify({message})});
export const getCurateHistory=(signal?:AbortSignal)=>api<{items:CurateMessage[]}>('/api/v2/curate/history',{signal});
export const clearCurateHistory=()=>api<{ok:boolean}>('/api/v2/curate/clear',{method:'POST',body:'{}'});
export const sendFeedback=(payload:{job_id?:string;kind:FeedbackKind;note?:string;company?:string;position?:string})=>api<{ok:boolean}>('/api/v2/feedback',{method:'POST',body:JSON.stringify(payload)});
export const getNotify=()=>api<{notify:NotifySettings}>('/api/v2/notify');
export const setNotify=(notify_email:boolean)=>api<{notify:NotifySettings}>('/api/v2/notify',{method:'PUT',body:JSON.stringify({notify_email})});
