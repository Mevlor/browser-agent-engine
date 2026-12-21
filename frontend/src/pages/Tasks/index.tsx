import { PlayCircleOutlined, ReloadOutlined } from '@ant-design/icons';
import {
  App as AntdApp,
  Button,
  Card,
  Form,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Select,
  Segmented,
  Space,
  Switch,
  Table,
  Tag,
  Tooltip,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';

import { api, extractError } from '../../api/client';
import SearchBox from '../../components/SearchBox';
import { NameId } from '../../components/NameId';
import { isTerminal, TASK_STATUS_COLORS, TaskStatusTag } from '../../components/StatusTag';
import TaskDetailModal from '../../components/TaskDetailModal';
import { usePolling } from '../../hooks/usePolling';
import type { ParamSpec, Profile, Task, TaskBatch, TaskStatus, WorkflowDetail, WorkflowInfo } from '../../types';
import { formatDuration, formatTime } from '../../utils/format';
import { taskStatusLabel } from '../../utils/labels';

const STATUS_OPTIONS: { value: TaskStatus; label: string }[] = [
  'PENDING',
  'QUEUED',
  'RUNNING',
  'SUCCESS',
  'FAILED',
  'CANCELLED',
  'TIMEOUT',
].map((value) => ({ value: value as TaskStatus, label: taskStatusLabel(value as TaskStatus) }));

function paramControl(spec: ParamSpec) {
  if (spec.type === 'boolean') return <Switch />;
  if (spec.type === 'integer' || spec.type === 'number') {
    return <InputNumber style={{ width: '100%' }} precision={spec.type === 'integer' ? 0 : undefined} />;
  }
  if (spec.type === 'array') return <Select mode="tags" style={{ width: '100%' }} placeholder="输入后回车" />;
  if (spec.type === 'object') return <Input.TextArea rows={3} placeholder='{"key": "value"}' />;
  if (spec.choices && spec.choices.length > 0) {
    return (
      <Select
        style={{ width: '100%' }}
        options={spec.choices.map((choice) => ({ value: choice as string, label: String(choice) }))}
      />
    );
  }
  return <Input />;
}

const BATCH_STATUS_ORDER: TaskStatus[] = [
  'RUNNING',
  'QUEUED',
  'PENDING',
  'SUCCESS',
  'FAILED',
  'TIMEOUT',
  'CANCELLED',
];

function BatchStatusCounts({
  counts,
  total,
}: {
  counts: Partial<Record<TaskStatus, number>>;
  total: number;
}) {
  const parts = BATCH_STATUS_ORDER.filter((status) => counts[status]).map((status) => ({
    status,
    text: `${taskStatusLabel(status)} ${counts[status]}`,
  }));
  if (parts.length === 0) return <span>{total} 个任务</span>;
  return (
    <Space size={4} wrap>
      {parts.map((item) => (
        <Tag key={item.status} color={TASK_STATUS_COLORS[item.status]} style={{ marginInlineEnd: 0 }}>
          {item.text}
        </Tag>
      ))}
    </Space>
  );
}

export default function Tasks() {
  const { message } = AntdApp.useApp();
  const [searchParams, setSearchParams] = useSearchParams();
  const [tasks, setTasks] = useState<Task[]>([]);
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [workflows, setWorkflows] = useState<WorkflowInfo[]>([]);
  const [filters, setFilters] = useState<{ profile?: string; workflow?: string; status?: TaskStatus }>({});
  const [keyword, setKeyword] = useState('');
  const [loading, setLoading] = useState(false);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  // 视图：按批次分组（默认）或平铺。批次 = 一次触发的一组任务，避免同账号数 × 计划的列表过长
  const [view, setView] = useState<'batch' | 'flat'>(searchParams.get('view') === 'flat' ? 'flat' : 'batch');
  const [batches, setBatches] = useState<TaskBatch[]>([]);
  const [batchTotal, setBatchTotal] = useState(0);
  const [batchPage, setBatchPage] = useState(1);
  const [batchPageSize, setBatchPageSize] = useState(20);
  const [ungrouped, setUngrouped] = useState<Task[]>([]);
  const batchSeq = useRef(0);
  // 在途的「非静默」请求数：只有归零才关 loading，避免先发的请求被轮询顶掉后留下转圈
  const visiblePending = useRef(0);
  const scheduleId = searchParams.get('schedule') ?? undefined;
  const [drawerTask, setDrawerTask] = useState<string | null>(searchParams.get('task'));

  const [submitOpen, setSubmitOpen] = useState(false);
  const [detail, setDetail] = useState<WorkflowDetail | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [form] = Form.useForm();
  // 请求序号：快速切页/切筛选/切 Workflow 时，旧响应不能覆盖新结果
  const loadSeq = useRef(0);
  const detailSeq = useRef(0);

  // silent=true 用于轮询：不闪加载图标，只在手动刷新/切换筛选时显示
  const load = async (silent = false) => {
    const seq = ++loadSeq.current;
    if (!silent) {
      visiblePending.current += 1;
      setLoading(true);
    }
    try {
      const result = await api.listTasks({
        profile: filters.profile,
        workflow: filters.workflow,
        status: filters.status,
        q: keyword.trim() || undefined,
        limit: pageSize,
        offset: (page - 1) * pageSize,
      });
      if (seq !== loadSeq.current) return;
      setTasks(result.items);
      setTotal(result.total);
    } catch (exc) {
      if (seq === loadSeq.current) message.error(extractError(exc));
    } finally {
      if (!silent) {
        visiblePending.current = Math.max(0, visiblePending.current - 1);
        if (visiblePending.current === 0) setLoading(false);
      }
    }
  };

  // 分组视图：服务端按批次聚合，手动提交（无批次）单独一组
  const loadBatches = async (silent = false) => {
    const seq = ++batchSeq.current;
    if (!silent) {
      visiblePending.current += 1;
      setLoading(true);
    }
    try {
      const result = await api.listTaskBatches({
        profile: filters.profile,
        workflow: filters.workflow,
        status: filters.status,
        schedule_id: scheduleId,
        q: keyword.trim() || undefined,
        limit: batchPageSize,
        offset: (batchPage - 1) * batchPageSize,
      });
      if (seq !== batchSeq.current) return;
      setBatches(result.items);
      setBatchTotal(result.total);
      setUngrouped(result.ungrouped);
    } catch (exc) {
      if (seq === batchSeq.current) message.error(extractError(exc));
    } finally {
      if (!silent) {
        visiblePending.current = Math.max(0, visiblePending.current - 1);
        if (visiblePending.current === 0) setLoading(false);
      }
    }
  };

  const activeLoad = (silent = false) => (view === 'batch' ? loadBatches(silent) : load(silent));

  useEffect(() => {
    void activeLoad(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view, filters, page, pageSize, scheduleId, keyword, batchPage, batchPageSize]);

  const changeFilter = (patch: Partial<typeof filters>) => {
    setPage(1);
    setBatchPage(1);
    setFilters((prev) => ({ ...prev, ...patch }));
  };

  usePolling(() => activeLoad(true), 4000, true, false);

  useEffect(() => {
    Promise.all([api.listProfiles({ limit: 500 }), api.listWorkflows({ limit: 500 })])
      .then(([profileResult, workflowResult]) => {
        setProfiles(profileResult.items);
        setWorkflows(workflowResult.items);
      })
      .catch((exc) => message.error(extractError(exc)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const fromQuery = searchParams.get('task');
    if (fromQuery) setDrawerTask(fromQuery);
  }, [searchParams]);

  const closeDrawer = () => {
    setDrawerTask(null);
    if (searchParams.get('task')) {
      const next = new URLSearchParams(searchParams);
      next.delete('task');
      setSearchParams(next, { replace: true });
    }
  };

  const openDrawer = (taskId: string) => {
    setDrawerTask(taskId);
    const next = new URLSearchParams(searchParams);
    next.set('task', taskId);
    setSearchParams(next, { replace: true });
  };

  const onWorkflowChange = async (workflowId: string) => {
    const seq = ++detailSeq.current;
    form.resetFields();
    // resetFields 会清空 __workflow，这里立刻写回当前选择
    form.setFieldValue('__workflow', workflowId);
    setDetail(null);
    try {
      const workflow = await api.getWorkflow(workflowId);
      if (seq !== detailSeq.current) return; // 已切换到别的 Workflow，丢弃旧响应
      setDetail(workflow);
      const initial: Record<string, unknown> = {};
      Object.entries(workflow.params).forEach(([name, spec]) => {
        if (spec.default !== null && spec.default !== undefined) {
          // object/array 默认值要转成 JSON 文本，否则 TextArea 里会显示 [object Object]
          initial[name] =
            typeof spec.default === 'object' ? JSON.stringify(spec.default, null, 2) : spec.default;
        }
      });
      form.setFieldsValue(initial);
    } catch (exc) {
      if (seq === detailSeq.current) message.error(extractError(exc));
    }
  };

  const submit = async () => {
    let values: Record<string, unknown>;
    try {
      values = await form.validateFields();
    } catch {
      return; // 校验失败由字段红字提示，Modal 的 onOk 不能抛未捕获异常
    }
    if (!detail || detail.id !== values.__workflow) {
      message.error('Workflow 参数仍在加载，请稍候再提交');
      return;
    }
    const params: Record<string, unknown> = {};
    for (const [name, spec] of Object.entries(detail.params)) {
      const raw = values[name];
      if (raw === undefined || raw === null || raw === '') continue;
      if (spec.type === 'object' && typeof raw === 'string') {
        try {
          params[name] = JSON.parse(raw);
        } catch {
          message.error(`参数 ${name} 需要合法 JSON`);
          return;
        }
      } else {
        params[name] = raw;
      }
    }

    setSubmitting(true);
    try {
      const created = await api.submitTask({
        workflow: values.__workflow as string,
        profile: values.__profile as string,
        params,
        timeout: (values.__timeout as number | undefined) ?? undefined,
        max_runtime: (values.__max_runtime as number | undefined) ?? undefined,
      });
      message.success(`任务已提交：${created.task_id}（${created.status}）`);
      setSubmitOpen(false);
      form.resetFields();
      setDetail(null);
      await load();
      openDrawer(created.task_id);
    } catch (exc) {
      message.error(extractError(exc));
    } finally {
      setSubmitting(false);
    }
  };

  const act = async (action: 'cancel' | 'retry', task: Task) => {
    try {
      const updated = action === 'cancel' ? await api.cancelTask(task.id) : await api.retryTask(task.id);
      message.success(`${action === 'cancel' ? '已请求取消' : '已重新入队'}：${updated.status}`);
      await activeLoad();
    } catch (exc) {
      message.error(extractError(exc));
    }
  };

  const retryBatch = async (batchId: string) => {
    try {
      const result = await api.retryBatch(batchId);
      const skipped = result.failed.length ? `，${result.failed.length} 个未能重试` : '';
      message.success(`已重新入队 ${result.retried.length} 个任务${skipped}`);
      await loadBatches();
    } catch (exc) {
      message.error(extractError(exc));
    }
  };

  const columns: ColumnsType<Task> = [
    {
      title: '任务 ID',
      dataIndex: 'id',
      width: 170,
      render: (id: string) => <a onClick={() => openDrawer(id)}>{id}</a>,
    },
    {
      title: 'Workflow',
      dataIndex: 'workflow_id',
      width: 230,
      render: (_, record) => <NameId name={record.workflow_name} id={record.workflow_id} />,
    },
    {
      title: 'Profile',
      dataIndex: 'profile_id',
      width: 190,
      render: (_, record) => (
        <Space size={4}>
          <NameId name={record.profile_name} id={record.profile_id} />
          {record.target_label && <Tag color="geekblue">{record.target_label}</Tag>}
        </Space>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      width: 110,
      render: (status: TaskStatus) => <TaskStatusTag status={status} />,
    },
    { title: '次数', dataIndex: 'attempts', width: 70 },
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
    {
      title: '操作',
      width: 150,
      render: (_, record) => (
        <Space size={0}>
          <Button type="link" size="small" onClick={() => openDrawer(record.id)}>
            详情
          </Button>
          {!isTerminal(record.status) ? (
            <Popconfirm title="取消该任务？" onConfirm={() => act('cancel', record)}>
              <Button type="link" size="small" danger>
                取消
              </Button>
            </Popconfirm>
          ) : (
            <Button type="link" size="small" onClick={() => act('retry', record)}>
              重试
            </Button>
          )}
        </Space>
      ),
    },
  ];

  // 批次子表：复用任务列的精简版，点任务号进详情抽屉
  const batchChildColumns: ColumnsType<Task> = [
    {
      title: '任务',
      dataIndex: 'id',
      width: 170,
      render: (id: string) => <a onClick={() => openDrawer(id)}>{id}</a>,
    },
    {
      title: '账号',
      dataIndex: 'profile_id',
      width: 190,
      render: (_, record) => (
        <Space size={4}>
          <NameId name={record.profile_name} id={record.profile_id} />
          {record.target_label && <Tag color="geekblue">{record.target_label}</Tag>}
        </Space>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      width: 100,
      render: (status: TaskStatus) => <TaskStatusTag status={status} />,
    },
    {
      title: '开始',
      dataIndex: 'started_at',
      width: 130,
      render: (value: string | null) => formatTime(value),
    },
    {
      title: '耗时',
      dataIndex: 'duration_seconds',
      width: 90,
      render: (value: number | null) => formatDuration(value),
    },
    {
      title: '操作',
      width: 150,
      render: (_, record) => (
        <Space size={0}>
          <Button type="link" size="small" onClick={() => openDrawer(record.id)}>
            详情
          </Button>
          {!isTerminal(record.status) ? (
            <Popconfirm title="取消该任务？" onConfirm={() => act('cancel', record)}>
              <Button type="link" size="small" danger>
                取消
              </Button>
            </Popconfirm>
          ) : (
            <Button type="link" size="small" onClick={() => act('retry', record)}>
              重试
            </Button>
          )}
        </Space>
      ),
    },
  ];

  const MANUAL_BATCH = '__manual__';
  const batchRows: TaskBatch[] = [...batches];
  if (ungrouped.length > 0 && batchPage === 1) {
    const counts: Partial<Record<TaskStatus, number>> = {};
    ungrouped.forEach((task) => {
      counts[task.status] = (counts[task.status] ?? 0) + 1;
    });
    batchRows.push({
      batch_id: MANUAL_BATCH,
      trigger_at: ungrouped[0]?.created_at ?? null,
      last_at: ungrouped[0]?.finished_at ?? null,
      total: ungrouped.length,
      counts,
      workflow_id: null,
      workflow_name: null,
      schedule_id: null,
      schedule_name: null,
      tasks: ungrouped,
    });
  }

  const batchColumns: ColumnsType<TaskBatch> = [
    {
      title: '触发时间',
      dataIndex: 'trigger_at',
      width: 165,
      render: (value: string | null, record) =>
        record.batch_id === MANUAL_BATCH ? <Tag color="default">手动提交</Tag> : formatTime(value),
    },
    {
      title: 'Workflow',
      dataIndex: 'workflow_id',
      width: 250,
      render: (_, record) =>
        record.batch_id === MANUAL_BATCH ? (
          <span style={{ color: 'var(--ant-color-text-secondary)' }}>—</span>
        ) : (
          <NameId name={record.workflow_name ?? ''} id={record.workflow_id ?? ''} />
        ),
    },
    {
      title: '触发来源',
      dataIndex: 'schedule_name',
      width: 190,
      render: (value: string | null, record) =>
        record.batch_id === MANUAL_BATCH ? '—' : value || record.schedule_id || '未命名计划',
    },
    { title: '账号数', dataIndex: 'total', width: 80 },
    {
      title: '状态',
      width: 230,
      render: (_, record) => <BatchStatusCounts counts={record.counts} total={record.total} />,
    },
    {
      title: '最近结束',
      dataIndex: 'last_at',
      width: 150,
      render: (value: string | null) => formatTime(value),
    },
    {
      title: '操作',
      width: 150,
      render: (_, record) => {
        if (record.batch_id === MANUAL_BATCH) return <span>—</span>;
        const retryable =
          (record.counts.FAILED ?? 0) + (record.counts.TIMEOUT ?? 0) + (record.counts.CANCELLED ?? 0);
        if (retryable === 0) {
          return (
            <Button size="small" type="link" disabled>
              无失败项
            </Button>
          );
        }
        return (
          <Popconfirm
            title={`重试该批次里 ${retryable} 个失败/超时/取消的任务？`}
            onConfirm={() => retryBatch(record.batch_id)}
          >
            <Button size="small" type="link">
              重试失败项（{retryable}）
            </Button>
          </Popconfirm>
        );
      },
    },
  ];

  return (
    <>
      <Card
        size="small"
        bordered={false}
        title="任务中心"
        extra={
          <Space>
            <SearchBox
              value={keyword}
              placeholder="搜索任务 ID / Workflow / Profile"
              width={240}
              onChange={(value) => {
                setKeyword(value);
                setPage(1);
                setBatchPage(1);
              }}
            />
            <Segmented
              size="small"
              value={view}
              onChange={(value) => setView(value as 'batch' | 'flat')}
              options={[
                { label: '按批次', value: 'batch' },
                { label: '平铺', value: 'flat' },
              ]}
            />
            {scheduleId && (
              <Tag
                closable
                onClose={() => {
                  const next = new URLSearchParams(searchParams);
                  next.delete('schedule');
                  setSearchParams(next, { replace: true });
                }}
              >
                计划：{scheduleId}
              </Tag>
            )}
            <Select
              allowClear
              size="small"
              placeholder="Profile"
              style={{ width: 130 }}
              value={filters.profile}
              optionFilterProp="label"
              options={profiles.map((item) => ({
                value: item.id,
                label: item.name ? `${item.name}（${item.id}）` : item.id,
              }))}
              onChange={(value) => changeFilter({ profile: value })}
            />
            <Select
              allowClear
              size="small"
              placeholder="Workflow"
              style={{ width: 200 }}
              value={filters.workflow}
              optionFilterProp="label"
              showSearch
              options={workflows.map((item) => ({
                value: item.id,
                label: item.name ? `${item.name}（${item.id}）` : item.id,
              }))}
              onChange={(value) => changeFilter({ workflow: value })}
            />
            <Select
              allowClear
              size="small"
              placeholder="状态"
              style={{ width: 120 }}
              value={filters.status}
              options={STATUS_OPTIONS}
              onChange={(value) => changeFilter({ status: value })}
            />
            <Button size="small" icon={<ReloadOutlined />} onClick={() => void activeLoad()}>
              刷新
            </Button>
            <Button size="small" type="primary" icon={<PlayCircleOutlined />} onClick={() => setSubmitOpen(true)}>
              提交任务
            </Button>
          </Space>
        }
      >
        {view === 'batch' ? (
          <Table
            rowKey="batch_id"
            size="small"
            loading={loading}
            columns={batchColumns}
            dataSource={batchRows}
            expandable={{
              expandedRowRender: (record) => (
                <>
                  <Table
                    rowKey="id"
                    size="small"
                    columns={batchChildColumns}
                    dataSource={record.tasks}
                    pagination={{ pageSize: 10, size: 'small', showSizeChanger: false }}
                    locale={{ emptyText: '该批次没有任务' }}
                  />
                  {record.tasks_truncated && (
                    <div style={{ marginTop: 6, color: 'var(--ant-color-text-secondary)', fontSize: 12 }}>
                      仅显示最近 {record.tasks.length} 条；要看全部请切到「平铺」并按 Workflow 筛选
                    </div>
                  )}
                </>
              ),
              rowExpandable: (record) => record.tasks.length > 0,
            }}
            pagination={{
              current: batchPage,
              pageSize: batchPageSize,
              total: batchTotal + (ungrouped.length > 0 ? 1 : 0),
              showSizeChanger: true,
              pageSizeOptions: [20, 50, 100],
              onChange: (nextPage, nextSize) => {
                setBatchPage(nextPage);
                setBatchPageSize(nextSize);
              },
              showTotal: (count) => `共 ${count} 个批次`,
            }}
            scroll={{ x: 1100 }}
            locale={{ emptyText: '暂无任务' }}
          />
        ) : (
          <Table
            rowKey="id"
            size="small"
            loading={loading}
            columns={columns}
            dataSource={tasks}
            pagination={{
              current: page,
              pageSize,
              total,
              showSizeChanger: true,
              pageSizeOptions: [20, 50, 100],
              onChange: (nextPage, nextSize) => {
                setPage(nextPage);
                setPageSize(nextSize);
              },
              showTotal: (count) => `共 ${count} 个任务`,
            }}
            scroll={{ x: 1000 }}
            locale={{ emptyText: '暂无任务' }}
          />
        )}
      </Card>

      <Modal
        title="提交任务"
        open={submitOpen}
        onCancel={() => setSubmitOpen(false)}
        onOk={submit}
        okText="提交"
        confirmLoading={submitting}
        width={560}
        destroyOnClose
      >
        <Form form={form} layout="vertical" preserve={false}>
          <Form.Item name="__workflow" label="Workflow" rules={[{ required: true, message: '请选择 Workflow' }]}>
            <Select
              showSearch
              optionFilterProp="label"
              placeholder="选择 Workflow"
              options={workflows
                .filter((item) => item.enabled && item.valid)
                .map((item) => ({ value: item.id, label: `${item.id}@${item.version}` }))}
              onChange={onWorkflowChange}
            />
          </Form.Item>

          <Form.Item name="__profile" label="Profile" rules={[{ required: true, message: '请选择 Profile' }]}>
            <Select
              placeholder="选择 Profile"
              options={profiles.map((item) => ({
                value: item.id,
                label: `${item.id}（${item.status}）`,
                disabled: !item.enabled,
              }))}
            />
          </Form.Item>

          {detail &&
            Object.entries(detail.params).map(([name, spec]) => (
              <Form.Item
                key={name}
                name={name}
                label={
                  <Space size={4}>
                    {name}
                    <Tag style={{ fontSize: 11 }}>{spec.type}</Tag>
                    {spec.required && <Tag color="red" style={{ fontSize: 11 }}>必填</Tag>}
                  </Space>
                }
                rules={[
                  { required: spec.required, message: `请填写 ${name}` },
                ]}
                tooltip={spec.description}
                valuePropName={spec.type === 'boolean' ? 'checked' : 'value'}
              >
                {paramControl(spec)}
              </Form.Item>
            ))}

          <Form.Item
            name="__timeout"
            label="超时（秒）"
            tooltip="留空使用 Workflow 或系统默认；0 表示不限制（长任务建议用 context.heartbeat() 续期）"
          >
            <InputNumber min={0} style={{ width: '100%' }} placeholder="留空=默认，0=不限制" />
          </Form.Item>

          <Form.Item
            name="__max_runtime"
            label="最大运行时间（秒）"
            tooltip="绝对上限，心跳也不能突破；留空或 0 表示不限制"
          >
            <InputNumber min={0} style={{ width: '100%' }} placeholder="留空=不限制" />
          </Form.Item>
        </Form>
      </Modal>

      <TaskDetailModal taskId={drawerTask} open={!!drawerTask} onClose={closeDrawer} onChanged={load} />
    </>
  );
}
