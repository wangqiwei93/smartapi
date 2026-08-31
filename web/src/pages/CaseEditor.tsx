import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import {
  ArrowLeft,
  ChevronRight,
  ChevronDown,
  Folder,
  FolderOpen,
  FileText,
  Plus,
  FolderPlus,
  Save,
  Play,
  CheckCircle2,
  XCircle,
  AlertTriangle,
  Trash2,
  RefreshCw,
  Loader2,
  FilePlus2,
  Globe,
} from 'lucide-react';
import { casesApi, executionApi, environmentsApi } from '../api/client';

interface TreeNode {
  name: string;
  path: string;
  type: 'dir' | 'file';
  depth: number;
  children: TreeNode[];
}

const NEW_CASE_TEMPLATE = `# SmartAPI-Test 测试用例
name: "新测试用例"
description: "请填写用例描述"
tags:
  - smoke
base_url: "https://api.example.com"
variables: {}
steps:
  - id: step1
    name: "步骤1 - 示例请求"
    request:
      method: GET
      url: "/api/example"
    asserts:
      - target: status_code
        operator: eq
        expected: 200
`;

function buildTree(dirs: string[], files: string[]): TreeNode {
  const root: TreeNode = { name: '', path: '', type: 'dir', depth: 0, children: [] };
  const nodeMap: Record<string, TreeNode> = { '': root };

  const sortedDirs = [...dirs].sort((a, b) => a.length - b.length);
  for (const d of sortedDirs) {
    const parts = d.split('/');
    let cur = '';
    let parent = root;
    for (const p of parts) {
      cur = cur ? `${cur}/${p}` : p;
      if (!nodeMap[cur]) {
        const node: TreeNode = { name: p, path: cur, type: 'dir', depth: 0, children: [] };
        nodeMap[cur] = node;
        parent.children.push(node);
      }
      parent = nodeMap[cur];
    }
  }

  for (const f of files) {
    const parts = f.split('/');
    const dirPath = parts.slice(0, -1).join('/');
    const parent = nodeMap[dirPath] || root;
    parent.children.push({ name: parts[parts.length - 1], path: f, type: 'file', depth: 0, children: [] });
  }

  const sortAndSetDepth = (n: TreeNode, depth: number) => {
    n.depth = depth;
    n.children.sort((a, b) =>
      a.type === b.type ? a.name.localeCompare(b.name) : a.type === 'dir' ? -1 : 1,
    );
    n.children.forEach((c) => sortAndSetDepth(c, depth + 1));
  };
  sortAndSetDepth(root, 0);
  return root;
}

export default function CaseEditor() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();

  const [dirs, setDirs] = useState<string[]>([]);
  const [files, setFiles] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);

  const [selectedPath, setSelectedPath] = useState('');
  const [content, setContent] = useState('');
  const [dirty, setDirty] = useState(false);
  const [validMsg, setValidMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [diagnostics, setDiagnostics] = useState<{
    missing_variables: string[];
    warnings: string[];
    variables: string[];
  }>({ missing_variables: [], warnings: [], variables: [] });
  const [saving, setSaving] = useState(false);

  const [activeDir, setActiveDir] = useState('');
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [creating, setCreating] = useState<'file' | 'dir' | null>(null);
  const [createName, setCreateName] = useState('');
  const [creatingBusy, setCreatingBusy] = useState(false);

  const [debugging, setDebugging] = useState(false);
  const [debugResult, setDebugResult] = useState<any>(null);

  const [envs, setEnvs] = useState<any[]>([]);
  const [selectedEnv, setSelectedEnv] = useState('');

  const loadTree = useCallback(() => {
    setLoading(true);
    casesApi.tree().then((res) => {
      setDirs(res.data.dirs || []);
      setFiles(res.data.files || []);
      setLoading(false);
    }).catch(() => setLoading(false));
  }, []);

  useEffect(() => { loadTree(); }, [loadTree]);

  // 加载可用环境配置
  useEffect(() => {
    environmentsApi.list().then((res) => setEnvs(res.data.environments || [])).catch(() => {});
  }, []);

  // URL 参数：?file=xxx 自动打开指定文件；?new=1 打开新建文件输入框
  useEffect(() => {
    const file = searchParams.get('file');
    if (file) {
      openFile(file);
    } else if (searchParams.get('new') === '1') {
      setCreating('file');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams]);

  const tree = useMemo(() => buildTree(dirs, files), [dirs, files]);

  const switchDir = (path: string) => {
    setActiveDir(path);
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });
  };

  const openFile = (path: string) => {
    if (dirty && !confirm('当前文件有未保存的修改，确定放弃并切换？')) return;
    setDebugResult(null);
    setValidMsg(null);
    setDiagnostics({ missing_variables: [], warnings: [], variables: [] });
    casesApi.get(path).then((res) => {
      setSelectedPath(res.data.file);
      setContent(res.data.content);
      setDirty(false);
      // 选中文件时自动展开其所在目录
      const dir = path.includes('/') ? path.slice(0, path.lastIndexOf('/')) : '';
      if (dir) setExpanded((prev) => new Set(prev).add(dir));
    }).catch((err) => {
      alert(err.response?.data?.detail || err.message || '加载文件失败');
    });
  };

  const startCreate = (type: 'file' | 'dir') => {
    setCreating(type);
    setCreateName('');
  };

  const cancelCreate = () => {
    setCreating(null);
    setCreateName('');
  };

  const confirmCreate = () => {
    const name = createName.trim();
    if (!name) return;
    const fullPath = activeDir ? `${activeDir}/${name}` : name;
    setCreatingBusy(true);
    if (creating === 'dir') {
      casesApi.createFolder(fullPath).then(() => {
        setCreatingBusy(false);
        setCreating(null);
        setCreateName('');
        setActiveDir(fullPath);
        setExpanded((prev) => new Set(prev).add(fullPath).add(activeDir || ''));
        loadTree();
      }).catch((err) => {
        setCreatingBusy(false);
        alert(err.response?.data?.detail || err.message || '创建目录失败');
      });
    } else {
      casesApi.create({ filename: fullPath, content: NEW_CASE_TEMPLATE }).then(() => {
        setCreatingBusy(false);
        setCreating(null);
        setCreateName('');
        loadTree();
        openFile(fullPath);
      }).catch((err) => {
        setCreatingBusy(false);
        alert(err.response?.data?.detail || err.message || '创建文件失败');
      });
    }
  };

  const deleteFile = (path: string) => {
    if (!confirm(`确定删除用例文件 ${path}？`)) return;
    casesApi.delete(path).then(() => {
      if (selectedPath === path) {
        setSelectedPath('');
        setContent('');
        setDirty(false);
        setDebugResult(null);
      }
      loadTree();
    }).catch((err) => {
      alert(err.response?.data?.detail || err.message || '删除失败');
    });
  };

  const validateContent = () => {
    if (!content.trim()) return;
    casesApi.validate(content).then((res) => {
      const d = res.data;
      if (d.valid) setValidMsg({ ok: true, text: `校验通过：${d.name}，共 ${d.steps_count} 个步骤` });
      else setValidMsg({ ok: false, text: `校验失败：${d.error}` });
    }).catch((err) => {
      setValidMsg({ ok: false, text: `校验失败：${err.response?.data?.detail || err.message}` });
    });
  };

  const validateWithDiagnostics = () => {
    if (!content.trim()) return;
    casesApi.validate(content).then((res) => {
      const d = res.data;
      if (d.valid) {
        setDiagnostics({
          missing_variables: d.missing_variables || [],
          warnings: d.warnings || [],
          variables: d.variables || [],
        });
      }
    }).catch(() => {});
  };

  useEffect(() => {
    if (!selectedPath || !content.trim()) return;
    const timer = window.setTimeout(validateWithDiagnostics, 700);
    return () => window.clearTimeout(timer);
  }, [content, selectedPath]);

  const saveCase = () => {
    if (!selectedPath) return;
    setSaving(true);
    casesApi.update(selectedPath, content).then(() => {
      setSaving(false);
      setDirty(false);
      setValidMsg({ ok: true, text: '已保存' });
      loadTree();
    }).catch((err) => {
      setSaving(false);
      setValidMsg({ ok: false, text: `保存失败：${err.response?.data?.detail || err.message}` });
    });
  };

  const debugCase = () => {
    if (!selectedPath) return;
    if (dirty) {
      alert('请先保存当前修改，再执行调试');
      return;
    }
    setDebugging(true);
    setDebugResult(null);
    executionApi.runSync({ file: selectedPath, environment: selectedEnv || undefined })
      .then((res) => {
        setDebugging(false);
        setDebugResult(res.data);
      })
      .catch((err) => {
        setDebugging(false);
        setDebugResult({ status: 'failed', error: err.response?.data?.detail || err.message || '执行失败' });
      });
  };

  const renderNode = (node: TreeNode) => {
    if (node.type === 'dir') {
      const isOpen = expanded.has(node.path);
      const isActive = activeDir === node.path;
      return (
        <div key={node.path || 'root'}>
          <div
            className={`flex items-center gap-1.5 py-1 px-2 rounded-md cursor-pointer text-sm hover:bg-indigo-50 ${
              isActive ? 'bg-indigo-50 text-indigo-700' : 'text-gray-700'
            }`}
            style={{ paddingLeft: `${node.depth * 16 + 8}px` }}
            onClick={() => switchDir(node.path)}
            title={node.path || '根目录'}
          >
            {isOpen ? <ChevronDown className="w-3.5 h-3.5 text-gray-400 shrink-0" /> : <ChevronRight className="w-3.5 h-3.5 text-gray-400 shrink-0" />}
            {isOpen ? <FolderOpen className="w-4 h-4 text-amber-500 shrink-0" /> : <Folder className="w-4 h-4 text-amber-500 shrink-0" />}
            <span className="truncate font-medium">{node.name || 'testcases'}</span>
          </div>
          {isOpen && node.children.map((c) => renderNode(c))}
        </div>
      );
    }
    const isSelected = selectedPath === node.path;
    return (
      <div
        key={node.path}
        className={`group flex items-center gap-1.5 py-1 px-2 rounded-md cursor-pointer text-sm ${
          isSelected ? 'bg-indigo-600 text-white' : 'text-gray-700 hover:bg-indigo-50'
        }`}
        style={{ paddingLeft: `${node.depth * 16 + 24}px` }}
        onClick={() => openFile(node.path)}
        title={node.path}
      >
        <FileText className={`w-4 h-4 shrink-0 ${isSelected ? 'text-white' : 'text-sky-500'}`} />
        <span className="truncate flex-1">{node.name}</span>
        <button
          onClick={(e) => { e.stopPropagation(); deleteFile(node.path); }}
          className={`p-0.5 rounded opacity-0 group-hover:opacity-100 hover:bg-red-500/20 ${
            isSelected ? 'text-white hover:text-red-200' : 'text-gray-400 hover:text-red-500'
          }`}
          title="删除文件"
        >
          <Trash2 className="w-3.5 h-3.5" />
        </button>
      </div>
    );
  };

  const debug = debugResult;
  const debugStat = debug?.result;

  return (
    <div className="flex flex-col h-full">
      {/* 顶部工具栏 */}
      <div className="flex items-center justify-between px-6 py-3 border-b border-gray-200 bg-white shrink-0">
        <div className="flex items-center gap-3 min-w-0">
          <button
            onClick={() => navigate('/cases')}
            className="p-2 rounded-lg hover:bg-gray-100 text-gray-500"
            title="返回用例列表"
          >
            <ArrowLeft className="w-4 h-4" />
          </button>
          <div className="min-w-0">
            <div className="text-sm font-semibold text-gray-900 truncate">
              {selectedPath || '用例编辑器'}
            </div>
            {selectedPath && (
              <div className="text-xs text-gray-400 flex items-center gap-2">
                {dirty && <span className="text-amber-500">未保存</span>}
                {!dirty && <span>已保存</span>}
              </div>
            )}
          </div>
        </div>
        <div className="flex items-center gap-2">
          {selectedPath && (
            <>
              <button
                onClick={validateContent}
                className="px-3 py-2 rounded-lg text-sm font-medium bg-amber-50 text-amber-600 hover:bg-amber-100 transition-colors flex items-center gap-1.5"
              >
                <FilePlus2 className="w-4 h-4" />
                校验
              </button>
              <button
                onClick={saveCase}
                disabled={saving || !dirty}
                className="px-3 py-2 rounded-lg text-sm font-medium bg-indigo-600 text-white hover:bg-indigo-700 disabled:opacity-50 transition-colors flex items-center gap-1.5"
              >
                <Save className="w-4 h-4" />
                {saving ? '保存中...' : '保存'}
              </button>
              <div className="flex items-center gap-1.5">
                <Globe className="w-4 h-4 text-gray-400" />
                <select
                  value={selectedEnv}
                  onChange={(e) => setSelectedEnv(e.target.value)}
                  className="px-3 py-2 rounded-lg border border-gray-200 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
                  title="选择调试运行环境"
                >
                  <option value="">默认环境</option>
                  {envs.map((env) => (
                    <option key={env.file} value={env.name}>{env.name}</option>
                  ))}
                </select>
              </div>
              <button
                onClick={debugCase}
                disabled={debugging}
                className="px-3 py-2 rounded-lg text-sm font-medium bg-green-600 text-white hover:bg-green-700 disabled:opacity-50 transition-colors flex items-center gap-1.5"
              >
                {debugging ? <Loader2 className="w-4 h-4 animate-spin" /> : <Play className="w-4 h-4" />}
                {debugging ? '调试中...' : '调试'}
              </button>
            </>
          )}
        </div>
      </div>

      {/* 主体 */}
      <div className="flex flex-1 min-h-0">
        {/* 左侧文件树 */}
        <div className="w-72 border-r border-gray-200 bg-white flex flex-col shrink-0">
          <div className="px-4 py-3 border-b border-gray-200 flex items-center justify-between">
            <span className="text-xs font-semibold text-gray-500 uppercase tracking-wide">项目结构</span>
            <div className="flex items-center gap-1">
              <button
                onClick={() => startCreate('file')}
                className="p-1.5 rounded-md hover:bg-indigo-50 text-gray-500 hover:text-indigo-600"
                title="新建文件"
              >
                <Plus className="w-4 h-4" />
              </button>
              <button
                onClick={() => startCreate('dir')}
                className="p-1.5 rounded-md hover:bg-indigo-50 text-gray-500 hover:text-indigo-600"
                title="新建文件夹"
              >
                <FolderPlus className="w-4 h-4" />
              </button>
              <button
                onClick={loadTree}
                className="p-1.5 rounded-md hover:bg-gray-100 text-gray-500 hover:text-gray-700"
                title="刷新"
              >
                <RefreshCw className="w-4 h-4" />
              </button>
            </div>
          </div>

          {/* 新建输入行 */}
          {creating && (
            <div className="px-3 py-2 border-b border-indigo-100 bg-indigo-50/50">
              <div className="text-xs text-indigo-600 mb-1.5">
                {creating === 'file' ? '新建文件' : '新建文件夹'}
                {activeDir && <span className="text-gray-400"> 于 {activeDir}/</span>}
              </div>
              <div className="flex items-center gap-1.5">
                <input
                  autoFocus
                  value={createName}
                  onChange={(e) => setCreateName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') confirmCreate();
                    if (e.key === 'Escape') cancelCreate();
                  }}
                  placeholder={creating === 'file' ? 'xxx.yaml' : '目录名'}
                  className="flex-1 min-w-0 px-2 py-1.5 rounded-md border border-gray-200 text-xs font-mono focus:outline-none focus:ring-2 focus:ring-indigo-500"
                />
                <button
                  onClick={confirmCreate}
                  disabled={creatingBusy || !createName.trim()}
                  className="px-2.5 py-1.5 rounded-md bg-indigo-600 text-white text-xs disabled:opacity-50"
                >
                  {creatingBusy ? '...' : '创建'}
                </button>
                <button onClick={cancelCreate} className="px-2 py-1.5 rounded-md bg-gray-100 text-gray-600 text-xs">
                  取消
                </button>
              </div>
            </div>
          )}

          <div className="flex-1 overflow-auto py-2">
            {loading ? (
              <div className="flex justify-center py-8">
                <Loader2 className="w-5 h-5 animate-spin text-indigo-500" />
              </div>
            ) : (
              renderNode(tree)
            )}
          </div>
        </div>

        {/* 右侧编辑区 */}
        <div className="flex-1 flex flex-col min-w-0 bg-gray-50">
          {selectedPath ? (
            <>
              <div className="flex-1 p-4 min-h-0">
                {(diagnostics.missing_variables.length > 0 || diagnostics.warnings.length > 0 || diagnostics.variables.length > 0) && (
                  <div className="mb-3 rounded-lg border border-amber-100 bg-amber-50 p-3 text-xs text-amber-700 space-y-1">
                    {diagnostics.missing_variables.length > 0 && (
                      <div>未定义变量：{diagnostics.missing_variables.join(', ')}</div>
                    )}
                    {diagnostics.warnings.map((warning) => <div key={warning}>{warning}</div>)}
                    {diagnostics.variables.length > 0 && (
                      <div>可用变量：{diagnostics.variables.join(', ')}</div>
                    )}
                  </div>
                )}
                {validMsg && (
                  <div className={`mb-3 flex items-center gap-2 rounded-lg p-2.5 text-sm ${
                    validMsg.ok ? 'bg-green-50 text-green-700' : 'bg-red-50 text-red-700'
                  }`}>
                    {validMsg.ok ? <CheckCircle2 className="w-4 h-4 shrink-0" /> : <AlertTriangle className="w-4 h-4 shrink-0" />}
                    <span className="truncate">{validMsg.text}</span>
                  </div>
                )}
                <textarea
                  value={content}
                  onChange={(e) => { setContent(e.target.value); setDirty(true); setValidMsg(null); }}
                  spellCheck={false}
                  className="w-full h-full min-h-[300px] bg-gray-900 text-gray-100 rounded-xl p-4 text-sm font-mono leading-relaxed resize-none focus:outline-none focus:ring-2 focus:ring-indigo-500"
                  onKeyDown={(e) => {
                    if ((e.ctrlKey || e.metaKey) && e.key === 's') {
                      e.preventDefault();
                      saveCase();
                    }
                  }}
                />
              </div>

              {/* 调试结果 */}
              {debug && (
                <div className="border-t border-gray-200 bg-white max-h-[40%] overflow-auto">
                  <div className="px-5 py-3 border-b border-gray-200 flex items-center justify-between sticky top-0 bg-white">
                    <span className="text-sm font-semibold text-gray-900">调试结果</span>
                    {debugStat ? (
                      <span className={`text-sm font-semibold ${
                        debug.status === 'completed' ? 'text-green-600' : 'text-red-600'
                      }`}>
                        通过率 {debugStat.pass_rate}%（{debugStat.passed}/{debugStat.total}）
                      </span>
                    ) : (
                      <span className="text-sm text-red-600">执行失败</span>
                    )}
                  </div>
                  {debug.error && (
                    <div className="px-5 py-3 text-sm text-red-600 bg-red-50">{debug.error}</div>
                  )}
                  {debugStat?.cases?.map((tc: any, i: number) => (
                    <div key={i} className="px-5 py-3 border-b border-gray-100 last:border-0">
                      <div className="flex items-center gap-2 text-sm">
                        {tc.success ? (
                          <CheckCircle2 className="w-4 h-4 text-green-500 shrink-0" />
                        ) : (
                          <XCircle className="w-4 h-4 text-red-500 shrink-0" />
                        )}
                        <span className="font-medium text-gray-800">{tc.case_name}</span>
                        <span className="text-xs text-gray-400">
                          {tc.passed_steps}/{tc.total_steps} 步通过
                          {tc.total_time ? ` | ${tc.total_time.toFixed(2)}s` : ''}
                        </span>
                      </div>
                      {tc.step_results?.map((st: any, j: number) => (
                        <div key={j} className="ml-6 mt-1.5">
                          <div className="flex items-center gap-2 text-xs">
                            <span className={st.success ? 'text-green-600' : 'text-red-600'}>
                              {st.success ? '✓' : '✗'}
                            </span>
                            <span className="text-gray-700 font-mono">{st.step_id || st.step_name}</span>
                            <span className="text-gray-400">{st.request_method} {st.request_url}</span>
                            <span className="text-gray-400">[{st.status_code ?? '-'}]</span>
                            <span className="text-gray-400">{st.response_time.toFixed ? `${st.response_time.toFixed(2)}ms` : st.response_time}ms</span>
                          </div>
                          {st.assert_results?.length > 0 && (
                            <div className="ml-5 mt-0.5 space-y-0.5">
                              {st.assert_results.map((a: any, k: number) => (
                                <div key={k} className={`text-xs font-mono ${a.passed ? 'text-green-600' : 'text-red-600'}`}>
                                  {a.passed ? '✓' : '✗'} 断言 {a.target} {a.operator} {JSON.stringify(a.expected)}
                                  {!a.passed && <>（实际: {JSON.stringify(a.actual)}）</>}
                                </div>
                              ))}
                            </div>
                          )}
                          {st.error && <div className="ml-5 text-xs text-red-500 font-mono mt-0.5">{st.error}</div>}
                        </div>
                      ))}
                    </div>
                  ))}
                </div>
              )}
            </>
          ) : (
            <div className="flex-1 flex items-center justify-center text-gray-400">
              <div className="text-center">
                <FileText className="w-12 h-12 mx-auto mb-3 opacity-50" />
                <p className="text-sm">从左侧选择用例文件，或点击「新建文件」开始编写</p>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
