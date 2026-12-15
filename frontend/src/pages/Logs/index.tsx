import { ReloadOutlined } from '@ant-design/icons';
import {
  Alert,
  App as AntdApp,
  Button,
  Card,
  Descriptions,
  Empty,
  Image,
  Select,
  Space,
  Table,
  Tag,
  Typography,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';

import { api, extractError } from '../../api/client';
import SearchBox from '../../components/SearchBox';
import { NameId } from '../../components/NameId';
import { isTerminal, LevelTag, TaskStatusTag } from '../../components/StatusTag';
import { usePolling } from '../../hooks/usePolling';
import type { Artifact, Task, TaskLog, TaskResult } from '../../types';
import { formatDuration, formatSize, formatTime } from '../../utils/format';
import { taskStatusLabel } from '../../utils/labels';

const LOG_COLUMNS: ColumnsType<TaskLog> = [
  { title: '时间', dataIndex: 'created_at', width: 120, render: (value: string) => formatTime(value) },
  { title: '级别', dataIndex: 'level', width: 90, render: (level: string) => <LevelTag level={level} /> },
  { title: '内容', dataIndex: 'message', render: (text: string) => <pre>{text}</pre> },
];

const FILE_COLUMNS: ColumnsType<Artifact> = [
  {
    title: '文件',
    dataIndex: 'name',
    render: (name: string, record) => (
      <a href={record.url} target="_blank" rel="noreferrer">
        {name}
      </a>
    ),
  },
  { title: '大小', dataIndex: 'size', width: 100, render: (size: number) => formatSize(size) },
  { title: '修改时间', dataIndex: 'modified_at', width: 150 },
];

export default function Logs() {
  const { message } = AntdApp.useApp();
  const [searchParams, setSearchParams] = useSearchParams();
  const [keyword, setKeyword] = useState('');
  const initialTask = searchParams.get('task');
  const [taskId, setTaskId] = useState<string | undefined>(
    initialTask && initialTask !== 'undefined' ? initialTask : undefined,
  );
  const [options, setOptions] = useState<Task[]>([]);
  const [task, setTask] = useState<Task | null>(null);
  const [logs, setLogs] = useState<TaskLog[]>([]);

  const visibleLogs = logs.filter((entry) => {
    const text = keyword.trim().toLowerCase();
    if (!text) return true;
    return (
      (entry.message || '').toLowerCase().includes(text) ||
      (entry.level || '').toLowerCase().includes(text)
    );
  });
  const [result, setResult] = useState<TaskResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const loadSeq = useRef(0);

  useEffect(() => {
    api
      .listTasks({ limit: 200 })
      .then((result) => setOptions(result.items))
      .catch((exc) => message.error(extractError(exc)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const load = async () => {
    if (!taskId) return;
    const seq = ++loadSeq.current;
    try {
      const current = await api.getTask(taskId);
      if (seq !== loadSeq.current) return; // 已切到别的任务，丢弃旧响应
      setTask(current);
      const nextLogs = (await api.taskLogs(taskId)).items;
      if (seq !== loadSeq.current) return;
      setLogs(nextLogs);
      if (isTerminal(current.status)) {
        const nextResult = await api.taskResult(taskId);
        if (seq === loadSeq.current) setResult(nextResult);
      }
      if (seq === loadSeq.current) setError(null);
    } catch (exc) {
      if (seq === loadSeq.current) setError(extractError(exc));
    }
  };

  useEffect(() => {
    setTask(null);
    setLogs([]);
    setResult(null);
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [taskId]);

  usePolling(load, 2000, !!taskId && (!task || !isTerminal(task.status)), false);

  const select = (value?: string) => {
    setTaskId(value);
    if (value) {
      setSearchParams({ task: value }, { replace: true });
    } else {
      setSearchParams({}, { replace: true }); // 清空时不要写入 ?task=undefined
      setError(null);
    }
  };

  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      <Card
        size="small"
        bordered={false}
        title="日志与结果"
        extra={
          <Space>
            <Select
              showSearch
              allowClear
              placeholder="选择任务（可按名称或任务 ID 搜索）"
              style={{ width: 360 }}
              value={taskId}
              optionFilterProp="label"
              options={options.map((item) => ({
                value: item.id,
                label: `${item.workflow_name || item.workflow_id} · ${
                  item.profile_name || item.profile_id
                } · ${taskStatusLabel(item.status)} (${item.id})`,
              }))}
              onChange={select}
            />
            <Button size="small" icon={<ReloadOutlined />} onClick={load} disabled={!taskId}>
              刷新
            </Button>
          </Space>
        }
      >
        {error && <Alert type="error" showIcon message={error} />}
        {!task ? (
          <Empty description="请选择一个任务查看日志与结果" />
        ) : (
          <Descriptions size="small" column={3} bordered>
            <Descriptions.Item label="任务">{task.id}</Descriptions.Item>
            <Descriptions.Item label="状态">
              <TaskStatusTag status={task.status} />
            </Descriptions.Item>
            <Descriptions.Item label="耗时">{formatDuration(task.duration_seconds)}</Descriptions.Item>
            <Descriptions.Item label="Workflow">
              <NameId name={task.workflow_name} id={`${task.workflow_id}@${task.workflow_version}`} />
            </Descriptions.Item>
            <Descriptions.Item label="Profile">
              <NameId name={task.profile_name} id={task.profile_id} />
            </Descriptions.Item>
            <Descriptions.Item label="创建时间">{formatTime(task.created_at)}</Descriptions.Item>
          </Descriptions>
        )}
      </Card>

      {task && (
        <>
          <Card
            size="small"
            bordered={false}
            title={`执行日志（${visibleLogs.length}/${logs.length}）`}
            styles={{ body: { padding: 0 } }}
            extra={
              <SearchBox
                value={keyword}
                placeholder="搜索日志内容 / 级别"
                onChange={setKeyword}
              />
            }
          >
            <Table
              rowKey="id"
              size="small"
              columns={LOG_COLUMNS}
              dataSource={visibleLogs}
              pagination={false}
              scroll={{ y: 360 }}
              locale={{ emptyText: '暂无日志' }}
            />
          </Card>

          <Card size="small" bordered={false} title="下载文件" styles={{ body: { padding: 0 } }}>
            <Table
              rowKey="name"
              size="small"
              columns={FILE_COLUMNS}
              dataSource={result?.files ?? []}
              pagination={false}
              locale={{ emptyText: '无下载文件' }}
            />
          </Card>

          <Card size="small" bordered={false} title="执行截图">
            {result?.screenshots.length ? (
              <Image.PreviewGroup>
                <Space wrap>
                  {result.screenshots.map((item) => (
                    <Space key={item.name} direction="vertical" size={2}>
                      <Image width={160} src={item.url} />
                      <Tag style={{ fontSize: 11 }}>{item.name}</Tag>
                    </Space>
                  ))}
                </Space>
              </Image.PreviewGroup>
            ) : (
              <Typography.Text type="secondary">无截图</Typography.Text>
            )}
          </Card>
        </>
      )}
    </Space>
  );
}
