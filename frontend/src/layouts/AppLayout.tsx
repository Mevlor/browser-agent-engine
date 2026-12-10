import {
  ApiOutlined,
  DashboardOutlined,
  FieldTimeOutlined,
  FileTextOutlined,
  KeyOutlined,
  PlayCircleOutlined,
  SettingOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons';
import { Badge, Layout, Menu, Space, Typography } from 'antd';
import { useEffect, useState } from 'react';
import { Link, Outlet, useLocation } from 'react-router-dom';

import { api } from '../api/client';

const { Sider, Header, Content } = Layout;

const MENU = [
  { key: '/', icon: <DashboardOutlined />, label: <Link to="/">总览</Link> },
  { key: '/profiles', icon: <ApiOutlined />, label: <Link to="/profiles">Profile 管理</Link> },
  {
    key: 'assets',
    icon: <ThunderboltOutlined />,
    label: '资产',
    children: [
      { key: '/workflows', label: <Link to="/workflows">Workflow 资产</Link> },
      { key: '/workflows/lib', label: <Link to="/workflows/lib">公共步骤库</Link> },
    ],
  },
  { key: '/tasks', icon: <PlayCircleOutlined />, label: <Link to="/tasks">Task 任务中心</Link> },
  { key: '/schedules', icon: <FieldTimeOutlined />, label: <Link to="/schedules">计划任务</Link> },
  { key: '/logs', icon: <FileTextOutlined />, label: <Link to="/logs">日志与结果</Link> },
  { key: '/credentials', icon: <KeyOutlined />, label: <Link to="/credentials">凭据库</Link> },
  { key: '/settings', icon: <SettingOutlined />, label: <Link to="/settings">系统设置</Link> },
];

const TITLES: Record<string, string> = {
  '/': '总览',
  '/profiles': 'Profile 管理',
  '/workflows': 'Workflow 资产',
  '/workflows/lib': '公共步骤库',
  '/tasks': 'Task 任务中心',
  '/schedules': '计划任务',
  '/logs': '日志与结果',
  '/credentials': '凭据库',
  '/settings': '系统设置',
};

export default function AppLayout() {
  const location = useLocation();
  const [openKeys, setOpenKeys] = useState<string[]>(['assets']);
  const [online, setOnline] = useState(false);
  const [version, setVersion] = useState('');

  useEffect(() => {
    let cancelled = false;
    const check = async () => {
      try {
        const status = await api.systemStatus();
        if (!cancelled) {
          setOnline(status.started);
          setVersion(status.version);
        }
      } catch {
        if (!cancelled) setOnline(false);
      }
    };
    check();
    const timer = window.setInterval(check, 15000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, []);

  return (
    <Layout style={{ minHeight: '100vh' }}>
      <Sider
        width={220}
        theme="dark"
        style={{
          position: 'sticky',
          top: 0,
          height: '100vh',
          alignSelf: 'flex-start',
          overflowY: 'auto',
        }}
      >
        <div style={{ padding: '18px 16px', color: '#fff' }}>
          <Typography.Text strong style={{ color: '#fff', fontSize: 15 }}>
            Browser Agent
          </Typography.Text>
          <div style={{ color: 'rgba(255,255,255,0.45)', fontSize: 12, letterSpacing: 1 }}>ENGINE</div>
        </div>
        <Menu
          theme="dark"
          mode="inline"
          selectedKeys={[location.pathname]}
          openKeys={openKeys}
          onOpenChange={(keys) => setOpenKeys(keys as string[])}
          items={MENU}
        />
      </Sider>
      <Layout>
        <Header
          style={{
            background: '#fff',
            padding: '0 24px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            borderBottom: '1px solid #f0f0f0',
            height: 56,
            lineHeight: '56px',
          }}
        >
          <Typography.Title level={5} style={{ margin: 0 }}>
            {TITLES[location.pathname] ?? 'Browser Agent Engine'}
          </Typography.Title>
          <Space size={16}>
            <Space size={6}>
              <Badge status={online ? 'success' : 'error'} />
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {online ? `引擎运行中 v${version}` : '引擎未连接'}
              </Typography.Text>
            </Space>
            <a href="/docs" target="_blank" rel="noreferrer" style={{ fontSize: 12 }}>
              API 文档
            </a>
          </Space>
        </Header>
        <Content style={{ padding: 24, background: '#f5f5f5' }}>
          <div style={{ width: '100%', maxWidth: 1400, margin: '0 auto' }}>
            <Outlet />
          </div>
        </Content>
      </Layout>
    </Layout>
  );
}
