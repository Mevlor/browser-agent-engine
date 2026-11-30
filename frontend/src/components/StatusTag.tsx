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

const TASK_COLORS: Record<TaskStatus, string> = {
  PENDING: 'default',
  QUEUED: 'gold',
  RUNNING: 'processing',
  SUCCESS: 'success',
  FAILED: 'error',
  CANCELLED: 'default',
  TIMEOUT: 'warning',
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
    <Tag color={TASK_COLORS[status] ?? 'default'} title={status}>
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
