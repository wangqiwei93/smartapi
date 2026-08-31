import { createContext, useCallback, useContext, useState, type ReactNode } from 'react';
import { authApi } from './api/client';

export interface AuthUser {
  username: string;
  role: string;
  role_label?: string;
  must_change_password?: boolean;
}

interface AuthContextValue {
  user: AuthUser | null;
  login: (username: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(() => {
    try {
      const raw = localStorage.getItem('smartapi_user');
      return raw ? JSON.parse(raw) : null;
    } catch {
      return null;
    }
  });

  const login = useCallback(async (username: string, password: string) => {
    const { data } = await authApi.login(username, password);
    const u: AuthUser = {
      username: data.username,
      role: data.role,
      role_label: data.role_label,
      must_change_password: data.must_change_password,
    };
    localStorage.setItem('smartapi_token', data.token);
    localStorage.setItem('smartapi_user', JSON.stringify(u));
    setUser(u);
  }, []);

  const logout = useCallback(async () => {
    try {
      await authApi.logout();
    } catch {
      // 登出失败忽略，本地会话必须清理
    }
    localStorage.removeItem('smartapi_token');
    localStorage.removeItem('smartapi_user');
    setUser(null);
    window.location.href = '/login';
  }, []);

  const refreshUser = useCallback(async () => {
    try {
      const { data } = await authApi.me();
      const u: AuthUser = {
        username: data.username,
        role: data.role,
        role_label: data.role_label,
        must_change_password: data.must_change_password,
      };
      localStorage.setItem('smartapi_user', JSON.stringify(u));
      setUser(u);
    } catch {
      // 忽略，由 401 拦截器处理
    }
  }, []);

  return (
    <AuthContext.Provider value={{ user, login, logout, refreshUser }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth 必须在 AuthProvider 内使用');
  return ctx;
}
