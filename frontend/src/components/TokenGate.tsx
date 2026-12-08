import { Input, Modal, Typography } from 'antd';
import { useEffect, useState } from 'react';

/**
 * 访问令牌补录：任何接口返回 401 时弹窗，避免「改令牌 / 换浏览器」后整站锁死。
 */
export default function TokenGate() {
  const [open, setOpen] = useState(false);
  const [value, setValue] = useState('');

  useEffect(() => {
    const handler = () => setOpen(true);
    window.addEventListener('ba:unauthorized', handler);
    return () => window.removeEventListener('ba:unauthorized', handler);
  }, []);

  const submit = () => {
    const token = value.trim();
    if (!token) return;
    localStorage.setItem('ba_token', token);
    window.location.reload();
  };

  return (
    <Modal
      open={open}
      title="需要访问令牌"
      okText="保存并刷新"
      onOk={submit}
      okButtonProps={{ disabled: !value.trim() }}
      cancelButtonProps={{ style: { display: 'none' } }}
      closable={false}
      maskClosable={false}
      keyboard={false}
    >
      <Typography.Paragraph type="secondary">
        当前服务启用了访问令牌，请求被拒绝（401）。请输入与 <code>config/settings.json</code> 中
        <code>server.auth_token</code> 一致的值；重启服务后新令牌才生效。
      </Typography.Paragraph>
      <Input.Password
        autoFocus
        value={value}
        onChange={(event) => setValue(event.target.value)}
        onPressEnter={submit}
        placeholder="输入访问令牌"
      />
    </Modal>
  );
}
