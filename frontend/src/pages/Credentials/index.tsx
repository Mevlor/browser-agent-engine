import {
  App as AntdApp,
  Alert,
  Button,
  Card,
  Checkbox,
  Drawer,
  Input,
  Modal,
  Popconfirm,
  Space,
  Table,
  Tag,
  Typography,
  Upload,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { useCallback, useEffect, useRef, useState } from 'react';

import { api, extractError } from '../../api/client';
import type { CredentialImportPreview, CredentialMeta } from '../../types';
import { formatTime } from '../../utils/format';

interface FieldRow {
  key: number;
  name: string;
  value: string;
  existing: boolean;
  removed: boolean;
}

let rowSeq = 0;
const newRow = (name = '', value = ''): FieldRow => ({
  key: (rowSeq += 1),
  name,
  value,
  existing: false,
  removed: false,
});

export default function Credentials() {
  const { message } = AntdApp.useApp();
  const [items, setItems] = useState<CredentialMeta[]>([]);
  const loadSeq = useRef(0);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [loading, setLoading] = useState(false);

  // 编辑抽屉
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [editingAlias, setEditingAlias] = useState<string | null>(null);
  const [alias, setAlias] = useState('');
  const [rows, setRows] = useState<FieldRow[]>([]);

  // 导入弹窗
  const [importOpen, setImportOpen] = useState(false);
  const [preview, setPreview] = useState<CredentialImportPreview | null>(null);
  const [overwrite, setOverwrite] = useState(false);
  const [importing, setImporting] = useState(false);

  const refresh = useCallback(async () => {
    const seq = ++loadSeq.current;
    setLoading(true);
    try {
      const result = await api.listCredentials({ limit: pageSize, offset: (page - 1) * pageSize });
      if (seq !== loadSeq.current) return;
      setItems(result.items);
      setTotal(result.total);
    } catch (error) {
      if (seq === loadSeq.current) message.error(extractError(error));
    } finally {
      if (seq === loadSeq.current) setLoading(false);
    }
  }, [message, page, pageSize]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const openAdd = () => {
    setEditingAlias(null);
    setAlias('');
    setRows([newRow()]);
    setDrawerOpen(true);
  };

  const openEdit = (record: CredentialMeta) => {
    setEditingAlias(record.alias);
    setAlias(record.alias);
    setRows(record.fields.map((name) => ({ ...newRow(name, ''), existing: true, removed: false })));
    setDrawerOpen(true);
  };

  const save = async () => {
    const trimmed = alias.trim();
    if (!trimmed) {
      message.warning('请填取代号');
      return;
    }
    const fields: Record<string, string> = {};
    const removeFields: string[] = [];
    for (const row of rows) {
      const name = row.name.trim();
      if (!name) continue;
      if (row.removed) {
        if (row.existing) removeFields.push(name);
        continue;
      }
      if (row.value === '' && row.existing) continue; // 留空=保留原值
      if (row.value === '' && !editingAlias) {
        message.warning(`字段 ${name} 的值不能为空`);
        return;
      }
      fields[name] = row.value;
    }
    if (Object.keys(fields).length === 0 && removeFields.length === 0) {
      message.warning('没有可保存的字段');
      return;
    }
    try {
      await api.upsertCredential({ alias: trimmed, fields, remove_fields: removeFields });
      message.success(editingAlias ? '已更新' : '已添加');
      setDrawerOpen(false);
      void refresh();
    } catch (error) {
      message.error(extractError(error));
    }
  };

  const downloadTemplate = async () => {
    try {
      const blob = await api.downloadCredentialTemplate();
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = 'credentials-template.xlsx';
      link.click();
      URL.revokeObjectURL(url);
    } catch (error) {
      message.error(extractError(error));
    }
  };

  const onUpload = async (file: File) => {
    try {
      const data = await api.previewCredentialImport(file);
      setPreview(data);
      setOverwrite(false);
    } catch (error) {
      message.error(extractError(error));
    }
    return false; // 阻止 antd 自动上传
  };

  const confirmImport = async () => {
    if (!preview) return;
    setImporting(true);
    try {
      const result = await api.confirmCredentialImport(preview.import_id, overwrite);
      message.success(
        `导入完成：新增/更新 ${result.imported.length} 条${
          result.skipped.length ? `，跳过 ${result.skipped.length} 条（同名未覆盖）` : ''
        }`,
      );
      setImportOpen(false);
      setPreview(null);
      void refresh();
    } catch (error) {
      message.error(extractError(error));
    } finally {
      setImporting(false);
    }
  };

  const columns: ColumnsType<CredentialMeta> = [
    { title: '代号', dataIndex: 'alias', width: 180 },
    {
      title: '字段',
      dataIndex: 'fields',
      render: (fields: string[]) => (
        <Space wrap size={4}>
          {fields.map((name) => (
            <Tag key={name}>{name}</Tag>
          ))}
        </Space>
      ),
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
        <Space size={4}>
          <Button size="small" type="link" onClick={() => openEdit(record)}>
            编辑
          </Button>
          <Popconfirm
            title={`删除凭据 ${record.alias}？`}
            onConfirm={async () => {
              try {
                await api.deleteCredential(record.alias);
                message.success(`已删除 ${record.alias}`);
                await refresh();
              } catch (error) {
                message.error(extractError(error)); // 失败必须有反馈，不能静默留下凭据
              }
            }}
          >
            <Button size="small" type="link" danger>
              删除
            </Button>
          </Popconfirm>
        </Space>
      ),
    },
  ];

  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      <Alert
        type="info"
        showIcon
        message="凭据只存在本机 config/credentials.json，接口不回显值，AI / MCP 不可读"
        description="Workflow 执行时通过 _lib/credentials.load(代号) 读取；密码、API key 等不要走任务参数。"
      />
      <Card
        size="small"
        bordered={false}
        title={`凭据库（${total}）`}
        extra={
          <Space>
            <Button onClick={downloadTemplate}>下载导入模板</Button>
            <Button onClick={() => setImportOpen(true)}>从 Excel 导入</Button>
            <Button type="primary" onClick={openAdd}>
              添加凭据
            </Button>
          </Space>
        }
      >
        <Table
          rowKey="alias"
          columns={columns}
          dataSource={items}
          loading={loading}
          pagination={{
            current: page,
            pageSize,
            total,
            showSizeChanger: true,
            pageSizeOptions: [20, 50, 100],
            showTotal: (count) => `共 ${count} 条凭据`,
            onChange: (nextPage, nextSize) => {
              setPage(nextPage);
              setPageSize(nextSize);
            },
          }}
        />
      </Card>

      <Drawer
        title={editingAlias ? `编辑凭据：${editingAlias}` : '添加凭据'}
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        width={520}
        destroyOnHidden
        extra={
          <Button type="primary" onClick={save}>
            保存
          </Button>
        }
      >
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <div>
            <Typography.Text type="secondary">代号（workflow / AI 只认这个名字）</Typography.Text>
            <Input
              value={alias}
              disabled={editingAlias !== null}
              placeholder="如 shop_pdd"
              onChange={(e) => setAlias(e.target.value)}
            />
          </div>
          <Typography.Text type="secondary">
            {editingAlias ? '字段值留空 = 保留原值；勾选删除 = 移除该字段' : '字段名自定义：username、password、api_key……'}
          </Typography.Text>
          {rows.map((row, index) => (
            <Space key={row.key} style={{ width: '100%' }} align="baseline">
              <Input
                style={{ width: 150 }}
                value={row.name}
                disabled={row.existing}
                placeholder="字段名"
                onChange={(e) => setRows(rows.map((r, i) => (i === index ? { ...r, name: e.target.value } : r)))}
              />
              <Input.Password
                style={{ width: 220 }}
                value={row.value}
                disabled={row.removed}
                placeholder={row.existing ? '留空保留原值' : '值'}
                onChange={(e) => setRows(rows.map((r, i) => (i === index ? { ...r, value: e.target.value } : r)))}
              />
              {row.existing ? (
                <Checkbox
                  checked={row.removed}
                  onChange={(e) => setRows(rows.map((r, i) => (i === index ? { ...r, removed: e.target.checked } : r)))}
                >
                  删除
                </Checkbox>
              ) : (
                <Button
                  size="small"
                  danger
                  onClick={() => setRows(rows.filter((_, i) => i !== index))}
                >
                  移除
                </Button>
              )}
            </Space>
          ))}
          <Button block type="dashed" onClick={() => setRows([...rows, newRow()])}>
            + 加一个字段
          </Button>
        </Space>
      </Drawer>

      <ModalImport
        open={importOpen}
        preview={preview}
        overwrite={overwrite}
        importing={importing}
        onUpload={onUpload}
        onOverwriteChange={setOverwrite}
        onConfirm={confirmImport}
        onClose={() => {
          setImportOpen(false);
          setPreview(null);
        }}
        onTemplate={downloadTemplate}
      />
    </Space>
  );
}

function ModalImport(props: {
  open: boolean;
  preview: CredentialImportPreview | null;
  overwrite: boolean;
  importing: boolean;
  onUpload: (file: File) => Promise<boolean | void>;
  onOverwriteChange: (value: boolean) => void;
  onConfirm: () => void;
  onClose: () => void;
  onTemplate: () => void;
}) {
  return (
    <Modal
      title="从 Excel / CSV 导入"
      open={props.open}
      onCancel={props.onClose}
      onOk={props.preview ? props.onConfirm : undefined}
      okText={props.preview ? '确认导入' : '先上传文件'}
      okButtonProps={{ disabled: !props.preview || props.importing, loading: props.importing }}
      cancelButtonProps={{ disabled: props.importing }}
      width={720}
      destroyOnHidden
    >
      <Space direction="vertical" size={12} style={{ width: '100%' }}>
        <Alert
          type="info"
          showIcon
          message="格式：首列「代号」，表头其余列是字段名，一行一条凭据"
          description={
            <Space>
              <span>不确定格式？</span>
              <Button size="small" onClick={props.onTemplate}>
                下载导入模板
              </Button>
            </Space>
          }
        />
        <Upload accept=".xlsx,.csv" maxCount={1} beforeUpload={(file) => props.onUpload(file) as Promise<void>}>
          <Button>选择文件（.xlsx / .csv）</Button>
        </Upload>
        {props.preview && (
          <>
            <Table
              rowKey="alias"
              size="small"
              pagination={false}
              dataSource={props.preview.rows}
              columns={[
                { title: '代号', dataIndex: 'alias', width: 140 },
                {
                  title: '字段',
                  dataIndex: 'fields',
                  render: (fields: string[]) => fields.join('、'),
                },
                {
                  title: '值',
                  dataIndex: 'masked',
                  render: (masked: Record<string, string>) =>
                    Object.entries(masked)
                      .map(([name, mask]) => `${name}=${mask}`)
                      .join('、'),
                },
                {
                  title: '状态',
                  width: 90,
                  render: (_, row) => (row.will_overwrite ? <Tag color="orange">同名覆盖</Tag> : <Tag color="green">新增</Tag>),
                },
              ]}
            />
            <Checkbox checked={props.overwrite} onChange={(e) => props.onOverwriteChange(e.target.checked)}>
              允许覆盖同名代号（不勾选则跳过同名）
            </Checkbox>
          </>
        )}
      </Space>
    </Modal>
  );
}
