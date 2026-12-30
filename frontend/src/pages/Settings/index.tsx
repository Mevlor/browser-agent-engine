import {
  App as AntdApp,
  Alert,
  Button,
  Card,
  Col,
  Descriptions,
  Form,
  Input,
  InputNumber,
  Row,
  Space,
  Switch,
  Tag,
  Typography,
} from 'antd';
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

export default function Settings() {
  const { message } = AntdApp.useApp();
  const [form] = Form.useForm();
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [lastResult, setLastResult] = useState<UpdateSettingsResult | null>(null);
  const [token, setToken] = useState(() => localStorage.getItem('ba_token') ?? '');
  const [tokenBusy, setTokenBusy] = useState(false);

  // 监听设置随表单编辑实时预览，提前提示「对外监听」的必备条件
  const watchedHost = String((Form.useWatch('server_host', form) ?? settings?.server.host ?? '127.0.0.1') || '');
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

  return (
    <div style={{ width: '100%' }}>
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
            改完点右上角「保存修改」；标注需要重启的项会列出提示
          </Typography.Text>
        </div>
        <Space>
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
          message={`已生效：${lastResult.applied.map(settingLabel).join('、') || '无'}`}
          description={
            lastResult.requires_restart.length > 0
              ? `需要重启生效：${lastResult.requires_restart.map(settingLabel).join('、')}`
              : undefined
          }
          closable
          onClose={() => setLastResult(null)}
        />
      )}

      <Form form={form} layout="vertical">
        <Row gutter={[16, 16]}>
          <Col xs={24} xl={14}>
            <Space direction="vertical" size={16} style={{ width: '100%' }}>
              <Card size="small" bordered={false} title="调度与重试" loading={loading}>
                <Row gutter={16}>
                  <Col xs={24} sm={12}>
                    <Form.Item
                      name="max_concurrent_profiles"
                      label="最大并发 Profile 数"
                      tooltip="同时运行的 Profile 数量上限，不是任务总数；存在运行中任务时无法修改"
                      rules={[{ required: true }]}
                    >
                      <InputNumber min={1} max={32} style={{ width: '100%' }} />
                    </Form.Item>
                  </Col>
                  <Col xs={24} sm={12}>
                    <Form.Item
                      name="default_timeout"
                      label="任务默认超时（秒）"
                      rules={[{ required: true }]}
                      tooltip="只对 Workflow 里没写 timeout 的任务生效；流程 manifest 自己声明的超时优先（例如登录类流程 1800 秒）"
                    >
                      <InputNumber min={1} style={{ width: '100%' }} />
                    </Form.Item>
                  </Col>
                  <Col xs={24} sm={12}>
                    <Form.Item
                      name="retry_times"
                      label="重试次数上限"
                      tooltip="自动重试默认关闭，此处为上限"
                    >
                      <InputNumber min={0} max={10} style={{ width: '100%' }} />
                    </Form.Item>
                  </Col>
                  <Col xs={24} sm={12}>
                    <Form.Item
                      name="auto_retry"
                      label="失败自动重试"
                      valuePropName="checked"
                      tooltip="默认关闭：有副作用的 Workflow（下单、同步）重跑可能产生重复数据"
                    >
                      <Switch />
                    </Form.Item>
                  </Col>
                </Row>
              </Card>

              <Card size="small" bordered={false} title="浏览器行为">
                <Row gutter={16}>
                  <Col xs={24} sm={8}>
                    <Form.Item
                      name="keep_alive"
                      label="浏览器保活"
                      valuePropName="checked"
                      tooltip="开启后任务结束与引擎退出时保留浏览器进程"
                    >
                      <Switch />
                    </Form.Item>
                  </Col>
                  <Col xs={24} sm={8}>
                    <Form.Item
                      name="close_after_task"
                      label="任务结束关闭浏览器"
                      valuePropName="checked"
                      tooltip="任务跑完立即关闭该账号的浏览器，释放内存；登录态保存在账号目录，下次启动无需重登。人工启动的浏览器不会被自动关闭"
                    >
                      <Switch />
                    </Form.Item>
                  </Col>
                  <Col xs={24} sm={8}>
                    <Form.Item
                      name="headless"
                      label="无头模式"
                      valuePropName="checked"
                      tooltip="下次启动浏览器时生效"
                    >
                      <Switch />
                    </Form.Item>
                  </Col>
                </Row>
              </Card>

              <Card size="small" bordered={false} title="存储与清理">
                <Row gutter={16}>
                  <Col xs={24} sm={12}>
                    <Form.Item
                      name="artifact_retention_days"
                      label="产物保留天数"
                      tooltip="下载文件、截图与任务日志，默认 30 天"
                    >
                      <InputNumber min={1} max={365} style={{ width: '100%' }} />
                    </Form.Item>
                  </Col>
                  <Col xs={24} sm={12}>
                    <Form.Item
                      name="log_retention_days"
                      label="日志保留天数"
                      tooltip="重启服务后生效"
                    >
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

          <Col xs={24} xl={10}>
            <Space direction="vertical" size={16} style={{ width: '100%' }}>
              <Card size="small" bordered={false} title="服务监听">
                <Row gutter={16}>
                  <Col xs={16} sm={14}>
                    <Form.Item
                      name="server_host"
                      label="监听地址"
                      rules={[{ required: true, whitespace: true, message: '请输入监听地址' }]}
                      tooltip="127.0.0.1 仅本机可访问；0.0.0.0 监听所有网卡（对外访问需同时开启「允许远程访问」并配置令牌）"
                    >
                      <Input placeholder="127.0.0.1" autoComplete="off" />
                    </Form.Item>
                  </Col>
                  <Col xs={8} sm={10}>
                    <Form.Item
                      name="server_port"
                      label="监听端口"
                      rules={[{ required: true, message: '请输入端口' }]}
                    >
                      <InputNumber min={1} max={65535} precision={0} style={{ width: '100%' }} />
                    </Form.Item>
                  </Col>
                </Row>
                <Form.Item
                  name="allow_remote"
                  label="允许远程访问"
                  valuePropName="checked"
                  style={{ marginBottom: 8 }}
                  tooltip="关闭时只允许监听本机回环地址；开启后必须配置访问令牌，否则保存与启动都会被拒绝"
                >
                  <Switch />
                </Form.Item>
                {watchedHostIsRemote && !watchedAllowRemote && (
                  <Alert
                    type="warning"
                    showIcon
                    style={{ marginBottom: 8 }}
                    message={`监听 ${watchedHost} 属于对外监听：请开启「允许远程访问」`}
                  />
                )}
                {watchedHostIsRemote && watchedAllowRemote && !tokenConfigured && (
                  <Alert
                    type="error"
                    showIcon
                    style={{ marginBottom: 8 }}
                    message="对外监听必须先保存访问令牌：在下方「访问令牌」卡片保存后，再回来保存修改"
                  />
                )}
                {watchedHostIsRemote && watchedAllowRemote && tokenConfigured && (
                  <Alert
                    type="info"
                    showIcon
                    style={{ marginBottom: 8 }}
                    message={`重启服务后其他设备可用 http://<本机IP>:${watchedPort} 访问；客户端需携带 X-Auth-Token`}
                  />
                )}
                <Typography.Paragraph type="secondary" style={{ margin: '4px 0 0', fontSize: 12 }}>
                  修改监听地址、端口或远程开关后需重启服务生效（托盘菜单「重启服务」或重新运行 Start-Engine.bat）。
                </Typography.Paragraph>
              </Card>

              <Card
                size="small"
                bordered={false}
                title={
                  <Space size={8}>
                    访问令牌
                    {settings?.server.auth_token_set ? (
                      <Tag color="green" style={{ marginInlineEnd: 0 }}>
                        已启用
                      </Tag>
                    ) : (
                      <Tag style={{ marginInlineEnd: 0 }}>未启用</Tag>
                    )}
                  </Space>
                }
              >
                <Typography.Paragraph type="secondary" style={{ marginTop: 0, fontSize: 12 }}>
                  配置后 /api/* 与 /mcp 需要携带令牌，/files/* 使用签名链接。修改后需重启服务生效；保存时会同时写入本机浏览器，供管理后台自身调用。
                </Typography.Paragraph>
                <Input.Password
                  value={token}
                  onChange={(event) => setToken(event.target.value)}
                  placeholder="输入令牌；留空表示不启用"
                  autoComplete="off"
                />
                <Space style={{ marginTop: 8 }} wrap>
                  <Button type="primary" loading={tokenBusy} onClick={() => persistToken(token.trim())}>
                    保存令牌
                  </Button>
                  <Button loading={tokenBusy} onClick={testToken}>
                    测试
                  </Button>
                  <Button
                    danger
                    disabled={!token}
                    onClick={() => {
                      setToken('');
                      persistToken('');
                    }}
                  >
                    清除
                  </Button>
                </Space>
              </Card>

              <Card size="small" bordered={false} title="接入地址（复制给 AI 客户端）">
                <Typography.Text strong style={{ fontSize: 13 }}>
                  MCP 端点
                </Typography.Text>
                <Typography.Paragraph type="secondary" style={{ margin: '2px 0 6px', fontSize: 12 }}>
                  Codex / Claude / WorkBuddy 等 MCP 客户端用这个地址接入。
                </Typography.Paragraph>
                <Space.Compact style={{ width: '100%' }}>
                  <Input readOnly value={endpoint.mcp} />
                  <Button onClick={() => copy(endpoint.mcp, 'MCP 端点')}>复制</Button>
                </Space.Compact>

                <Typography.Text strong style={{ fontSize: 13, display: 'block', marginTop: 12 }}>
                  REST API
                </Typography.Text>
                <Typography.Paragraph type="secondary" style={{ margin: '2px 0 6px', fontSize: 12 }}>
                  脚本、curl 用这个地址。
                </Typography.Paragraph>
                <Space.Compact style={{ width: '100%' }}>
                  <Input readOnly value={endpoint.api} />
                  <Button onClick={() => copy(endpoint.api, 'REST 地址')}>复制</Button>
                </Space.Compact>

                {isWildcardHost && (
                  <Alert
                    type="info"
                    showIcon
                    style={{ marginTop: 10 }}
                    message={`监听地址是 ${endpointHost}，复制出的是本机回环地址；其他设备访问请把 127.0.0.1 换成这台机器的 IP 或域名`}
                  />
                )}
                {settings?.server.auth_token_set ? (
                  <Alert
                    type="info"
                    showIcon
                    style={{ marginTop: 10 }}
                    message="已启用访问令牌，客户端请求需携带 X-Auth-Token"
                  />
                ) : (
                  <Alert
                    type="warning"
                    showIcon
                    style={{ marginTop: 10 }}
                    message="未启用访问令牌，仅建议在本机使用；对外监听必须先配置令牌"
                  />
                )}
              </Card>

              <Card size="small" bordered={false} title="服务信息">
                <Descriptions size="small" column={1} bordered styles={{ label: { width: 96 }, content: { wordBreak: 'break-all' } }}>
                  <Descriptions.Item label="配置监听">
                    {settings?.server.host}:{settings?.server.port}
                  </Descriptions.Item>
                  <Descriptions.Item label="实际监听">
                    {settings?.runtime ? `${settings.runtime.host}:${settings.runtime.port}` : '-'}
                  </Descriptions.Item>
                  <Descriptions.Item label="数据库">{settings?.storage.database ?? '-'}</Descriptions.Item>
                  <Descriptions.Item label="Workflow 目录">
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
