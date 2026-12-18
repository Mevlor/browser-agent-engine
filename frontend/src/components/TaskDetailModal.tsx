import { ReloadOutlined } from '@ant-design/icons';
import {
  Alert,
  App as AntdApp,
  Button,
  Descriptions,
  Modal,
  Empty,
  Image,
  Popconfirm,
  Space,
  Table,
  Tabs,
  Tag,
  Typography,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { useEffect, useRef, useState } from 'react';

import { api, extractError } from '../api/client';
import { NameId } from './NameId';
import { isTerminal, LevelTag, TaskStatusTag } from './StatusTag';
import { usePolling } from '../hooks/usePolling';
import type { Artifact, Task, TaskLog, TaskResult } from '../types';
import { formatDuration, formatSize, formatTime } from '../utils/format';
import { errorTypeLabel } from '../utils/labels';

const LOG_COLUMNS: ColumnsType<TaskLog> = [
  {
    title: '时间',
    dataIndex: 'created_at',
    width: 110,
    render: (value: string) => formatTime(value),
  },
  { title: '级别', dataIndex: 'level', width: 90, render: (level: string) => <LevelTag level={level} /> },
  { title: '内容', dataIndex: 'message', render: (text: string) => <pre>{text}</pre> },
];

const FILE_COLUMNS: ColumnsType<Artifact> = [
  {
    title: '文件',
    dataIndex: 'name',
    render: (name: string, record) => (
      <a href={record.url} target="_blank" rel="noreferrer">
        {name}
      </a>
    ),
  },
  { title: '大小', dataIndex: 'size', width: 100, render: (size: number) => formatSize(size) },
  { title: '修改时间', dataIndex: 'modified_at', width: 150 },
];

interface Props {
  taskId: string | null;
  open: boolean;
  onClose: () => void;
  onChanged?: () => void;
}

export default function TaskDetailDrawer({ taskId, open, onClose, onChanged }: Props) {
  const { message } = AntdApp.useApp();
  const [task, setTask] = useState<Task | null>(null);
  const [logs, setLogs] = useState<TaskLog[]>([]);
  const [logTotal, setLogTotal] = useState(0);
  const [logPage, setLogPage] = useState(1);
  const [logPageSize, setLogPageSize] = useState(20);
  const [logsLoading, setLogsLoading] = useState(false);
  const [result, setResult] = useState<TaskResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const loadSeq = useRef(0);
  const logsSeq = useRef(0);
  const visibleLogPending = useRef(0);
  const logQuery = useRef({ page: 1, size: 20 });

  useEffect(() => {
    logQuery.current = { page: logPage, size: logPageSize };
  }, [logPage, logPageSize]);

  const loadLogs = async (page: number, size: number, silent = false) => {
    if (!taskId) return;
    // 用户正在翻页/改页大小时，轮询的静默刷新让路，避免把刚翻到的页顶掉
    if (silent && visibleLogPending.current > 0) return;
    const seq = ++logsSeq.current;
    if (!silent) {
      visibleLogPending.current += 1;
      setLogsLoading(true);
    }
    try {
      const data = await api.taskLogs(taskId, { limit: size, offset: (page - 1) * size });
      if (seq !== logsSeq.current) return;
      setLogs(data.items);
      setLogTotal(data.total);
    } catch (exc) {
      if (seq === logsSeq.current) setError(extractError(exc));
    } finally {
      if (!silent) {
        visibleLogPending.current = Math.max(0, visibleLogPending.current - 1);
        if (visibleLogPending.current === 0) setLogsLoading(false);
      }
    }
  };

  const load = async () => {
    if (!taskId) return;
    const seq = ++loadSeq.current;
    try {
      const current = await api.getTask(taskId);
      if (seq !== loadSeq.current) return; // 已切到别的任务，丢弃旧响应
      setTask(current);
      // 轮询时静默刷新当前页日志（不闪 loading）
      void loadLogs(logQuery.current.page, logQuery.current.size, true);
      if (isTerminal(current.status)) {
        const nextResult = await api.taskResult(taskId);
        if (seq === loadSeq.current) setResult(nextResult);
      }
      if (seq === loadSeq.current) setError(null);
    } catch (exc) {
      if (seq === loadSeq.current) setError(extractError(exc));
    }
  };

  useEffect(() => {
    if (open && taskId) {
      setTask(null);
      setLogs([]);
      setLogTotal(0);
      setResult(null);
      setLogPage(1);
      load();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, taskId]);

  // 日志按页拉取（服务端分页）：翻页 / 改页大小 / 切任务都走这里
  useEffect(() => {
    if (open && taskId) {
      void loadLogs(logPage, logPageSize);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, taskId, logPage, logPageSize]);

  usePolling(load, 2000, open && !!taskId && (!task || !isTerminal(task.status)), false);

  const act = async (action: 'cancel' | 'retry') => {
    if (!taskId) return;
    try {
      const updated = action === 'cancel' ? await api.cancelTask(taskId) : await api.retryTask(taskId);
      message.success(`${action === 'cancel' ? '已请求取消' : '已重新入队'}：${updated.status}`);
      onChanged?.();
      await load();
    } catch (exc) {
      message.error(extractError(exc));
    }
  };

  return (
    <Modal
      title={
        task
          ? `${task.workflow_name || task.workflow_id} · ${task.id}`
          : taskId
            ? `任务 ${taskId}`
            : '任务详情'
      }
      open={open}
      onCancel={onClose}
      width="clamp(960px, 62vw, 1680px)"
      className="app-modal"
      destroyOnHidden
      styles={{ body: { height: 'clamp(520px, 74vh, 1560px)', overflow: 'hidden' } }}
      footer={
        <Space>
          <Button icon={<ReloadOutlined />} onClick={load}>
            刷新
          </Button>
          {task && !isTerminal(task.status) && (
            <Popconfirm
              title="取消后任务会被终止，且不可恢复。确定取消？"
              onConfirm={() => act('cancel')}
            >
              <Button danger>取消</Button>
            </Popconfirm>
          )}
          {task && isTerminal(task.status) && <Button onClick={() => act('retry')}>重试</Button>}
          <Button type="primary" onClick={onClose}>
            关闭
          </Button>
        </Space>
      }
    >
      {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 12 }} />}
      {!task ? (
        <Empty description="加载中" />
      ) : (
        <div className="modal-fill">
          <Tabs
          items={[
            {
              key: 'overview',
              label: '概览',
              children: (
                <Space direction="vertical" size={12} style={{ width: '100%' }}>
                  <Descriptions size="small" column={2} bordered>
                    <Descriptions.Item label="状态">
                      <TaskStatusTag status={task.status} />
                    </Descriptions.Item>
                    <Descriptions.Item label="耗时">{formatDuration(task.duration_seconds)}</Descriptions.Item>
                    <Descriptions.Item label="Workflow">
                      <NameId
                        name={task.workflow_name}
                        id={`${task.workflow_id}@${task.workflow_version}`}
                      />
                    </Descriptions.Item>
                    <Descriptions.Item label="Profile">
                      <Space size={4}>
                        <NameId name={task.profile_name} id={task.profile_id} />
                        {task.target_label && <Tag color="geekblue">{task.target_label}</Tag>}
                      </Space>
                    </Descriptions.Item>
                    <Descriptions.Item label="执行次数">{task.attempts}</Descriptions.Item>
                    <Descriptions.Item label="超时设置">
                      {task.timeout_seconds ? `${task.timeout_seconds}s` : '-'}
                    </Descriptions.Item>
                    <Descriptions.Item label="创建">{formatTime(task.created_at)}</Descriptions.Item>
                    <Descriptions.Item label="开始">{formatTime(task.started_at)}</Descriptions.Item>
                    <Descriptions.Item label="结束">{formatTime(task.finished_at)}</Descriptions.Item>
                    <Descriptions.Item label="错误类型">
                      <span title={task.error_type ?? undefined}>{errorTypeLabel(task.error_type)}</span>
                    </Descriptions.Item>
                  </Descriptions>

                  <div>
                    <Typography.Text type="secondary">任务参数</Typography.Text>
                    <pre style={{ background: '#fafafa', padding: 8, marginTop: 4 }}>
                      {JSON.stringify(task.params, null, 2)}
                    </pre>
                  </div>

                  {task.error && (
                    <Alert
                      type={task.status === 'TIMEOUT' ? 'warning' : 'error'}
                      showIcon
                      message="失败信息"
                      description={<pre style={{ maxHeight: 240, overflow: 'auto' }}>{task.error}</pre>}
                    />
                  )}
                </Space>
              ),
            },
            {
              key: 'logs',
              label: `日志 (${logTotal})`,
              children: (
                <Table
                  rowKey="id"
                  size="small"
                  loading={logsLoading}
                  columns={LOG_COLUMNS}
                  dataSource={logs}
                  pagination={{
                    current: logPage,
                    pageSize: logPageSize,
                    total: logTotal,
                    showSizeChanger: true,
                    pageSizeOptions: [20, 50, 100],
                    showTotal: (count) => `共 ${count} 条日志`,
                    onChange: (nextPage, nextSize) => {
                      setLogPage(nextPage);
                      setLogPageSize(nextSize);
                    },
                  }}
                  scroll={{ y: 'calc(clamp(520px, 74vh, 1560px) - 154px)' }}
                  locale={{ emptyText: '暂无日志' }}
                />
              ),
            },
            {
              key: 'result',
              label: '结果与产物',
              children: result ? (
                <Space direction="vertical" size={16} style={{ width: '100%' }}>
                  {result.result && (
                    <div>
                      <Typography.Text type="secondary">返回数据</Typography.Text>
                      <pre style={{ background: '#fafafa', padding: 8, marginTop: 4, maxHeight: 240, overflow: 'auto' }}>
                        {JSON.stringify(result.result, null, 2)}
                      </pre>
                    </div>
                  )}

                  <div>
                    <Space style={{ marginBottom: 8 }} align="center">
                      <Typography.Title level={5} style={{ margin: 0 }}>
                        下载文件
                      </Typography.Title>
                      <Button
                        size="small"
                        onClick={async () => {
                          try {
                            await api.downloadTaskArchive(task.id);
                          } catch (error) {
                            message.error(extractError(error));
                          }
                        }}
                      >
                        打包下载
                      </Button>
                    </Space>
                    <Table
                      rowKey="name"
                      size="small"
                      columns={FILE_COLUMNS}
                      dataSource={result.files}
                      pagination={false}
                      locale={{ emptyText: '无下载文件' }}
                    />
                  </div>

                  <div>
                    <Typography.Title level={5} style={{ marginTop: 0 }}>
                      执行截图
                    </Typography.Title>
                    {result.screenshots.length === 0 ? (
                      <Typography.Text type="secondary">无截图</Typography.Text>
                    ) : (
                      <Image.PreviewGroup>
                        <Space wrap>
                          {result.screenshots.map((item) => (
                            <Space key={item.name} direction="vertical" size={2}>
                              <Image width={140} src={item.url} />
                              <Tag style={{ fontSize: 11 }}>{item.name}</Tag>
                            </Space>
                          ))}
                        </Space>
                      </Image.PreviewGroup>
                    )}
                  </div>
                </Space>
              ) : (
                <Empty description="任务尚未结束" />
              ),
            },
          ]}
          />
        </div>
      )}
    </Modal>
  );
}
