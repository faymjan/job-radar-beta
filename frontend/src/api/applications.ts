import{api}from'./client';import type{Application}from'../types';export const getApplications=(signal?:AbortSignal)=>api<{items:Application[]}>('/api/v2/applications',{signal});
