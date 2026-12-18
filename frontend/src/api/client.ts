import axios, { AxiosError } from 'axios';

import type { AppSettings, Artifact, CredentialImportPreview, CredentialMeta, LibModuleMeta, Metrics, Overview, Profile, ScheduleInfo, ScheduleTarget, SystemStatus, Task, TaskBatch, TaskLog, TaskResult, TaskStatus, UpdateSettingsResult, WorkflowDetail, WorkflowInfo } from '../types';

const http = axios.create({ baseURL: '/api', timeout: 30000 });

/** Blob 触发浏览器下载（带附件头由后端负责，这里只负责落盘） */
function saveBlob(data: Blob, filename: string) {
  const objectUrl = URL.createObjectURL(data);
  const link = document.createElement('a');
  link.href = objectUrl;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
}

// 配置了服务端访问令牌时（server.auth_token），从 localStorage 读取并附带
http.interceptors.request.use((config) => {
  const token = localStorage.getItem('ba_token');
  if (token) {
    config.headers.set('X-Auth-Token', token);
  }
  return config;
});

// 401 统一广播：由 App 层的令牌补录弹窗接住（换机器/改令牌后不至于锁死）
http.interceptors.response.use(
  (response) => response,
  (error: AxiosError) => {
    if (error?.response?.status === 401) {
      window.dispatchEvent(new CustomEvent('ba:unauthorized'));
    }
    return Promise.reject(error);
  },
);

/** 从后端统一错误结构里提取可读信息 */
export function extractError(error: unknown): string {
  const axiosError = error as AxiosError<{ error?: { message?: string; fields?: { field: string; message: string }[] } }>;
  if (axiosError?.response?.status === 401) {
    return '令牌无效或已变更（服务端重启后才生效），请重新输入访问令牌';
  }
  const payload = axiosError?.response?.data?.error;
  if (payload) {
    const fields = (payload.fields ?? [])
      .map((f) => ('loc' in f ? `${(f as { loc: (string | number)[] }).loc.join('.')}: ${f.message}` : `${(f as { field: string }).field}: ${f.message}`))
      .join('; ');
    return fields ? `${payload.message}（${fields}）` : payload.message ?? '请求失败';
  }
  if (axiosError?.message) return axiosError.message;
  return String(error);
}

export const api = {
  // ---- system ----
  systemStatus: async (): Promise<SystemStatus> => (await http.get('/system/status')).data,
  testToken: async (token: string): Promise<'ok' | 'invalid' | 'disabled'> => {
    // 先确认服务端运行时是否真的启用了鉴权，否则任何令牌都会「通过」
    const status = (await http.get('/system/status')).data as SystemStatus;
    if (!status.auth?.token_required) return 'disabled';
    try {
      await http.get('/system/status', { headers: { 'X-Auth-Token': token } });
      return 'ok';
    } catch {
      return 'invalid';
    }
  },
  metrics: async (days = 7): Promise<Metrics> => (await http.get('/system/metrics', { params: { days } })).data,
  overview: async (days = 14): Promise<Overview> => (await http.get('/system/overview', { params: { days } })).data,
  getSettings: async (): Promise<AppSettings> => (await http.get('/system/settings')).data.settings,
  updateSettings: async (payload: Record<string, unknown>): Promise<UpdateSettingsResult> =>
    (await http.put('/system/settings', payload)).data,

  // ---- profiles ----
  listProfiles: async (params?: {
    limit?: number;
    offset?: number;
    q?: string;
  }): Promise<{ items: Profile[]; total: number }> => {
    const data = (await http.get('/profiles', { params })).data;
    return { items: data.items, total: data.total ?? data.items.length };
  },
  createProfile: async (payload: {
    id: string;
    name?: string;
    port: number;
  }): Promise<Profile> => (await http.post('/profiles', payload)).data.profile,
  updateProfile: async (
    id: string,
    payload: { name?: string; port?: number; enabled?: boolean },
  ): Promise<Profile> => (await http.put(`/profiles/${id}`, payload)).data.profile,
  startProfile: async (id: string): Promise<Profile> =>
    (await http.post(`/profiles/${id}/start`)).data.profile,
  forceKillProfile: async (id: string): Promise<Profile> =>
    (await http.post(`/profiles/${id}/force-kill`)).data.profile,
  stopProfile: async (id: string): Promise<Profile> =>
    (await http.post(`/profiles/${id}/stop`)).data.profile,

  // ---- workflows ----
  listWorkflows: async (params?: {
    category?: string;
    limit?: number;
    offset?: number;
    q?: string;
  }): Promise<{ items: WorkflowInfo[]; total: number }> => {
    const data = (await http.get('/workflows', { params })).data;
    return { items: data.items, total: data.total ?? data.items.length };
  },
  rescanWorkflows: async (): Promise<WorkflowInfo[]> =>
    (await http.post('/workflows/rescan')).data.items,
  getWorkflow: async (id: string): Promise<WorkflowDetail> =>
    (await http.get(`/workflows/${id}`)).data.workflow,
  getWorkflowSource: async (
    id: string,
    version?: string,
  ): Promise<{
    entry: string;
    code: string | null;
    manifest: string | null;
    extra_files: Record<string, string>;
    files: string[];
  }> => (await http.get(`/workflows/${id}/source`, { params: { version } })).data.source,
  enableWorkflow: async (id: string): Promise<WorkflowInfo> =>
    (await http.post(`/workflows/${id}/enable`)).data.workflow,
  disableWorkflow: async (id: string): Promise<WorkflowInfo> =>
    (await http.post(`/workflows/${id}/disable`)).data.workflow,
  importWorkflow: async (file: File): Promise<WorkflowInfo> => {
    const form = new FormData();
    form.append('file', file);
    return (await http.post('/workflows/import', form)).data.workflow;
  },

  // ---- tasks ----
  listTasks: async (params: {
    profile?: string;
    workflow?: string;
    status?: TaskStatus | string;
    q?: string;
    limit?: number;
    offset?: number;
  }): Promise<{ items: Task[]; total: number }> => {
    const data = (await http.get('/tasks', { params })).data;
    return { items: data.items, total: data.total };
  },
  listTaskBatches: async (params: {
    profile?: string;
    workflow?: string;
    status?: TaskStatus | string;
    schedule_id?: string;
    q?: string;
    limit?: number;
    offset?: number;
  }): Promise<{ items: TaskBatch[]; ungrouped: Task[]; total: number }> => {
    const data = (await http.get('/tasks/batches', { params })).data;
    return { items: data.items, ungrouped: data.ungrouped, total: data.total };
  },
  // 下载走带令牌的请求再落成 Blob：window.open 无法携带 X-Auth-Token，启用令牌后会 401
  retryBatch: async (
    batchId: string,
  ): Promise<{ retried: string[]; failed: { task_id: string; reason: string }[] }> => {
    const data = (await http.post(`/tasks/batches/${encodeURIComponent(batchId)}/retry`)).data;
    return { retried: data.retried, failed: data.failed };
  },
  downloadWorkflowExport: async (id: string, version?: string): Promise<void> => {
    const response = await http.get('/workflows/export', {
      params: version ? { workflow_id: id, version } : { workflow_id: id },
      responseType: 'blob',
    });
    saveBlob(response.data as Blob, `${id.replace(/[\\/]/g, '_')}${version ? `@${version}` : ''}.zip`);
  },
  downloadTaskArchive: async (id: string): Promise<void> => {
    const response = await http.get(`/tasks/${id}/archive`, { responseType: 'blob' });
    saveBlob(response.data as Blob, `${id}.zip`);
  },
  getTask: async (id: string): Promise<Task> => (await http.get(`/tasks/${id}`)).data.task,
  submitTask: async (payload: {
    workflow: string;
    profile: string;
    params: Record<string, unknown>;
    timeout?: number;
    max_runtime?: number;
  }): Promise<{ task_id: string; status: TaskStatus }> => (await http.post('/tasks', payload)).data,
  cancelTask: async (id: string): Promise<Task> => (await http.post(`/tasks/${id}/cancel`)).data.task,
  retryTask: async (id: string): Promise<Task> => (await http.post(`/tasks/${id}/retry`)).data.task,

  // ---- results ----
  taskResult: async (id: string): Promise<TaskResult> => (await http.get(`/tasks/${id}/result`)).data,
  taskLogs: async (
    id: string,
    params?: { limit?: number; offset?: number; tail?: boolean; level?: string },
  ): Promise<{ items: TaskLog[]; total: number }> => {
    const data = (await http.get(`/tasks/${id}/logs`, { params })).data;
    return { items: data.items, total: data.total ?? data.items.length };
  },
  taskFiles: async (id: string): Promise<Artifact[]> => (await http.get(`/tasks/${id}/files`)).data.items,
  taskScreenshots: async (id: string): Promise<Artifact[]> =>
    (await http.get(`/tasks/${id}/screenshots`)).data.items,

  // ---- credentials（写值不回显：接口只回代号/字段名） ----
  listCredentials: async (params?: {
    limit?: number;
    offset?: number;
  }): Promise<{ items: CredentialMeta[]; total: number }> => {
    const data = (await http.get('/credentials', { params })).data;
    return { items: data.items, total: data.total ?? data.items.length };
  },
  upsertCredential: async (payload: {
    alias: string;
    fields: Record<string, string>;
    remove_fields?: string[];
  }): Promise<CredentialMeta> => (await http.put('/credentials', payload)).data.credential,
  deleteCredential: async (alias: string): Promise<boolean> =>
    (await http.delete(`/credentials/${encodeURIComponent(alias)}`)).data.deleted,
  downloadCredentialTemplate: async (): Promise<Blob> =>
    (await http.get('/credentials/template', { responseType: 'blob' })).data,
  previewCredentialImport: async (file: File): Promise<CredentialImportPreview> => {
    const form = new FormData();
    form.append('file', file);
    return (await http.post('/credentials/import/preview', form)).data;
  },
  confirmCredentialImport: async (
    importId: string,
    overwrite: boolean,
  ): Promise<{ imported: string[]; skipped: string[] }> =>
    (await http.post('/credentials/import/confirm', { import_id: importId, overwrite })).data,

  // ---- _lib 公共步骤库 ----
  listLibModules: async (): Promise<LibModuleMeta[]> => (await http.get('/workflows/lib')).data.items,
  getLibModule: async (name: string): Promise<{ name: string; source: string }> =>
    (await http.get('/workflows/lib/module', { params: { name } })).data.module,
  writeLibModule: async (name: string, source: string): Promise<{ name: string; size: number }> =>
    (await http.put('/workflows/lib/module', { name, source })).data.module,

  // ---- 计划任务 ----
  listSchedules: async (): Promise<ScheduleInfo[]> => (await http.get('/schedules')).data.items,
  createSchedule: async (payload: {
    name?: string;
    workflow_id: string;
    targets: ScheduleTarget[];
    params: Record<string, unknown>;
    mode?: string;
    cron?: string;
    enabled: boolean;
  }): Promise<ScheduleInfo> => (await http.post('/schedules', payload)).data.schedule,
  updateSchedule: async (
    id: string,
    payload: Partial<{
      name: string;
      workflow_id: string;
      targets: ScheduleTarget[];
      params: Record<string, unknown>;
      mode: string;
      cron: string;
      enabled: boolean;
    }>,
  ): Promise<ScheduleInfo> => (await http.put(`/schedules/${id}`, payload)).data.schedule,
  deleteSchedule: async (id: string): Promise<boolean> =>
    (await http.delete(`/schedules/${id}`)).data.deleted,
  runSchedule: async (id: string): Promise<{ task_id: string; schedule: ScheduleInfo }> =>
    (await http.post(`/schedules/${id}/run`)).data,
};
