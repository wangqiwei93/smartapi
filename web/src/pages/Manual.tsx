import { useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { BookOpen, ListTree, Loader2, RefreshCw } from 'lucide-react';
import { docsApi } from '../api/client';
import Markdown from '../components/Markdown';

interface DocItem {
  filename: string;
  title: string;
  size: number;
}

interface TocItem {
  level: number;
  id: string;
  text: string;
}

/** 从 Markdown 中提取 h1/h2/h3 标题生成目录 */
function buildToc(content: string): TocItem[] {
  const items: TocItem[] = [];
  const regex = /^(#{1,3})\s+(.+?)\s*$/gm;
  let match: RegExpExecArray | null;
  while ((match = regex.exec(content)) !== null) {
    const text = match[2].trim();
    items.push({
      level: match[1].length,
      id: text.replace(/\s+/g, '-'),
      text,
    });
  }
  return items;
}

export default function Manual() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [docs, setDocs] = useState<DocItem[]>([]);
  const [current, setCurrent] = useState<string>('');
  const [content, setContent] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  const loadList = () => {
    docsApi.list()
      .then((res) => {
        const items: DocItem[] = res.data.items || [];
        setDocs(items);
        const fromQuery = searchParams.get('doc');
        const first = items.find((d) => d.filename === '06-操作手册.md') || items[0];
        const target = items.find((d) => d.filename === fromQuery) || first;
        if (target) {
          setCurrent(target.filename);
        } else {
          setCurrent('');
          setContent('');
        }
      })
      .catch(() => { setDocs([]); setCurrent(''); setContent(''); });
  };

  const loadContent = (filename: string) => {
    setLoading(true);
    setError('');
    docsApi.get(filename)
      .then((res) => {
        setContent(res.data.content || '');
        setSearchParams({ doc: filename }, { replace: true });
      })
      .catch(() => { setError(`加载文档失败：${filename}`); setContent(''); })
      .finally(() => setLoading(false));
  };

  useEffect(() => { loadList(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, []);

  useEffect(() => {
    if (current) loadContent(current);
    /* eslint-disable-next-line react-hooks/exhaustive-deps */
  }, [current]);

  const toc = useMemo(() => buildToc(content), [content]);
  const currentTitle = docs.find((d) => d.filename === current)?.title || '操作手册';

  return (
    <div className="p-6 space-y-5">
      {/* 头部 */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <div className="p-2.5 rounded-xl bg-indigo-50 text-indigo-600">
            <BookOpen className="w-6 h-6" />
          </div>
          <div>
            <h1 className="text-xl font-bold text-gray-900">操作手册</h1>
            <p className="text-sm text-gray-500">系统使用说明与操作指南，实时读取 doc/ 目录下的文档</p>
          </div>
        </div>
        <button
          onClick={loadList}
          className="px-3 py-2 rounded-lg text-sm font-medium border border-gray-200 text-gray-600 hover:bg-gray-100 flex items-center gap-1.5"
        >
          <RefreshCw className="w-4 h-4" />
          刷新
        </button>
      </div>

      <div className="flex gap-5 items-start">
        {/* 左侧文档列表 */}
        <aside className="w-56 shrink-0 bg-white rounded-xl border border-gray-200 overflow-hidden">
          <div className="px-4 py-3 text-xs font-semibold text-gray-500 uppercase border-b border-gray-200 flex items-center gap-1.5">
            <ListTree className="w-3.5 h-3.5" />
            文档
          </div>
          <div className="p-2">
            {docs.length === 0 ? (
              <div className="px-2 py-6 text-sm text-gray-400 text-center">暂无文档</div>
            ) : (
              docs.map((doc) => (
                <button
                  key={doc.filename}
                  onClick={() => setCurrent(doc.filename)}
                  className={`w-full text-left px-3 py-2 rounded-lg text-sm transition-colors ${
                    current === doc.filename
                      ? 'bg-indigo-50 text-indigo-700 font-medium'
                      : 'text-gray-600 hover:bg-gray-100'
                  }`}
                >
                  <div className="truncate" title={doc.title}>{doc.title}</div>
                  <div className="text-xs text-gray-400 truncate mt-0.5 font-mono">{doc.filename}</div>
                </button>
              ))
            )}
          </div>
        </aside>

        {/* 右侧内容 */}
        <main className="flex-1 min-w-0">
          <div className="bg-white rounded-xl border border-gray-200 overflow-hidden">
            {/* 文档头 */}
            <div className="px-6 py-4 border-b border-gray-200 bg-gray-50/50">
              <h2 className="text-lg font-bold text-gray-900">{currentTitle}</h2>
              <div className="text-xs text-gray-400 font-mono mt-0.5">{current}</div>
            </div>

            {/* 目录 */}
            {toc.length > 0 && (
              <div className="px-6 py-3 border-b border-gray-200 bg-indigo-50/40">
                <div className="text-xs font-semibold text-gray-500 mb-2 flex items-center gap-1.5">
                  <ListTree className="w-3.5 h-3.5" />
                  本文目录
                </div>
                <nav className="flex flex-wrap gap-1.5">
                  {toc.filter((t) => t.level <= 2).map((item) => (
                    <a
                      key={item.id}
                      href={`#${item.id}`}
                      className="px-2.5 py-1 rounded-md text-xs text-indigo-700 bg-white border border-indigo-100 hover:bg-indigo-100 transition-colors"
                    >
                      {item.text}
                    </a>
                  ))}
                </nav>
              </div>
            )}

            {/* 正文 */}
            <div className="px-6 py-5 max-w-none">
              {loading ? (
                <div className="py-16 text-center">
                  <Loader2 className="w-6 h-6 animate-spin text-indigo-500 mx-auto" />
                </div>
              ) : error ? (
                <div className="py-10 text-center text-sm text-red-500">{error}</div>
              ) : (
                <Markdown content={content} />
              )}
            </div>
          </div>
        </main>
      </div>
    </div>
  );
}
