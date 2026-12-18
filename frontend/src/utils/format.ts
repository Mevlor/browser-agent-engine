import dayjs from 'dayjs';

export const formatTime = (value: string | null | undefined) =>
  value ? dayjs(value).format('MM-DD HH:mm:ss') : '-';

export const formatDuration = (seconds: number | null | undefined) =>
  seconds === null || seconds === undefined ? '-' : `${seconds.toFixed(2)}s`;

/** 累计时长：秒 → 「2h 3m 5s / 3m 5s / 5s」（总览页用） */
export const formatLongDuration = (seconds: number | null | undefined) => {
  if (seconds === null || seconds === undefined || Number.isNaN(seconds)) return '-';
  const total = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (hours > 0) return `${hours}h ${minutes}m ${secs}s`;
  if (minutes > 0) return `${minutes}m ${secs}s`;
  return `${secs}s`;
};

export const formatSize = (bytes: number) => {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
};
