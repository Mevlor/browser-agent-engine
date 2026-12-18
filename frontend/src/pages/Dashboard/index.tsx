import { Alert, Card, Col, Progress, Row, Space, Statistic, Table, Tag, Typography } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { useState } from 'react';
import { Link } from 'react-router-dom';

import { api, extractError } from '../../api/client';
import { NameId } from '../../components/NameId';
import { usePolling } from '../../hooks/usePolling';
import type { Overview, OverviewRanking, SystemStatus, TaskStatus } from '../../types';
import { formatLongDuration, formatTime } from '../../utils/format';
import { taskStatusLabel } from '../../utils/labels';

const TASK_STATUS_ORDER = ['RUNNING', 'QUEUED', 'PENDING', 'SUCCESS', 'FAILED', 'CANCELLED', 'TIMEOUT'] as const;

const rankingColumns: ColumnsType<OverviewRanking> = [
  {
    title: '排名',
    width: 60,
    render: (_, __, index) => (
      <Typography.Text type={index < 3 ? undefined : 'secondary'}>{index + 1}</Typography.Text>
    ),
  },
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
  { title: '执行次数', dataIndex: 'total', width: 90 },
  {
    title: '成功率',
    dataIndex: 'success_rate',
    width: 90,
    render: (value: number | null) => (value === null ? '-' : `${(value * 100).toFixed(0)}%`),
  },
  {
    title: '累计耗时',
    dataIndex: 'runtime_seconds',
    width: 110,
    render: (value: number) => formatLongDuration(value),
  },
  {
    title: '平均耗时',
    dataIndex: 'avg_seconds',
    width: 100,
    render: (value: number | null) => formatLongDuration(value),
  },
];

/** 极简柱状图（不引图表库）：14 天趋势用，hover 有 title 提示。 */
function BarChart({
  bars,
  color,
  unit = '',
}: {
  bars: { label: string; value: number; tip: string }[];
  color: string;
  unit?: string;
}) {
  const max = Math.max(1, ...bars.map((item) => item.value));
  const width = 560;
  const height = 190;
  const padTop = 16;
  const padBottom = 24;
  const padX = 6;
  const slot = (width - padX * 2) / Math.max(1, bars.length);
  const barWidth = Math.min(30, slot * 0.62);
  const plotHeight = height - padTop - padBottom;

  return (
    <svg viewBox={`0 0 ${width} ${height}`} style={{ width: '100%', height: 190 }} role="img">
      <line x1={padX} y1={height - padBottom} x2={width - padX} y2={height - padBottom} stroke="#f0f0f0" />
      {bars.map((item, index) => {
        const barHeight = (item.value / max) * plotHeight;
        const x = padX + index * slot + (slot - barWidth) / 2;
        const y = height - padBottom - barHeight;
        return (
          <g key={item.label}>
            <rect
              x={x}
              y={barHeight > 0 ? y : height - padBottom - 1}
              width={barWidth}
              height={Math.max(barHeight, item.value > 0 ? 2 : 0)}
              rx={3}
              fill={color}
              opacity={item.value > 0 ? 0.9 : 0.15}
            >
              <title>{item.tip}</title>
            </rect>
            {(index === 0 || index === bars.length - 1 || index % 3 === 0) && (
              <text x={x + barWidth / 2} y={height - 8} textAnchor="middle" fontSize={10} fill="#999">
                {item.label}
              </text>
            )}
          </g>
        );
      })}
      <text x={padX} y={11} fontSize={10} fill="#999">
        峰值 {max}
        {unit}
      </text>
    </svg>
  );
}

export default function Dashboard() {
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [overview, setOverview] = useState<Overview | null>(null);
  const [error, setError] = useState<string | null>(null);

  usePolling(async () => {
    try {
      const [systemStatus, overviewData] = await Promise.all([api.systemStatus(), api.overview(14)]);
      setStatus(systemStatus);
      setOverview(overviewData);
      setError(null);
    } catch (exc) {
      setError(extractError(exc));
    }
  }, 5000);

  const taskCounts = status?.tasks;
  const totals = overview?.totals;
  const cards = [
    { title: 'Profile 总数', value: status?.profiles.total ?? 0 },
    { title: '运行中浏览器', value: status?.profiles.running ?? 0 },
    { title: '执行中任务', value: taskCounts?.RUNNING ?? 0 },
    { title: '排队任务', value: (taskCounts?.QUEUED ?? 0) + (taskCounts?.PENDING ?? 0) },
    { title: 'Workflow 总数', value: status?.workflows.total ?? 0 },
    { title: '成功 / 失败', value: `${taskCounts?.SUCCESS ?? 0} / ${taskCounts?.FAILED ?? 0}` },
    { title: '累计执行次数', value: totals?.tasks ?? 0 },
    { title: '累计运行时间', value: formatLongDuration(totals?.runtime_seconds ?? 0) },
  ];

  const daily = overview?.daily ?? [];
  const countBars = daily.map((item) => ({
    label: item.date.slice(5),
    value: item.tasks,
    tip: `${item.date}：执行 ${item.tasks} 次（成功 ${item.success} / 失败 ${item.failed}）`,
  }));
  const runtimeBars = daily.map((item) => ({
    label: item.date.slice(5),
    value: Math.round((item.runtime_seconds / 60) * 10) / 10,
    tip: `${item.date}：运行 ${formatLongDuration(item.runtime_seconds)}`,
  }));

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
          <Col key={item.title} xs={12} md={8} xl={6} xxl={3}>
            <Card size="small" bordered={false}>
              <Statistic title={item.title} value={item.value} valueStyle={{ fontSize: 24 }} />
            </Card>
          </Col>
        ))}
      </Row>

      <Row gutter={[16, 16]}>
        <Col xs={24} lg={12}>
          <Card size="small" title={`近 ${overview?.window_days ?? 14} 天执行次数`} bordered={false}>
            <BarChart bars={countBars} color="#1677ff" unit=" 次" />
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card size="small" title={`近 ${overview?.window_days ?? 14} 天运行时长`} bordered={false}>
            <BarChart bars={runtimeBars} color="#52c41a" unit=" 分钟" />
          </Card>
        </Col>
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
                {status?.uptime_seconds ? formatLongDuration(status.uptime_seconds) : '-'}
              </Typography.Text>
            </div>
          </Card>
        </Col>
      </Row>

      <Card size="small" title="任务排行" bordered={false} styles={{ body: { padding: 0 } }}>
        <Table
          rowKey="workflow_id"
          size="small"
          columns={rankingColumns}
          dataSource={overview?.ranking ?? []}
          pagination={false}
          locale={{ emptyText: '暂无任务记录' }}
        />
      </Card>
    </Space>
  );
}
