import { Typography } from 'antd';

import LibModules from '../Workflows/LibModules';

/** 公共步骤库（_lib）独立页面：与 Workflow 资产平级，改动影响面比单个流程大。 */
export default function Lib() {
  return (
    <div>
      <Typography.Paragraph type="secondary" style={{ marginBottom: 12, fontSize: 12 }}>
        这里的模块被多个 Workflow 共用。保存后引用它的流程立即热重载；改动
        <b>不在快照范围内</b>，改坏了不能一键回滚，所以先看「被引用」一列再动手。
      </Typography.Paragraph>
      <LibModules />
    </div>
  );
}
