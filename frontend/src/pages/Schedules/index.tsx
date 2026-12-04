import {
  App as AntdApp,
  Alert,
  Button,
  Card,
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
import { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';

import { api, extractError } from '../../api/client';
import { usePolling } from '../../hooks/usePolling';
import type { Profile, ScheduleInfo, WorkflowInfo } from '../../types';
import { formatTime } from '../../utils/format';

interface FormValues {
  name?: string;
  workflow_id: string;
  profile_id: string;
  mode: 'interval' | 'daily';
  interval_minutes: number;
  time_of_day: string;
  params: string;
  enabled: boolean;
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
  const [form] = Form.useForm<FormValues>();
  const mode = Form.useWatch('mode', form);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setItems(await api.listSchedules());
    } catch (error) {
      message.error(extractError(error));
    } finally {
      setLoading(false);
    }
  }, [message]);

  usePolling(load, 10000);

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

  const openCreate = () => {
    setEditing(null);
    form.setFieldsValue({
      name: '',
      workflow_id: undefined as unknown as string,
      profile_id: undefined as unknown as string,
      mode: 'daily',
      interval_minutes: 60,
      time_of_day: '09:00',
      params: '{}',
      enabled: true,
    });
    setModalOpen(true);
  };

  const openEdit = (record: ScheduleInfo) => {
    setEditing(record);
    form.setFieldsValue({
      name: record.name,
      workflow_id: record.workflow_id,
      profile_id: record.profile_id,
      mode: record.schedule_type,
      interval_minutes: record.interval_minutes,
      time_of_day: record.time_of_day,
      params: JSON.stringify(record.params, null, 2),
      enabled: record.enabled,
    });
    setModalOpen(true);
  };

  const save = async () => {
    const values = await form.validateFields();
    let params: Record<string, unknown>;
    try {
      params = values.params.trim() ? JSON.parse(values.params) : {};
    } catch {
      message.error('任务参数必须是合法 JSON');
      return;
    }
    const payload = {
      name: values.name?.trim() || undefined,
      workflow_id: values.workflow_id,
      profile_id: values.profile_id,
      params,
      schedule_type: values.mode,
      interval_minutes: values.interval_minutes,
      time_of_day: values.time_of_day,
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

  const frequency = (record: ScheduleInfo) =>
    record.schedule_type === 'daily' ? `每天 ${record.time_of_day}` : `每 ${record.interval_minutes} 分钟`;

  const columns: ColumnsType<ScheduleInfo> = [
    {
      title: '名称',
      dataIndex: 'name',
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
      title: 'Workflow / Profile',
      width: 220,
      render: (_, record) => (
        <Space direction="vertical" size={0}>
          <Typography.Text>{workflowName(record.workflow_id) || record.workflow_id}</Typography.Text>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {profileName(record.profile_id) || record.profile_id}
          </Typography.Text>
        </Space>
      ),
    },
    { title: '频率', width: 130, render: (_, record) => <Tag>{frequency(record)}</Tag> },
    {
      title: '下次运行',
      dataIndex: 'next_run_at',
      width: 150,
      render: (value: string | null, record) =>
        record.enabled ? formatTime(value) : <Typography.Text type="secondary">已停用</Typography.Text>,
    },
    {
      title: '上次运行',
      width: 190,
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
      width: 80,
      render: (_, record) => (
        <Switch size="small" checked={record.enabled} onChange={(checked) => void toggle(record, checked)} />
      ),
    },
    {
      title: '操作',
      width: 180,
      render: (_, record) => (
        <Space size={4}>
          <Button size="small" type="link" onClick={() => void runNow(record)}>
            立即运行
          </Button>
          <Button size="small" type="link" onClick={() => openEdit(record)}>
            编辑
          </Button>
          <Popconfirm
            title={`删除计划 ${record.name || record.id}？`}
            onConfirm={async () => {
              await api.deleteSchedule(record.id);
              message.success('已删除');
              void load();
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

  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      <Alert
        type="info"
        showIcon
        message="计划任务到点自动提交 Workflow 任务，走与手动提交相同的队列、并发与超时约束"
        description="间隔模式从保存时刻起算；每天模式按本机本地时间。「立即运行」只跑一次，不影响下次运行时间。"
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
        <Table rowKey="id" size="small" columns={columns} dataSource={items} loading={loading} pagination={false} />
      </Card>

      <Modal
        title={editing ? `编辑计划：${editing.name || editing.id}` : '新建计划任务'}
        open={modalOpen}
        onCancel={() => setModalOpen(false)}
        onOk={save}
        okText="保存"
        confirmLoading={saving}
        width={620}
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
          <Form.Item name="profile_id" label="Profile" rules={[{ required: true, message: '请选择 Profile' }]}>
            <Select
              showSearch
              optionFilterProp="label"
              options={profiles.map((item) => ({
                value: item.id,
                label: `${item.name || item.id}（${item.id}）`,
              }))}
            />
          </Form.Item>
          <Form.Item name="mode" label="频率">
            <Radio.Group
              optionType="button"
              options={[
                { value: 'daily', label: '每天固定时刻' },
                { value: 'interval', label: '按间隔' },
              ]}
            />
          </Form.Item>
          {mode === 'daily' && (
            <Form.Item
              name="time_of_day"
              label="每天几点（本地时间）"
              rules={[
                { required: true, message: '请填时间' },
                { pattern: /^([01]\d|2[0-3]):[0-5]\d$/, message: '格式 HH:MM，如 09:30' },
              ]}
            >
              <Input style={{ width: 160 }} placeholder="09:30" />
            </Form.Item>
          )}
          {mode === 'interval' && (
            <Form.Item name="interval_minutes" label="每多少分钟运行一次" rules={[{ required: true }]}>
              <InputNumber min={1} max={10080} style={{ width: 200 }} addonAfter="分钟" />
            </Form.Item>
          )}
          <Form.Item
            name="params"
            label="任务参数（JSON）"
            rules={[{ required: true, message: '至少填 {}' }]}
          >
            <Input.TextArea rows={5} style={{ fontFamily: 'Consolas, monospace', fontSize: 12 }} />
          </Form.Item>
          <Form.Item name="enabled" label="启用" valuePropName="checked">
            <Switch />
          </Form.Item>
        </Form>
      </Modal>
    </Space>
  );
}
