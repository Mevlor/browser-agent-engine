import { Button, Checkbox, Empty, Input, Space, Typography } from 'antd';
import { useMemo, useState } from 'react';

import type { Profile } from '../types';

interface Props {
  value?: string[];
  onChange?: (value: string[]) => void;
  profiles: Profile[];
}

/**
 * 账号勾选列表：一次展开、逐行打勾，不用每选一个就重新打开下拉。
 * 用在计划任务表单的「用哪些浏览器」。
 */
export default function ProfileCheckList({ value = [], onChange, profiles }: Props) {
  const [keyword, setKeyword] = useState('');

  const filtered = useMemo(() => {
    const text = keyword.trim().toLowerCase();
    if (!text) return profiles;
    return profiles.filter(
      (item) =>
        (item.name || '').toLowerCase().includes(text) || item.id.toLowerCase().includes(text),
    );
  }, [profiles, keyword]);

  const selectableIds = filtered.filter((item) => item.enabled).map((item) => item.id);
  const allChecked =
    selectableIds.length > 0 && selectableIds.every((id) => value.includes(id));

  const toggle = (id: string, checked: boolean) => {
    onChange?.(checked ? [...value, id] : value.filter((item) => item !== id));
  };

  return (
    <div style={{ border: '1px solid #d9d9d9', borderRadius: 6, padding: 8 }}>
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          marginBottom: 6,
          gap: 8,
        }}
      >
        <Input
          allowClear
          size="small"
          placeholder="搜索账号"
          value={keyword}
          onChange={(event) => setKeyword(event.target.value)}
          style={{ width: 200 }}
        />
        <Space size={4}>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            已选 {value.length}
          </Typography.Text>
          <Button
            size="small"
            type="link"
            disabled={!selectableIds.length || allChecked}
            onClick={() => onChange?.(Array.from(new Set([...value, ...selectableIds])))}
          >
            全选
          </Button>
          <Button size="small" type="link" disabled={!value.length} onClick={() => onChange?.([])}>
            清空
          </Button>
        </Space>
      </div>
      <div style={{ maxHeight: 240, overflowY: 'auto' }}>
        {filtered.length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="没有匹配的账号" />
        ) : (
          filtered.map((item) => (
            <div key={item.id} style={{ padding: '2px 2px' }}>
              <Checkbox
                checked={value.includes(item.id)}
                disabled={!item.enabled}
                onChange={(event) => toggle(item.id, event.target.checked)}
              >
                {item.name ? `${item.name}（${item.id}）` : item.id}
                {!item.enabled && (
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    {' '}
                    · 已停用
                  </Typography.Text>
                )}
              </Checkbox>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
