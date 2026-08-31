import { useCallback, useEffect, useState } from 'react';
import {
  ScrollText,
  RefreshCw,
  Search,
  Trash2,
  Loader2,
  CheckCircle2,
  XCircle,
  Clock,
} from 'lucide-react';
import { logsApi } from '../api/client';

interface LogItem {
  id: string;
  time: string;
  action: string;
  target: string;
  status: number;
  operator: string;
  detail?: string;
  cost_ms?: number;
}

interface StatsData {
  total: number;
  success: number;
  failed: number;
  actions: Record<string, number>;
}

export default function Logs() {
  const [items, setItems] = useState<LogItem[]>([]);
  const [stats, setStats] = useState<StatsData | null>(null);
  const [loading, setLoading] = useState(false);
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(0);
  const [pageSize] = useState(20);

  const [actionFilter, setActionFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [keyword, setKeyword] = useState('');
  const [searchInput, setSearchInput] = useState('');

  const load = useCallback(() => {
    setLoading(true);
    logsApi.list({
      page,
      page_size: pageSize,
      action: actionFilter || undefined,
      status: statusFilter ? Number(statusFilter) : undefined,
      keyword: keyword || undefined,
    }).then((res) => {
      setItems(res.data.items || []);
      setTotal(res.data.total || 0);
    }).catch(() => setItems([]))
      .finally(() => setLoading(false));
  }, [page, pageSize, actionFilter, statusFilter, keyword]);

  const loadStats = useCallback(() => {
    logsApi.stats().then((res) => setStats(res.data)).catch(() => setStats(null));
  }, []);

  useEffect(() => { load(); }, [load]);
  useEffect(() => { loadStats(); }, [loadStats]);

  // 关键字输入防抖
  const handleSearch = () => {
    setPage(1);
    setKeyword(searchInput.trim());
  };

  const handleClear = () => {
    setSearchInput('');
    setKeyword('');
    setActionFilter('');
    setStatusFilter('');
    setPage(1);
  };

  const handleClearAll = () => {
    if (!window.confirm('确认清空全部操作日志？该操作不可恢复。')) return;
    logsApi.clear().then(() => {
      load();
      loadStats();
    }).catch(() => window.alert('清空失败'));
  };

  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const statusClass = (status: number) =>
    status < 400
      ? 'bg-green-50 text-green-700 ring-green-200'
      : 'bg-red-50 text-red-700 ring-red-200';

  return (
    <div className="p-6 space-y-5">
      {/* 头部 */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <div className="p-2.5 rounded-xl bg-indigo-50 text-indigo-600">
            <ScrollText className="w-6 h-6" />
          </div>
          <div>
            <h1 className="text-xl font-bold text-gray-900">操作日志</h1>
            <p className="text-sm text-gray-500">记录系统中每次页面操作（创建/修改/删除/执行等）</p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={() => { load(); loadStats(); }}
            className="px-3 py-2 rounded-lg text-sm font-medium border border-gray-200 text-gray-600 hover:bg-gray-100 flex items-center gap-1.5"
          >
            <RefreshCw className="w-4 h-4" />
            刷新
          </button>
          <button
            onClick={handleClearAll}
            className="px-3 py-2 rounded-lg text-sm font-medium bg-red-50 text-red-600 hover:bg-red-100 flex items-center gap-1.5"
          >
            <Trash2 className="w-4 h-4" />
            清空
          </button>
        </div>
      </div>

      {/* 统计卡片 */}
      <div className="grid grid-cols-4 gap-4">
        <div className="bg-white rounded-xl border border-gray-200 p-4">
          <div className="text-sm text-gray-500">总操作数</div>
          <div className="text-2xl font-bold text-gray-900 mt-1">{stats?.total ?? '-'}</div>
        </div>
        <div className="bg-white rounded-xl border border-gray-200 p-4">
          <div className="text-sm text-gray-500 flex items-center gap-1">
            <CheckCircle2 className="w-3.5 h-3.5 text-green-500" /> 成功
          </div>
          <div className="text-2xl font-bold text-green-600 mt-1">{stats?.success ?? '-'}</div>
        </div>
        <div className="bg-white rounded-xl border border-gray-200 p-4">
          <div className="text-sm text-gray-500 flex items-center gap-1">
            <XCircle className="w-3.5 h-3.5 text-red-500" /> 失败
          </div>
          <div className="text-2xl font-bold text-red-600 mt-1">{stats?.failed ?? '-'}</div>
        </div>
        <div className="bg-white rounded-xl border border-gray-200 p-4">
          <div className="text-sm text-gray-500 flex items-center gap-1">
            <Clock className="w-3.5 h-3.5 text-indigo-500" /> 最近动作
          </div>
          <div className="text-sm font-medium text-gray-700 mt-1 truncate" title={stats?.actions ? Object.entries(stats.actions).slice(0, 3).map(([k, v]) => `${k}×${v}`).join('、') : ''}>
            {stats?.actions ? Object.entries(stats.actions).slice(0, 3).map(([k, v]) => `${k}×${v}`).join('、') : '-'}
          </div>
        </div>
      </div>

      {/* 筛选区 */}
      <div className="bg-white rounded-xl border border-gray-200 p-4 flex flex-wrap items-center gap-3">
        <div className="flex items-center gap-2 flex-1 min-w-[240px]">
          <div className="relative flex-1 max-w-xs">
            <Search className="w-4 h-4 text-gray-400 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter') handleSearch(); }}
              placeholder="搜索目标/详情/操作人..."
              className="w-full pl-9 pr-3 py-2 rounded-lg border border-gray-200 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
            />
          </div>
          <button
            onClick={handleSearch}
            className="px-3 py-2 rounded-lg text-sm font-medium bg-indigo-600 text-white hover:bg-indigo-700"
          >
            搜索
          </button>
        </div>
        <select
          value={actionFilter}
          onChange={(e) => { setActionFilter(e.target.value); setPage(1); }}
          className="px-3 py-2 rounded-lg border border-gray-200 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
        >
          <option value="">全部动作</option>
          {stats?.actions && Object.keys(stats.actions).map((a) => (
            <option key={a} value={a}>{a}</option>
          ))}
        </select>
        <select
          value={statusFilter}
          onChange={(e) => { setStatusFilter(e.target.value); setPage(1); }}
          className="px-3 py-2 rounded-lg border border-gray-200 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
        >
          <option value="">全部状态</option>
          <option value="200">成功 (2xx/3xx)</option>
          <option value="400">失败 (4xx)</option>
          <option value="500">错误 (5xx)</option>
        </select>
        <button
          onClick={handleClear}
          className="px-3 py-2 rounded-lg text-sm text-gray-500 hover:text-gray-700 hover:bg-gray-100"
        >
          重置
        </button>
      </div>

      {/* 日志表格 */}
      <div className="bg-white rounded-xl border border-gray-200 overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="bg-gray-50 border-b border-gray-200 text-left text-xs text-gray-500 uppercase">
                <th className="px-4 py-3 font-medium">时间</th>
                <th className="px-4 py-3 font-medium">操作人</th>
                <th className="px-4 py-3 font-medium">动作</th>
                <th className="px-4 py-3 font-medium">目标</th>
                <th className="px-4 py-3 font-medium">结果</th>
                <th className="px-4 py-3 font-medium">耗时</th>
                <th className="px-4 py-3 font-medium">详情</th>
              </tr>
            </thead>
            <tbody>
              {loading ? (
                <tr>
                  <td colSpan={7} className="px-4 py-12 text-center">
                    <Loader2 className="w-6 h-6 animate-spin text-indigo-500 mx-auto" />
                  </td>
                </tr>
              ) : items.length === 0 ? (
                <tr>
                  <td colSpan={7} className="px-4 py-12 text-center text-gray-400">
                    暂无操作日志
                  </td>
                </tr>
              ) : (
                items.map((item) => (
                  <tr key={item.id} className="border-b border-gray-100 hover:bg-gray-50">
                    <td className="px-4 py-3 text-gray-600 whitespace-nowrap font-mono text-xs">
                      {item.time}
                    </td>
                    <td className="px-4 py-3 text-gray-600 whitespace-nowrap font-mono text-xs">
                      {item.operator}
                    </td>
                    <td className="px-4 py-3 whitespace-nowrap">
                      <span className="inline-flex items-center px-2 py-0.5 rounded-md bg-indigo-50 text-indigo-700 text-xs font-medium">
                        {item.action}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-gray-700 font-mono text-xs max-w-[200px] truncate" title={item.target}>
                      {item.target}
                    </td>
                    <td className="px-4 py-3">
                      <span className={`inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium ring-1 ring-inset ${statusClass(item.status)}`}>
                        {item.status}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-gray-500 text-xs whitespace-nowrap">
                      {item.cost_ms != null ? `${item.cost_ms} ms` : '-'}
                    </td>
                    <td className="px-4 py-3 text-gray-500 text-xs max-w-[300px] truncate" title={item.detail}>
                      {item.detail || '-'}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
        {/* 分页 */}
        <div className="flex items-center justify-between px-4 py-3 border-t border-gray-200">
          <div className="text-sm text-gray-500">
            共 {total} 条记录
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              disabled={page <= 1}
              className="px-3 py-1.5 rounded-lg text-sm border border-gray-200 text-gray-600 hover:bg-gray-100 disabled:opacity-40 disabled:cursor-not-allowed"
            >
              上一页
            </button>
            <span className="text-sm text-gray-600">
              {page} / {totalPages}
            </span>
            <button
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              disabled={page >= totalPages}
              className="px-3 py-1.5 rounded-lg text-sm border border-gray-200 text-gray-600 hover:bg-gray-100 disabled:opacity-40 disabled:cursor-not-allowed"
            >
              下一页
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
