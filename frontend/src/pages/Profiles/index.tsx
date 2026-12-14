import { PlusOutlined, ReloadOutlined } from '@ant-design/icons';
import {
  App as AntdApp,
  Button,
  Card,
  Form,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Switch,
  Space,
  Table,
  Typography,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';

import { api, extractError } from '../../api/client';
import SearchBox from '../../components/SearchBox';
import { ProfileStatusTag } from '../../components/StatusTag';
import { usePolling } from '../../hooks/usePolling';
import type { Profile } from '../../types';

export default function Profiles() {
  const { message } = AntdApp.useApp();
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const loadSeq = useRef(0);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [loading, setLoading] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [form] = Form.useForm<{ id: string; name?: string; port: number }>();
  const [editTarget, setEditTarget] = useState<Profile | null>(null);
  const [savingEdit, setSavingEdit] = useState(false);
  const [editForm] = Form.useForm<{ name: string; port: number; enabled: boolean }>();

  const [keyword, setKeyword] = useState('');

  const load = async () => {
    const seq = ++loadSeq.current;
    try {
      // 服务端分页：只取当前页，列表再大也不会拖垮接口
      const result = await api.listProfiles({
        limit: pageSize,
        offset: (page - 1) * pageSize,
        q: keyword.trim() || undefined,
      });
      if (seq !== loadSeq.current) return;
      setProfiles(result.items);
      setTotal(result.total);
    } catch (exc) {
      if (seq === loadSeq.current) message.error(extractError(exc));
    }
  };

  usePolling(load, 4000, true, false);

  // 翻页/改页大小立即加载，不用等下一轮轮询
  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page, pageSize, keyword]);

  const runAction = async (action: 'start' | 'stop' | 'force-kill', profile: Profile) => {
    setLoading(true);
    try {
      const updated =
        action === 'start'
          ? await api.startProfile(profile.id)
          : action === 'stop'
            ? await api.stopProfile(profile.id)
            : await api.forceKillProfile(profile.id);
      message.success(`${profile.id} → ${updated.status}`);
      await load();
    } catch (exc) {
      message.error(extractError(exc));
      await load();
    } finally {
      setLoading(false);
    }
  };

  const openEdit = (profile: Profile) => {
    setEditTarget(profile);
    editForm.setFieldsValue({ name: profile.name, port: profile.port, enabled: profile.enabled });
  };

  const handleEdit = async () => {
    if (!editTarget) return;
    let values: { name: string; port: number; enabled: boolean };
    try {
      values = await editForm.validateFields();
    } catch {
      return;
    }
    setSavingEdit(true);
    try {
      await api.updateProfile(editTarget.id, values);
      message.success(`已更新 ${editTarget.id}`);
      setEditTarget(null);
      await load();
    } catch (exc) {
      message.error(extractError(exc));
    } finally {
      setSavingEdit(false);
    }
  };

  const handleCreate = async () => {
    let values: { id: string; name?: string; port: number };
    try {
      values = await form.validateFields();
    } catch {
      return;
    }
    setCreating(true);
    try {
      await api.createProfile({ id: values.id, name: values.name ?? '', port: values.port });
      message.success(`已创建 Profile ${values.id}`);
      setCreateOpen(false);
      form.resetFields();
      await load();
    } catch (exc) {
      message.error(extractError(exc));
    } finally {
      setCreating(false);
    }
  };

  const columns: ColumnsType<Profile> = [
    {
      title: '名称',
      dataIndex: 'name',
      width: 180,
      render: (name: string, record: Profile) => name || record.id,
    },
    {
      title: 'ID',
      dataIndex: 'id',
      width: 140,
      render: (id: string) => (
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          {id}
        </Typography.Text>
      ),
    },
    { title: '端口', dataIndex: 'port', width: 90 },
    {
      title: '状态',
      dataIndex: 'status',
      width: 110,
      render: (status: Profile['status'], record) => (
        <Space size={4}>
          <ProfileStatusTag status={status} />
          {record.last_error && (
            <Typography.Text type="danger" style={{ fontSize: 12 }} title={record.last_error}>
              !
            </Typography.Text>
          )}
        </Space>
      ),
    },
    { title: 'PID', dataIndex: 'pid', width: 90, render: (pid: number | null) => pid ?? '-' },
    {
      title: '当前任务',
      dataIndex: 'current_task_id',
      width: 170,
      render: (taskId: string | null) => (taskId ? <Link to={`/tasks?task=${taskId}`}>{taskId}</Link> : '-'),
    },
    {
      title: '调试地址',
      dataIndex: 'debug_url',
      render: (url: string) => (
        <a href={url} target="_blank" rel="noreferrer" style={{ fontSize: 12 }}>
          {url}
        </a>
      ),
    },
    {
      title: '操作',
      width: 210,
      render: (_, record) => (
        <Space size={4}>
          <Button size="small" type="link" onClick={() => openEdit(record)}>
            编辑
          </Button>
          <Popconfirm
            title={`启动 ${record.id} 的浏览器？`}
            onConfirm={() => runAction('start', record)}
            disabled={record.status === 'RUNNING'}
          >
            <Button size="small" type="link" disabled={record.status === 'RUNNING' || !record.enabled}>
              启动
            </Button>
          </Popconfirm>
          <Popconfirm
            title={`关闭 ${record.id} 的浏览器？用户数据目录会保留。`}
            onConfirm={() => runAction('stop', record)}
            disabled={record.status === 'STOPPED'}
          >
            <Button size="small" type="link" danger disabled={record.status === 'STOPPED'}>
              关闭
            </Button>
          </Popconfirm>
          {(record.status === 'STOPPING' || record.status === 'ERROR') && (
            <Popconfirm
              title={`强制结束 ${record.id} 的浏览器进程？正在执行的任务会被中断。`}
              onConfirm={() => runAction('force-kill', record)}
            >
              <Button size="small" type="link" danger>
                强制停止
              </Button>
            </Popconfirm>
          )}
        </Space>
      ),
    },
  ];

  return (
    <Card
      size="small"
      bordered={false}
      title="浏览器 Profile"
      extra={
        <Space>
          <SearchBox
            value={keyword}
            placeholder="搜索 ID / 名称"
            onChange={(value) => {
              setKeyword(value);
              setPage(1);
            }}
          />
          <Button icon={<ReloadOutlined />} size="small" onClick={load}>
            刷新
          </Button>
          <Button type="primary" size="small" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>
            新建 Profile
          </Button>
        </Space>
      }
    >
      <Table
        rowKey="id"
        size="small"
        loading={loading}
        columns={columns}
        dataSource={profiles}
        pagination={{
          current: page,
          pageSize,
          total,
          showSizeChanger: true,
          pageSizeOptions: [20, 50, 100],
          showTotal: (count) => `共 ${count} 个 Profile`,
          onChange: (nextPage, nextSize) => {
            setPage(nextPage);
            setPageSize(nextSize);
          },
        }}
        scroll={{ x: 1000 }}
        locale={{ emptyText: '暂无 Profile' }}
      />

      <Modal
        title={editTarget ? `编辑 ${editTarget.id}` : '编辑 Profile'}
        open={!!editTarget}
        onCancel={() => setEditTarget(null)}
        onOk={handleEdit}
        confirmLoading={savingEdit}
        okText="保存"
        destroyOnClose
      >
        <Form form={editForm} layout="vertical" preserve={false}>
          <Form.Item name="name" label="显示名称" rules={[{ required: true, message: '请输入名称' }]}>
            <Input />
          </Form.Item>
          <Form.Item
            name="port"
            label="调试端口"
            extra={editTarget?.status === 'RUNNING' ? '浏览器运行中，需先关闭才能修改端口' : '每个 Profile 必须使用独立端口'}
            rules={[{ required: true, message: '请输入端口' }]}
          >
            <InputNumber
              min={1024}
              max={65535}
              style={{ width: '100%' }}
              disabled={editTarget?.status === 'RUNNING'}
            />
          </Form.Item>
          <Form.Item name="enabled" label="启用" valuePropName="checked">
            <Switch />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title="新建 Profile"
        open={createOpen}
        onCancel={() => setCreateOpen(false)}
        onOk={handleCreate}
        confirmLoading={creating}
        okText="创建"
        destroyOnClose
      >
        <Form form={form} layout="vertical" preserve={false}>
          <Form.Item
            name="id"
            label="Profile ID"
            rules={[{ required: true, message: '请输入 Profile ID' }]}
            extra="字母、数字、下划线、中划线，创建后不可修改"
          >
            <Input placeholder="account_d" />
          </Form.Item>
          <Form.Item name="name" label="显示名称">
            <Input placeholder="电商账号 D" />
          </Form.Item>
          <Form.Item
            name="port"
            label="调试端口"
            rules={[{ required: true, message: '请输入端口' }]}
            extra="每个 Profile 必须使用独立端口，建议 9222 起"
          >
            <InputNumber min={1024} max={65535} style={{ width: '100%' }} placeholder="9225" />
          </Form.Item>
        </Form>
      </Modal>
    </Card>
  );
}
