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

/** 执行目标行：同一浏览器可多行，用 account_param 的取值区分账号 */
interface TargetRow {
  key: string;
  profile_id?: string;
  account?: string;
}

let targetRowSeq = 0;
const newRowKey = () => `row_${++targetRowSeq}`;
const ACCOUNT_PARAM_GUESS = ['shop', 'shop_id', 'shop_name', 'store', 'account', '账号', '店铺'];

interface FormValues {
  name?: string;
  workflow_id: string;
  account_param?: string;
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
  // 执行目标行（同一浏览器可多行）
  const [targetRows, setTargetRows] = useState<TargetRow[]>([]);
  const [targetError, setTargetError] = useState('');
  // 每个目标行的参数覆盖：row.key -> 覆盖项（账号字段单独一列，不在这里）
  const [overrides, setOverrides] = useState<Record<string, Record<string, unknown>>>({});
  const [overrideTarget, setOverrideTarget] = useState<string | null>(null);
  // 当前 Workflow 的参数定义（账号字段下拉与覆盖弹窗共用）
  const [workflowSpecs, setWorkflowSpecs] = useState<Record<string, ParamSpec>>({});
  const mode = Form.useWatch('mode', form) ?? 'daily';
  const selectedWorkflow = Form.useWatch('workflow_id', form);
  const accountParam = (Form.useWatch('account_param', form) as string | undefined) ?? '';

  // 换 Workflow 时拉一次参数定义；账号字段没选或已失效时按常见名字猜一个
  useEffect(() => {
    if (!selectedWorkflow) {
      setWorkflowSpecs({});
      return;
    }
    let cancelled = false;
    api
      .getWorkflow(selectedWorkflow)
      .then((detail) => {
        if (cancelled) return;
        const specs = (detail.params ?? {}) as Record<string, ParamSpec>;
        setWorkflowSpecs(specs);
        const keys = Object.keys(specs);
        const current = form.getFieldValue('account_param') as string | undefined;
        if (!current || !keys.includes(current)) {
          // 编辑旧计划且原来没设账号字段时不要自动猜，避免强要求补值
          const guess =
            editing && !editing.account_param
              ? ''
              : ACCOUNT_PARAM_GUESS.find((key) => keys.includes(key)) || '';
          form.setFieldValue('account_param', guess || undefined);
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedWorkflow, editing, form]);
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
  const profileName = (id: string) => profiles.find((item) => item.id === id)?.name || '';

  const visibleSchedules = items.filter((item) => {
    const text = keyword.trim().toLowerCase();
    if (!text) return true;
    return (
      (item.name || '').toLowerCase().includes(text) ||
      item.id.toLowerCase().includes(text) ||
      item.workflow_id.toLowerCase().includes(text) ||
      (workflowName(item.workflow_id) || '').toLowerCase().includes(text) ||
      item.profile_ids.some(
        (id) => id.toLowerCase().includes(text) || profileName(id).toLowerCase().includes(text),
      )
    );
  });

  const updateRow = (key: string, patch: Partial<TargetRow>) => {
    setTargetRows((prev) => prev.map((row) => (row.key === key ? { ...row, ...patch } : row)));
    setTargetError('');
  };

  const removeRow = (key: string) => {
    setTargetRows((prev) => prev.filter((row) => row.key !== key));
    setOverrides((prev) => {
      const next = { ...prev };
      delete next[key];
      return next;
    });
  };

  const addRow = () => {
    setTargetRows((prev) => [
      ...prev,
      { key: newRowKey(), profile_id: prev[prev.length - 1]?.profile_id, account: '' },
    ]);
    setTargetError('');
  };

  const openCreate = () => {
    setEditing(null);
    form.setFieldsValue({
      name: '',
      workflow_id: undefined as unknown as string,
      account_param: undefined,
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
    setTargetRows([{ key: newRowKey(), profile_id: undefined, account: '' }]);
    setTargetError('');
    setModalOpen(true);
  };

  const openEdit = (record: ScheduleInfo) => {
    setEditing(record);
    const accountKey = record.account_param || '';
    const parsed = (record.targets.length ? record.targets : [{ profile_id: '', params: {} }]).map(
      (target) => {
        const params = { ...((target.params || {}) as Record<string, unknown>) };
        const account = accountKey ? String(params[accountKey] ?? '') : '';
        if (accountKey) delete params[accountKey];
        return {
          row: { key: newRowKey(), profile_id: target.profile_id || undefined, account },
          params,
        };
      },
    );
    form.setFieldsValue({
      name: record.name,
      workflow_id: record.workflow_id,
      account_param: accountKey || undefined,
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
    setTargetRows(parsed.map((item) => item.row));
    setOverrides(
      Object.fromEntries(
        parsed
          .filter((item) => Object.keys(item.params).length > 0)
          .map((item) => [item.row.key, item.params]),
      ),
    );
    setTargetError('');
    setOverrideTarget(null);
    setModalOpen(true);
  };

  const openOverride = (rowKey: string) => {
    if (!selectedWorkflow) {
      message.warning('请先选择 Workflow —— 可覆盖的参数由它的 manifest 定义');
      return;
    }
    if (Object.keys(workflowSpecs).length === 0) {
      message.info('这个 Workflow 的 manifest 没有声明参数，无需覆盖');
      return;
    }
    overrideForm.resetFields();
    overrideForm.setFieldsValue({ ...(overrides[rowKey] || {}) });
    setOverrideTarget(rowKey);
  };

  const rowLabel = (rowKey: string | null) => {
    if (!rowKey) return '';
    const row = targetRows.find((item) => item.key === rowKey);
    if (!row) return '';
    const profile = (row.profile_id && (profileName(row.profile_id) || row.profile_id)) || '未选浏览器';
    return row.account ? `${profile} · ${row.account}` : profile;
  };

  const saveOverride = () => {
    if (!overrideTarget) return;
    const specs = workflowSpecs;
    const values = overrideForm.getFieldsValue(true) as Record<string, unknown>;
    const cleaned: Record<string, unknown> = {};
    for (const [key, spec] of Object.entries(specs)) {
      if (key === accountParam) continue; // 账号字段在目标行里填写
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
    const accountKey = (values.account_param || '').trim();
    if (targetRows.length === 0) {
      setTargetError('至少添加一个执行账号');
      return;
    }
    for (const row of targetRows) {
      if (!row.profile_id) {
        setTargetError('每一行都要选择浏览器');
        return;
      }
      if (accountKey && !(row.account || '').trim()) {
        setTargetError(`每一行都要填写账号字段 ${accountKey} 的值`);
        return;
      }
    }
    if (accountKey) {
      const seenAccounts = new Set<string>();
      for (const row of targetRows) {
        const mark = `${row.profile_id} / ${(row.account || '').trim()}`;
        if (seenAccounts.has(mark)) {
          setTargetError(`同一浏览器下账号重复：${mark}`);
          return;
        }
        seenAccounts.add(mark);
      }
    }
    setTargetError('');
    const targets = targetRows.map((row) => {
      const rowParams: Record<string, unknown> = { ...(overrides[row.key] || {}) };
      if (accountKey) rowParams[accountKey] = (row.account || '').trim();
      return Object.keys(rowParams).length > 0
        ? { profile_id: row.profile_id as string, params: rowParams }
        : { profile_id: row.profile_id as string };
    });
    const payload = {
      name: values.name?.trim() || undefined,
      workflow_id: values.workflow_id,
      account_param: accountKey || undefined,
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
            {record.targets.slice(0, 3).map((target, index) => {
              const account =
                record.account_param && target.params
                  ? target.params[record.account_param as string]
                  : undefined;
              const base = profileName(target.profile_id) || target.profile_id;
              return (
                <Tag key={`${target.profile_id}-${index}`}>
                  {account !== undefined ? `${base} · ${String(account)}` : base}
                </Tag>
              );
            })}
            {record.targets.length > 3 && <Tag>+{record.targets.length - 3}</Tag>}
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
          <Space size={8}>
            <SearchBox
              value={keyword}
              onChange={(value) => {
                setKeyword(value);
                setPage(1);
              }}
              placeholder="搜索计划名 / Workflow / 账号"
            />
            <Button size="small" type="primary" onClick={openCreate}>
              新建计划
            </Button>
          </Space>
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
            name="account_param"
            label="账号字段"
            tooltip="同一浏览器里要跑多个账号时，用哪个参数区分它们（如 shop）；留空 = 每个浏览器一条目标"
            extra="同一浏览器内的多个账号会排队串行执行"
          >
            <Select
              allowClear
              placeholder="不区分（每个浏览器一条目标）"
              options={Object.keys(workflowSpecs).map((key) => ({
                value: key,
                label: `${key}（${workflowSpecs[key].type}）${
                  workflowSpecs[key].description ? ` · ${workflowSpecs[key].description}` : ''
                }`,
              }))}
            />
          </Form.Item>
          <Form.Item
            label="执行账号"
            required
            validateStatus={targetError ? 'error' : undefined}
            help={targetError || undefined}
            extra="同一浏览器可加多行，用上面的账号字段区分；到点每个目标各提交一个任务，共用同一批次"
          >
            <div style={{ border: '1px solid #d9d9d9', borderRadius: 6, padding: 8 }}>
              {targetRows.map((row) => {
                const overrideCount = Object.keys(overrides[row.key] || {}).length;
                return (
                  <div
                    key={row.key}
                    style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 6 }}
                  >
                    <Select
                      style={{ flex: 1, minWidth: 170 }}
                      showSearch
                      optionFilterProp="label"
                      placeholder="选择浏览器"
                      value={row.profile_id}
                      options={profiles.map((item) => ({
                        value: item.id,
                        label: `${item.name || item.id}（${item.id}）${item.enabled ? '' : ' · 已停用'}`,
                        disabled: !item.enabled,
                      }))}
                      onChange={(value) => updateRow(row.key, { profile_id: value })}
                    />
                    {accountParam && (
                      <Input
                        style={{ width: 180 }}
                        placeholder={`${accountParam}，如 店铺A`}
                        value={row.account}
                        onChange={(event) => updateRow(row.key, { account: event.target.value })}
                      />
                    )}
                    <Button size="small" type="link" onClick={() => openOverride(row.key)}>
                      参数{overrideCount > 0 ? ` (${overrideCount})` : ''}
                    </Button>
                    <Button
                      size="small"
                      type="link"
                      danger
                      disabled={targetRows.length <= 1}
                      onClick={() => removeRow(row.key)}
                    >
                      删除
                    </Button>
                  </div>
                );
              })}
              <Button type="dashed" size="small" onClick={addRow}>
                + 添加账号
              </Button>
            </div>
          </Form.Item>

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
          overrideTarget
            ? `${rowLabel(overrideTarget)} · ${selectedWorkflow ?? ''} 的参数覆盖`
            : '参数覆盖'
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
          {Object.entries(workflowSpecs)
            .filter(([key]) => key !== accountParam)
            .map(([key, spec]) => {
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
          {Object.keys(workflowSpecs).filter((key) => key !== accountParam).length === 0 && (
            <Typography.Text type="secondary">这个 Workflow 没有可单独覆盖的参数</Typography.Text>
          )}
        </Form>
      </Modal>
    </Space>
  );
}
