import {
  App as AntdApp,
  Alert,
  Button,
  Card,
  Col,
  Form,
  Input,
  InputNumber,
  Row,
  Space,
  Switch,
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

export default function Settings() {
  const { message } = AntdApp.useApp();
  const [form] = Form.useForm();
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [lastResult, setLastResult] = useState<UpdateSettingsResult | null>(null);
  const [token, setToken] = useState(() => localStorage.getItem('ba_token') ?? '');
  const [tokenBusy, setTokenBusy] = useState(false);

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
      message.success(`已更新 ${result.applied.length} 项配置`);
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
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      {lastResult && (
        <Alert
          type="success"
          showIcon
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

      <Card
        size="small"
        bordered={false}
        title="调度与浏览器"
        loading={loading}
        extra={
          <Space>
            <Button size="small" onClick={load}>
              重置
            </Button>
            <Button size="small" type="primary" loading={saving} onClick={save}>
              保存
            </Button>
          </Space>
        }
      >
        <Form form={form} layout="vertical">
          {settings?.runtime && (
            <Alert
              type={settings.runtime.source === 'cli' ? 'warning' : 'info'}
              showIcon
              style={{ marginBottom: 16 }}
              message={`当前实际监听 ${settings.runtime.host}:${settings.runtime.port}`}
              description={
                settings.runtime.source === 'cli'
                  ? `配置文件里是 ${settings.server.host}:${settings.server.port}，本次由命令行参数覆盖；改地址需重启服务。`
                  : '与配置文件一致；修改监听地址需要重启服务。'
              }
            />
          )}
          <Row gutter={24}>
            <Col span={8}>
              <Form.Item
                name="max_concurrent_profiles"
                label="最大并发 Profile 数"
                tooltip="同时运行的 Profile 数量上限，不是任务总数；存在运行中任务时无法修改"
                rules={[{ required: true }]}
              >
                <InputNumber min={1} max={32} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item
                name="default_timeout"
                label="任务默认超时（秒）"
                rules={[{ required: true }]}
                tooltip="只对 Workflow 里没写 timeout 的任务生效；流程 manifest 自己声明的超时优先（例如登录类流程 1800 秒）"
              >
                <InputNumber min={1} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="retry_times" label="重试次数上限" tooltip="自动重试默认关闭，此处为上限">
                <InputNumber min={0} max={10} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item
                name="auto_retry"
                label="失败自动重试"
                valuePropName="checked"
                tooltip="默认关闭：有副作用的 Workflow（下单、同步）重跑可能产生重复数据"
              >
                <Switch />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="artifact_retention_days" label="产物保留天数" tooltip="下载文件、截图与任务日志，默认 30 天">
                <InputNumber min={1} max={365} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item
                name="keep_alive"
                label="浏览器保活"
                valuePropName="checked"
                tooltip="开启后任务结束与引擎退出时保留浏览器进程"
              >
                <Switch />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item
                name="close_after_task"
                label="任务结束关闭浏览器"
                valuePropName="checked"
                tooltip="任务跑完立即关闭该账号的浏览器，释放内存；登录态保存在账号目录，下次启动无需重登。人工启动的浏览器不会被自动关闭"
              >
                <Switch />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item
                name="headless"
                label="无头模式"
                valuePropName="checked"
                tooltip="下次启动浏览器时生效"
              >
                <Switch />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="log_retention_days" label="日志保留天数" tooltip="重启服务后生效">
                <InputNumber min={1} max={365} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="downloads" label="下载目录">
                <Input placeholder="./downloads" />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="screenshots" label="截图目录">
                <Input placeholder="./screenshots" />
              </Form.Item>
            </Col>
          </Row>
        </Form>
      </Card>

      <Card size="small" bordered={false} title="访问令牌">
        <Typography.Paragraph type="secondary" style={{ marginTop: 0 }}>
          配置后 /api/* 与 /mcp 需要携带令牌，/files/* 使用签名链接。服务端状态：
          {settings?.server.auth_token_set ? '已配置（***）' : '未配置'}。修改后需重启服务生效；
          保存时会同时写入本机浏览器，供管理后台自身调用。
        </Typography.Paragraph>
        <Space.Compact style={{ width: '100%' }}>
          <Input.Password
            value={token}
            onChange={(event) => setToken(event.target.value)}
            placeholder="留空表示不启用令牌"
            autoComplete="off"
          />
          <Button type="primary" loading={tokenBusy} onClick={() => persistToken(token.trim())}>
            保存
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
        </Space.Compact>
      </Card>

      <Card size="small" bordered={false} title="接入地址（复制给 AI 客户端）">
        <Typography.Paragraph type="secondary" style={{ marginBottom: 8 }}>
          MCP 端点：Codex / Claude / WorkBuddy 等 MCP 客户端用这个地址接入。
        </Typography.Paragraph>
        <Space.Compact style={{ width: '100%' }}>
          <Input readOnly value={endpoint.mcp} />
          <Button onClick={() => copy(endpoint.mcp, 'MCP 端点')}>复制</Button>
        </Space.Compact>
        {isWildcardHost && (
          <Alert
            type="info"
            showIcon
            style={{ marginTop: 8 }}
            message={`监听地址是 ${endpointHost}，复制出的是本机回环地址；其他设备访问请把 127.0.0.1 换成这台机器的 IP 或域名`}
          />
        )}
        <Typography.Paragraph type="secondary" style={{ margin: '12px 0 8px' }}>
          REST API：脚本、curl 用这个地址。
        </Typography.Paragraph>
        <Space.Compact style={{ width: '100%' }}>
          <Input readOnly value={endpoint.api} />
          <Button onClick={() => copy(endpoint.api, 'REST 地址')}>复制</Button>
        </Space.Compact>
        {settings?.server.auth_token_set ? (
          <Alert
            type="info"
            showIcon
            style={{ marginTop: 12 }}
            message="已启用访问令牌，客户端请求需携带 X-Auth-Token"
          />
        ) : (
          <Alert
            type="warning"
            showIcon
            style={{ marginTop: 12 }}
            message="未启用访问令牌，仅建议在本机使用；对外监听必须先配置令牌"
          />
        )}
      </Card>

      <Card size="small" bordered={false} title="服务信息">
        <Typography.Paragraph type="secondary" style={{ marginBottom: 4 }}>
          服务端口：{settings?.server.host}:{settings?.server.port}（修改需重启服务）
        </Typography.Paragraph>
        <Typography.Paragraph type="secondary" style={{ marginBottom: 4 }}>
          数据库：{settings?.storage.database}
        </Typography.Paragraph>
        <Typography.Paragraph type="secondary" style={{ marginBottom: 0 }}>
          Workflow 目录：{settings?.storage.workflows}
        </Typography.Paragraph>
      </Card>
    </Space>
  );
}
