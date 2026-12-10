import { SearchOutlined } from '@ant-design/icons';
import { Input } from 'antd';

interface Props {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  width?: number;
}

/** 统一搜索框：所有列表页共用，风格一致（小尺寸 + 前置放大镜 + 可清空）。 */
export default function SearchBox({ value, onChange, placeholder = '搜索', width = 220 }: Props) {
  return (
    <Input
      allowClear
      size="small"
      prefix={<SearchOutlined />}
      placeholder={placeholder}
      style={{ width }}
      value={value}
      onChange={(event) => onChange(event.target.value)}
    />
  );
}
