import { Alert, Card, Col, DatePicker, Progress, Row, Segmented, Space, Statistic, Table, Tag, Typography } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import dayjs from 'dayjs';
import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';

import { api, extractError } from '../../api/client';
import { NameId } from '../../components/NameId';
import { usePolling } from '../../hooks/usePolling';
import type { OverviewDaily, Overview, OverviewRanking, ScheduleInfo, SystemStatus } from '../../types';
import { formatLongDuration, formatTime } from '../../utils/format';

const HEATMAP_COLORS = ['#ebedf0', '#9be9a8', '#40c463', '#30a14e', '#216e39'];

/** 热力档位：按当天运行时长（秒）相对最大值分 5 档，0 表示无运行 */
function heatLevel(seconds: number, max: number): number {
  if (seconds <= 0) return 0;
  const ratio = seconds / Math.max(1, max);
  if (ratio <= 0.25) return 1;
  if (ratio <= 0.5) return 2;
  if (ratio <= 0.75) return 3;
  return 4;
}

/** 从下次运行时间换算相对时间（「3 分钟后」「2 小时后」） */
function formatCountdown(iso: string | null | undefined): string {
  if (!iso) return '';
  const diff = (new Date(iso).getTime() - Date.now()) / 1000;
  if (Number.isNaN(diff)) return '';
  if (diff <= 5) return '即将触发';
  if (diff < 60) return `${Math.ceil(diff)} 秒后`;
  if (diff < 3600) return `${Math.ceil(diff / 60)} 分钟后`;
  if (diff < 86400) return `${Math.ceil(diff / 3600)} 小时后`;
  return `${Math.ceil(diff / 86400)} 天后`;
}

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

/** 全年执行热力图（GitHub 贡献图样式，自绘 SVG，无图表库依赖）。每格 = 一天，颜色 = 当天运行时长。 */
function YearHeatmap({
  daily,
  align = 'right',
  resetKey = '',
}: {
  daily: OverviewDaily[];
  align?: 'left' | 'right';
  resetKey?: string;
}) {
  const max = Math.max(1, ...daily.map((item) => item.runtime_seconds));
  const cell = 11;
  const gap = 3;
  const leftPad = 2;
  const labelWidth = 30;
  const topPad = 18;
  // 周一为每行第一格：偏移放在开头，空格不画
  const firstDate = daily[0]?.date;
  const offset = firstDate ? (new Date(`${firstDate}T00:00:00Z`).getUTCDay() + 6) % 7 : 0;
  const weeks = Math.ceil((daily.length + offset) / 7);
  const width = leftPad + weeks * (cell + gap) + 4;
  const height = topPad + 7 * (cell + gap) + 4;
  const months: { col: number; label: string }[] = [];
  daily.forEach((item, index) => {
    if (item.date.endsWith('-01')) {
      months.push({ col: Math.floor((index + offset) / 7), label: `${Number(item.date.slice(5, 7))}月` });
    }
  });

  const scrollRef = useRef<HTMLDivElement | null>(null);
  // 近一年默认滚到最右（最近日期）；按年查看默认停在最左（1 月）
  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollLeft = align === 'right' ? el.scrollWidth : 0;
  }, [daily.length, align, resetKey]);

  return (
    <>
      <div style={{ display: 'flex', alignItems: 'flex-start' }}>
        {/* 星期标签固定在左侧，不随热力图横向滚动 */}
        <svg
          width={labelWidth}
          height={height}
          viewBox={`0 0 ${labelWidth} ${height}`}
          style={{ flexShrink: 0, display: 'block' }}
          aria-hidden
        >
          {[0, 2, 4, 6].map((row) => (
            <text key={row} x={labelWidth - 4} y={topPad + row * (cell + gap) + cell - 1} fontSize={10} fill="#8c8c8c" textAnchor="end">
              {['周一', '', '周三', '', '周五', '', '周日'][row]}
            </text>
          ))}
        </svg>
        <div ref={scrollRef} className="heatmap-viewport">
          <svg viewBox={`0 0 ${width} ${height}`} width={width} height={height} role="img" style={{ display: 'block' }}>
            {months.map((month, index) => (
              <text
                key={`${month.label}-${month.col}`}
                x={leftPad + month.col * (cell + gap)}
                y={12}
                fontSize={10}
                fill="#8c8c8c"
              >
                {index === 0 || month.col - months[index - 1].col >= 2 ? month.label : ''}
              </text>
            ))}
            {daily.map((item, index) => {
              const position = index + offset;
              const col = Math.floor(position / 7);
              const row = position % 7;
              const level = heatLevel(item.runtime_seconds, max);
              return (
                <rect
                  key={item.date}
                  x={leftPad + col * (cell + gap)}
                  y={topPad + row * (cell + gap)}
                  width={cell}
                  height={cell}
                  rx={2}
                  fill={HEATMAP_COLORS[level]}
                >
                  <title>{`${item.date}：运行 ${formatLongDuration(item.runtime_seconds)} · 执行 ${item.tasks} 次（成功 ${item.success} / 失败 ${item.failed}）`}</title>
                </rect>
              );
            })}
          </svg>
        </div>
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginTop: 6, flexWrap: 'wrap' }}>
        <Typography.Text type="secondary" style={{ fontSize: 11 }}>
          少
        </Typography.Text>
        {HEATMAP_COLORS.map((color) => (
          <span key={color} style={{ width: 11, height: 11, borderRadius: 2, background: color, display: 'inline-block' }} />
        ))}
        <Typography.Text type="secondary" style={{ fontSize: 11 }}>
          多
        </Typography.Text>
        <Typography.Text type="secondary" style={{ fontSize: 11, marginLeft: 12 }}>
          每格一天 · 颜色越深当天运行越久 · 鼠标悬停看明细
        </Typography.Text>
      </div>
    </>
  );
}

export default function Dashboard() {
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [overview, setOverview] = useState<Overview | null>(null);
  const [schedules, setSchedules] = useState<ScheduleInfo[]>([]);
  const [error, setError] = useState<string | null>(null);
  // 热力图：滚动近一年 / 按自然年（可选年份）
  const [heatMode, setHeatMode] = useState<'recent' | 'year'>('recent');
  const [heatYear, setHeatYear] = useState<number | null>(null);

  usePolling(async () => {
    try {
      const [systemStatus, overviewData, scheduleList] = await Promise.all([
        api.systemStatus(),
        api.overview(730),
        api.listSchedules(),
      ]);
      setStatus(systemStatus);
      setOverview(overviewData);
      setSchedules(scheduleList);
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

  const fullDaily = overview?.daily ?? [];
  const byDate = new Map(fullDaily.map((item) => [item.date, item]));
  // 可选年份：数据里覆盖到的自然年（含 1 月 1 日才认为这一年完整可选）
  const availableYears = Array.from(
    new Set(fullDaily.filter((item) => item.date.endsWith('-01-01')).map((item) => Number(item.date.slice(0, 4)))),
  ).sort((a, b) => b - a);
  const thisYear = new Date().getFullYear();
  const selectedYear = heatYear && availableYears.includes(heatYear) ? heatYear : availableYears[0] ?? thisYear;
  let daily: OverviewDaily[];
  if (heatMode === 'year') {
    daily = [];
    const end = Date.UTC(selectedYear + 1, 0, 1);
    for (let ts = Date.UTC(selectedYear, 0, 1); ts < end; ts += 86400000) {
      const key = new Date(ts).toISOString().slice(0, 10);
      daily.push(
        byDate.get(key) ?? { date: key, tasks: 0, success: 0, failed: 0, runtime_seconds: 0 },
      );
    }
  } else {
    daily = fullDaily.slice(-365);
  }
  const activeDays = daily.filter((item) => item.tasks > 0).length;
  const yearTotal = daily.reduce((sum, item) => sum + item.tasks, 0);
  const upcoming = schedules
    .filter((item) => item.enabled && item.next_run_at)
    .sort((a, b) => new Date(a.next_run_at as string).getTime() - new Date(b.next_run_at as string).getTime())
    .slice(0, 5);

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

      <Row gutter={[16, 16]} align="stretch">
        <Col xs={24} xl={12} style={{ display: 'flex' }}>
          <Card
            size="small"
            bordered={false}
            style={{ width: '100%', height: '100%' }}
            title={
              <Space size={8}>
                执行热力图
                <Tag color="green" style={{ marginInlineEnd: 0, fontWeight: 400 }}>
                  活跃 {activeDays} 天
                </Tag>
              </Space>
            }
            extra={
              <Space size={12} wrap>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  共 {yearTotal} 次
                </Typography.Text>
                <Segmented
                  size="small"
                  value={heatMode}
                  onChange={(value) => setHeatMode(value as 'recent' | 'year')}
                  options={[
                    { label: '近一年', value: 'recent' },
                    { label: '年', value: 'year' },
                  ]}
                />
                {heatMode === 'year' && (
                  <DatePicker
                    size="small"
                    picker="year"
                    allowClear={false}
                    value={dayjs(String(selectedYear))}
                    style={{ width: 92 }}
                    disabledDate={(current) => !availableYears.includes(current.year())}
                    onChange={(value) => value && setHeatYear(value.year())}
                  />
                )}
              </Space>
            }
          >
            <YearHeatmap
              daily={daily}
              align={heatMode === 'recent' ? 'right' : 'left'}
              resetKey={`${heatMode}-${selectedYear}`}
            />
          </Card>
        </Col>
        <Col xs={24} xl={12}>
          <div className="stat-grid">
            {cards.map((item) => (
              <Card
                key={item.title}
                size="small"
                bordered={false}
                style={{ height: '100%' }}
                styles={{
                  body: {
                    height: '100%',
                    display: 'flex',
                    flexDirection: 'column',
                    justifyContent: 'center',
                    padding: '12px 14px',
                  },
                }}
              >
                <Statistic title={item.title} value={item.value} valueStyle={{ fontSize: 22 }} />
              </Card>
            ))}
          </div>
        </Col>
      </Row>

      <Row gutter={[16, 16]} align="stretch">
        <Col xs={24} lg={12} style={{ display: 'flex' }}>
          <Card size="small" title="系统资源" bordered={false} style={{ width: '100%', height: '100%' }}>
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
        <Col xs={24} lg={12} style={{ display: 'flex' }}>
          <Card
            size="small"
            title="接下来要跑"
            bordered={false}
            style={{ width: '100%', height: '100%' }}
            extra={<Link to="/schedules">全部计划</Link>}
          >
            {upcoming.length === 0 ? (
              <Typography.Text type="secondary">没有启用中的计划任务</Typography.Text>
            ) : (
              <Space direction="vertical" size={10} style={{ width: '100%' }}>
                {upcoming.map((item) => (
                  <div key={item.id} style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <Link to="/schedules" style={{ minWidth: 0, flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      <Typography.Text strong>{item.name || item.id}</Typography.Text>
                    </Link>
                    <Tag style={{ marginInlineEnd: 0 }}>{item.targets.length} 个账号</Tag>
                    <Typography.Text type="secondary" style={{ fontSize: 12, whiteSpace: 'nowrap' }}>
                      {formatCountdown(item.next_run_at)} · {item.next_run_at ? formatTime(item.next_run_at).slice(0, 11) : '-'}
                    </Typography.Text>
                  </div>
                ))}
              </Space>
            )}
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
