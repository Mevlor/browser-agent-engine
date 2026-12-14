import { Alert, App as AntdApp, Button, Card, Input, Modal, Space, Table, Tag, Tooltip } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { useCallback, useEffect, useState } from 'react';

import { api, extractError } from '../../api/client';
import SearchBox from '../../components/SearchBox';
import type { LibModuleMeta } from '../../types';
import { formatTime } from '../../utils/format';

/** _lib 公共步骤库管理：跨 Workflow 复用的代码模块（AI 经 MCP 读写，人在这里管理）。 */
export default function LibModules() {
  const { message } = AntdApp.useApp();
  const [items, setItems] = useState<LibModuleMeta[]>([]);
  const [loading, setLoading] = useState(false);
  const [editorOpen, setEditorOpen] = useState(false);
  const [name, setName] = useState('');
  const [source, setSource] = useState('');
  const [isNew, setIsNew] = useState(false);
  const [saving, setSaving] = useState(false);
  const [editingRefs, setEditingRefs] = useState<string[]>([]);
  const [keyword, setKeyword] = useState('');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      setItems(await api.listLibModules());
    } catch (error) {
      message.error(extractError(error));
    } finally {
      setLoading(false);
    }
  }, [message]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const openNew = () => {
    setIsNew(true);
    setEditingRefs([]);
    setName('');
    setSource('"""公共步骤：说明用途与用法。"""\n\n\ndef helper():\n    ...\n');
    setEditorOpen(true);
  };

  const openEdit = async (record: LibModuleMeta) => {
    try {
      const module = await api.getLibModule(record.name);
      setIsNew(false);
      setEditingRefs(record.used_by_labels ?? record.used_by ?? []);
      setName(module.name);
      setSource(module.source);
      setEditorOpen(true);
    } catch (error) {
      message.error(extractError(error));
    }
  };

  const save = async () => {
    const trimmed = name.trim();
    if (!trimmed) {
      message.warning('请填写模块名');
      return;
    }
    setSaving(true);
    try {
      await api.writeLibModule(trimmed, source);
      message.success('已保存，引用它的 Workflow 自动热重载');
      setEditorOpen(false);
      void refresh();
    } catch (error) {
      message.error(extractError(error));
    } finally {
      setSaving(false);
    }
  };

  const visible = items.filter((item) => {
    const text = keyword.trim().toLowerCase();
    if (!text) return true;
    return (
      item.name.toLowerCase().includes(text) ||
      item.used_by.some((workflowId) => workflowId.toLowerCase().includes(text))
    );
  });

  const columns: ColumnsType<LibModuleMeta> = [
    {
      title: '模块',
      dataIndex: 'name',
      render: (value: string) => <Tag>_lib/{value}</Tag>,
    },
    {
      title: '被引用',
      dataIndex: 'ref_count',
      width: 110,
      render: (count: number, record) =>
        count > 0 ? (
          <Tooltip
            overlayInnerStyle={{ maxWidth: 460 }}
            title={
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                {(record.references ?? []).length > 0
                  ? record.references!.map((ref) => (
                      <div
                        key={ref.id}
                        style={{ display: 'flex', alignItems: 'baseline', gap: 8, whiteSpace: 'nowrap' }}
                      >
                        <span
                          title={ref.name || ref.id}
                          style={{ maxWidth: 260, overflow: 'hidden', textOverflow: 'ellipsis' }}
                        >
                          {ref.name || ref.id}
                        </span>
                        {ref.name && ref.name !== ref.id && (
                          <span
                            title={ref.id}
                            style={{
                              maxWidth: 220,
                              overflow: 'hidden',
                              textOverflow: 'ellipsis',
                              fontSize: 11,
                              color: 'rgba(255, 255, 255, 0.55)',
                            }}
                          >
                            {ref.id}
                          </span>
                        )}
                      </div>
                    ))
                  : (record.used_by_labels ?? record.used_by).map((label) => (
                      <div key={label}>{label}</div>
                    ))}
              </div>
            }
          >
            <Tag color="blue">{count} 个流程</Tag>
          </Tooltip>
        ) : (
          <Tag>未引用</Tag>
        ),
    },
    {
      title: '大小',
      dataIndex: 'size',
      width: 90,
      render: (value: number) => `${Math.max(1, Math.round(value / 1024))} KB`,
    },
    {
      title: '更新时间',
      dataIndex: 'updated_at',
      width: 170,
      render: (value: string | null) => (value ? formatTime(value) : '-'),
    },
    {
      title: '操作',
      width: 130,
      render: (_, record) => (
        <Button size="small" type="link" onClick={() => openEdit(record)}>
          查看 / 编辑
        </Button>
      ),
    },
  ];

  return (
    <Card
      size="small"
      bordered={false}
      title={`公共步骤库（_lib，${items.length} 个模块）`}
      extra={
        <Space>
          <SearchBox
            value={keyword}
            placeholder="搜索模块名 / 引用的流程"
            onChange={(value) => {
              setKeyword(value);
              setPage(1);
            }}
          />
          <Button size="small" type="primary" onClick={openNew}>
            新建模块
          </Button>
        </Space>
      }
    >
      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 12 }}
        message="跨 Workflow 复用的代码放这里，Workflow 里用 from _lib.模块名 import 函数 引用"
        description="弹窗处理、验证码客户端、站点适配等公共逻辑只写一份；保存后引用它的 Workflow 自动热重载。"
      />
      <Table
        rowKey="name"
        size="small"
        columns={columns}
        dataSource={visible}
        loading={loading}
        pagination={{
          current: page,
          pageSize,
          showSizeChanger: true,
          pageSizeOptions: [20, 50, 100],
          onChange: (nextPage, nextSize) => {
            setPage(nextPage);
            setPageSize(nextSize);
          },
          showTotal: (count) => `共 ${count} 个模块`,
        }}
        locale={{ emptyText: '还没有公共库模块' }}
      />
      <Modal
        title={isNew ? '新建公共库模块' : `编辑：_lib/${name}`}
        open={editorOpen}
        onCancel={() => setEditorOpen(false)}
        onOk={save}
        okText="保存"
        confirmLoading={saving}
        width="clamp(960px, 62vw, 1680px)"
        className="app-modal"
        destroyOnHidden
        styles={{ body: { height: 'clamp(520px, 74vh, 1560px)' } }}
      >
        <div style={{ display: 'flex', flexDirection: 'column', height: '100%', gap: 12 }}>
          {!isNew && editingRefs.length > 0 && (
            <Alert
              type="warning"
              showIcon
              message={`该模块正被 ${editingRefs.length} 个流程引用`}
              description={`${editingRefs.join('、')}；保存后它们会立即热重载，公共库不在快照范围内，改坏了不能一键回滚。`}
            />
          )}
          {isNew && (
            <Input
              value={name}
              addonBefore="_lib/"
              placeholder="模块名，如 popups.py 或 sites/jd.py"
              onChange={(e) => setName(e.target.value)}
            />
          )}
          <div style={{ flex: 1, minHeight: 0 }}>
            <Input.TextArea
              value={source}
              onChange={(e) => setSource(e.target.value)}
              style={{
                height: '100%',
                resize: 'none',
                fontFamily: 'Consolas, monospace',
                fontSize: 13,
                lineHeight: 1.65,
              }}
            />
          </div>
        </div>
      </Modal>
    </Card>
  );
}
