export type ProfileStatus = 'STOPPED' | 'STARTING' | 'RUNNING' | 'STOPPING' | 'ERROR';
export type TaskStatus =
  | 'PENDING'
  | 'QUEUED'
  | 'RUNNING'
  | 'SUCCESS'
  | 'FAILED'
  | 'CANCELLED'
  | 'TIMEOUT';

export interface Profile {
  id: string;
  name: string;
  port: number;
  user_data_path: string;
  enabled: boolean;
  status: ProfileStatus;
  connected: boolean;
  pid: number | null;
  current_task_id: string | null;
  last_error: string | null;
  debug_url: string;
}

export interface ParamSpec {
  type: 'string' | 'integer' | 'number' | 'boolean' | 'array' | 'object';
  required: boolean;
  default: unknown;
  description: string;
  choices: unknown[] | null;
}

export interface WorkflowInfo {
  id: string;
  name: string;
  version: string;
  description: string;
  category: string;
  entry: string;
  function: string;
  path: string;
  enabled: boolean;
  params: Record<string, ParamSpec>;
  timeout?: number | null;
  valid: boolean;
  error: string | null;
}

export interface WorkflowSource {
  entry: string;
  code: string | null;
  manifest: string | null;
  extra_files: Record<string, string>;
  files: string[];
}

export interface WorkflowDetail extends WorkflowInfo {
  readme: string | null;
  validation: { id: string; version: string | null; valid: boolean; errors: string[] };
}

export interface Task {
  id: string;
  profile_id: string;
  workflow_id: string;
  workflow_name: string;
  profile_name: string;
  workflow_version: string;
  params: Record<string, unknown>;
  status: TaskStatus;
  result: Record<string, unknown> | null;
  error: string | null;
  error_type: string | null;
  attempts: number;
  timeout_seconds: number | null;
  max_runtime_seconds: number | null;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  duration_seconds: number | null;
  batch_id?: string | null;
  schedule_id?: string | null;
  schedule_name?: string | null;
  /** 计划目标的账号标签（同一浏览器多账号时用于区分，如店铺名） */
  target_label?: string;
}

/** 一次触发形成的批次（任务中心分组视图的一行） */
export interface TaskBatch {
  batch_id: string;
  trigger_at: string | null;
  last_at: string | null;
  total: number;
  /** 子任务是否被截断（每批只返回最近 20 条，避免轮询响应过大） */
  tasks_truncated?: boolean;
  counts: Partial<Record<TaskStatus, number>>;
  workflow_id: string | null;
  workflow_name: string | null;
  schedule_id: string | null;
  schedule_name: string | null;
  tasks: Task[];
}

export interface TaskLog {
  id: number;
  task_id: string;
  level: string;
  message: string;
  created_at: string;
}

export interface Artifact {
  name: string;
  size: number;
  modified_at: string;
  url: string;
}

export interface TaskResult {
  task_id: string;
  status: TaskStatus;
  success: boolean;
  /** 任务本身是否成功（与接口层 success 区分） */
  task_success: boolean | null;
  result: Record<string, unknown> | null;
  error: string | null;
  error_type: string | null;
  duration_seconds: number | null;
  screenshots: Artifact[];
  files: Artifact[];
}

export interface SchedulerStatus {
  running: { task_id: string; profile_id: string }[];
  queued: Record<string, number>;
  max_concurrent_profiles: number;
  started: boolean;
  orphaned_threads: number;
  degraded: boolean;
}

export interface SystemStatus {
  version: string;
  started: boolean;
  started_at: string | null;
  uptime_seconds: number | null;
  profiles: {
    total: number;
    running: number;
    items: { id: string; name: string; port: number; status: ProfileStatus; pid: number | null }[];
  };
  workflows: { total: number; enabled: number; invalid: number };
  tasks: Record<TaskStatus, number>;
  scheduler: SchedulerStatus;
  auth: { token_required: boolean };
  server: { host: string; port: number; source: 'cli' | 'config' };
  cleanup: {
    last_run: string | null;
    trigger: string | null;
    retention_days: number;
    removed_artifact_dirs: number;
    removed_logs: number;
    next_run: string | null;
    ok: boolean | null;
  };
  system: {
    cpu_percent: number;
    memory_percent: number;
    memory_used_mb: number;
    python: string;
    platform: string;
  };
}

export interface AppSettings {
  server: {
    host: string;
    port: number;
    allow_remote: boolean;
    auth_token?: string;
    auth_token_set?: boolean;
  };
  runtime?: { host: string; port: number; source: 'cli' | 'config' };
  scheduler: {
    max_concurrent_profiles: number;
    default_timeout: number;
    retry_times: number;
    auto_retry: boolean;
  };
  browser: {
    executable_path: string;
    headless: boolean;
    keep_alive: boolean;
    close_after_task: boolean;
    launch_timeout: number;
    extra_args: string[];
  };
  storage: {
    database: string;
    logs: string;
    downloads: string;
    screenshots: string;
    profiles: string;
    workflows: string;
    log_retention_days: number;
    artifact_retention_days: number;
  };
}

export interface UpdateSettingsResult {
  settings: AppSettings;
  applied: string[];
  changed: string[];
  requires_restart: string[];
}

export interface WorkflowMetrics {
  workflow_id: string;
  workflow_name: string;
  exists: boolean;
  total: number;
  finished: number;
  SUCCESS: number;
  FAILED: number;
  CANCELLED: number;
  TIMEOUT: number;
  success_rate: number | null;
  p50_seconds: number | null;
  p95_seconds: number | null;
  avg_seconds: number | null;
}

export interface OverviewDaily {
  date: string;
  tasks: number;
  success: number;
  failed: number;
  runtime_seconds: number;
}

export interface OverviewRanking {
  workflow_id: string;
  workflow_name: string;
  exists: boolean;
  total: number;
  success: number;
  finished: number;
  success_rate: number | null;
  runtime_seconds: number;
  avg_seconds: number | null;
}

export interface Overview {
  generated_at: string;
  window_days: number;
  totals: { tasks: number; runtime_seconds: number; success: number; failed: number };
  daily: OverviewDaily[];
  ranking: OverviewRanking[];
}

export interface Metrics {
  window_days: number;
  generated_at: string;
  total: number;
  workflows: WorkflowMetrics[];
  errors: { error_type: string; count: number }[];
}

export interface CredentialMeta {
  alias: string;
  fields: string[];
  updated_at: string | null;
}

export interface CredentialImportRow {
  alias: string;
  fields: string[];
  masked: Record<string, string>;
  will_overwrite: boolean;
}

export interface CredentialImportPreview {
  import_id: string;
  rows: CredentialImportRow[];
  total: number;
}

export interface LibModuleMeta {
  name: string;
  size: number;
  updated_at: string | null;
  /** 引用该模块的 Workflow 数量与清单（静态扫描 import 得出） */
  ref_count: number;
  used_by: string[];
  /** 引用方展示名（名称（ID）），用于 tooltip 更直观 */
  used_by_labels?: string[];
  /** 结构化引用：名称 + ID，前端按「名称（主）+ ID（辅）」逐行展示 */
  references?: { id: string; name: string }[];
}

export interface ScheduleTarget {
  profile_id: string;
  /** 该账号的参数覆盖；不填则只用公共参数 */
  params?: Record<string, unknown>;
}

export interface ScheduleInfo {
  id: string;
  name: string;
  workflow_id: string;
  targets: ScheduleTarget[];
  profile_ids: string[];
  /** 账号字段（如 shop）：同一浏览器多账号时用它区分；空 = 一个浏览器一条目标 */
  account_param?: string;
  params: Record<string, unknown>;
  mode: 'minutely' | 'hourly' | 'daily' | 'weekly' | 'monthly' | 'cron';
  cron: string;
  description: string;
  schedule_type: 'interval' | 'daily' | 'cron';
  interval_minutes: number;
  time_of_day: string;
  enabled: boolean;
  next_run_at: string | null;
  last_run_at: string | null;
  last_task_id: string | null;
  last_error: string | null;
}
