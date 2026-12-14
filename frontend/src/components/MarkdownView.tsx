import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';

/**
 * README 渲染：支持表格（GFM）、代码块等。react-markdown 默认转义 HTML，
 * 不会执行 README 里的脚本，适合展示 AI 写的文档。
 */
export default function MarkdownView({
  text,
  height = '100%',
}: {
  text: string;
  height?: number | string;
}) {
  return (
    <div
      className="markdown-body"
      style={{
        maxHeight: height,
        overflow: 'auto',
        padding: '8px 14px',
        background: '#fafafa',
        border: '1px solid #f0f0f0',
        borderRadius: 6,
      }}
    >
      <ReactMarkdown remarkPlugins={[remarkGfm]}>{text}</ReactMarkdown>
    </div>
  );
}
