import { Alert, Card, Col, Progress, Row, Space, Statistic, Table, Tag, Typography } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { useState } from 'react';
import { Link } from 'react-router-dom';

import { api, extractError } from '../../api/client';
import { NameId } from '../../components/NameId';
import { TaskStatusTag } from '../../components/StatusTag';
import { usePolling } from '../../hooks/usePolling';
import type { Metrics, WorkflowMetrics, SystemStatus, Task, TaskStatus } from '../../types';
import { formatDuration, formatTime } from '../../utils/format';
import { errorTypeLabel, taskStatusLabel } from '../../utils/labels';

const TASK_STATUS_ORDER = ['RUNNING', 'QUEUED', 'PENDING', 'SUCCESS', 'FAILED', 'CANCELLED', 'TIMEOUT'] as const;

const columns: ColumnsType<Task> = [
  {
    title: '任务',
    dataIndex: 'id',
    render: (id: string) => <Link to={`/tasks?task=${id}`}>{id}</Link>,
  },
  {
    title: 'Workflow',
    dataIndex: 'workflow_id',
    render: (_, record) => <NameId name={record.workflow_name} id={record.workflow_id} />,
  },
  {
    title: 'Profile',
    dataIndex: 'profile_id',
    width: 170,
    render: (_, record) => <NameId name={record.profile_name} id={record.profile_id} />,
  },
  {
    title: '状态',
    dataIndex: 'status',
    width: 110,
    render: (status) => <TaskStatusTag status={status} />,
  },
  {
    title: '耗时',
    dataIndex: 'duration_seconds',
    width: 90,
    render: (value: number | null) => formatDuration(value),
  },
  {
    title: '创建时间',
    dataIndex: 'created_at',
    width: 130,
    render: (value: string | null) => formatTime(value),
  },
];

const metricColumns: ColumnsType<WorkflowMetrics> = [
  {
    title: 'Workflow',
    dataIndex: 'workflow_id',
    render: (value: string, record) => (
      <Space size={4}>
        <NameId name={record.workflow_name} id={value} />
        {!record.exists && <Tag color="default">已删除</Tag>}
      </Space>
    ),
  },
  { title: '任务', dataIndex: 'total', width: 70 },
  {
    title: '成功率',
    dataIndex: 'success_rate',
    width: 90,
    render: (value: number | null) => (value === null ? '-' : `${(value * 100).toFixed(0)}%`),
  },
  {
    title: 'P50 耗时',
    dataIndex: 'p50_seconds',
    width: 90,
    render: (value: number | null) => (value === null ? '-' : `${value}s`),
  },
  {
    title: 'P95 耗时',
    dataIndex: 'p95_seconds',
    width: 90,
    render: (value: number | null) => (value === null ? '-' : `${value}s`),
  },
];

export default function Dashboard() {
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [metrics, setMetrics] = useState<Metrics | null>(null);
  const [tasks, setTasks] = useState<Task[]>([]);
  const [error, setError] = useState<string | null>(null);

  usePolling(async () => {
    try {
      const [systemStatus, recent, metricData] = await Promise.all([
        api.systemStatus(),
        api.listTasks({ limit: 6 }),
        api.metrics(7),
      ]);
      setStatus(systemStatus);
      setTasks(recent.items);
      setMetrics(metricData);
      setError(null);
    } catch (exc) {
      setError(extractError(exc));
    }
  }, 3000);

  const taskCounts = status?.tasks;
  const cards = [
    { title: 'Profile 总数', value: status?.profiles.total ?? 0 },
    { title: '运行中浏览器', value: status?.profiles.running ?? 0 },
    { title: '执行中任务', value: taskCounts?.RUNNING ?? 0 },
    { title: '排队任务', value: (taskCounts?.QUEUED ?? 0) + (taskCounts?.PENDING ?? 0) },
    { title: 'Workflow 总数', value: status?.workflows.total ?? 0 },
    { title: '成功 / 失败', value: `${taskCounts?.SUCCESS ?? 0} / ${taskCounts?.FAILED ?? 0}` },
  ];

  const errorProfiles = status?.profiles.items.filter((item) => item.status === 'ERROR') ?? [];

  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      {error && <Alert type="error" message={error} showIcon />}
      {status?.scheduler.degraded && (
        <Alert
          type="error"
          showIcon
          message={`调度器已降级：${status.scheduler.orphaned_threads} 个执行线程无响应，已拒绝新任务`}
          description="请重启服务释放这些线程；重启后未完成任务会标记为 Interrupted。"
        />
      )}
      {errorProfiles.length > 0 && (
        <Alert
          type="warning"
          showIcon
          message={`${errorProfiles.length} 个 Profile 处于错误状态：${errorProfiles
            .map((p) => (p.name ? `${p.name} (${p.id})` : p.id))
            .join(', ')}`}
          action={<Link to="/profiles">去处理</Link>}
        />
      )}

      <Row gutter={[16, 16]}>
        {cards.map((item) => (
          <Col key={item.title} xs={12} md={8} xl={4}>
            <Card size="small" bordered={false}>
              <Statistic title={item.title} value={item.value} valueStyle={{ fontSize: 24 }} />
            </Card>
          </Col>
        ))}
      </Row>

      <Row gutter={[16, 16]}>
        <Col xs={24} lg={12}>
          <Card size="small" title="系统资源" bordered={false}>
            <Space direction="vertical" size={12} style={{ width: '100%' }}>
              <div>
                <Typography.Text type="secondary">CPU 占用</Typography.Text>
                <Progress percent={Math.round(status?.system.cpu_percent ?? 0)} size="small" />
              </div>
              <div>
                <Typography.Text type="secondary">内存占用</Typography.Text>
                <Progress
                  percent={Math.round(status?.system.memory_percent ?? 0)}
                  size="small"
                  status="normal"
                  format={(percent) => `${percent}%`}
                />
              </div>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                已用 {status?.system.memory_used_mb ?? 0} MB · Python {status?.system.python ?? '-'} ·
                并发上限 {status?.scheduler.max_concurrent_profiles ?? '-'}
              </Typography.Text>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                产物清理：{status?.cleanup.last_run ? formatTime(status.cleanup.last_run) : '未执行'} · 保留{' '}
                {status?.cleanup.retention_days ?? 30} 天 · 上次删除{' '}
                {status?.cleanup.removed_artifact_dirs ?? 0} 目录 / {status?.cleanup.removed_logs ?? 0} 条日志
              </Typography.Text>
            </Space>
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card size="small" title="任务分布" bordered={false}>
            <Space wrap size={[8, 8]}>
              {TASK_STATUS_ORDER.map((key) => (
                <Tag key={key} color={key === 'RUNNING' ? 'processing' : undefined}>
                  {taskStatusLabel(key as TaskStatus)} {taskCounts?.[key] ?? 0}
                </Tag>
              ))}
            </Space>
            <div style={{ marginTop: 16 }}>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                运行中任务 {status?.scheduler.running.length ?? 0} 个 · 排队 Profile{' '}
                {Object.keys(status?.scheduler.queued ?? {}).length} 个 · 运行时长{' '}
                {status?.uptime_seconds ? `${Math.round(status.uptime_seconds)}s` : '-'}
              </Typography.Text>
            </div>
          </Card>
        </Col>
      </Row>

      <Card
        size="small"
        title={`运行指标（近 ${metrics?.window_days ?? 7} 天）`}
        bordered={false}
        extra={
          metrics && metrics.errors.length > 0 ? (
            <Space size={4} wrap>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                失败 Top:
              </Typography.Text>
              {metrics.errors.map((item) => (
                <Tag key={item.error_type} color="red" title={item.error_type}>
                  {errorTypeLabel(item.error_type)} {item.count}
                </Tag>
              ))}
            </Space>
          ) : null
        }
        styles={{ body: { padding: 0 } }}
      >
        <Table
          rowKey="workflow_id"
          size="small"
          columns={metricColumns}
          dataSource={metrics?.workflows ?? []}
          pagination={false}
          locale={{ emptyText: '近 7 天暂无任务' }}
        />
      </Card>

      <Card
        size="small"
        title="最近任务"
        bordered={false}
        extra={<Link to="/tasks">全部任务</Link>}
        styles={{ body: { padding: 0 } }}
      >
        <Table
          rowKey="id"
          size="small"
          columns={columns}
          dataSource={tasks}
          pagination={false}
          locale={{ emptyText: '暂无任务' }}
        />
      </Card>
    </Space>
  );
}
