import { Button, Checkbox, Empty, Input, Space, Typography } from 'antd';
import { useMemo, useState } from 'react';

import type { Profile } from '../types';

interface Props {
  value?: string[];
  onChange?: (value: string[]) => void;
  profiles: Profile[];
  /** 每账号的参数覆盖（用于在行内显示「已覆盖 N 项 / 使用公共参数」） */
  overrides?: Record<string, Record<string, unknown>>;
  onEditParams?: (profileId: string) => void;
}

/**
 * 账号勾选列表：一次展开、逐行打勾，不用每选一个就重新打开下拉。
 * 用在计划任务表单的「用哪些浏览器」。
 */
export default function ProfileCheckList({
  value = [],
  onChange,
  profiles,
  overrides,
  onEditParams,
}: Props) {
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
          filtered.map((item) => {
            const checked = value.includes(item.id);
            const overrideCount = Object.keys(overrides?.[item.id] || {}).length;
            return (
              <div
                key={item.id}
                style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '2px 2px' }}
              >
                <Checkbox
                  checked={checked}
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
                <span style={{ flex: 1 }} />
                {checked && (
                  <span style={{ fontSize: 12, color: '#8c8c8c' }}>
                    {overrideCount > 0 ? `已覆盖 ${overrideCount} 项参数` : '使用公共参数'}
                  </span>
                )}
                {checked && onEditParams && (
                  <Button size="small" type="link" onClick={() => onEditParams(item.id)}>
                    参数
                  </Button>
                )}
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
