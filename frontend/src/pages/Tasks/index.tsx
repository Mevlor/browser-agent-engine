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
import { NameId } from '../../components/NameId';
import { isTerminal, TaskStatusTag } from '../../components/StatusTag';
import TaskDetailDrawer from '../../components/TaskDetailDrawer';
import { usePolling } from '../../hooks/usePolling';
import type { ParamSpec, Profile, Task, TaskStatus, WorkflowDetail, WorkflowInfo } from '../../types';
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

export default function Tasks() {
  const { message } = AntdApp.useApp();
  const [searchParams, setSearchParams] = useSearchParams();
  const [tasks, setTasks] = useState<Task[]>([]);
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [workflows, setWorkflows] = useState<WorkflowInfo[]>([]);
  const [filters, setFilters] = useState<{ profile?: string; workflow?: string; status?: TaskStatus }>({});
  const [loading, setLoading] = useState(false);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [drawerTask, setDrawerTask] = useState<string | null>(searchParams.get('task'));

  const [submitOpen, setSubmitOpen] = useState(false);
  const [detail, setDetail] = useState<WorkflowDetail | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [form] = Form.useForm();
  // 请求序号：快速切页/切筛选/切 Workflow 时，旧响应不能覆盖新结果
  const loadSeq = useRef(0);
  const detailSeq = useRef(0);

  const load = async () => {
    const seq = ++loadSeq.current;
    setLoading(true);
    try {
      const result = await api.listTasks({
        profile: filters.profile,
        workflow: filters.workflow,
        status: filters.status,
        limit: pageSize,
        offset: (page - 1) * pageSize,
      });
      if (seq !== loadSeq.current) return;
      setTasks(result.items);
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
  }, [filters, page, pageSize]);

  const changeFilter = (patch: Partial<typeof filters>) => {
    setPage(1);
    setFilters((prev) => ({ ...prev, ...patch }));
  };

  usePolling(load, 4000);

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
      await load();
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
      width: 170,
      render: (_, record) => <NameId name={record.profile_name} id={record.profile_id} />,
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

  return (
    <>
      <Card
        size="small"
        bordered={false}
        title="任务中心"
        extra={
          <Space>
            <Select
              allowClear
              size="small"
              placeholder="Profile"
              style={{ width: 130 }}
              value={filters.profile}
              options={profiles.map((item) => ({ value: item.id, label: item.id }))}
              onChange={(value) => changeFilter({ profile: value })}
            />
            <Select
              allowClear
              size="small"
              placeholder="Workflow"
              style={{ width: 200 }}
              value={filters.workflow}
              options={workflows.map((item) => ({ value: item.id, label: item.id }))}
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
            <Button size="small" icon={<ReloadOutlined />} onClick={load}>
              刷新
            </Button>
            <Button size="small" type="primary" icon={<PlayCircleOutlined />} onClick={() => setSubmitOpen(true)}>
              提交任务
            </Button>
          </Space>
        }
      >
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

      <TaskDetailDrawer taskId={drawerTask} open={!!drawerTask} onClose={closeDrawer} onChanged={load} />
    </>
  );
}
