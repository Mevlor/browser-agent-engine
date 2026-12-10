import { ImportOutlined, ReloadOutlined } from '@ant-design/icons';
import {
  Alert,
  App as AntdApp,
  Button,
  Card,
  Descriptions,
  Drawer,
  Space,
  Switch,
  Table,
  Tag,
  Typography,
  Upload,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { Link } from 'react-router-dom';
import { useEffect, useRef, useState } from 'react';

import { api, extractError } from '../../api/client';
import SearchBox from '../../components/SearchBox';
import type { ParamSpec, WorkflowDetail, WorkflowInfo } from '../../types';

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
    } catch (exc) {
      if (seq === detailSeq.current) message.error(extractError(exc));
    }
  };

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

      <Drawer
        title={detail ? `${detail.name} (${detail.id}@${detail.version})` : 'Workflow 详情'}
        width={720}
        open={detailOpen}
        onClose={() => setDetailOpen(false)}
        extra={
          detail && (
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
          )
        }
      >
        {detail && (
          <Space direction="vertical" size={16} style={{ width: '100%' }}>
            {detail.validation.errors.length > 0 && (
              <Alert type="error" showIcon message="校验未通过" description={detail.validation.errors.join('；')} />
            )}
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

            <div>
              <Typography.Title level={5}>README</Typography.Title>
              <Card size="small" styles={{ body: { maxHeight: 320, overflow: 'auto', background: '#fafafa' } }}>
                <pre>{detail.readme || '（未提供 README.md）'}</pre>
              </Card>
            </div>
          </Space>
        )}
      </Drawer>
    </>
  );
}
