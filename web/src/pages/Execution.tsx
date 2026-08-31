import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Play,
  Clock,
  CheckCircle2,
  XCircle,
  RefreshCw,
  Filter,
  Folder,
  FileText,
  FileBarChart2,
  Gauge,
  X,
  Activity,
} from 'lucide-react';
import { executionApi, casesApi, environmentsApi, reportsApi } from '../api/client';

interface ExecutionRecord {
  id: string;
  case_file: string;
  status: string;
  started_at: string | null;
  finished_at: string | null;
  result: any;
  error: string | null;
  progress?: {
    total?: number;
    completed?: number;
    current_case?: string | null;
  };
}

interface CaseItem {
  file: string;
  name: string;
}

function statusBadge(status: string) {
  const map: Record<string, string> = {
    completed: 'bg-green-100 text-green-700',
    failed: 'bg-red-100 text-red-700',
    cancelled: 'bg-amber-100 text-amber-700',
    running: 'bg-blue-100 text-blue-700',
    pending: 'bg-gray-100 text-gray-600',
  };
  const labelMap: Record<string, string> = {
    completed: '通过',
    failed: '失败',
    running: '执行中',
    pending: '等待中',
  };
  return (
    <span className={`px-2.5 py-1 rounded-full text-xs font-medium ${map[status] || map.pending}`}>
      {labelMap[status] || status}
    </span>
  );
}

export default function Execution() {
  const navigate = useNavigate();
  const [records, setRecords] = useState<ExecutionRecord[]>([]);
  const [cases, setCases] = useState<CaseItem[]>([]);
  const [directories, setDirectories] = useState<string[]>([]);
  const [envs, setEnvs] = useState<{ file: string; name: string }[]>([]);
  const [loading, setLoading] = useState(true);
  const [filterStatus, setFilterStatus] = useState('');
  const [historyDir, setHistoryDir] = useState('');
  const [historyFile, setHistoryFile] = useState('');
  const [historyCases, setHistoryCases] = useState<CaseItem[]>([]);
  const [runDir, setRunDir] = useState('');
  const [selectedCase, setSelectedCase] = useState('');
  const [selectedEnv, setSelectedEnv] = useState('');
  const [running, setRunning] = useState(false);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [generatingId, setGeneratingId] = useState<string | null>(null);
  const [retryingId, setRetryingId] = useState<string | null>(null);
  const [historyPage, setHistoryPage] = useState(1);
  const [historyTotal, setHistoryTotal] = useState(0);
  const historyPageSize = 20;

  // 压测
  const [showLoadTest, setShowLoadTest] = useState(false);
  const [ltRunning, setLtRunning] = useState(false);
  const [ltTaskId, setLtTaskId] = useState<string | null>(null);
  const [ltTask, setLtTask] = useState<any>(null);
  const [ltConfig, setLtConfig] = useState({
    concurrency: 10,
    mode: 'duration' as 'duration' | 'requests',
    duration: 30,
    totalRequests: 100,
    rps: '',
    rampUp: 0,
  });

  const loadData = () => {
    setLoading(true);
    Promise.all([
      executionApi.history({
        page: historyPage,
        page_size: historyPageSize,
        status: filterStatus || undefined,
        directory: historyDir || undefined,
        file: historyFile || undefined,
      }),
      casesApi.directories(),
      environmentsApi.list(),
    ]).then(([execRes, dirsRes, envsRes]) => {
      setRecords(execRes.data.records || []);
      setHistoryTotal(execRes.data.total || 0);
      setDirectories(dirsRes.data.directories || []);
      setEnvs(envsRes.data.environments || []);
      setLoading(false);
    }).catch(() => setLoading(false));
  };

  useEffect(() => { setHistoryPage(1); }, [filterStatus, historyDir, historyFile]);
  useEffect(() => { loadData(); }, [filterStatus, historyDir, historyFile, historyPage]);

  useEffect(() => {
    const timer = window.setInterval(() => {
      if (records.some((record) => ['pending', 'running'].includes(record.status))) {
        loadData();
      }
    }, 1500);
    return () => window.clearInterval(timer);
  }, [records, filterStatus, historyDir, historyFile]);

  // 按目录调用后端 /api/v1/cases?directory=xxx 加载用例（初始为空串加载全部）
  const loadCases = (dir: string) => {
    casesApi.list({ directory: dir || undefined }).then((res) => {
      setCases(res.data.cases || []);
    }).catch(() => setCases([]));
  };

  // 执行面板目录变化时，重新调用后端接口获取对应目录下的用例文件
  useEffect(() => { loadCases(runDir); }, [runDir]);

  // 执行面板用例文件选项：与用例管理页一致，取接口 /api/v1/cases?directory=xxx 返回数据的 file 去重排序
  const runFiles = [...new Set(cases.map((c) => c.file))].sort();

  // 历史记录区：与用例管理页一致，目录筛选时调用 /api/v1/cases?directory=xxx 获取该目录下用例文件（未选目录时获取全部文件作为选项）
  useEffect(() => {
    casesApi.list({ directory: historyDir || undefined }).then((res) => {
      setHistoryCases(res.data.cases || []);
    }).catch(() => setHistoryCases([]));
  }, [historyDir]);

  // 历史记录文件筛选选项：与用例管理页一致，始终取接口返回的用例文件列表
  const historyFiles = [...new Set(historyCases.map((c) => c.file))].sort();

  const executeCase = () => {
    if (!selectedCase) return;
    setRunning(true);
    executionApi.run({ file: selectedCase, environment: selectedEnv || undefined }).then(() => {
      setRunning(false);
      setTimeout(loadData, 1000);
    }).catch(() => setRunning(false));
  };

  const batchExecute = () => {
    setRunning(true);
    // 按当前选择的目录批量执行该目录下所有用例；未选择目录时执行全部
    executionApi.batch({
      directory: runDir || undefined,
      environment: selectedEnv || undefined,
    }).then(() => {
      setRunning(false);
      setTimeout(loadData, 2000);
    }).catch(() => setRunning(false));
  };

  const openLoadTest = () => {
    if (!selectedCase) return;
    setLtTask(null);
    setShowLoadTest(true);
  };

  const startLoadTest = () => {
    if (!selectedCase || ltRunning) return;
    setLtRunning(true);
    setLtTask(null);
    const payload: any = {
      file: selectedCase,
      environment: selectedEnv || undefined,
      concurrency: Number(ltConfig.concurrency) || 10,
      ramp_up: Number(ltConfig.rampUp) || 0,
    };
    if (ltConfig.mode === 'duration') {
      payload.duration = Number(ltConfig.duration) || 30;
    } else {
      payload.total_requests = Number(ltConfig.totalRequests) || 100;
    }
    if (ltConfig.rps) payload.rps = Number(ltConfig.rps);

    executionApi.loadTest(payload).then((res) => {
      const taskId = res.data.task_id;
      setLtTaskId(taskId);
      const timer = setInterval(() => {
        executionApi.loadTestStatus(taskId).then((r) => {
          const data = r.data;
          setLtTask(data);
           if (['completed', 'failed', 'cancelled'].includes(data.status)) {
             clearInterval(timer);
             setLtRunning(false);
             setLtTaskId(null);
           }
        }).catch(() => { clearInterval(timer); setLtRunning(false); });
      }, 1000);
    }).catch(() => setLtRunning(false));
  };

  const cancelLoadTest = () => {
    if (!ltTaskId) return;
    executionApi.cancelLoadTest(ltTaskId).catch(() => {});
  };

  const generateReport = (execId: string) => {
    setGeneratingId(execId);
    reportsApi.generate(execId).then((res) => {
      setGeneratingId(null);
      navigate(`/reports/view/${res.data.file}`);
    }).catch(() => setGeneratingId(null));
  };

  const retryExecution = (execId: string) => {
    setRetryingId(execId);
    executionApi.retry(execId)
      .then(() => setTimeout(loadData, 500))
      .catch(() => {})
      .finally(() => setRetryingId(null));
  };

  const cancelExecution = (execId: string) => {
    executionApi.cancel(execId)
      .then(() => setTimeout(loadData, 300))
      .catch(() => {});
  };

  const durationStr = (r: ExecutionRecord) => {
    if (!r.started_at || !r.finished_at) return '-';
    const ms = new Date(r.finished_at).getTime() - new Date(r.started_at).getTime();
    return ms < 1000 ? `${ms}ms` : `${(ms / 1000).toFixed(1)}s`;
  };

  return (
    <div className="p-8">
      <div className="flex items-center justify-between mb-6">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">执行管理</h1>
          <p className="text-gray-500 mt-1">执行测试用例并查看历史记录</p>
        </div>
        <button
          onClick={loadData}
          className="p-2 rounded-lg hover:bg-gray-100 text-gray-400 hover:text-gray-600 transition-colors"
          title="刷新"
        >
          <RefreshCw className="w-5 h-5" />
        </button>
      </div>

      {/* 执行面板 */}
      <div className="bg-white rounded-xl border border-gray-200 p-6 mb-6">
        <h2 className="text-sm font-semibold text-gray-700 mb-4">执行用例</h2>
        <div className="flex items-center gap-4">
          <div className="flex items-center gap-2">
            <Folder className="w-4 h-4 text-gray-400" />
            <select
              value={runDir}
              onChange={(e) => { setRunDir(e.target.value); setSelectedCase(''); }}
              className="px-4 py-2.5 rounded-lg border border-gray-200 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
              title="按项目目录查询"
            >
              <option value="">全部目录</option>
              {directories.map((d) => (
                <option key={d} value={d}>{d}</option>
              ))}
            </select>
          </div>
          <div className="flex items-center gap-2 flex-1 max-w-md">
            <FileText className="w-4 h-4 text-gray-400" />
            <select
              value={selectedCase}
              onChange={(e) => setSelectedCase(e.target.value)}
              className="w-full px-4 py-2.5 rounded-lg border border-gray-200 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
            >
              <option value="">选择用例文件...</option>
              {runFiles.map((f) => (
                <option key={f} value={f}>{f}</option>
              ))}
            </select>
          </div>
          <select
            value={selectedEnv}
            onChange={(e) => setSelectedEnv(e.target.value)}
            className="px-4 py-2.5 rounded-lg border border-gray-200 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
          >
            <option value="">默认环境</option>
            {envs.map((env) => (
              <option key={env.file} value={env.name}>{env.name}</option>
            ))}
          </select>
          <button
            onClick={executeCase}
            disabled={!selectedCase || running}
            className="px-5 py-2.5 bg-indigo-600 text-white rounded-lg text-sm font-medium hover:bg-indigo-700 disabled:opacity-50 disabled:cursor-not-allowed transition-colors flex items-center gap-2"
          >
            {running ? (
              <div className="w-4 h-4 border-2 border-white border-t-transparent rounded-full animate-spin" />
            ) : (
              <Play className="w-4 h-4" />
            )}
            执行
          </button>
          <button
            onClick={batchExecute}
            disabled={running}
            className="px-5 py-2.5 bg-white border border-gray-200 text-gray-700 rounded-lg text-sm font-medium hover:bg-gray-50 disabled:opacity-50 transition-colors"
            title={runDir ? `批量执行 ${runDir} 目录下所有用例` : '批量执行全部用例'}
          >
            {runDir ? '批量执行该目录' : '批量执行全部'}
          </button>
          <button
            onClick={openLoadTest}
            disabled={!selectedCase}
            className="px-5 py-2.5 bg-amber-500 text-white rounded-lg text-sm font-medium hover:bg-amber-600 disabled:opacity-50 disabled:cursor-not-allowed transition-colors flex items-center gap-2"
            title="对所选用例执行接口压测"
          >
            <Gauge className="w-4 h-4" />
            压测
          </button>
        </div>
      </div>

      {/* 压测模态框 */}
      {showLoadTest && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50 p-4">
          <div className="bg-white rounded-2xl shadow-xl w-full max-w-2xl max-h-[90vh] overflow-y-auto">
            <div className="flex items-center justify-between px-6 py-4 border-b border-gray-100">
              <div className="flex items-center gap-2">
                <Gauge className="w-5 h-5 text-amber-500" />
                <h2 className="text-lg font-semibold text-gray-900">接口压测</h2>
              </div>
              <button
                onClick={() => setShowLoadTest(false)}
                disabled={ltRunning}
                className="p-2 rounded-lg hover:bg-gray-100 text-gray-400 hover:text-gray-600 disabled:opacity-50"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="px-6 py-5">
              <div className="text-sm text-gray-600 mb-4">
                压测用例：<span className="font-medium text-gray-900">{selectedCase}</span>
                {selectedEnv && <span className="ml-2 text-amber-600">环境：{selectedEnv}</span>}
              </div>

              {/* 配置表单（运行中隐藏） */}
              {!ltRunning && (
                <div className="grid grid-cols-2 gap-4">
                  <div>
                    <label className="block text-xs font-medium text-gray-500 mb-1.5">并发用户数</label>
                    <input
                      type="number"
                      min={1}
                      value={ltConfig.concurrency}
                      onChange={(e) => setLtConfig({ ...ltConfig, concurrency: Number(e.target.value) })}
                      className="w-full px-3 py-2 rounded-lg border border-gray-200 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-gray-500 mb-1.5">渐变秒数 (ramp-up)</label>
                    <input
                      type="number"
                      min={0}
                      value={ltConfig.rampUp}
                      onChange={(e) => setLtConfig({ ...ltConfig, rampUp: Number(e.target.value) })}
                      className="w-full px-3 py-2 rounded-lg border border-gray-200 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-gray-500 mb-1.5">RPS 上限（可选，0 不限）</label>
                    <input
                      type="number"
                      min={0}
                      value={ltConfig.rps}
                      onChange={(e) => setLtConfig({ ...ltConfig, rps: e.target.value })}
                      placeholder="不限制"
                      className="w-full px-3 py-2 rounded-lg border border-gray-200 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-gray-500 mb-1.5">结束条件</label>
                    <div className="flex gap-2">
                      <button
                        onClick={() => setLtConfig({ ...ltConfig, mode: 'duration' })}
                        className={`flex-1 px-3 py-2 rounded-lg text-sm font-medium border transition-colors ${
                          ltConfig.mode === 'duration'
                            ? 'bg-indigo-50 border-indigo-300 text-indigo-700'
                            : 'bg-white border-gray-200 text-gray-500 hover:bg-gray-50'
                        }`}
                      >
                        按时长
                      </button>
                      <button
                        onClick={() => setLtConfig({ ...ltConfig, mode: 'requests' })}
                        className={`flex-1 px-3 py-2 rounded-lg text-sm font-medium border transition-colors ${
                          ltConfig.mode === 'requests'
                            ? 'bg-indigo-50 border-indigo-300 text-indigo-700'
                            : 'bg-white border-gray-200 text-gray-500 hover:bg-gray-50'
                        }`}
                      >
                        按请求数
                      </button>
                    </div>
                  </div>
                  {ltConfig.mode === 'duration' ? (
                    <div>
                      <label className="block text-xs font-medium text-gray-500 mb-1.5">持续时长（秒）</label>
                      <input
                        type="number"
                        min={1}
                        value={ltConfig.duration}
                        onChange={(e) => setLtConfig({ ...ltConfig, duration: Number(e.target.value) })}
                        className="w-full px-3 py-2 rounded-lg border border-gray-200 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
                      />
                    </div>
                  ) : (
                    <div>
                      <label className="block text-xs font-medium text-gray-500 mb-1.5">总请求数</label>
                      <input
                        type="number"
                        min={1}
                        value={ltConfig.totalRequests}
                        onChange={(e) => setLtConfig({ ...ltConfig, totalRequests: Number(e.target.value) })}
                        className="w-full px-3 py-2 rounded-lg border border-gray-200 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
                      />
                    </div>
                  )}
                </div>
              )}

              {/* 运行中进度 */}
              {ltRunning && (
                <div className="flex flex-col items-center py-6">
                  <div className="w-10 h-10 border-4 border-amber-200 border-t-amber-500 rounded-full animate-spin mb-4" />
                  <p className="text-sm text-gray-600 font-medium mb-4">压测进行中...</p>
                  {ltTask?.result && (
                    <div className="grid grid-cols-4 gap-3 w-full">
                      <div className="text-center p-3 bg-gray-50 rounded-lg">
                        <div className="text-lg font-bold text-gray-900">{ltTask.result.total_requests || 0}</div>
                        <div className="text-xs text-gray-500">已请求</div>
                      </div>
                      <div className="text-center p-3 bg-green-50 rounded-lg">
                        <div className="text-lg font-bold text-green-600">{ltTask.result.success_rate || 0}%</div>
                        <div className="text-xs text-gray-500">成功率</div>
                      </div>
                      <div className="text-center p-3 bg-indigo-50 rounded-lg">
                        <div className="text-lg font-bold text-indigo-600">{ltTask.result.qps || 0}</div>
                        <div className="text-xs text-gray-500">当前 QPS</div>
                      </div>
                      <div className="text-center p-3 bg-indigo-50 rounded-lg">
                        <div className="text-lg font-bold text-indigo-600">{ltTask.result.latency?.avg ?? '-'}</div>
                        <div className="text-xs text-gray-500">平均延迟 ms</div>
                      </div>
                    </div>
                  )}
                </div>
              )}

              {/* 完成结果 */}
              {!ltRunning && ltTask?.status === 'completed' && ltTask?.result && (
                <div className="space-y-4">
                  <div className="grid grid-cols-4 gap-3">
                    <div className="text-center p-3 bg-indigo-50 rounded-lg">
                      <div className="text-xl font-bold text-indigo-600">{ltTask.result.total_requests}</div>
                      <div className="text-xs text-gray-500">总请求数</div>
                    </div>
                    <div className="text-center p-3 bg-green-50 rounded-lg">
                      <div className="text-xl font-bold text-green-600">{ltTask.result.success_count}</div>
                      <div className="text-xs text-gray-500">成功</div>
                    </div>
                    <div className="text-center p-3 bg-red-50 rounded-lg">
                      <div className="text-xl font-bold text-red-600">{ltTask.result.failed_count}</div>
                      <div className="text-xs text-gray-500">失败</div>
                    </div>
                    <div className="text-center p-3 bg-green-50 rounded-lg">
                      <div className="text-xl font-bold text-green-600">{ltTask.result.success_rate}%</div>
                      <div className="text-xs text-gray-500">成功率</div>
                    </div>
                  </div>

                  <div className="grid grid-cols-3 gap-3">
                    <div className="text-center p-3 bg-gray-50 rounded-lg">
                      <div className="text-lg font-bold text-indigo-600">{ltTask.result.qps}</div>
                      <div className="text-xs text-gray-500">QPS</div>
                    </div>
                    <div className="text-center p-3 bg-gray-50 rounded-lg">
                      <div className="text-lg font-bold text-gray-900">{ltTask.result.duration}s</div>
                      <div className="text-xs text-gray-500">压测时长</div>
                    </div>
                    <div className="text-center p-3 bg-gray-50 rounded-lg">
                      <div className="text-lg font-bold text-gray-900">{ltTask.result.status_codes ? Object.keys(ltTask.result.status_codes).length : 0}</div>
                      <div className="text-xs text-gray-500">状态码种类</div>
                    </div>
                  </div>

                  <div>
                    <div className="text-xs font-medium text-gray-500 mb-2">延迟分布（ms）</div>
                    <div className="grid grid-cols-6 gap-2">
                      {[
                        ['最小', ltTask.result.latency.min],
                        ['平均', ltTask.result.latency.avg],
                        ['中位', ltTask.result.latency.median],
                        ['P95', ltTask.result.latency.p95],
                        ['P99', ltTask.result.latency.p99],
                        ['最大', ltTask.result.latency.max],
                      ].map(([label, value]) => (
                        <div key={label as string} className="text-center p-2 bg-gray-50 rounded-lg">
                          <div className="text-sm font-bold text-gray-900">{value}</div>
                          <div className="text-[10px] text-gray-500">{label}</div>
                        </div>
                      ))}
                    </div>
                  </div>

                  {ltTask.result.status_codes && Object.keys(ltTask.result.status_codes).length > 0 && (
                    <div>
                      <div className="text-xs font-medium text-gray-500 mb-2">状态码分布</div>
                      <div className="flex flex-wrap gap-2">
                        {Object.entries(ltTask.result.status_codes).map(([code, count]) => (
                          <span
                            key={code}
                            className={`px-3 py-1.5 rounded-full text-xs font-medium ${
                              code.startsWith('2') ? 'bg-green-100 text-green-700' :
                              code.startsWith('4') ? 'bg-amber-100 text-amber-700' :
                              code.startsWith('5') ? 'bg-red-100 text-red-700' :
                              'bg-gray-100 text-gray-600'
                            }`}
                          >
                            {code}: {String(count)}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}

                  {ltTask.result.report_file && (
                    <button
                      onClick={() => navigate(`/reports/view/${ltTask.result.report_file}`)}
                      className="w-full px-4 py-2.5 bg-indigo-600 text-white rounded-lg text-sm font-medium hover:bg-indigo-700 transition-colors flex items-center justify-center gap-2"
                    >
                      <FileBarChart2 className="w-4 h-4" />
                      查看压测报告
                    </button>
                  )}
                </div>
              )}

              {/* 失败提示 */}
              {!ltRunning && ltTask?.status === 'failed' && (
                <div className="bg-red-50 text-red-700 rounded-lg p-4 text-sm">
                  <p className="font-medium mb-1">压测失败</p>
                  <p>{ltTask.error || '未知错误'}</p>
                </div>
              )}

              <div className="flex items-center justify-end gap-3 mt-6">
                {ltRunning && ltTaskId && (
                  <button
                    onClick={cancelLoadTest}
                    className="px-4 py-2 rounded-lg border border-red-200 text-red-600 text-sm hover:bg-red-50 flex items-center gap-2"
                  >
                    <XCircle className="w-4 h-4" />
                    取消压测
                  </button>
                )}
                <button
                  onClick={() => setShowLoadTest(false)}
                  disabled={ltRunning}
                  className="px-4 py-2 rounded-lg border border-gray-200 text-gray-600 text-sm hover:bg-gray-50 disabled:opacity-50"
                >
                  关闭
                </button>
                {!ltRunning && ltTask?.status !== 'completed' && (
                  <button
                    onClick={startLoadTest}
                    disabled={ltRunning}
                    className="px-5 py-2 bg-amber-500 text-white rounded-lg text-sm font-medium hover:bg-amber-600 disabled:opacity-50 transition-colors flex items-center gap-2"
                  >
                    <Activity className="w-4 h-4" />
                    启动压测
                  </button>
                )}
              </div>
            </div>
          </div>
        </div>
      )}

      {/* 筛选 */}
      <div className="flex items-center gap-3 mb-4 flex-wrap">
        <Filter className="w-4 h-4 text-gray-400" />
        {['', 'completed', 'failed', 'running', 'pending'].map((s) => (
          <button
            key={s}
            onClick={() => setFilterStatus(s)}
            className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-colors ${
              filterStatus === s
                ? 'bg-indigo-100 text-indigo-700'
                : 'bg-gray-100 text-gray-500 hover:bg-gray-200'
            }`}
          >
            {s === '' ? '全部' : s === 'completed' ? '通过' : s === 'failed' ? '失败' : s === 'running' ? '执行中' : '等待中'}
          </button>
        ))}
        <div className="flex items-center gap-2 ml-auto">
          <Folder className="w-4 h-4 text-gray-400" />
          <select
            value={historyDir}
            onChange={(e) => { setHistoryDir(e.target.value); setHistoryFile(''); }}
            className="px-3 py-2 rounded-lg border border-gray-200 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
            title="按项目目录查询执行记录"
          >
            <option value="">全部目录</option>
            {directories.map((d) => (
              <option key={d} value={d}>{d}</option>
            ))}
          </select>
        </div>
        <div className="flex items-center gap-2">
          <FileText className="w-4 h-4 text-gray-400" />
          <select
            value={historyFile}
            onChange={(e) => setHistoryFile(e.target.value)}
            className="px-3 py-2 rounded-lg border border-gray-200 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
            title="按 yaml 文件筛选执行记录"
          >
            <option value="">全部文件</option>
            {historyFiles.map((f) => (
              <option key={f} value={f}>{f}</option>
            ))}
          </select>
        </div>
      </div>

      {/* 执行历史 */}
      {loading ? (
        <div className="flex justify-center py-12">
          <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-indigo-600" />
        </div>
      ) : records.length === 0 ? (
        <div className="text-center py-20 text-gray-400">
          <Clock className="w-12 h-12 mx-auto mb-3 opacity-50" />
          <p>暂无执行记录</p>
        </div>
      ) : (
        <div className="space-y-3">
          {records.map((r) => (
            <div key={r.id} className="bg-white rounded-xl border border-gray-200 overflow-hidden">
              <div
                className="px-6 py-4 flex items-center justify-between cursor-pointer hover:bg-gray-50 transition-colors"
                onClick={() => setExpandedId(expandedId === r.id ? null : r.id)}
              >
                <div className="flex items-center gap-4">
                  {r.status === 'completed' ? (
                    <CheckCircle2 className="w-5 h-5 text-green-500" />
                  ) : r.status === 'failed' ? (
                    <XCircle className="w-5 h-5 text-red-500" />
                  ) : (
                    <Clock className="w-5 h-5 text-gray-400" />
                  )}
                  <div>
                    <div className="text-sm font-medium text-gray-900">{r.case_file}</div>
                    <div className="text-xs text-gray-400 mt-0.5">
                      ID: {r.id} | {r.started_at ? new Date(r.started_at).toLocaleString('zh-CN') : '-'}
                    </div>
                  </div>
                </div>
                <div className="flex items-center gap-4">
                  <span className="text-xs text-gray-400">{durationStr(r)}</span>
                  {statusBadge(r.status)}
                  {['pending', 'running'].includes(r.status) && r.progress && (
                    <span className="text-xs text-blue-600">
                      {r.progress.completed || 0}/{r.progress.total || 0}
                    </span>
                  )}
                  {r.result && (
                    <span className="text-xs text-gray-500">
                      {r.result.passed}/{r.result.total}
                    </span>
                  )}
                  {r.status === 'completed' && r.result && (
                    <button
                      onClick={(e) => { e.stopPropagation(); generateReport(r.id); }}
                      disabled={generatingId === r.id}
                      className="px-3 py-1.5 bg-indigo-600 text-white rounded-lg text-xs font-medium hover:bg-indigo-700 disabled:opacity-50 transition-colors flex items-center gap-1.5"
                      title="从该执行记录生成报告"
                    >
                      <FileBarChart2 className="w-3.5 h-3.5" />
                      {generatingId === r.id ? '生成中...' : '生成报告'}
                    </button>
                  )}
                  {['failed', 'cancelled'].includes(r.status) && (
                    <button
                      onClick={(e) => { e.stopPropagation(); retryExecution(r.id); }}
                      disabled={retryingId === r.id}
                      className="px-3 py-1.5 bg-amber-500 text-white rounded-lg text-xs font-medium hover:bg-amber-600 disabled:opacity-50"
                    >
                      {retryingId === r.id ? '重试中...' : '重新执行'}
                    </button>
                  )}
                  {['pending', 'running'].includes(r.status) && (
                    <button
                      onClick={(e) => { e.stopPropagation(); cancelExecution(r.id); }}
                      className="px-3 py-1.5 border border-red-200 text-red-600 rounded-lg text-xs font-medium hover:bg-red-50"
                    >
                      取消
                    </button>
                  )}
                </div>
              </div>

              {expandedId === r.id && r.result && (
                <div className="px-6 pb-4 border-t border-gray-100 pt-4">
                  <div className="grid grid-cols-4 gap-4 mb-4">
                    <div className="text-center p-3 bg-gray-50 rounded-lg">
                      <div className="text-lg font-bold text-gray-900">{r.result.total}</div>
                      <div className="text-xs text-gray-500">总用例</div>
                    </div>
                    <div className="text-center p-3 bg-green-50 rounded-lg">
                      <div className="text-lg font-bold text-green-600">{r.result.passed}</div>
                      <div className="text-xs text-gray-500">通过</div>
                    </div>
                    <div className="text-center p-3 bg-red-50 rounded-lg">
                      <div className="text-lg font-bold text-red-600">{r.result.failed}</div>
                      <div className="text-xs text-gray-500">失败</div>
                    </div>
                    <div className="text-center p-3 bg-indigo-50 rounded-lg">
                      <div className="text-lg font-bold text-indigo-600">{r.result.pass_rate}%</div>
                      <div className="text-xs text-gray-500">通过率</div>
                    </div>
                  </div>
                  {r.result.cases?.map((c: any, i: number) => (
                    <div key={i} className="border border-gray-100 rounded-lg p-3 mb-2">
                      <div className="text-sm font-medium mb-2 flex items-center gap-2">
                        {c.success ? <CheckCircle2 className="w-4 h-4 text-green-500" /> : <XCircle className="w-4 h-4 text-red-500" />}
                        {c.case_name}
                        <span className="text-xs text-gray-400">({c.total_time?.toFixed(0)}ms)</span>
                      </div>
                      {c.step_results?.map((s: any, j: number) => (
                        <div key={j} className={`text-xs p-2 rounded mb-1 flex items-center justify-between ${s.success ? 'bg-green-50' : 'bg-red-50'}`}>
                          <span>{s.step_name}</span>
                          <span className="text-gray-500">{s.status_code} | {s.response_time}ms</span>
                        </div>
                      ))}
                    </div>
                  ))}
                  {r.error && (
                    <div className="bg-red-50 text-red-700 rounded-lg p-3 text-sm">{r.error}</div>
                  )}
                </div>
              )}
            </div>
          ))}
          <div className="flex items-center justify-between py-3 text-sm text-gray-500">
            <span>共 {historyTotal} 条</span>
            <div className="flex items-center gap-2">
              <button
                disabled={historyPage <= 1}
                onClick={() => setHistoryPage((page) => Math.max(1, page - 1))}
                className="px-3 py-1.5 border border-gray-200 rounded-lg disabled:opacity-40"
              >
                上一页
              </button>
              <span>第 {historyPage} 页</span>
              <button
                disabled={historyPage * historyPageSize >= historyTotal}
                onClick={() => setHistoryPage((page) => page + 1)}
                className="px-3 py-1.5 border border-gray-200 rounded-lg disabled:opacity-40"
              >
                下一页
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
