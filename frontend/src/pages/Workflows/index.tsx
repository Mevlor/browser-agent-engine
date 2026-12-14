import { ImportOutlined, ReloadOutlined } from '@ant-design/icons';
import {
  Alert,
  App as AntdApp,
  Button,
  Card,
  Descriptions,
  Modal,
  Space,
  Spin,
  Switch,
  Table,
  Tabs,
  Tag,
  Typography,
  Upload,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { Link } from 'react-router-dom';
import { useEffect, useRef, useState } from 'react';

import { api, extractError } from '../../api/client';
import MarkdownView from '../../components/MarkdownView';
import SearchBox from '../../components/SearchBox';
import type { ParamSpec, WorkflowDetail, WorkflowInfo, WorkflowSource } from '../../types';

/** 只读代码视图：左侧行号、右侧源码，整体滚动，不做编辑。 */
function CodeView({ code, height = 520, wrap = false }: { code: string; height?: number; wrap?: boolean }) {
  const lines = code.split('\n');
  return (
    <div
      style={{
        display: 'flex',
        maxHeight: height,
        overflow: 'auto',
        background: '#fafafa',
        border: '1px solid #f0f0f0',
        borderRadius: 6,
        fontFamily: 'Consolas, monospace',
        fontSize: 12.5,
        lineHeight: 1.65,
      }}
    >
      <pre
        style={{
          margin: 0,
          padding: '10px 10px 10px 14px',
          color: '#bbb',
          textAlign: 'right',
          userSelect: 'none',
          borderRight: '1px solid #f0f0f0',
        }}
      >
        {lines.map((_, index) => index + 1).join('\n')}
      </pre>
      <pre style={{ margin: 0, padding: '10px 14px', flex: 1, whiteSpace: wrap ? 'pre-wrap' : 'pre' }}>{code}</pre>
    </div>
  );
}

const PARAM_COLUMNS: ColumnsType<{ name: string; spec: ParamSpec }> = [
  { title: '参数', dataIndex: 'name', width: 160 },
  { title: '类型', width: 90, render: (_, row) => <Tag>{row.spec.type}</Tag> },
  { title: '必填', width: 70, render: (_, row) => (row.spec.required ? '是' : '否') },
  {
    title: '默认值',
    width: 120,
    render: (_, row) =>
      row.spec.default === null || row.spec.default === undefined ? '-' : JSON.stringify(row.spec.default),
  },
  { title: '说明', render: (_, row) => row.spec.description || '-' },
];

export default function Workflows() {
  const { message } = AntdApp.useApp();
  const [items, setItems] = useState<WorkflowInfo[]>([]);
  const loadSeq = useRef(0);
  const detailSeq = useRef(0);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [loading, setLoading] = useState(false);
  const [keyword, setKeyword] = useState('');
  const [detail, setDetail] = useState<WorkflowDetail | null>(null);
  const [detailOpen, setDetailOpen] = useState(false);
  const [source, setSource] = useState<WorkflowSource | null>(null);
  const [sourceLoading, setSourceLoading] = useState(false);
  const [sourceError, setSourceError] = useState('');
  const [activeFile, setActiveFile] = useState('');

  const load = async () => {
    const seq = ++loadSeq.current;
    setLoading(true);
    try {
      const result = await api.listWorkflows({
        limit: pageSize,
        offset: (page - 1) * pageSize,
        q: keyword.trim() || undefined,
      });
      if (seq !== loadSeq.current) return;
      setItems(result.items);
      setTotal(result.total);
    } catch (exc) {
      if (seq === loadSeq.current) message.error(extractError(exc));
    } finally {
      if (seq === loadSeq.current) setLoading(false);
    }
  };

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page, pageSize, keyword]);

  const rescan = async () => {
    setLoading(true);
    try {
      await api.rescanWorkflows();
      // 扫描结果可能改变条目数：回到第一页并同步 total，避免分页器与行数不一致
      const result = await api.listWorkflows({ limit: pageSize, offset: 0 });
      setPage(1);
      setItems(result.items);
      setTotal(result.total);
      message.success(`已重新扫描，共 ${result.total} 个 Workflow`);
    } catch (exc) {
      message.error(extractError(exc));
    } finally {
      setLoading(false);
    }
  };

  const openDetail = async (id: string) => {
    const seq = ++detailSeq.current;
    try {
      const workflow = await api.getWorkflow(id);
      if (seq !== detailSeq.current) return; // 快速点两行时只认最后一次
      setDetail(workflow);
      setDetailOpen(true);
      setSource(null);
      setSourceError('');
      setSourceLoading(true);
      try {
        const loaded = await api.getWorkflowSource(id, workflow.version);
        if (seq !== detailSeq.current) return;
        setSource(loaded);
        setActiveFile(loaded.entry);
      } catch (error) {
        if (seq === detailSeq.current) setSourceError(extractError(error));
      } finally {
        if (seq === detailSeq.current) setSourceLoading(false);
      }
    } catch (exc) {
      if (seq === detailSeq.current) message.error(extractError(exc));
    }
  };

  const sourceFiles = source
    ? [
        { name: source.entry, code: source.code ?? '' },
        ...Object.entries(source.extra_files).map(([name, code]) => ({ name, code })),
        { name: 'manifest.json', code: source.manifest ?? '' },
      ]
    : [];
  const activeCode = sourceFiles.find((file) => file.name === activeFile)?.code ?? sourceFiles[0]?.code ?? '';

  const toggle = async (record: WorkflowInfo, enabled: boolean) => {
    try {
      const updated = enabled
        ? await api.enableWorkflow(record.id)
        : await api.disableWorkflow(record.id);
      message.success(`${record.id} 已${updated.enabled ? '启用' : '停用'}`);
      await load();
    } catch (exc) {
      message.error(extractError(exc));
    }
  };

  const columns: ColumnsType<WorkflowInfo> = [
    {
      title: '名称',
      dataIndex: 'name',
      render: (name: string, record) => (
        <a onClick={() => openDetail(record.id)}>{name || record.id}</a>
      ),
    },
    {
      title: 'ID',
      dataIndex: 'id',
      width: 230,
      render: (id: string) => (
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          {id}
        </Typography.Text>
      ),
    },
    { title: '版本', dataIndex: 'version', width: 90 },
    { title: '分类', dataIndex: 'category', width: 110 },
    {
      title: '参数',
      width: 80,
      render: (_, record) => Object.keys(record.params).length,
    },
    {
      title: '状态',
      width: 120,
      render: (_, record) =>
        record.valid ? <Tag color="success">有效</Tag> : <Tag color="error">定义异常</Tag>,
    },
    {
      title: '启用',
      width: 90,
      render: (_, record) => (
        <Switch size="small" checked={record.enabled} onChange={(checked) => toggle(record, checked)} />
      ),
    },
    {
      title: '操作',
      width: 90,
      render: (_, record) => (
        <Button type="link" size="small" onClick={() => openDetail(record.id)}>
          详情
        </Button>
      ),
    },
  ];

  return (
    <>
      <Card
        size="small"
        bordered={false}
        title="Workflow 资产"
        extra={
          <Space>
            <SearchBox
              value={keyword}
              placeholder="搜索 ID / 名称 / 分类"
              onChange={(value) => {
                setKeyword(value);
                setPage(1);
              }}
            />
            <Link to="/workflows/lib">
              <Button size="small">公共步骤库</Button>
            </Link>
            <Button icon={<ReloadOutlined />} size="small" onClick={rescan}>
              重新扫描
            </Button>
            <Upload
              accept=".zip"
              showUploadList={false}
              beforeUpload={async (file) => {
                try {
                  const imported = await api.importWorkflow(file as File);
                  message.success(`已导入 ${imported.id}@${imported.version}`);
                  await load();
                } catch (exc) {
                  message.error(extractError(exc));
                }
                return false;
              }}
            >
              <Button size="small" type="primary" icon={<ImportOutlined />}>
                导入 ZIP
              </Button>
            </Upload>
          </Space>
        }
      >
        <Table
          rowKey={(record) => `${record.id}@${record.version}`}
          size="small"
          loading={loading}
          columns={columns}
          dataSource={items}
          pagination={{
            current: page,
            pageSize,
            total,
            showSizeChanger: true,
            pageSizeOptions: [20, 50, 100],
            showTotal: (count) => `共 ${count} 个 Workflow`,
            onChange: (nextPage, nextSize) => {
              setPage(nextPage);
              setPageSize(nextSize);
            },
          }}
          scroll={{ x: 900 }}
          expandable={{
            expandedRowRender: (record) => (
              <Typography.Text type="secondary">{record.description || '（无描述）'}</Typography.Text>
            ),
          }}
        />
      </Card>

      <Modal
        title={detail ? `${detail.name || detail.id} · ${detail.id}@${detail.version}` : 'Workflow 详情'}
        open={detailOpen}
        onCancel={() => setDetailOpen(false)}
        footer={null}
        width={1080}
        destroyOnHidden
        styles={{ body: { maxHeight: '78vh', overflowY: 'auto' } }}
      >
        {detail && (
          <Tabs
            items={[
              {
                key: 'overview',
                label: '概览',
                children: (
                  <Space direction="vertical" size={16} style={{ width: '100%' }}>
                    {detail.validation.errors.length > 0 && (
                      <Alert
                        type="error"
                        showIcon
                        message="校验未通过"
                        description={detail.validation.errors.join('；')}
                      />
                    )}
                    <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                      <Button
                        size="small"
                        onClick={async () => {
                          try {
                            await api.downloadWorkflowExport(detail.id, detail.version);
                          } catch (error) {
                            message.error(extractError(error));
                          }
                        }}
                      >
                        导出 ZIP
                      </Button>
                    </div>
                    <Descriptions size="small" column={1} bordered>
                      <Descriptions.Item label="描述">{detail.description || '-'}</Descriptions.Item>
                      <Descriptions.Item label="分类">{detail.category}</Descriptions.Item>
                      <Descriptions.Item label="入口">
                        {detail.entry} · {detail.function}()
                      </Descriptions.Item>
                      <Descriptions.Item label="目录">{detail.path}</Descriptions.Item>
                      <Descriptions.Item label="状态">
                        {detail.enabled ? <Tag color="success">已启用</Tag> : <Tag>已停用</Tag>}
                      </Descriptions.Item>
                    </Descriptions>

                    <div>
                      <Typography.Title level={5}>参数定义</Typography.Title>
                      <Table
                        rowKey="name"
                        size="small"
                        pagination={false}
                        columns={PARAM_COLUMNS}
                        dataSource={Object.entries(detail.params).map(([name, spec]) => ({ name, spec }))}
                        locale={{ emptyText: '该 Workflow 不需要参数' }}
                      />
                    </div>
                  </Space>
                ),
              },
              {
                key: 'readme',
                label: 'README',
                children: (
                  <MarkdownView text={detail.readme || '（未提供 README.md）'} height={560} />
                ),
              },
              {
                key: 'code',
                label: '代码',
                children: sourceLoading ? (
                  <div style={{ padding: 40, textAlign: 'center' }}>
                    <Spin />
                  </div>
                ) : sourceError ? (
                  <Alert
                    type="warning"
                    showIcon
                    message="读取源码失败"
                    description={`${sourceError}（源码接口需要重启引擎后才会生效）`}
                  />
                ) : sourceFiles.length ? (
                  <Space direction="vertical" size={12} style={{ width: '100%' }}>
                    <Space wrap size={6}>
                      {sourceFiles.map((file) => (
                        <Button
                          key={file.name}
                          size="small"
                          type={file.name === (activeFile || sourceFiles[0].name) ? 'primary' : 'default'}
                          onClick={() => setActiveFile(file.name)}
                        >
                          {file.name}
                        </Button>
                      ))}
                    </Space>
                    <CodeView code={activeCode} height={560} />
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      只读视图；要改代码请通过 MCP 写流程，或在 workdir 里编辑后重新扫描。
                    </Typography.Text>
                  </Space>
                ) : (
                  <Typography.Text type="secondary">没有读取到源码</Typography.Text>
                ),
              },
            ]}
          />
        )}
      </Modal>
    </>
  );
}
