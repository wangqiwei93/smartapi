import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { Plus, RefreshCw, ShieldCheck, Trash2 } from 'lucide-react';
import { authApi } from '../api/client';

interface RoleItem {
  code: string;
  name: string;
  permissions: string[];
  built_in: boolean;
}

const PERMISSIONS = [
  ['cases:write', '用例管理'],
  ['environments:write', '环境管理'],
  ['execution:run', '执行测试'],
  ['reports:generate', '生成报告'],
  ['mock:write', 'Mock 管理'],
  ['users:manage', '用户管理'],
  ['roles:manage', '角色管理'],
  ['logs:manage', '日志管理'],
];

export default function Roles() {
  const [roles, setRoles] = useState<RoleItem[]>([]);
  const [form, setForm] = useState({ code: '', name: '', permissions: [] as string[] });
  const [editing, setEditing] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const { data } = await authApi.roles();
      setRoles(data || []);
    } catch (err: any) {
      setError(err?.response?.data?.detail || '角色加载失败');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const reset = () => {
    setEditing(null);
    setForm({ code: '', name: '', permissions: [] });
    setError('');
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError('');
    try {
      if (editing) await authApi.updateRole(editing, { name: form.name, permissions: form.permissions });
      else await authApi.createRole(form);
      setMessage(editing ? '角色已更新，关联用户需要重新登录' : '角色已创建');
      reset();
      load();
    } catch (err: any) {
      setError(err?.response?.data?.detail || '保存失败');
    }
  };

  const remove = async (role: RoleItem) => {
    if (!window.confirm(`确定删除角色 ${role.name} 吗？`)) return;
    try {
      await authApi.deleteRole(role.code);
      setMessage('角色已删除');
      load();
    } catch (err: any) {
      setError(err?.response?.data?.detail || '删除失败');
    }
  };

  return (
    <div className="p-6 max-w-6xl mx-auto">
      <div className="flex items-center justify-between mb-6">
        <div>
          <h1 className="text-xl font-bold text-gray-900 flex items-center gap-2"><ShieldCheck className="w-5 h-5 text-indigo-600" />角色管理</h1>
          <p className="text-sm text-gray-500 mt-1">配置角色权限并控制平台功能访问范围</p>
        </div>
        <button onClick={() => { reset(); setMessage(''); }} className="px-3 py-2 bg-indigo-600 text-white text-sm rounded-lg flex items-center gap-1.5"><Plus className="w-4 h-4" />新建角色</button>
      </div>
      {(message || error) && <div className={`mb-4 px-3 py-2 rounded-lg text-sm ${error ? 'bg-red-50 text-red-700' : 'bg-emerald-50 text-emerald-700'}`}>{error || message}</div>}

      <div className="grid grid-cols-1 lg:grid-cols-[1fr_360px] gap-5">
        <div className="bg-white rounded-xl border border-gray-200 overflow-hidden">
          <table className="w-full text-sm">
            <thead className="bg-gray-50 text-left text-xs text-gray-500"><tr><th className="px-4 py-3">角色</th><th className="px-4 py-3">权限</th><th className="px-4 py-3 text-right">操作</th></tr></thead>
            <tbody>{loading ? <tr><td colSpan={3} className="p-8 text-center text-gray-400"><RefreshCw className="w-4 h-4 animate-spin inline" /></td></tr> : roles.map((role) => <tr key={role.code} className="border-t border-gray-100">
              <td className="px-4 py-3"><div className="font-medium text-gray-900">{role.name}</div><div className="text-xs text-gray-400">{role.code}{role.built_in ? ' · 内置' : ''}</div></td>
              <td className="px-4 py-3 text-xs text-gray-600">{role.permissions.includes('*') ? '全部权限' : role.permissions.join(', ') || '只读'}</td>
              <td className="px-4 py-3 text-right"><button title="编辑角色" onClick={() => { setEditing(role.code); setForm({ code: role.code, name: role.name, permissions: role.permissions }); }} className="text-indigo-600 mr-3">编辑</button>{!role.built_in && <button title="删除角色" onClick={() => remove(role)} className="text-red-500"><Trash2 className="w-4 h-4 inline" /></button>}</td>
            </tr>)}</tbody>
          </table>
        </div>

        <form onSubmit={submit} className="bg-white rounded-xl border border-gray-200 p-5 space-y-4">
          <h2 className="font-semibold text-gray-900">{editing ? '编辑角色' : '新建角色'}</h2>
          <input required disabled={!!editing} value={form.code} onChange={(e) => setForm({ ...form, code: e.target.value })} placeholder="角色编码" className="w-full px-3 py-2 border border-gray-200 rounded-lg text-sm disabled:bg-gray-50" />
          <input required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="角色名称" className="w-full px-3 py-2 border border-gray-200 rounded-lg text-sm" />
          <div><div className="text-sm font-medium text-gray-700 mb-2">权限</div><div className="space-y-2">{PERMISSIONS.map(([code, label]) => <label key={code} className="flex items-center gap-2 text-sm text-gray-600"><input type="checkbox" checked={form.permissions.includes(code)} onChange={(e) => setForm({ ...form, permissions: e.target.checked ? [...form.permissions, code] : form.permissions.filter((p) => p !== code) })} />{label}<span className="text-xs text-gray-400">{code}</span></label>)}</div></div>
          <div className="flex justify-end gap-2"><button type="button" onClick={reset} className="px-3 py-2 border border-gray-200 rounded-lg text-sm">清空</button><button type="submit" className="px-3 py-2 bg-indigo-600 text-white rounded-lg text-sm">保存</button></div>
        </form>
      </div>
    </div>
  );
}
