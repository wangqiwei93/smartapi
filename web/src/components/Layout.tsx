import { NavLink, Outlet } from 'react-router-dom';
import {
  LayoutDashboard,
  FileText,
  Play,
  Settings,
  BarChart3,
  Database,
  Zap,
  ScrollText,
  BookOpen,
  Users as UsersIcon,
  LogOut,
  ShieldCheck,
} from 'lucide-react';
import { useAuth } from '../auth';

const baseNavItems = [
  { to: '/', icon: LayoutDashboard, label: '仪表盘' },
  { to: '/cases', icon: FileText, label: '用例管理' },
  { to: '/execution', icon: Play, label: '执行管理' },
  { to: '/reports', icon: BarChart3, label: '测试报告' },
  { to: '/environments', icon: Settings, label: '环境配置' },
  { to: '/mock', icon: Database, label: 'Mock 管理' },
  { to: '/logs', icon: ScrollText, label: '操作日志' },
  { to: '/manual', icon: BookOpen, label: '操作手册' },
];

const adminNavItem = { to: '/users', icon: UsersIcon, label: '用户管理' };
const rolesNavItem = { to: '/roles', icon: ShieldCheck, label: '角色管理' };

const ROLE_STYLES: Record<string, string> = {
  admin: 'bg-indigo-100 text-indigo-700',
  executor: 'bg-emerald-100 text-emerald-700',
  viewer: 'bg-gray-100 text-gray-600',
};

export default function Layout() {
  const { user, logout } = useAuth();
  const navItems = user?.role === 'admin' ? [...baseNavItems, adminNavItem, rolesNavItem] : baseNavItems;
  return (
    <div className="flex h-screen bg-gray-50">
      {/* 侧边栏 */}
      <aside className="w-60 bg-white border-r border-gray-200 flex flex-col">
        <div className="h-16 flex items-center px-6 border-b border-gray-200">
          <Zap className="w-6 h-6 text-indigo-600 mr-2" />
          <span className="text-lg font-bold text-gray-900">SmartAPI</span>
          <span className="ml-1 text-xs bg-indigo-100 text-indigo-700 px-1.5 py-0.5 rounded-full font-medium">
            Test
          </span>
        </div>
        <nav className="flex-1 py-4 px-3 space-y-1">
          {navItems.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.to === '/'}
              className={({ isActive }) =>
                `flex items-center gap-3 px-3 py-2.5 rounded-lg text-sm font-medium transition-colors ${
                  isActive
                    ? 'bg-indigo-50 text-indigo-700'
                    : 'text-gray-600 hover:bg-gray-100 hover:text-gray-900'
                }`
              }
            >
              <item.icon className="w-5 h-5" />
              {item.label}
            </NavLink>
          ))}
        </nav>
        <div className="p-4 border-t border-gray-200 space-y-3">
          {user && (
            <div className="flex items-center justify-between gap-2">
              <div className="min-w-0 flex items-center gap-2">
                <ShieldCheck className="w-4 h-4 text-gray-400 shrink-0" />
                <div className="min-w-0">
                  <div className="text-sm font-medium text-gray-900 truncate">{user.username}</div>
                  <span
                    className={`inline-block text-[10px] px-1.5 py-0.5 rounded-full font-medium ${
                      ROLE_STYLES[user.role] || ROLE_STYLES.viewer
                    }`}
                  >
                    {user.role_label || user.role}
                  </span>
                </div>
              </div>
              <button
                onClick={logout}
                title="退出登录"
                className="p-1.5 rounded-md text-gray-400 hover:text-red-600 hover:bg-red-50 transition-colors"
              >
                <LogOut className="w-4 h-4" />
              </button>
            </div>
          )}
          <div className="text-xs text-gray-400">SmartAPI-Test v0.1.0</div>
        </div>
      </aside>

      {/* 主内容 */}
      <main className="flex-1 overflow-auto">
        <Outlet />
      </main>
    </div>
  );
}
