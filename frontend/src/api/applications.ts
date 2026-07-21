import{api}from'./client';import type{Application}from'../types';export const getApplications=()=>api<{items:Application[]}>('/api/v2/applications');
