import { useCallback, useEffect, useState, type FormEvent } from 'react';
import {
  Users as UsersIcon,
  UserPlus,
  RefreshCw,
  Trash2,
  KeyRound,
  Loader2,
  X,
  AlertCircle,
  ShieldCheck,
} from 'lucide-react';
import { authApi } from '../api/client';
import { useAuth } from '../auth';

interface UserItem {
  username: string;
  role: string;
  created_at?: string;
}

interface RoleItem { code: string; name: string; permissions: string[]; built_in: boolean }

const ROLE_STYLES: Record<string, string> = {
  admin: 'bg-indigo-100 text-indigo-700',
  executor: 'bg-emerald-100 text-emerald-700',
  viewer: 'bg-gray-100 text-gray-600',
};

function Modal({
  title,
  onClose,
  children,
}: {
  title: string;
  onClose: () => void;
  children: React.ReactNode;
}) {
  return (
    <div className="fixed inset-0 bg-gray-900/40 flex items-center justify-center z-50 p-4" onClick={onClose}>
      <div
        className="bg-white rounded-xl shadow-xl w-full max-w-md p-6"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between mb-4">
          <h3 className="text-base font-semibold text-gray-900">{title}</h3>
          <button onClick={onClose} className="text-gray-400 hover:text-gray-600">
            <X className="w-5 h-5" />
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}

export default function Users() {
  const { user: me, refreshUser } = useAuth();
  const [items, setItems] = useState<UserItem[]>([]);
  const [roles, setRoles] = useState<RoleItem[]>([]);
  const [loading, setLoading] = useState(false);

  // 模态框状态
  const [showCreate, setShowCreate] = useState(false);
  const [createForm, setCreateForm] = useState({ username: '', password: '', role: 'viewer' });

  const [showResetPwd, setShowResetPwd] = useState<string | null>(null);
  const [resetPwd, setResetPwd] = useState('');

  const [showMyPwd, setShowMyPwd] = useState(false);
  const [myPwdForm, setMyPwdForm] = useState({ old_password: '', new_password: '' });

  const [editRoleUser, setEditRoleUser] = useState<string | null>(null);
  const [editRole, setEditRole] = useState('');

  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const load = useCallback(() => {
    setLoading(true);
    Promise.all([authApi.users(), authApi.roles()])
      .then(([usersRes, rolesRes]) => {
        setItems(usersRes.data || []);
        setRoles(rolesRes.data || []);
      })
      .catch(() => setItems([]))
      .finally(() => setLoading(false));
  }, []);

  const roleLabel = (role: string) => roles.find((item) => item.code === role)?.name || role;

  useEffect(() => {
    load();
  }, [load]);

  const flashNotice = (msg: string) => {
    setNotice(msg);
    setTimeout(() => setNotice(''), 3000);
  };

  const handleCreate = async (e: FormEvent) => {
    e.preventDefault();
    setError('');
    try {
      await authApi.createUser(createForm);
      setShowCreate(false);
      setCreateForm({ username: '', password: '', role: 'viewer' });
      load();
      flashNotice(`用户 ${createForm.username} 已创建`);
    } catch (err: any) {
      setError(err?.response?.data?.detail || '创建失败');
    }
  };

  const handleResetPwd = async (e: FormEvent) => {
    e.preventDefault();
    setError('');
    try {
      await authApi.updateUser(showResetPwd!, { password: resetPwd });
      setShowResetPwd(null);
      setResetPwd('');
      flashNotice(`用户 ${showResetPwd} 密码已重置`);
    } catch (err: any) {
      setError(err?.response?.data?.detail || '重置失败');
    }
  };

  const handleChangeRole = async (username: string) => {
    setError('');
    try {
      await authApi.updateUser(username, { role: editRole });
      setEditRoleUser(null);
      load();
      if (username === me?.username) {
        await refreshUser();
      }
      flashNotice(`用户 ${username} 角色已更新`);
    } catch (err: any) {
      setError(err?.response?.data?.detail || '更新失败');
    }
  };

  const handleDelete = async (username: string) => {
    if (!window.confirm(`确定删除用户 ${username} 吗？`)) return;
    setError('');
    try {
      await authApi.deleteUser(username);
      load();
      flashNotice(`用户 ${username} 已删除`);
    } catch (err: any) {
      setError(err?.response?.data?.detail || '删除失败');
    }
  };

  const handleMyPwd = async (e: FormEvent) => {
    e.preventDefault();
    setError('');
    try {
      const response = await authApi.changePassword(myPwdForm);
      if (response.data.token) {
        localStorage.setItem('smartapi_token', response.data.token);
      }
      setShowMyPwd(false);
      setMyPwdForm({ old_password: '', new_password: '' });
      flashNotice('密码已修改，请使用新密码重新登录');
    } catch (err: any) {
      setError(err?.response?.data?.detail || '修改失败');
    }
  };

  const inputCls =
    'w-full px-3 py-2 border border-gray-200 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:border-transparent';

  return (
    <div className="p-6 max-w-5xl mx-auto">
      <div className="flex items-center justify-between mb-6">
        <div>
          <h1 className="text-xl font-bold text-gray-900 flex items-center gap-2">
            <UsersIcon className="w-5 h-5 text-indigo-600" />
            用户管理
          </h1>
          <p className="text-sm text-gray-500 mt-1">管理平台账号与角色权限</p>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={() => setShowMyPwd(true)}
            className="px-3 py-2 border border-gray-200 text-gray-700 text-sm rounded-lg hover:bg-gray-50 flex items-center gap-1.5"
          >
            <KeyRound className="w-4 h-4" />
            修改密码
          </button>
          <button
            onClick={() => setShowCreate(true)}
            className="px-3 py-2 bg-indigo-600 hover:bg-indigo-700 text-white text-sm rounded-lg flex items-center gap-1.5"
          >
            <UserPlus className="w-4 h-4" />
            新增用户
          </button>
        </div>
      </div>

      {notice && (
        <div className="mb-4 text-sm text-emerald-700 bg-emerald-50 border border-emerald-100 rounded-lg px-3 py-2.5">
          {notice}
        </div>
      )}

      <div className="bg-white rounded-xl border border-gray-200 overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs text-gray-500 border-b border-gray-100 bg-gray-50">
                <th className="px-4 py-3 font-medium">用户名</th>
                <th className="px-4 py-3 font-medium">角色</th>
                <th className="px-4 py-3 font-medium">创建时间</th>
                <th className="px-4 py-3 font-medium text-right">操作</th>
              </tr>
            </thead>
            <tbody>
              {loading && (
                <tr>
                  <td colSpan={4} className="px-4 py-8 text-center text-gray-400">
                    <Loader2 className="w-5 h-5 animate-spin inline-block" />
                  </td>
                </tr>
              )}
              {!loading && items.length === 0 && (
                <tr>
                  <td colSpan={4} className="px-4 py-8 text-center text-gray-400">
                    暂无用户
                  </td>
                </tr>
              )}
              {items.map((u) => (
                <tr key={u.username} className="border-b border-gray-50 hover:bg-gray-50/50">
                  <td className="px-4 py-3 font-medium text-gray-900 flex items-center gap-2">
                    {u.username}
                    {u.username === me?.username && (
                      <span className="text-[10px] bg-gray-100 text-gray-500 px-1.5 py-0.5 rounded-full">
                        当前账号
                      </span>
                    )}
                  </td>
                  <td className="px-4 py-3">
                    {editRoleUser === u.username ? (
                      <div className="flex items-center gap-2">
                        <select
                          value={editRole}
                          onChange={(e) => setEditRole(e.target.value)}
                          className="px-2 py-1 border border-gray-200 rounded-lg text-sm"
                        >
                          {roles.map((r) => (
                            <option key={r.code} value={r.code}>
                              {r.name}
                            </option>
                          ))}
                        </select>
                        <button
                          onClick={() => handleChangeRole(u.username)}
                          className="px-2 py-1 text-xs bg-indigo-600 text-white rounded-md hover:bg-indigo-700"
                        >
                          保存
                        </button>
                        <button
                          onClick={() => setEditRoleUser(null)}
                          className="px-2 py-1 text-xs text-gray-500 hover:text-gray-700"
                        >
                          取消
                        </button>
                      </div>
                    ) : (
                      <span
                        className={`inline-block px-2 py-0.5 rounded-full text-xs font-medium ${
                          ROLE_STYLES[u.role] || ROLE_STYLES.viewer
                        }`}
                      >
                        {roleLabel(u.role)}
                      </span>
                    )}
                  </td>
                  <td className="px-4 py-3 text-gray-500">{u.created_at || '-'}</td>
                  <td className="px-4 py-3">
                    <div className="flex items-center justify-end gap-1">
                      <button
                        onClick={() => {
                          setEditRoleUser(u.username);
                          setEditRole(u.role);
                        }}
                        className="p-1.5 rounded-md text-gray-400 hover:text-indigo-600 hover:bg-indigo-50"
                        title="修改角色"
                      >
                        <ShieldCheck className="w-4 h-4" />
                      </button>
                      <button
                        onClick={() => setShowResetPwd(u.username)}
                        className="p-1.5 rounded-md text-gray-400 hover:text-emerald-600 hover:bg-emerald-50"
                        title="重置密码"
                      >
                        <KeyRound className="w-4 h-4" />
                      </button>
                      {u.username !== me?.username && (
                        <button
                          onClick={() => handleDelete(u.username)}
                          className="p-1.5 rounded-md text-gray-400 hover:text-red-600 hover:bg-red-50"
                          title="删除用户"
                        >
                          <Trash2 className="w-4 h-4" />
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* 新增用户 */}
      {showCreate && (
        <Modal title="新增用户" onClose={() => setShowCreate(false)}>
          {error && (
            <div className="mb-3 flex items-start gap-2 text-sm text-red-600 bg-red-50 border border-red-100 rounded-lg px-3 py-2">
              <AlertCircle className="w-4 h-4 mt-0.5 shrink-0" />
              <span>{error}</span>
            </div>
          )}
          <form onSubmit={handleCreate} className="space-y-4">
            <div>
              <label className="block text-sm font-medium text-gray-700 mb-1">用户名</label>
              <input
                type="text"
                required
                value={createForm.username}
                onChange={(e) => setCreateForm({ ...createForm, username: e.target.value })}
                placeholder="登录用户名"
                className={inputCls}
              />
            </div>
            <div>
              <label className="block text-sm font-medium text-gray-700 mb-1">初始密码</label>
              <input
                type="password"
                required
                value={createForm.password}
                onChange={(e) => setCreateForm({ ...createForm, password: e.target.value })}
                placeholder="至少 6 位"
                className={inputCls}
              />
            </div>
            <div>
              <label className="block text-sm font-medium text-gray-700 mb-1">角色</label>
              <select
                value={createForm.role}
                onChange={(e) => setCreateForm({ ...createForm, role: e.target.value })}
                className={inputCls}
              >
                {roles.map((r) => (
                  <option key={r.code} value={r.code}>
                    {r.name}
                  </option>
                ))}
              </select>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowCreate(false)}
                className="px-4 py-2 text-sm text-gray-600 hover:bg-gray-50 rounded-lg border border-gray-200"
              >
                取消
              </button>
              <button
                type="submit"
                className="px-4 py-2 text-sm bg-indigo-600 hover:bg-indigo-700 text-white rounded-lg"
              >
                创建
              </button>
            </div>
          </form>
        </Modal>
      )}

      {/* 重置密码 */}
      {showResetPwd && (
        <Modal title={`重置密码 - ${showResetPwd}`} onClose={() => setShowResetPwd(null)}>
          {error && (
            <div className="mb-3 flex items-start gap-2 text-sm text-red-600 bg-red-50 border border-red-100 rounded-lg px-3 py-2">
              <AlertCircle className="w-4 h-4 mt-0.5 shrink-0" />
              <span>{error}</span>
            </div>
          )}
          <form onSubmit={handleResetPwd} className="space-y-4">
            <div>
              <label className="block text-sm font-medium text-gray-700 mb-1">新密码</label>
              <input
                type="password"
                required
                value={resetPwd}
                onChange={(e) => setResetPwd(e.target.value)}
                placeholder="至少 6 位"
                className={inputCls}
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowResetPwd(null)}
                className="px-4 py-2 text-sm text-gray-600 hover:bg-gray-50 rounded-lg border border-gray-200"
              >
                取消
              </button>
              <button
                type="submit"
                className="px-4 py-2 text-sm bg-indigo-600 hover:bg-indigo-700 text-white rounded-lg"
              >
                重置
              </button>
            </div>
          </form>
        </Modal>
      )}

      {/* 修改我的密码 */}
      {showMyPwd && (
        <Modal title="修改我的密码" onClose={() => setShowMyPwd(false)}>
          {error && (
            <div className="mb-3 flex items-start gap-2 text-sm text-red-600 bg-red-50 border border-red-100 rounded-lg px-3 py-2">
              <AlertCircle className="w-4 h-4 mt-0.5 shrink-0" />
              <span>{error}</span>
            </div>
          )}
          <form onSubmit={handleMyPwd} className="space-y-4">
            <div>
              <label className="block text-sm font-medium text-gray-700 mb-1">原密码</label>
              <input
                type="password"
                required
                value={myPwdForm.old_password}
                onChange={(e) => setMyPwdForm({ ...myPwdForm, old_password: e.target.value })}
                className={inputCls}
              />
            </div>
            <div>
              <label className="block text-sm font-medium text-gray-700 mb-1">新密码</label>
              <input
                type="password"
                required
                value={myPwdForm.new_password}
                onChange={(e) => setMyPwdForm({ ...myPwdForm, new_password: e.target.value })}
                placeholder="至少 6 位"
                className={inputCls}
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowMyPwd(false)}
                className="px-4 py-2 text-sm text-gray-600 hover:bg-gray-50 rounded-lg border border-gray-200"
              >
                取消
              </button>
              <button
                type="submit"
                className="px-4 py-2 text-sm bg-indigo-600 hover:bg-indigo-700 text-white rounded-lg"
              >
                确认修改
              </button>
            </div>
          </form>
        </Modal>
      )}

      <div className="mt-4 flex justify-end">
        <button
          onClick={load}
          className="px-3 py-2 text-sm text-gray-600 hover:bg-gray-50 rounded-lg border border-gray-200 flex items-center gap-1.5"
        >
          <RefreshCw className="w-4 h-4" />
          刷新
        </button>
      </div>
    </div>
  );
}
