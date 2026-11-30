import type { ProfileStatus, TaskStatus } from '../types';

/** 界面展示用语：状态、级别、错误类型一律翻成中文，原始枚举值只留在 tooltip 里备用。 */

const TASK_STATUS_LABELS: Record<TaskStatus, string> = {
  PENDING: '等待',
  QUEUED: '排队',
  RUNNING: '执行中',
  SUCCESS: '成功',
  FAILED: '失败',
  CANCELLED: '已取消',
  TIMEOUT: '超时',
};

const PROFILE_STATUS_LABELS: Record<ProfileStatus, string> = {
  STOPPED: '已停止',
  STARTING: '启动中',
  RUNNING: '运行中',
  STOPPING: '停止中',
  ERROR: '错误',
};

const LEVEL_LABELS: Record<string, string> = {
  DEBUG: '调试',
  INFO: '信息',
  WARNING: '警告',
  WARN: '警告',
  ERROR: '错误',
};

/** 常见错误类型 → 人话。Workflow 里抛的自定义异常查不到时保留原名。 */
const ERROR_TYPE_LABELS: Record<string, string> = {
  BrowserStartError: '浏览器启动失败',
  WorkflowExecutionError: 'Workflow 执行失败',
  WorkflowLoadError: 'Workflow 加载失败',
  WorkflowParamError: '参数校验失败',
  WorkflowInvalid: 'Workflow 定义无效',
  WorkflowNotFound: 'Workflow 不存在',
  TaskCancelled: '任务被取消',
  TaskStateError: '任务状态冲突',
  TaskNotFound: '任务不存在',
  ElementNotFoundError: '页面元素未找到',
  TimeoutError: '执行超时',
  ProfileIsolated: 'Profile 被隔离',
  ProfileInUse: 'Profile 已被占用',
  PortAlreadyInUse: '端口被占用',
  SchedulerDegraded: '调度器已降级',
  KnowledgeError: '经验库写入失败',
};

export function taskStatusLabel(status: TaskStatus): string {
  return TASK_STATUS_LABELS[status] ?? status;
}

export function profileStatusLabel(status: ProfileStatus): string {
  return PROFILE_STATUS_LABELS[status] ?? status;
}

export function levelLabel(level: string): string {
  return LEVEL_LABELS[level] ?? level;
}

export function errorTypeLabel(errorType: string | null | undefined): string {
  if (!errorType) return '-';
  return ERROR_TYPE_LABELS[errorType] ?? errorType;
}
