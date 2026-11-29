import dayjs from 'dayjs';

export const formatTime = (value: string | null | undefined) =>
  value ? dayjs(value).format('MM-DD HH:mm:ss') : '-';

export const formatDuration = (seconds: number | null | undefined) =>
  seconds === null || seconds === undefined ? '-' : `${seconds.toFixed(2)}s`;

export const formatSize = (bytes: number) => {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
};
