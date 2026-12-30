import {
  App as AntdApp,
  Alert,
  Button,
  Card,
  Col,
  Descriptions,
  Divider,
  Form,
  Input,
  InputNumber,
  Row,
  Space,
  Switch,
  Tag,
  Typography,
} from 'antd';
import {
  ChromeOutlined,
  CloudServerOutlined,
  DatabaseOutlined,
  FieldTimeOutlined,
  InfoCircleOutlined,
  LinkOutlined,
} from '@ant-design/icons';
import type { ReactNode } from 'react';
import { useEffect, useState } from 'react';

import { api, extractError } from '../../api/client';
import type { AppSettings, UpdateSettingsResult } from '../../types';

/** 配置键 → 界面用语。保存结果里回的是配置路径，直接展示用户看不懂。 */
const SETTING_LABELS: Record<string, string> = {
  'scheduler.max_concurrent_profiles': '最大并发 Profile 数',
  'scheduler.default_timeout': '任务默认超时',
  'scheduler.retry_times': '重试次数上限',
  'scheduler.auto_retry': '失败自动重试',
  'storage.artifact_retention_days': '产物保留天数',
  'storage.log_retention_days': '日志保留天数',
  'storage.downloads': '下载目录',
  'storage.screenshots': '截图目录',
  'storage.database': '数据库路径',
  'storage.logs': '日志目录',
  'storage.workflows': 'Workflow 目录',
  'storage.profiles': 'Profile 目录',
  'browser.keep_alive': '浏览器保活',
  'browser.close_after_task': '任务结束关闭浏览器',
  'browser.headless': '无头模式',
  'server.host': '监听地址',
  'server.port': '监听端口',
  'server.allow_remote': '允许远程访问',
  'server.auth_token': '访问令牌',
  'workflow.write_enabled': 'AI 写 Workflow 权限',
};

function settingLabel(entry: string): string {
  // 形如 `browser.headless（下次启动浏览器生效）`：键翻成中文，括号备注原样保留
  const cut = entry.indexOf('（');
  const key = cut >= 0 ? entry.slice(0, cut) : entry;
  const note = cut >= 0 ? entry.slice(cut) : '';
  return `${SETTING_LABELS[key] ?? key}${note}`;
}

/** 回环监听地址：只在本机可访问，其余（0.0.0.0、::、局域网 IP 等）都算对外监听。 */
const LOOPBACK_HOSTS = new Set(['127.0.0.1', 'localhost', '::1']);

/** 卡片标题：图标 + 文案，保持各卡片标题的视觉节奏一致。 */
function CardTitle({ icon, title, extra }: { icon: ReactNode; title: string; extra?: ReactNode }) {
  return (
    <Space size={8}>
      <span style={{ display: 'inline-flex', color: 'rgba(0, 0, 0, 0.45)' }}>{icon}</span>
      <span>{title}</span>
      {extra}
    </Space>
  );
}

/** 开关类配置行：左侧标题 + 说明，右侧开关，多行之间用虚线分隔。 */
function SwitchRow({ name, label, hint }: { name: string; label: string; hint: string }) {
  return (
    <div className="setting-row">
      <div style={{ minWidth: 0 }}>
        <Typography.Text strong style={{ fontSize: 13 }}>
          {label}
        </Typography.Text>
        <Typography.Text
          type="secondary"
          style={{ display: 'block', fontSize: 12, marginTop: 2, lineHeight: 1.6 }}
        >
          {hint}
        </Typography.Text>
      </div>
      <Form.Item name={name} valuePropName="checked" noStyle>
        <Switch />
      </Form.Item>
    </div>
  );
}

export default function Settings() {
  const { message } = AntdApp.useApp();
  const [form] = Form.useForm();
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [lastResult, setLastResult] = useState<UpdateSettingsResult | null>(null);
  const [token, setToken] = useState(() => localStorage.getItem('ba_token') ?? '');
  const [tokenBusy, setTokenBusy] = useState(false);

  // 监听设置随表单编辑实时预览，提前提示「对外监听」的必备条件
  const watchedHost = String(Form.useWatch('server_host', form) ?? settings?.server.host ?? '127.0.0.1') || '';
  const watchedPort = Number(Form.useWatch('server_port', form) ?? settings?.server.port ?? 9000);
  const watchedAllowRemote = Boolean(Form.useWatch('allow_remote', form) ?? settings?.server.allow_remote ?? false);
  const watchedHostIsRemote = !LOOPBACK_HOSTS.has(watchedHost.trim().toLowerCase());
  const tokenConfigured = Boolean(settings?.server.auth_token_set);

  const runtime = settings?.runtime;
  const configuredAddress = settings ? `${settings.server.host}:${settings.server.port}` : '';
  const runtimeAddress = runtime ? `${runtime.host}:${runtime.port}` : '';
  const addressMismatch = Boolean(runtime && configuredAddress && runtimeAddress !== configuredAddress);

  const endpointHost = settings?.runtime?.host ?? settings?.server.host ?? '127.0.0.1';
  const endpointPort = settings?.runtime?.port ?? settings?.server.port ?? 9000;
  // 0.0.0.0 / :: 是监听地址不是访问地址；IPv6 在 URL 里要加方括号
  const isWildcardHost = !endpointHost || endpointHost === '0.0.0.0' || endpointHost === '::';
  const hostForUrl = isWildcardHost
    ? '127.0.0.1'
    : endpointHost.includes(':')
      ? `[${endpointHost}]`
      : endpointHost;
  const endpoint = {
    api: `http://${hostForUrl}:${endpointPort}/api`,
    mcp: `http://${hostForUrl}:${endpointPort}/mcp`,
  };

  const copy = async (text: string, label: string) => {
    try {
      await navigator.clipboard.writeText(text);
      message.success(`${label}已复制`);
    } catch {
      message.error('复制失败，请手动选中后复制');
    }
  };

  const load = async () => {
    setLoading(true);
    try {
      const current = await api.getSettings();
      setSettings(current);
      form.setFieldsValue({
        max_concurrent_profiles: current.scheduler.max_concurrent_profiles,
        default_timeout: current.scheduler.default_timeout,
        retry_times: current.scheduler.retry_times,
        auto_retry: current.scheduler.auto_retry,
        artifact_retention_days: current.storage.artifact_retention_days,
        keep_alive: current.browser.keep_alive,
        close_after_task: current.browser.close_after_task,
        headless: current.browser.headless,
        downloads: current.storage.downloads,
        screenshots: current.storage.screenshots,
        log_retention_days: current.storage.log_retention_days,
        server_host: current.server.host,
        server_port: current.server.port,
        allow_remote: current.server.allow_remote,
      });
      setDirty(false);
    } catch (exc) {
      message.error(extractError(exc));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const save = async () => {
    let values;
    try {
      values = await form.validateFields();
    } catch {
      return;
    }
    setSaving(true);
    try {
      const result = await api.updateSettings(values);
      setLastResult(result);
      setSettings(result.settings);
      setDirty(false);
      const appliedCount = result.applied.length;
      const restartCount = result.requires_restart.length;
      if (appliedCount > 0) {
        message.success(
          restartCount > 0
            ? `已更新 ${appliedCount} 项配置，另有 ${restartCount} 项需重启服务生效`
            : `已更新 ${appliedCount} 项配置`,
        );
      } else if (result.changed?.length) {
        message.success('配置已保存，重启服务后生效');
      } else {
        message.info('没有需要保存的修改');
      }
    } catch (exc) {
      message.error(extractError(exc));
    } finally {
      setSaving(false);
    }
  };

  const persistToken = async (next: string) => {
    setTokenBusy(true);
    try {
      const result = await api.updateSettings({ auth_token: next });
      // 不立刻切换本地令牌：服务端运行时仍用旧值，立即切换会导致全站 401
      setLastResult(result);
      setSettings(result.settings);
      message.success(
        next
          ? '令牌已保存，重启服务后生效；重启后若提示令牌无效，按弹窗输入新令牌即可'
          : '令牌已清除，重启服务后生效',
      );
    } catch (exc) {
      message.error(extractError(exc));
    } finally {
      setTokenBusy(false);
    }
  };

  const testToken = async () => {
    setTokenBusy(true);
    try {
      const result = await api.testToken(token.trim());
      if (result === 'disabled') {
        message.warning('服务端当前未启用鉴权（保存后需重启服务才会生效）');
      } else if (result === 'ok') {
        message.success('令牌有效');
      } else {
        message.error('令牌无效；若刚刚修改，请重启服务后再试');
      }
    } catch (exc) {
      message.error(extractError(exc));
    } finally {
      setTokenBusy(false);
    }
  };

  const appliedText = lastResult ? lastResult.applied.map(settingLabel).join('、') : '';
  const restartText = lastResult ? lastResult.requires_restart.map(settingLabel).join('、') : '';

  return (
    <div style={{ width: '100%' }}>
      {/* 页头：标题 + 操作按钮 */}
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          flexWrap: 'wrap',
          gap: 12,
          marginBottom: 16,
        }}
      >
        <div>
          <Typography.Title level={4} style={{ margin: 0 }}>
            系统设置
          </Typography.Title>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            调度、浏览器、存储与服务访问配置；标注「重启后生效」的项保存后需重启服务
          </Typography.Text>
        </div>
        <Space>
          {dirty && (
            <Tag color="orange" style={{ marginInlineEnd: 0 }}>
              有未保存修改
            </Tag>
          )}
          <Button onClick={load} loading={loading}>
            重新加载
          </Button>
          <Button type="primary" loading={saving} onClick={save}>
            保存修改
          </Button>
        </Space>
      </div>

      {lastResult && (
        <Alert
          type="success"
          showIcon
          style={{ marginBottom: 16 }}
          message={appliedText ? `已生效：${appliedText}` : '配置已保存'}
          description={restartText ? `需要重启服务生效：${restartText}` : undefined}
          closable
          onClose={() => setLastResult(null)}
        />
      )}

      <Form form={form} layout="vertical" onValuesChange={() => setDirty(true)}>
        <Row gutter={[16, 16]}>
          {/* 左栏：运行配置 */}
          <Col xs={24} xl={13}>
            <Space direction="vertical" size={16} style={{ width: '100%' }}>
              <Card
                size="small"
                bordered={false}
                title={<CardTitle icon={<FieldTimeOutlined />} title="调度与重试" />}
                loading={loading}
              >
                <Row gutter={16}>
                  <Col xs={24} sm={8}>
                    <Form.Item
                      name="max_concurrent_profiles"
                      label="最大并发 Profile 数"
                      rules={[{ required: true }]}
                      extra="同时运行的 Profile 上限，存在运行中任务时不能修改"
                    >
                      <InputNumber min={1} max={32} style={{ width: '100%' }} />
                    </Form.Item>
                  </Col>
                  <Col xs={24} sm={8}>
                    <Form.Item
                      name="default_timeout"
                      label="任务默认超时（秒）"
                      rules={[{ required: true }]}
                      extra="只对未声明 timeout 的 Workflow 生效"
                    >
                      <InputNumber min={1} style={{ width: '100%' }} />
                    </Form.Item>
                  </Col>
                  <Col xs={24} sm={8}>
                    <Form.Item name="retry_times" label="重试次数上限" extra="自动重试的次数上限">
                      <InputNumber min={0} max={10} style={{ width: '100%' }} />
                    </Form.Item>
                  </Col>
                </Row>
                <div className="setting-list" style={{ borderTop: '1px dashed #f0f0f0' }}>
                  <SwitchRow
                    name="auto_retry"
                    label="失败自动重试"
                    hint="默认关闭：有副作用的 Workflow（下单、同步）重跑可能产生重复数据"
                  />
                </div>
              </Card>

              <Card
                size="small"
                bordered={false}
                title={<CardTitle icon={<ChromeOutlined />} title="浏览器行为" />}
                loading={loading}
              >
                <div className="setting-list">
                  <SwitchRow
                    name="keep_alive"
                    label="浏览器保活"
                    hint="开启后任务结束与引擎退出时保留浏览器进程"
                  />
                  <SwitchRow
                    name="close_after_task"
                    label="任务结束关闭浏览器"
                    hint="任务跑完立即关闭该账号浏览器释放内存；登录态保存在账号目录，人工启动的浏览器不受影响"
                  />
                  <SwitchRow
                    name="headless"
                    label="无头模式"
                    hint="不显示浏览器窗口，下次启动浏览器时生效"
                  />
                </div>
              </Card>

              <Card
                size="small"
                bordered={false}
                title={<CardTitle icon={<DatabaseOutlined />} title="存储与清理" />}
                loading={loading}
              >
                <Row gutter={16}>
                  <Col xs={24} sm={12}>
                    <Form.Item
                      name="artifact_retention_days"
                      label="产物保留天数"
                      extra="下载文件、截图与任务日志，默认 30 天"
                    >
                      <InputNumber min={1} max={365} style={{ width: '100%' }} />
                    </Form.Item>
                  </Col>
                  <Col xs={24} sm={12}>
                    <Form.Item name="log_retention_days" label="日志保留天数" extra="重启服务后生效">
                      <InputNumber min={1} max={365} style={{ width: '100%' }} />
                    </Form.Item>
                  </Col>
                  <Col xs={24} sm={12}>
                    <Form.Item name="downloads" label="下载目录">
                      <Input placeholder="./downloads" />
                    </Form.Item>
                  </Col>
                  <Col xs={24} sm={12}>
                    <Form.Item name="screenshots" label="截图目录">
                      <Input placeholder="./screenshots" />
                    </Form.Item>
                  </Col>
                </Row>
              </Card>
            </Space>
          </Col>

          {/* 右栏：服务、访问与信息 */}
          <Col xs={24} xl={11}>
            <Space direction="vertical" size={16} style={{ width: '100%' }}>
              <Card
                size="small"
                bordered={false}
                title={<CardTitle icon={<CloudServerOutlined />} title="服务与访问" />}
                loading={loading}
              >
                <Row gutter={16}>
                  <Col xs={16} sm={15}>
                    <Form.Item
                      name="server_host"
                      label="监听地址"
                      rules={[{ required: true, whitespace: true, message: '请输入监听地址' }]}
                      extra="127.0.0.1 仅本机；0.0.0.0 对外监听"
                    >
                      <Input placeholder="127.0.0.1" autoComplete="off" />
                    </Form.Item>
                  </Col>
                  <Col xs={8} sm={9}>
                    <Form.Item
                      name="server_port"
                      label="监听端口"
                      rules={[{ required: true, message: '请输入端口' }]}
                    >
                      <InputNumber min={1} max={65535} precision={0} style={{ width: '100%' }} />
                    </Form.Item>
                  </Col>
                </Row>
                <div className="setting-list">
                  <SwitchRow
                    name="allow_remote"
                    label="允许远程访问"
                    hint="开启后才能监听 0.0.0.0 等非本机地址；必须先保存访问令牌，否则保存与启动都会被拒"
                  />
                </div>
                {watchedHostIsRemote && !watchedAllowRemote && (
                  <Alert
                    type="warning"
                    showIcon
                    style={{ marginTop: 10 }}
                    message={`监听 ${watchedHost} 属于对外监听：请开启「允许远程访问」`}
                  />
                )}
                {watchedHostIsRemote && watchedAllowRemote && !tokenConfigured && (
                  <Alert
                    type="error"
                    showIcon
                    style={{ marginTop: 10 }}
                    message="对外监听必须先保存访问令牌：在下方输入并保存令牌后，再保存修改"
                  />
                )}
                {watchedHostIsRemote && watchedAllowRemote && tokenConfigured && (
                  <Alert
                    type="info"
                    showIcon
                    style={{ marginTop: 10 }}
                    message={`重启后其他设备可用 http://<本机IP>:${watchedPort} 访问，客户端需携带 X-Auth-Token`}
                  />
                )}

                <Divider style={{ margin: '14px 0 12px' }} />

                <div
                  style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    marginBottom: 4,
                  }}
                >
                  <Typography.Text strong style={{ fontSize: 13 }}>
                    访问令牌
                  </Typography.Text>
                  {tokenConfigured ? (
                    <Tag color="green" style={{ marginInlineEnd: 0 }}>
                      已启用
                    </Tag>
                  ) : (
                    <Tag style={{ marginInlineEnd: 0 }}>未启用</Tag>
                  )}
                </div>
                <Typography.Paragraph type="secondary" style={{ margin: '0 0 8px', fontSize: 12 }}>
                  启用后 /api/* 与 /mcp 需携带 X-Auth-Token，/files/* 走签名链接；修改后需重启服务生效。
                </Typography.Paragraph>
                <Space.Compact style={{ width: '100%' }}>
                  <Input.Password
                    value={token}
                    onChange={(event) => setToken(event.target.value)}
                    placeholder="输入令牌；留空表示不启用"
                    autoComplete="off"
                  />
                  <Button type="primary" loading={tokenBusy} onClick={() => persistToken(token.trim())}>
                    保存令牌
                  </Button>
                </Space.Compact>
                <Space style={{ marginTop: 8 }} wrap>
                  <Button loading={tokenBusy} onClick={testToken}>
                    测试令牌
                  </Button>
                  <Button
                    danger
                    disabled={!token}
                    onClick={() => {
                      setToken('');
                      persistToken('');
                    }}
                  >
                    清除令牌
                  </Button>
                </Space>

                <Typography.Paragraph type="secondary" style={{ margin: '12px 0 0', fontSize: 12 }}>
                  修改监听地址、端口、远程开关或令牌后需重启服务生效（托盘菜单「重启服务」，或重新运行 Start-Engine.bat）。
                </Typography.Paragraph>
              </Card>

              <Card
                size="small"
                bordered={false}
                title={
                  <CardTitle
                    icon={<LinkOutlined />}
                    title="接入地址"
                    extra={
                      <Typography.Text type="secondary" style={{ fontSize: 12, fontWeight: 400 }}>
                        复制给 AI 客户端
                      </Typography.Text>
                    }
                  />
                }
              >
                <Row gutter={[12, 12]}>
                  <Col xs={24} sm={12}>
                    <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 4 }}>MCP 端点</div>
                    <Space.Compact style={{ width: '100%' }}>
                      <Input readOnly value={endpoint.mcp} />
                      <Button onClick={() => copy(endpoint.mcp, 'MCP 端点')}>复制</Button>
                    </Space.Compact>
                  </Col>
                  <Col xs={24} sm={12}>
                    <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 4 }}>REST API</div>
                    <Space.Compact style={{ width: '100%' }}>
                      <Input readOnly value={endpoint.api} />
                      <Button onClick={() => copy(endpoint.api, 'REST 地址')}>复制</Button>
                    </Space.Compact>
                  </Col>
                </Row>
                {(isWildcardHost || !tokenConfigured) && (
                  <div style={{ marginTop: 10, display: 'flex', flexDirection: 'column', gap: 8 }}>
                    {isWildcardHost && (
                      <Alert
                        type="info"
                        showIcon
                        message={`监听地址是 ${endpointHost}，上面是本机回环地址；其他设备访问请换成这台机器的 IP 或域名`}
                      />
                    )}
                    {!tokenConfigured && (
                      <Alert
                        type="warning"
                        showIcon
                        message="未启用访问令牌，仅建议本机使用；对外监听必须先配置令牌"
                      />
                    )}
                  </div>
                )}
              </Card>

              <Card
                size="small"
                bordered={false}
                title={<CardTitle icon={<InfoCircleOutlined />} title="运行信息" />}
              >
                <Descriptions
                  size="small"
                  column={2}
                  bordered
                  colon={false}
                  styles={{
                    label: { width: 84, whiteSpace: 'nowrap' },
                    content: { wordBreak: 'break-all' },
                  }}
                >
                  <Descriptions.Item label="配置监听">
                    {settings?.server.host}:{settings?.server.port}
                  </Descriptions.Item>
                  <Descriptions.Item label="实际监听">
                    {settings?.runtime ? `${settings.runtime.host}:${settings.runtime.port}` : '-'}
                  </Descriptions.Item>
                  <Descriptions.Item label="数据库" span={2}>
                    {settings?.storage.database ?? '-'}
                  </Descriptions.Item>
                  <Descriptions.Item label="Workflow 目录" span={2}>
                    {settings?.storage.workflows ?? '-'}
                  </Descriptions.Item>
                </Descriptions>
                {settings?.runtime && (
                  <Alert
                    type={settings.runtime.source === 'cli' || addressMismatch ? 'warning' : 'info'}
                    showIcon
                    style={{ marginTop: 10 }}
                    message={
                      settings.runtime.source === 'cli'
                        ? `本次由命令行参数覆盖监听地址（配置文件里是 ${configuredAddress}）；改地址需重启服务`
                        : addressMismatch
                          ? `配置的监听地址是 ${configuredAddress}，当前运行在 ${runtimeAddress}；重启服务后按新地址监听`
                          : '监听地址与配置文件一致；修改监听地址需要重启服务'
                    }
                  />
                )}
              </Card>
            </Space>
          </Col>
        </Row>
      </Form>
    </div>
  );
}
