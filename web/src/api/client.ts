import axios from 'axios';

const api = axios.create({
  baseURL: '/api/v1',
  timeout: 30000,
  headers: { 'Content-Type': 'application/json' },
});

// 请求拦截：自动携带登录 Token
api.interceptors.request.use((config) => {
  const token = localStorage.getItem('smartapi_token');
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

// 响应拦截：401 未登录/过期 → 清理本地会话并跳转登录页
api.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error.response?.status === 401) {
      localStorage.removeItem('smartapi_token');
      localStorage.removeItem('smartapi_user');
      if (window.location.pathname !== '/login') {
        window.location.href = '/login';
      }
    }
    return Promise.reject(error);
  },
);

// 认证与用户管理
export const authApi = {
  login: (username: string, password: string) =>
    api.post('/auth/login', { username, password }),
  logout: () => api.post('/auth/logout'),
  me: () => api.get('/auth/me'),
  changePassword: (data: { old_password: string; new_password: string }) =>
    api.put('/auth/password', data),
  users: () => api.get('/auth/users'),
  createUser: (data: { username: string; password: string; role: string }) =>
    api.post('/auth/users', data),
  updateUser: (username: string, data: { role?: string; password?: string }) =>
    api.put(`/auth/users/${username}`, data),
  deleteUser: (username: string) => api.delete(`/auth/users/${username}`),
  roles: () => api.get('/auth/roles'),
  createRole: (data: { code: string; name: string; permissions: string[] }) =>
    api.post('/auth/roles', data),
  updateRole: (code: string, data: { name?: string; permissions?: string[] }) =>
    api.put(`/auth/roles/${code}`, data),
  deleteRole: (code: string) => api.delete(`/auth/roles/${code}`),
};

// 用例管理
export const casesApi = {
  list: (params?: { tags?: string; priority?: string; directory?: string; filename?: string }) =>
    api.get('/cases', { params }),
  directories: () => api.get('/cases/directories'),
  tree: () => api.get('/cases/tree'),
  createFolder: (path: string) => api.post('/cases/folder', { path }),
  get: (filePath: string) => api.get(`/cases/${filePath}`),
  create: (data: { filename: string; content: string }) =>
    api.post('/cases', data),
  update: (filePath: string, content: string) =>
    api.put(`/cases/${filePath}`, { content }),
  delete: (filePath: string) => api.delete(`/cases/${filePath}`),
  validate: (content: string) => api.post('/cases/validate', { content }),
};

// 环境管理
export const environmentsApi = {
  list: () => api.get('/environments'),
  get: (name: string) => api.get(`/environments/${name}`),
  create: (data: { name: string; base_url: string; variables?: Record<string, unknown> }) =>
    api.post('/environments', data),
  update: (name: string, data: { content?: string; base_url?: string; variables?: Record<string, unknown>; headers?: Record<string, unknown> }) =>
    api.put(`/environments/${name}`, data),
  delete: (name: string) => api.delete(`/environments/${name}`),
};

// 执行管理
export const executionApi = {
  run: (data: { file: string; environment?: string; base_url?: string; variables?: Record<string, string> }) =>
    api.post('/execution/run', data),
  runSync: (data: { file: string; environment?: string; base_url?: string }) =>
    api.post('/execution/run-sync', data),
  batch: (data: { files?: string[]; directory?: string; environment?: string }) =>
    api.post('/execution/batch', data),
  status: (executionId: string) => api.get(`/execution/status/${executionId}`),
  cancel: (executionId: string) => api.post(`/execution/cancel/${executionId}`),
  retry: (executionId: string) => api.post(`/execution/retry/${executionId}`),
  history: (params?: { limit?: number; page?: number; page_size?: number; status?: string; file?: string; directory?: string }) =>
    api.get('/execution/history', { params }),
  loadTest: (data: {
    file: string;
    environment?: string;
    base_url?: string;
    concurrency?: number;
    duration?: number;
    total_requests?: number;
    rps?: number;
    ramp_up?: number;
    timeout?: number;
  }) => api.post('/execution/load-test', data),
  loadTestStatus: (taskId: string) => api.get(`/execution/load-test/${taskId}`),
  cancelLoadTest: (taskId: string) => api.post(`/execution/load-test/${taskId}/cancel`),
};

// 报告管理
export const reportsApi = {
  list: (params?: { page?: number; page_size?: number; keyword?: string; kind?: string; status?: string }) =>
    api.get('/reports', { params }),
  trend: (days = 30) => api.get('/reports/trend', { params: { days } }),
  summary: () => api.get('/reports/summary'),
  analysis: (fileName: string) => api.get('/reports/analysis', { params: { file_name: fileName } }),
  export: (fileName: string, format: 'json' | 'csv') =>
    api.get(`/reports/export/${fileName}`, { params: { format }, responseType: 'blob' }),
  generate: (executionId: string) => api.post(`/reports/generate/${executionId}`),
  delete: (fileName: string) => api.delete(`/reports/${fileName}`),
  download: (fileName: string) =>
    api.get(`/reports/download/${fileName}`, { responseType: 'blob' }),
};

// Mock 管理
export const mockApi = {
  configs: () => api.get('/mock/configs'),
  getConfig: (fileName: string) => api.get(`/mock/configs/${fileName}`),
  dataTypes: () => api.get('/mock/data-factory/types'),
};

// 操作日志
export const logsApi = {
  list: (params?: { page?: number; page_size?: number; action?: string; status?: number; keyword?: string }) =>
    api.get('/logs', { params }),
  stats: () => api.get('/logs/stats'),
  clear: () => api.delete('/logs'),
};

// 健康检查
export const healthApi = {
  check: () => api.get('/health'),
};

// 文档（操作手册等）
export const docsApi = {
  list: () => api.get('/docs'),
  get: (filename: string) => api.get(`/docs/${encodeURIComponent(filename)}`),
};

export default api;
