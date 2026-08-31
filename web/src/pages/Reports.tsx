import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  BarChart3,
  Download,
  Eye,
  Trash2,
  FileText,
  CheckCircle2,
  XCircle,
  TrendingUp,
} from 'lucide-react';
import { reportsApi, executionApi } from '../api/client';
import { LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer } from 'recharts';

interface ReportItem {
  file: string;
  size: number;
  modified: number;
  kind?: string;
}

interface TrendPoint {
  date: string;
  executions: number;
  requests: number;
  failed: number;
  success_rate: number;
}

interface Summary {
  total_executions: number;
  completed: number;
  failed: number;
  total_cases: number;
  passed_cases: number;
  failed_cases: number;
  pass_rate: number;
}

interface ReportAnalysis {
  file: string;
  supported: boolean;
  summary: {
    total_requests?: number;
    success_count?: number;
    failed_count?: number;
    success_rate?: number;
    qps?: number;
    latency?: { avg?: number; p95?: number; p99?: number };
  };
  failed_requests: { name: string; count: number }[];
  slow_requests: { name: string; latency: number; status_code?: number; success: boolean }[];
}

export default function Reports() {
  const navigate = useNavigate();
  const [reports, setReports] = useState<ReportItem[]>([]);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [loading, setLoading] = useState(true);
  const [executions, setExecutions] = useState<any[]>([]);
  const [generating, setGenerating] = useState<string | null>(null);
  const [keyword, setKeyword] = useState('');
  const [kind, setKind] = useState('');
  const [status, setStatus] = useState('');
  const [analysis, setAnalysis] = useState<ReportAnalysis | null>(null);
  const [analysisLoading, setAnalysisLoading] = useState(false);
  const [reportPage, setReportPage] = useState(1);
  const [reportTotal, setReportTotal] = useState(0);
  const [trend, setTrend] = useState<TrendPoint[]>([]);
  const reportPageSize = 20;

  const downloadReport = async (fileName: string) => {
    try {
      const response = await reportsApi.download(fileName);
      const url = URL.createObjectURL(response.data);
      const link = document.createElement('a');
      link.href = url;
      link.download = fileName.split('/').pop() || 'report.html';
      link.click();
      URL.revokeObjectURL(url);
    } catch {
      alert('报告下载失败，请重试');
    }
  };

  const loadData = () => {
    setLoading(true);
    Promise.all([
      reportsApi.list({ page: reportPage, page_size: reportPageSize, keyword: keyword || undefined, kind: kind || undefined, status: status || undefined }),
      reportsApi.summary(),
      executionApi.history({ limit: 20 }),
      reportsApi.trend(30),
    ]).then(([reportsRes, summaryRes, execRes, trendRes]) => {
      setReports(reportsRes.data.reports || []);
      setReportTotal(reportsRes.data.total || 0);
      setSummary(summaryRes.data);
      setExecutions(execRes.data.records || []);
      setTrend(trendRes.data.points || []);
      setLoading(false);
    }).catch(() => setLoading(false));
  };

  useEffect(() => { setReportPage(1); }, [keyword, kind, status]);
  useEffect(() => { loadData(); }, [keyword, kind, status, reportPage]);

  const inspectReport = async (fileName: string) => {
    setAnalysisLoading(true);
    try {
      const response = await reportsApi.analysis(fileName);
      setAnalysis(response.data);
    } catch {
      setAnalysis(null);
    } finally {
      setAnalysisLoading(false);
    }
  };

  const exportAnalysis = async (fileName: string, format: 'json' | 'csv') => {
    try {
      const response = await reportsApi.export(fileName, format);
      const url = URL.createObjectURL(response.data);
      const link = document.createElement('a');
      link.href = url;
      link.download = `report-analysis.${format}`;
      link.click();
      URL.revokeObjectURL(url);
    } catch {
      alert('分析数据导出失败，请重试');
    }
  };

  const generateReport = (execId: string) => {
    setGenerating(execId);
    reportsApi.generate(execId).then((res) => {
      setGenerating(null);
      navigate(`/reports/view/${res.data.file}`);
    }).catch(() => setGenerating(null));
  };

  const deleteReport = (fileName: string) => {
    if (!confirm(`确定删除报告 ${fileName}？`)) return;
    reportsApi.delete(fileName).then(() => loadData());
  };

  const formatSize = (bytes: number) => {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center h-full">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-indigo-600" />
      </div>
    );
  }

  return (
    <div className="p-8">
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-gray-900">测试报告</h1>
        <p className="text-gray-500 mt-1">查看测试执行报告和统计数据</p>
      </div>

      {/* 统计概览 */}
      {summary && (
        <div className="grid grid-cols-1 md:grid-cols-4 gap-4 mb-8">
          <div className="bg-white rounded-xl border border-gray-200 p-5">
            <div className="flex items-center gap-3">
              <div className="p-2 bg-blue-50 rounded-lg"><BarChart3 className="w-5 h-5 text-blue-600" /></div>
              <div>
                <div className="text-xl font-bold">{summary.total_executions}</div>
                <div className="text-xs text-gray-500">总执行次数</div>
              </div>
            </div>
          </div>
          <div className="bg-white rounded-xl border border-gray-200 p-5">
            <div className="flex items-center gap-3">
              <div className="p-2 bg-green-50 rounded-lg"><CheckCircle2 className="w-5 h-5 text-green-600" /></div>
              <div>
                <div className="text-xl font-bold text-green-600">{summary.passed_cases}</div>
                <div className="text-xs text-gray-500">通过用例</div>
              </div>
            </div>
          </div>
          <div className="bg-white rounded-xl border border-gray-200 p-5">
            <div className="flex items-center gap-3">
              <div className="p-2 bg-red-50 rounded-lg"><XCircle className="w-5 h-5 text-red-600" /></div>
              <div>
                <div className="text-xl font-bold text-red-600">{summary.failed_cases}</div>
                <div className="text-xs text-gray-500">失败用例</div>
              </div>
            </div>
          </div>
          <div className="bg-white rounded-xl border border-gray-200 p-5">
            <div className="flex items-center gap-3">
              <div className="p-2 bg-indigo-50 rounded-lg"><TrendingUp className="w-5 h-5 text-indigo-600" /></div>
              <div>
                <div className="text-xl font-bold text-indigo-600">{summary.pass_rate}%</div>
                <div className="text-xs text-gray-500">通过率</div>
              </div>
            </div>
          </div>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-3 mb-6">
        <input
          value={keyword}
          onChange={(event) => setKeyword(event.target.value)}
          placeholder="搜索报告文件名"
          className="px-3 py-2 border border-gray-200 rounded-lg text-sm"
        />
        <select value={kind} onChange={(event) => setKind(event.target.value)} className="px-3 py-2 border border-gray-200 rounded-lg text-sm">
          <option value="">全部类型</option>
          <option value="execution">普通执行</option>
          <option value="load_test">压测报告</option>
        </select>
        <select value={status} onChange={(event) => setStatus(event.target.value)} className="px-3 py-2 border border-gray-200 rounded-lg text-sm">
          <option value="">全部结果</option>
          <option value="passed">通过</option>
          <option value="failed">失败</option>
        </select>
        <button
          onClick={() => { setKeyword(''); setKind(''); setStatus(''); setAnalysis(null); }}
          className="px-3 py-2 border border-gray-200 rounded-lg text-sm text-gray-600 hover:bg-gray-50"
        >
          清空筛选
        </button>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-8">
        {/* 报告列表 */}
        <div className="bg-white rounded-xl border border-gray-200">
          <div className="px-6 py-4 border-b border-gray-200">
            <h2 className="font-semibold text-gray-900 flex items-center gap-2">
              <FileText className="w-5 h-5 text-gray-400" />
              HTML 报告
            </h2>
          </div>
          <div className="divide-y divide-gray-100 max-h-96 overflow-auto">
            {reports.length === 0 ? (
              <div className="p-8 text-center text-gray-400">暂无报告</div>
            ) : (
              reports.map((r) => (
                <div key={r.file} className="px-6 py-3 flex items-center justify-between hover:bg-gray-50">
                  <div className="min-w-0">
                    <button
                      onClick={() => navigate(`/reports/view/${r.file}`)}
                      className="text-sm font-medium text-gray-900 hover:text-indigo-600 hover:underline truncate text-left max-w-full"
                      title={`查看报告 ${r.file}`}
                    >
                      {r.file}
                    </button>
                    <div className="text-xs text-gray-400 mt-0.5">
                      {formatSize(r.size)} | {new Date(r.modified * 1000).toLocaleString('zh-CN')}
                    </div>
                  </div>
                  <div className="flex gap-2">
                    <button
                      onClick={() => navigate(`/reports/view/${r.file}`)}
                      title="查看报告"
                      className="p-1.5 rounded-lg hover:bg-gray-100 text-gray-400 hover:text-gray-600"
                    >
                      <Eye className="w-4 h-4" />
                    </button>
                    <button
                      onClick={() => inspectReport(r.file)}
                      title="分析报告"
                      className="px-2 py-1 rounded-lg text-xs text-indigo-600 hover:bg-indigo-50"
                    >
                      分析
                    </button>
                    <button
                      onClick={() => downloadReport(r.file)}
                      title="下载报告"
                      className="p-1.5 rounded-lg hover:bg-gray-100 text-gray-400 hover:text-gray-600"
                    >
                      <Download className="w-4 h-4" />
                    </button>
                    <button
                      onClick={() => deleteReport(r.file)}
                      className="p-1.5 rounded-lg hover:bg-red-50 text-gray-400 hover:text-red-600"
                    >
                      <Trash2 className="w-4 h-4" />
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>
          <div className="flex items-center justify-between px-6 py-3 text-sm text-gray-500 border-t border-gray-100">
            <span>共 {reportTotal} 条</span>
            <div className="flex items-center gap-2">
              <button
                disabled={reportPage <= 1}
                onClick={() => setReportPage((page) => Math.max(1, page - 1))}
                className="px-3 py-1.5 border border-gray-200 rounded-lg disabled:opacity-40"
              >
                上一页
              </button>
              <span>第 {reportPage} 页</span>
              <button
                disabled={reportPage * reportPageSize >= reportTotal}
                onClick={() => setReportPage((page) => page + 1)}
                className="px-3 py-1.5 border border-gray-200 rounded-lg disabled:opacity-40"
              >
                下一页
              </button>
            </div>
          </div>
        </div>

        {/* 从执行记录生成报告 */}
        <div className="bg-white rounded-xl border border-gray-200">
          <div className="px-6 py-4 border-b border-gray-200">
            <h2 className="font-semibold text-gray-900">从执行记录生成报告</h2>
          </div>
          <div className="divide-y divide-gray-100 max-h-96 overflow-auto">
            {executions.filter((e) => e.result).length === 0 ? (
              <div className="p-8 text-center text-gray-400">暂无可生成报告的执行记录</div>
            ) : (
              executions.filter((e) => e.result).map((e) => (
                <div key={e.id} className="px-6 py-3 flex items-center justify-between hover:bg-gray-50">
                  <div>
                    <div className="text-sm font-medium text-gray-900">{e.case_file}</div>
                    <div className="text-xs text-gray-400 mt-0.5">
                      ID: {e.id} | {e.started_at ? new Date(e.started_at).toLocaleString('zh-CN') : '-'}
                    </div>
                  </div>
                  <button
                    onClick={() => generateReport(e.id)}
                    disabled={generating === e.id}
                    className="px-3 py-1.5 bg-indigo-600 text-white rounded-lg text-xs font-medium hover:bg-indigo-700 disabled:opacity-50 transition-colors"
                  >
                    {generating === e.id ? '生成中...' : '生成报告'}
                  </button>
                </div>
              ))
            )}
          </div>
        </div>
      </div>

      <div className="mt-6 bg-white rounded-xl border border-gray-200 p-6">
        <div className="flex items-center justify-between mb-4">
          <h2 className="font-semibold text-gray-900">报告趋势（近 30 天）</h2>
          <TrendingUp className="w-5 h-5 text-indigo-500" />
        </div>
        <div className="h-64">
          {trend.length === 0 ? (
            <div className="h-full flex items-center justify-center text-sm text-gray-400">暂无趋势数据</div>
          ) : (
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={trend}>
                <CartesianGrid strokeDasharray="3 3" />
                <XAxis dataKey="date" />
                <YAxis domain={[0, 100]} />
                <Tooltip />
                <Line type="monotone" dataKey="success_rate" name="成功率 %" stroke="#4f46e5" strokeWidth={2} />
              </LineChart>
            </ResponsiveContainer>
          )}
        </div>
      </div>

      {analysisLoading && (
        <div className="mt-6 rounded-xl border border-gray-200 bg-white p-6 text-sm text-gray-500">
          正在分析报告...
        </div>
      )}
      {analysis && !analysisLoading && (
        <div className="mt-6 rounded-xl border border-gray-200 bg-white p-6">
          <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
            <div>
              <h2 className="font-semibold text-gray-900">报告分析</h2>
              <p className="text-xs text-gray-400 mt-1">{analysis.file}</p>
            </div>
            <div className="flex gap-2">
              <button onClick={() => exportAnalysis(analysis.file, 'json')} className="px-3 py-1.5 rounded-lg border border-gray-200 text-xs hover:bg-gray-50">
                导出 JSON
              </button>
              <button onClick={() => exportAnalysis(analysis.file, 'csv')} className="px-3 py-1.5 rounded-lg border border-gray-200 text-xs hover:bg-gray-50">
                导出 CSV
              </button>
            </div>
          </div>
          {!analysis.supported ? (
            <div className="text-sm text-gray-500">该报告暂不支持结构化分析。</div>
          ) : (
            <>
              <div className="grid grid-cols-2 md:grid-cols-6 gap-3 mb-6">
                {[
                  ['请求数', analysis.summary.total_requests],
                  ['成功数', analysis.summary.success_count],
                  ['失败数', analysis.summary.failed_count],
                  ['成功率', `${analysis.summary.success_rate ?? 0}%`],
                  ['P95', analysis.summary.latency?.p95 ?? '-'],
                  ['P99', analysis.summary.latency?.p99 ?? '-'],
                ].map(([label, value]) => (
                  <div key={String(label)} className="rounded-lg bg-gray-50 p-3 text-center">
                    <div className="text-lg font-bold text-gray-900">{value}</div>
                    <div className="text-xs text-gray-500">{label}</div>
                  </div>
                ))}
              </div>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
                <div>
                  <h3 className="text-sm font-semibold text-gray-700 mb-2">失败请求聚合</h3>
                  {analysis.failed_requests.length === 0 ? (
                    <div className="text-xs text-gray-400">暂无失败请求</div>
                  ) : analysis.failed_requests.map((item) => (
                    <div key={item.name} className="flex justify-between text-sm py-2 border-b border-gray-100">
                      <span className="truncate mr-3">{item.name}</span>
                      <span className="text-red-600">{item.count}</span>
                    </div>
                  ))}
                </div>
                <div>
                  <h3 className="text-sm font-semibold text-gray-700 mb-2">慢请求 Top 10</h3>
                  {analysis.slow_requests.length === 0 ? (
                    <div className="text-xs text-gray-400">暂无请求数据</div>
                  ) : analysis.slow_requests.map((item, index) => (
                    <div key={`${item.name}-${index}`} className="flex justify-between text-sm py-2 border-b border-gray-100">
                      <span className="truncate mr-3">{item.name}</span>
                      <span className="text-amber-600">{item.latency} ms</span>
                    </div>
                  ))}
                </div>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}
