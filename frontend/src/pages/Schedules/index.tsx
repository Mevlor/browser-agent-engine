import { InfoCircleOutlined } from '@ant-design/icons';
import {
  Alert,
  App as AntdApp,
  Button,
  Card,
  Checkbox,
  Form,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Radio,
  Select,
  Space,
  Switch,
  Table,
  Tag,
  Tooltip,
  Typography,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';

import { api, extractError } from '../../api/client';
import SearchBox from '../../components/SearchBox';
import { usePolling } from '../../hooks/usePolling';
import type { ParamSpec, Profile, ScheduleInfo, WorkflowInfo } from '../../types';
import { formatTime } from '../../utils/format';

type Mode = 'minutely' | 'hourly' | 'daily' | 'weekly' | 'monthly' | 'cron';

interface FormValues {
  name?: string;
  workflow_id: string;
  profile_ids: string[];
  mode: Mode;
  minute_interval: number;
  hour_interval: number;
  hour: number;
  minute: number;
  weekdays: number[];
  month: number;
  cron: string;
  params: string;
  enabled: boolean;
}

const MODE_OPTIONS: { value: Mode; label: string }[] = [
  { value: 'minutely', label: '每分' },
  { value: 'hourly', label: '每时' },
  { value: 'daily', label: '每天' },
  { value: 'weekly', label: '每周' },
  { value: 'monthly', label: '月份' },
  { value: 'cron', label: '高级' },
];

const WEEKDAY_OPTIONS = [
  { label: '周一', value: 1 },
  { label: '周二', value: 2 },
  { label: '周三', value: 3 },
  { label: '周四', value: 4 },
  { label: '周五', value: 5 },
  { label: '周六', value: 6 },
  { label: '周日', value: 0 },
];

const pad = (value: number) => String(value).padStart(2, '0');

/** 六种模式编译成 cron（后端以 cron 为准，mode 只决定回显）。 */
function buildCron(values: FormValues): string {
  const minute = pad(values.minute ?? 0);
  const hour = pad(values.hour ?? 0);
  const days = (values.weekdays || []).join(',');
  switch (values.mode) {
    case 'minutely':
      return `*/${Math.max(1, values.minute_interval || 1)} * * * *`;
    case 'hourly':
      return `${minute} */${Math.max(1, values.hour_interval || 1)} * * *`;
    case 'daily':
      return `${minute} ${hour} * * *`;
    case 'weekly':
      return `${minute} ${hour} * * ${days || '*'}`;
    case 'monthly':
      return `${minute} ${hour} * ${values.month || 1} ${days || '*'}`;
    default:
      return (values.cron || '').trim();
  }
}

/** 把已有 cron 还原成表单字段；认不出的模式落到「高级」。 */
function parseCron(cron: string): Partial<FormValues> {
  const parts = (cron || '').trim().split(/\s+/);
  if (parts.length !== 5) return { mode: 'cron', cron };
  const [mi, ho, dom, mon, dow] = parts;
  const num = (text: string) => (/^\d+$/.test(text) ? Number(text) : null);
  const step = (text: string) => (/^\*\/\d+$/.test(text) ? Number(text.slice(2)) : null);

  if (step(mi) !== null && ho === '*' && dom === '*' && mon === '*' && dow === '*') {
    return { mode: 'minutely', minute_interval: step(mi)! };
  }
  if (num(mi) !== null && step(ho) !== null && dom === '*' && mon === '*' && dow === '*') {
    return { mode: 'hourly', minute: num(mi)!, hour_interval: step(ho)! };
  }
  if (num(mi) !== null && num(ho) !== null && dom === '*' && mon === '*') {
    if (dow === '*') return { mode: 'daily', hour: num(ho)!, minute: num(mi)! };
    if (/^[\d,]+$/.test(dow)) {
      return { mode: 'weekly', hour: num(ho)!, minute: num(mi)!, weekdays: dow.split(',').map(Number) };
    }
    return { mode: 'cron', cron };
  }
  if (num(mi) !== null && num(ho) !== null && dom === '*' && num(mon) !== null) {
    if (dow === '*' || /^[\d,]+$/.test(dow)) {
      return {
        mode: 'monthly',
        hour: num(ho)!,
        minute: num(mi)!,
        month: num(mon)!,
        weekdays: dow === '*' ? [] : dow.split(',').map(Number),
      };
    }
  }
  return { mode: 'cron', cron };
}

export default function Schedules() {
  const { message } = AntdApp.useApp();
  const navigate = useNavigate();
  const [items, setItems] = useState<ScheduleInfo[]>([]);
  const [loading, setLoading] = useState(false);
  const [workflows, setWorkflows] = useState<WorkflowInfo[]>([]);
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<ScheduleInfo | null>(null);
  const [saving, setSaving] = useState(false);
  const [keyword, setKeyword] = useState('');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [form] = Form.useForm<FormValues>();
  const [overrideForm] = Form.useForm();
  // 账号级参数覆盖：profile_id -> 覆盖项；空对象表示只用公共参数
  const [overrides, setOverrides] = useState<Record<string, Record<string, unknown>>>({});
  const [overrideTarget, setOverrideTarget] = useState<string | null>(null);
  // 覆盖表单的字段来源：打开弹窗时按 Workflow 详情取，保证与 manifest 一致
  const [overrideSpecs, setOverrideSpecs] = useState<Record<string, ParamSpec>>({});
  const mode = Form.useWatch('mode', form) ?? 'daily';
  const selectedProfiles = Form.useWatch('profile_ids', form) ?? [];
  const selectedWorkflow = Form.useWatch('workflow_id', form);
  // 公共参数（用户填的 JSON）解析后用于提示「留空会继承什么」
  const publicParamsRaw = Form.useWatch('params', form) ?? '{}';
  const publicParams = useMemo(() => {
    try {
      const parsed = JSON.parse(publicParamsRaw);
      return parsed && typeof parsed === 'object' ? (parsed as Record<string, unknown>) : {};
    } catch {
      return {};
    }
  }, [publicParamsRaw]);
  const weekdays = Form.useWatch('weekdays', form) ?? [];
  const minuteValue = Form.useWatch('minute', form) ?? 0;
  const hourValue = Form.useWatch('hour', form) ?? 0;
  const monthValue = Form.useWatch('month', form) ?? 1;
  const minuteInterval = Form.useWatch('minute_interval', form) ?? 1;
  const hourInterval = Form.useWatch('hour_interval', form) ?? 1;

  const load = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      setItems(await api.listSchedules());
    } catch (error) {
      message.error(extractError(error));
    } finally {
      if (!silent) setLoading(false);
    }
  }, [message]);

  // 首屏主动加载（非静默，显示加载态）；轮询从第一个周期开始，避免重复请求
  useEffect(() => {
    void load();
  }, [load]);

  usePolling(() => load(true), 10000, true, false);

  useEffect(() => {
    Promise.all([api.listWorkflows({ limit: 500 }), api.listProfiles({ limit: 500 })])
      .then(([workflowResult, profileResult]) => {
        setWorkflows(workflowResult.items);
        setProfiles(profileResult.items);
      })
      .catch((error) => message.error(extractError(error)));
  }, [message]);

  const workflowName = (id: string) => workflows.find((item) => item.id === id)?.name || '';

  const visibleSchedules = items.filter((item) => {
    const text = keyword.trim().toLowerCase();
    if (!text) return true;
    return (
      item.name.toLowerCase().includes(text) ||
      item.workflow_id.toLowerCase().includes(text) ||
      (workflowName(item.workflow_id) || '').toLowerCase().includes(text) ||
      item.profile_ids.some((id) => id.toLowerCase().includes(text))
    );
  });
  const profileName = (id: string) => profiles.find((item) => item.id === id)?.name || '';

  const openCreate = () => {
    setEditing(null);
    form.setFieldsValue({
      name: '',
      workflow_id: undefined as unknown as string,
      profile_ids: [],
      mode: 'daily',
      minute_interval: 1,
      hour_interval: 1,
      hour: 9,
      minute: 0,
      weekdays: [],
      month: 1,
      cron: '',
      params: '{}',
      enabled: true,
    });
    setOverrides({});
    setOverrideTarget(null);
    setModalOpen(true);
  };

  const openEdit = (record: ScheduleInfo) => {
    setEditing(record);
    form.setFieldsValue({
      name: record.name,
      workflow_id: record.workflow_id,
      profile_ids: record.profile_ids,
      minute_interval: 1,
      hour_interval: 1,
      hour: 0,
      minute: 0,
      weekdays: [],
      month: 1,
      ...parseCron(record.cron),
      params: JSON.stringify(record.params, null, 2),
      enabled: record.enabled,
    });
    setOverrides(
      Object.fromEntries(
        record.targets.filter((target) => target.params && Object.keys(target.params).length > 0)
          .map((target) => [target.profile_id, target.params as Record<string, unknown>]),
      ),
    );
    setOverrideTarget(null);
    setModalOpen(true);
  };

  const workflowSpecs = (): Record<string, ParamSpec> => overrideSpecs;

  const openOverride = async (profileId: string) => {
    if (!selectedWorkflow) {
      message.warning('请先选择 Workflow —— 可覆盖的参数由它的 manifest 定义');
      return;
    }
    try {
      const detail = await api.getWorkflow(selectedWorkflow);
      const specs = (detail.params ?? {}) as Record<string, ParamSpec>;
      if (Object.keys(specs).length === 0) {
        message.info('这个 Workflow 的 manifest 没有声明参数，无需覆盖');
        return;
      }
      setOverrideSpecs(specs);
      overrideForm.resetFields();
      overrideForm.setFieldsValue({ ...(overrides[profileId] || {}) });
      setOverrideTarget(profileId);
    } catch (error) {
      message.error(extractError(error));
    }
  };

  const saveOverride = () => {
    if (!overrideTarget) return;
    const specs = workflowSpecs();
    const values = overrideForm.getFieldsValue(true) as Record<string, unknown>;
    const cleaned: Record<string, unknown> = {};
    for (const [key, spec] of Object.entries(specs)) {
      const raw = values[key];
      if (raw === undefined || raw === null || raw === '') continue;
      if (spec.type === 'integer' || spec.type === 'number') {
        const num = Number(raw);
        if (Number.isNaN(num)) {
          message.error(`参数 ${key} 需要数字`);
          return;
        }
        cleaned[key] = num;
      } else if (spec.type === 'boolean') {
        cleaned[key] = Boolean(raw);
      } else if ((spec.type === 'object' || spec.type === 'array') && typeof raw === 'string') {
        try {
          cleaned[key] = JSON.parse(raw);
        } catch {
          message.error(`参数 ${key} 需要合法 JSON`);
          return;
        }
      } else {
        cleaned[key] = raw;
      }
    }
    setOverrides((prev) => ({ ...prev, [overrideTarget]: cleaned }));
    setOverrideTarget(null);
  };

  const save = async () => {
    let values: FormValues;
    try {
      values = await form.validateFields();
    } catch {
      return; // 校验失败由字段红字提示
    }
    let params: Record<string, unknown>;
    try {
      params = values.params.trim() ? JSON.parse(values.params) : {};
    } catch {
      message.error('任务参数必须是合法 JSON');
      return;
    }
    const targets = values.profile_ids.map((profileId) => {
      const override = overrides[profileId];
      return override && Object.keys(override).length > 0
        ? { profile_id: profileId, params: override }
        : { profile_id: profileId };
    });
    const payload = {
      name: values.name?.trim() || undefined,
      workflow_id: values.workflow_id,
      targets,
      params,
      mode: values.mode,
      cron: buildCron(values),
      enabled: values.enabled,
    };
    setSaving(true);
    try {
      if (editing) {
        await api.updateSchedule(editing.id, payload);
        message.success('已更新');
      } else {
        await api.createSchedule(payload);
        message.success('已创建');
      }
      setModalOpen(false);
      void load();
    } catch (error) {
      message.error(extractError(error));
    } finally {
      setSaving(false);
    }
  };

  const toggle = async (record: ScheduleInfo, enabled: boolean) => {
    try {
      await api.updateSchedule(record.id, { enabled });
      message.success(enabled ? '已启用' : '已停用');
      void load();
    } catch (error) {
      message.error(extractError(error));
    }
  };

  const runNow = async (record: ScheduleInfo) => {
    try {
      const result = await api.runSchedule(record.id);
      message.success(`已提交任务 ${result.task_id}`);
      void load();
    } catch (error) {
      message.error(extractError(error));
    }
  };

  const hint = () => {
    switch (mode) {
      case 'minutely':
        return `每间隔 ${minuteInterval} 分钟执行，建议填写 60 的公约数`;
      case 'hourly':
        return `每间隔 ${hourInterval} 个小时，在第 ${minuteValue} 分钟执行`;
      case 'daily':
        return `每天的 ${hourValue} 时 ${minuteValue} 分执行`;
      case 'weekly':
        return weekdays.length ? `每周的指定日 ${hourValue}:${pad(minuteValue)} 执行` : '请选择星期几';
      case 'monthly':
        return `${monthValue} 月的${weekdays.length ? '每周指定日' : '每天'} ${hourValue} 时 ${minuteValue} 分执行`;
      default:
        return '可通过 Crontab 表达式定制更高级的计划周期';
    }
  };

  const columns: ColumnsType<ScheduleInfo> = [
    {
      title: '名称',
      dataIndex: 'name',
      width: 180,
      render: (value: string, record) => (
        <Space direction="vertical" size={0}>
          <Typography.Text strong>{value || record.id}</Typography.Text>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {record.id}
          </Typography.Text>
        </Space>
      ),
    },
    {
      title: 'Workflow / 账号',
      width: 240,
      render: (_, record) => (
        <Space direction="vertical" size={2}>
          <Typography.Text>{workflowName(record.workflow_id) || record.workflow_id}</Typography.Text>
          <Space size={2} wrap>
            {record.profile_ids.slice(0, 3).map((id) => (
              <Tag key={id}>{profileName(id) || id}</Tag>
            ))}
            {record.profile_ids.length > 3 && <Tag>+{record.profile_ids.length - 3}</Tag>}
          </Space>
        </Space>
      ),
    },
    {
      title: '频率',
      dataIndex: 'description',
      width: 170,
      render: (value: string, record) => (
        <Tooltip title={`cron: ${record.cron}`}>
          <Tag>{value || record.cron}</Tag>
        </Tooltip>
      ),
    },
    {
      title: '下次运行',
      dataIndex: 'next_run_at',
      width: 140,
      render: (value: string | null, record) =>
        record.enabled ? formatTime(value) : <Typography.Text type="secondary">已停用</Typography.Text>,
    },
    {
      title: '上次运行',
      width: 180,
      render: (_, record) =>
        record.last_run_at ? (
          <Space direction="vertical" size={0}>
            <span>{formatTime(record.last_run_at)}</span>
            {record.last_error ? (
              <Tooltip title={record.last_error}>
                <Typography.Text type="danger" style={{ fontSize: 12 }}>
                  触发失败
                </Typography.Text>
              </Tooltip>
            ) : record.last_task_id ? (
              <a style={{ fontSize: 12 }} onClick={() => navigate(`/tasks?task=${record.last_task_id}`)}>
                查看任务
              </a>
            ) : null}
          </Space>
        ) : (
          '-'
        ),
    },
    {
      title: '启用',
      width: 70,
      render: (_, record) => (
        <Switch size="small" checked={record.enabled} onChange={(checked) => void toggle(record, checked)} />
      ),
    },
    {
      title: '操作',
      width: 220,
      render: (_, record) => (
        <Space size={4}>
          <Button size="small" type="link" onClick={() => void runNow(record)}>
            立即运行
          </Button>
          <Button
            size="small"
            type="link"
            onClick={() => navigate(`/tasks?schedule=${encodeURIComponent(record.id)}&view=batch`)}
          >
            任务记录
          </Button>
          <Button size="small" type="link" onClick={() => openEdit(record)}>
            编辑
          </Button>
          <Popconfirm
            title={`删除计划 ${record.name || record.id}？`}
            onConfirm={async () => {
              try {
                await api.deleteSchedule(record.id);
                message.success('已删除');
                void load();
              } catch (error) {
                message.error(extractError(error)); // 失败必须提示，不能让用户以为删掉了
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

  const timeFields = (
    <div style={{ display: 'flex', gap: 16, marginBottom: 4 }}>
      <Form.Item name="hour" label="小时" rules={[{ required: true }]} style={{ marginBottom: 8 }}>
        <InputNumber min={0} max={23} style={{ width: 120 }} />
      </Form.Item>
      <Form.Item name="minute" label="分钟" rules={[{ required: true }]} style={{ marginBottom: 8 }}>
        <InputNumber min={0} max={59} style={{ width: 120 }} />
      </Form.Item>
    </div>
  );

  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      <Alert
        type="info"
        showIcon
        message="计划任务到点自动提交 Workflow 任务，走与手动提交相同的队列、并发与超时约束"
        description="时间按本机本地时区解释；「立即运行」只跑一次，不影响下次运行时间。"
      />
      <Card
        size="small"
        bordered={false}
        title={`计划任务（${items.length}）`}
        extra={
          <Button size="small" type="primary" onClick={openCreate}>
            新建计划
          </Button>
        }
      >
        <Table
          rowKey="id"
          size="small"
          columns={columns}
          dataSource={visibleSchedules}
          loading={loading}
          pagination={{
            current: page,
            pageSize,
            total: visibleSchedules.length,
            showSizeChanger: true,
            pageSizeOptions: [20, 50, 100],
            onChange: (nextPage, nextSize) => {
              setPage(nextPage);
              setPageSize(nextSize);
            },
            showTotal: (count) => `共 ${count} 个计划`,
          }}
          scroll={{ x: 1000 }}
          locale={{ emptyText: keyword ? '没有匹配的计划' : '还没有计划任务' }}
        />
      </Card>

      <Modal
        title={editing ? `编辑计划：${editing.name || editing.id}` : '新建计划任务'}
        open={modalOpen}
        onCancel={() => setModalOpen(false)}
        onOk={save}
        okText="保存"
        confirmLoading={saving}
        width={640}
        destroyOnHidden
      >
        <Form form={form} layout="vertical">
          <Form.Item name="name" label="名称">
            <Input placeholder="如：每天 9 点导出订单（不填自动生成）" />
          </Form.Item>
          <Form.Item name="workflow_id" label="Workflow" rules={[{ required: true, message: '请选择 Workflow' }]}>
            <Select
              showSearch
              optionFilterProp="label"
              options={workflows.map((item) => ({
                value: item.id,
                label: `${item.name || item.id}（${item.id}）`,
              }))}
            />
          </Form.Item>
          <Form.Item
            name="profile_ids"
            label="用哪些浏览器（账号）"
            rules={[{ required: true, message: '至少选择一个账号' }]}
            extra="到点每个账号各提交一个任务，共用同一批次；同一账号同时只跑一个任务"
          >
            <Select
              mode="multiple"
              showSearch
              optionFilterProp="label"
              placeholder="选择账号，可多选"
              options={profiles.map((item) => ({
                value: item.id,
                label: `${item.name || item.id}（${item.id}）${item.enabled ? '' : ' · 已停用'}`,
                disabled: !item.enabled,
              }))}
            />
          </Form.Item>

          {selectedProfiles.length > 0 && (
            <div style={{ marginBottom: 16 }}>
              {selectedProfiles.map((profileId) => {
                const overrideCount = Object.keys(overrides[profileId] || {}).length;
                return (
                  <div
                    key={profileId}
                    style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '2px 0' }}
                  >
                    <Tag>{profileId}</Tag>
                    <span style={{ flex: 1, color: 'var(--color-text-secondary)', fontSize: 12 }}>
                      {overrideCount > 0 ? `已覆盖 ${overrideCount} 项参数` : '使用公共参数'}
                    </span>
                    <Button size="small" type="link" onClick={() => openOverride(profileId)}>
                      参数
                    </Button>
                  </div>
                );
              })}
            </div>
          )}

          <Form.Item name="mode" label="频率">
            <Radio.Group optionType="button" options={MODE_OPTIONS} />
          </Form.Item>

          {mode === 'minutely' && (
            <div style={{ display: 'flex', gap: 16, marginBottom: 4 }}>
              <Form.Item
                name="minute_interval"
                label="分钟"
                rules={[{ required: true }]}
                style={{ marginBottom: 8 }}
              >
                <InputNumber min={1} max={59} style={{ width: 120 }} />
              </Form.Item>
            </div>
          )}
          {mode === 'hourly' && (
            <div style={{ display: 'flex', gap: 16, marginBottom: 4 }}>
              <Form.Item
                name="hour_interval"
                label="小时"
                rules={[{ required: true }]}
                style={{ marginBottom: 8 }}
              >
                <InputNumber min={1} max={23} style={{ width: 120 }} />
              </Form.Item>
              <Form.Item name="minute" label="分钟" rules={[{ required: true }]} style={{ marginBottom: 8 }}>
                <InputNumber min={0} max={59} style={{ width: 120 }} />
              </Form.Item>
            </div>
          )}
          {mode === 'daily' && timeFields}
          {mode === 'weekly' && (
            <Space direction="vertical" size={8} style={{ width: '100%' }}>
              <Form.Item
                name="weekdays"
                label="星期"
                rules={[
                  {
                    validator: (_, value: number[]) =>
                      value?.length ? Promise.resolve() : Promise.reject(new Error('至少选择一天')),
                  },
                ]}
                style={{ marginBottom: 0 }}
              >
                <Checkbox.Group options={WEEKDAY_OPTIONS} />
              </Form.Item>
              {timeFields}
            </Space>
          )}
          {mode === 'monthly' && (
            <Space direction="vertical" size={8} style={{ width: '100%' }}>
              <Form.Item name="month" label="月份" rules={[{ required: true }]} style={{ marginBottom: 0 }}>
                <InputNumber min={1} max={12} style={{ width: 110 }} addonAfter="月" />
              </Form.Item>
              <Form.Item name="weekdays" label="星期（不选=该月每天）" style={{ marginBottom: 0 }}>
                <Checkbox.Group options={WEEKDAY_OPTIONS} />
              </Form.Item>
              {timeFields}
            </Space>
          )}
          {mode === 'cron' && (
            <Form.Item
              name="cron"
              label="时间表达式"
              rules={[
                { required: true, message: '请输入 cron 表达式' },
                {
                  validator: (_, value: string) =>
                    (value || '').trim().split(/\s+/).length === 5
                      ? Promise.resolve()
                      : Promise.reject(new Error('需要 5 个字段：分 时 日 月 周，如 0 9 * * 1-5')),
                },
              ]}
            >
              <Input placeholder="请输入时间表达式，如 0 9 * * 1-5" />
            </Form.Item>
          )}

          <div style={{ margin: '0 0 16px', color: 'rgba(0, 0, 0, 0.45)', fontSize: 13 }}>
            <InfoCircleOutlined style={{ marginRight: 6 }} />
            {hint()}
          </div>

          <Form.Item name="params" label="任务参数（JSON）" rules={[{ required: true, message: '至少填 {}' }]}>
            <Input.TextArea rows={4} style={{ fontFamily: 'Consolas, monospace', fontSize: 12 }} />
          </Form.Item>
          <Form.Item name="enabled" label="启用" valuePropName="checked">
            <Switch />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title={
          overrideTarget ? `${overrideTarget} · ${selectedWorkflow ?? ''} 的参数覆盖` : '参数覆盖'
        }
        open={overrideTarget !== null}
        onCancel={() => setOverrideTarget(null)}
        onOk={saveOverride}
        okText="保存"
        width={480}
        destroyOnClose
      >
        <Alert
          type="info"
          showIcon
          message="留空的项使用公共参数；只有这个账号需要不同值时才填"
          style={{ marginBottom: 12 }}
        />
        <Form form={overrideForm} layout="vertical" preserve={false}>
          {Object.entries(workflowSpecs()).map(([key, spec]) => {
            const inherited = publicParams[key];
            const hint =
              inherited === undefined || inherited === null || inherited === ''
                ? spec.description || '留空 = 用公共参数'
                : `留空继承公共值：${typeof inherited === 'object' ? JSON.stringify(inherited) : String(inherited)}`;
            return (
              <Form.Item
                key={key}
                name={key}
                label={`${key}（${spec.type}）`}
                style={{ marginBottom: 12 }}
                extra={
                  spec.type === 'boolean' && inherited !== undefined
                    ? `不拨动 = 继承公共值 ${String(inherited)}`
                    : undefined
                }
              >
                {spec.type === 'boolean' ? <Switch /> : <Input placeholder={hint} />}
              </Form.Item>
            );
          })}
          {Object.keys(workflowSpecs()).length === 0 && (
            <Typography.Text type="secondary">这个 Workflow 的 manifest 没有声明参数</Typography.Text>
          )}
        </Form>
      </Modal>
    </Space>
  );
}
