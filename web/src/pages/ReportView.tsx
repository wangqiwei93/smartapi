import { useEffect, useState } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { ArrowLeft, ExternalLink, Loader2 } from 'lucide-react';
import api from '../api/client';

function normalizeReportPath(value: string) {
  let normalized = value.replace(/\\/g, '/').replace(/^\/+/, '');
  try {
    normalized = decodeURIComponent(normalized);
  } catch {
    // Keep the original path when a stale URL contains malformed encoding.
  }
  while (normalized.startsWith('api/v1/')) {
    normalized = normalized.slice('api/v1/'.length);
  }
  for (const prefix of ['reports/view/', 'reports/']) {
    if (normalized.startsWith(prefix)) {
      normalized = normalized.slice(prefix.length);
      break;
    }
  }
  return normalized;
}

export default function ReportView() {
  const params = useParams();
  const fileName = normalizeReportPath(params['*'] || '');
  const navigate = useNavigate();
  const src = `/api/v1/reports/view/${fileName.split('/').map(encodeURIComponent).join('/')}`;
  const [reportUrl, setReportUrl] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    let objectUrl = '';
    setError('');
    setReportUrl('');
    api.get(src, { responseType: 'text' })
      .then((response) => {
        objectUrl = URL.createObjectURL(new Blob([response.data], { type: 'text/html' }));
        setReportUrl(objectUrl);
      })
      .catch((err) => {
        setError(err.response?.data?.detail || '报告加载失败，请重新登录后重试');
      });
    return () => {
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [src]);

  const reload = () => window.location.reload();

  return (
    <div className="h-full flex flex-col">
      <div className="flex items-center justify-between px-8 py-4 bg-white border-b border-gray-200">
        <div className="flex items-center gap-4 min-w-0">
          <button
            onClick={() => navigate(-1)}
            className="p-2 rounded-lg hover:bg-gray-100 text-gray-500 hover:text-gray-700 transition-colors"
            title="返回"
          >
            <ArrowLeft className="w-5 h-5" />
          </button>
          <div className="min-w-0">
            <h1 className="text-lg font-bold text-gray-900">测试报告</h1>
            <p className="text-xs text-gray-400 truncate">{fileName}</p>
          </div>
        </div>
        <a
          href={reportUrl || '#'}
          target="_blank"
          rel="noreferrer"
          onClick={(event) => {
            if (!reportUrl) event.preventDefault();
          }}
          className="px-4 py-2 bg-indigo-600 text-white rounded-lg text-sm font-medium hover:bg-indigo-700 transition-colors flex items-center gap-2 shrink-0"
        >
          <ExternalLink className="w-4 h-4" />
          新窗口打开
        </a>
      </div>
      {error ? (
        <div className="flex-1 flex flex-col items-center justify-center gap-3 text-sm text-red-600">
          <div>{error}</div>
          <button
            onClick={reload}
            className="px-3 py-1.5 rounded-lg border border-red-200 text-red-600 hover:bg-red-50"
          >
            重新加载
          </button>
        </div>
      ) : reportUrl ? (
        <iframe src={reportUrl} title="测试报告" className="flex-1 w-full border-0 bg-white" />
      ) : (
        <div className="flex-1 flex items-center justify-center gap-2 text-sm text-gray-500">
          <Loader2 className="w-4 h-4 animate-spin" />
          正在加载报告...
        </div>
      )}
    </div>
  );
}
