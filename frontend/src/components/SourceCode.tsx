import { json } from '@codemirror/lang-json';
import { python } from '@codemirror/lang-python';
import { oneDark } from '@codemirror/theme-one-dark';
import CodeMirror from '@uiw/react-codemirror';

/**
 * 只读源码视图：CodeMirror + 语法高亮 + 行号 + 折叠。
 * 不可编辑（editable=false），用于 Workflow 详情里"看代码"。
 */
export default function SourceCode({
  code,
  filename,
  height = '100%',
}: {
  code: string;
  filename: string;
  height?: string;
}) {
  const language = filename.endsWith('.json') ? json() : python();
  return (
    <div style={{ border: '1px solid #2a2a2a', borderRadius: 6, overflow: 'hidden', height }}>
      <CodeMirror
        value={code}
        height={height}
        theme={oneDark}
        extensions={[language]}
        editable={false}
        readOnly
        basicSetup={{
          lineNumbers: true,
          foldGutter: true,
          highlightActiveLine: false,
          highlightActiveLineGutter: false,
          autocompletion: false,
        }}
        style={{ fontSize: 12.5 }}
      />
    </div>
  );
}
