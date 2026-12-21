import { Tag } from 'antd';

import type { ProfileStatus, TaskStatus } from '../types';
import { levelLabel, profileStatusLabel, taskStatusLabel } from '../utils/labels';

const PROFILE_COLORS: Record<ProfileStatus, string> = {
  STOPPED: 'default',
  STARTING: 'processing',
  RUNNING: 'success',
  STOPPING: 'warning',
  ERROR: 'error',
};

//: 任务状态统一配色：7 种状态 7 种颜色，任务列表、批次标签、详情共用
//: 灰=未开始、金=排队、蓝=执行中、绿=成功、红=失败、橙=超时、紫=已取消
export const TASK_STATUS_COLORS: Record<TaskStatus, string> = {
  PENDING: 'default',
  QUEUED: 'gold',
  RUNNING: 'processing',
  SUCCESS: 'success',
  FAILED: 'error',
  TIMEOUT: 'orange',
  CANCELLED: 'purple',
};

export function ProfileStatusTag({ status }: { status: ProfileStatus }) {
  return (
    <Tag color={PROFILE_COLORS[status] ?? 'default'} title={status}>
      {profileStatusLabel(status)}
    </Tag>
  );
}

export function TaskStatusTag({ status }: { status: TaskStatus }) {
  return (
    <Tag color={TASK_STATUS_COLORS[status] ?? 'default'} title={status}>
      {taskStatusLabel(status)}
    </Tag>
  );
}

export function LevelTag({ level }: { level: string }) {
  const color = level === 'ERROR' ? 'error' : level === 'WARNING' ? 'warning' : 'default';
  return (
    <Tag color={color} title={level}>
      {levelLabel(level)}
    </Tag>
  );
}

export const isTerminal = (status: TaskStatus) =>
  ['SUCCESS', 'FAILED', 'CANCELLED', 'TIMEOUT'].includes(status);
