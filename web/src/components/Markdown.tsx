import React from 'react';

/**
 * 轻量 Markdown 渲染组件
 * 支持：标题（带锚点）、段落、表格、代码块、行内代码、粗体、链接、有序/无序列表、引用、分隔线
 * 不引入第三方依赖，由后端返回原始 Markdown 文本渲染。
 */

function slugify(text: string): string {
  return text.trim().replace(/\s+/g, '-');
}

/** 行内格式：`code`、**bold**、[label](url) */
function renderInline(text: string, keyPrefix: string): React.ReactNode[] {
  const nodes: React.ReactNode[] = [];
  const regex = /(`[^`]+`)|(\*\*[^*\n]+\*\*)|(\[[^\]]+\]\([^)\n]+\))/g;
  let last = 0;
  let match: RegExpExecArray | null;
  let i = 0;
  while ((match = regex.exec(text)) !== null) {
    if (match.index > last) nodes.push(text.slice(last, match.index));
    const k = `${keyPrefix}-${i}`;
    if (match[1]) {
      nodes.push(
        <code key={k} className="px-1.5 py-0.5 rounded bg-gray-100 text-pink-600 font-mono text-[0.85em]">
          {match[1].slice(1, -1)}
        </code>,
      );
    } else if (match[2]) {
      nodes.push(<strong key={k}>{match[2].slice(2, -2)}</strong>);
    } else if (match[3]) {
      const inner = match[3];
      const idx = inner.indexOf('](');
      const label = inner.slice(1, idx);
      const href = inner.slice(idx + 2, -1);
      const isAnchor = href.startsWith('#');
      nodes.push(
        <a
          key={k}
          href={href}
          className={isAnchor ? 'text-indigo-600 hover:underline' : 'text-indigo-600 hover:underline'}
          target={isAnchor ? undefined : '_blank'}
          rel={isAnchor ? undefined : 'noreferrer'}
        >
          {label}
        </a>,
      );
    }
    i += 1;
    last = regex.lastIndex;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

function parseTableRow(line: string): string[] {
  return line
    .trim()
    .replace(/^\|/, '')
    .replace(/\|$/, '')
    .split('|')
    .map((c) => c.trim());
}

interface MarkdownProps {
  content: string;
}

export default function Markdown({ content }: MarkdownProps) {
  const lines = content.split(/\r?\n/);
  const blocks: React.ReactNode[] = [];
  let i = 0;
  let key = 0;

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    // 代码块
    if (/^```/.test(trimmed)) {
      const buf: string[] = [];
      i += 1;
      while (i < lines.length && !/^```/.test(lines[i].trim())) {
        buf.push(lines[i]);
        i += 1;
      }
      i += 1; // 跳过结束标记
      blocks.push(
        <pre key={key++} className="bg-gray-900 text-gray-100 rounded-lg p-4 overflow-x-auto text-sm leading-relaxed">
          <code className="font-mono">{buf.join('\n')}</code>
        </pre>,
      );
      continue;
    }

    // 表格：当前行以 | 开头且下一行是分隔行
    if (
      /^\s*\|.*\|\s*$/.test(line) &&
      i + 1 < lines.length &&
      /^\s*\|?[\s:|-]+\|?\s*$/.test(lines[i + 1]) &&
      lines[i + 1].includes('-')
    ) {
      const header = parseTableRow(line);
      i += 2;
      const body: string[][] = [];
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i]) && lines[i].includes('|')) {
        body.push(parseTableRow(lines[i]));
        i += 1;
      }
      blocks.push(
        <div key={key++} className="overflow-x-auto rounded-lg border border-gray-200">
          <table className="w-full text-sm">
            <thead>
              <tr className="bg-gray-50 border-b border-gray-200 text-left text-xs text-gray-500">
                {header.map((h, idx) => (
                  <th key={idx} className="px-4 py-2.5 font-semibold whitespace-nowrap">
                    {renderInline(h, `th-${idx}`)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {body.map((row, ridx) => (
                <tr key={ridx} className="border-b border-gray-100 hover:bg-gray-50">
                  {row.map((cell, cidx) => (
                    <td key={cidx} className="px-4 py-2.5 text-gray-700 align-top">
                      {renderInline(cell, `td-${ridx}-${cidx}`)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
      continue;
    }

    // 标题
    const heading = trimmed.match(/^(#{1,6})\s+(.+)$/);
    if (heading) {
      const level = heading[1].length;
      const text = heading[2].trim();
      const id = slugify(text);
      const cls = [
        'text-2xl font-bold text-gray-900 mt-8 mb-3 pb-2 border-b border-gray-200',
        'text-xl font-bold text-gray-900 mt-6 mb-2',
        'text-lg font-semibold text-gray-900 mt-5 mb-2',
        'text-base font-semibold text-gray-900 mt-4 mb-1',
        'text-sm font-semibold text-gray-900 mt-3 mb-1',
        'text-sm font-semibold text-gray-700 mt-3 mb-1',
      ][level - 1];
      const Tag = `h${Math.min(level, 6)}` as 'h1' | 'h2' | 'h3' | 'h4' | 'h5' | 'h6';
      blocks.push(
        <Tag key={key++} id={id} className={cls}>
          {renderInline(text, `h-${id}`)}
        </Tag>,
      );
      i += 1;
      continue;
    }

    // 引用块
    if (/^>\s?/.test(trimmed)) {
      const buf: string[] = [];
      while (i < lines.length && /^>\s?/.test(lines[i].trim())) {
        buf.push(lines[i].replace(/^>\s?/, ''));
        i += 1;
      }
      blocks.push(
        <blockquote key={key++} className="border-l-4 border-indigo-200 bg-indigo-50/60 rounded-r-lg px-4 py-3 text-sm text-gray-700 my-3">
          {buf.map((b, idx) => (
            <p key={idx} className={idx > 0 ? 'mt-1' : ''}>{renderInline(b, `bq-${idx}`)}</p>
          ))}
        </blockquote>,
      );
      continue;
    }

    // 分隔线
    if (/^\s*(---+|\*\*\*+)\s*$/.test(line)) {
      blocks.push(<hr key={key++} className="my-5 border-gray-200" />);
      i += 1;
      continue;
    }

    // 无序列表
    if (/^\s*[-*]\s+/.test(line)) {
      const items: { text: string; indent: number }[] = [];
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        const m = lines[i].match(/^(\s*)[-*]\s+(.*)$/);
        items.push({ text: m ? m[2] : lines[i], indent: m ? m[1].length : 0 });
        i += 1;
      }
      blocks.push(
        <ul key={key++} className="list-disc pl-6 space-y-1 my-3 text-sm text-gray-800">
          {items.map((item, idx) => (
            <li key={idx} className={item.indent > 0 ? 'ml-4' : ''}>
              {renderInline(item.text, `ul-${idx}`)}
            </li>
          ))}
        </ul>,
      );
      continue;
    }

    // 有序列表
    if (/^\s*\d+[.)]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*\d+[.)]\s+/, ''));
        i += 1;
      }
      blocks.push(
        <ol key={key++} className="list-decimal pl-6 space-y-1 my-3 text-sm text-gray-800">
          {items.map((item, idx) => (
            <li key={idx}>{renderInline(item, `ol-${idx}`)}</li>
          ))}
        </ol>,
      );
      continue;
    }

    // 空行
    if (!trimmed) {
      i += 1;
      continue;
    }

    // 段落：合并连续非空行
    const buf: string[] = [];
    while (i < lines.length && lines[i].trim()) {
      buf.push(lines[i]);
      i += 1;
    }
    blocks.push(
      <p key={key++} className="text-sm text-gray-700 leading-relaxed my-2.5">
        {renderInline(buf.join(' '), `p-${key}`)}
      </p>,
    );
  }

  return <div className="markdown-body">{blocks}</div>;
}
