import { Tooltip, Typography } from 'antd';

/**
 * 名称为主、ID 为辅的展示。
 * 没有名称（或名称与 ID 相同）时只显示 ID。
 */
export function NameId({
  name,
  id,
  showId = true,
}: {
  name?: string | null;
  id: string;
  showId?: boolean;
}) {
  const display = (name ?? '').trim();
  if (!display || display === id) return <span>{id}</span>;
  return (
    <Tooltip title={id}>
      <span>
        {display}
        {showId && (
          <>
            {' '}
            <Typography.Text type="secondary" style={{ fontSize: 11 }}>
              {id}
            </Typography.Text>
          </>
        )}
      </span>
    </Tooltip>
  );
}
