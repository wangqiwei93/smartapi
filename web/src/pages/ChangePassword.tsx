import { useState, type FormEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { Lock, Save } from 'lucide-react';
import { authApi } from '../api/client';
import { useAuth } from '../auth';

export default function ChangePassword() {
  const navigate = useNavigate();
  const { user, refreshUser } = useAuth();
  const [oldPassword, setOldPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError('');
    if (newPassword.length < 8 || !/[A-Za-z]/.test(newPassword) || !/\d/.test(newPassword)) {
      setError('新密码至少 8 位，并同时包含字母和数字');
      return;
    }
    setSaving(true);
    try {
      const response = await authApi.changePassword({ old_password: oldPassword, new_password: newPassword });
      if (response.data.token) {
        localStorage.setItem('smartapi_token', response.data.token);
      }
      await refreshUser();
      navigate('/', { replace: true });
    } catch (err: any) {
      setError(err.response?.data?.detail || '密码修改失败');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="p-8 max-w-xl">
      <h1 className="text-2xl font-bold text-gray-900">修改密码</h1>
      <p className="text-sm text-gray-500 mt-1 mb-6">
        {user?.must_change_password ? '首次登录必须修改密码后才能继续使用系统' : '更新当前账号登录密码'}
      </p>
      <form onSubmit={submit} className="bg-white border border-gray-200 rounded-xl p-6 space-y-4">
        {error && <div className="text-sm text-red-600 bg-red-50 rounded-lg px-3 py-2">{error}</div>}
        <label className="block text-sm text-gray-700">
          原密码
          <div className="relative mt-1">
            <Lock className="absolute left-3 top-2.5 w-4 h-4 text-gray-400" />
            <input type="password" value={oldPassword} onChange={(e) => setOldPassword(e.target.value)} className="w-full pl-9 pr-3 py-2 border rounded-lg" required />
          </div>
        </label>
        <label className="block text-sm text-gray-700">
          新密码
          <input type="password" value={newPassword} onChange={(e) => setNewPassword(e.target.value)} className="w-full mt-1 px-3 py-2 border rounded-lg" required />
        </label>
        <button disabled={saving} className="px-4 py-2 bg-indigo-600 text-white rounded-lg flex items-center gap-2 disabled:opacity-50">
          <Save className="w-4 h-4" />
          {saving ? '保存中...' : '保存密码'}
        </button>
      </form>
    </div>
  );
}
