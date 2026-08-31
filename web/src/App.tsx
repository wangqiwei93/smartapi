import { type ReactNode } from 'react';
import { BrowserRouter, Routes, Route, Navigate, useLocation } from 'react-router-dom';
import { AuthProvider } from './auth';
import Layout from './components/Layout';
import Login from './pages/Login';
import Dashboard from './pages/Dashboard';
import Cases from './pages/Cases';
import CaseEditor from './pages/CaseEditor';
import Execution from './pages/Execution';
import Reports from './pages/Reports';
import ReportView from './pages/ReportView';
import Environments from './pages/Environments';
import Mock from './pages/Mock';
import Logs from './pages/Logs';
import Manual from './pages/Manual';
import Users from './pages/Users';
import Roles from './pages/Roles';
import ChangePassword from './pages/ChangePassword';

function RequireAuth({ children }: { children: ReactNode }) {
  const token = localStorage.getItem('smartapi_token');
  const location = useLocation();
  if (!token) {
    return <Navigate to="/login" replace />;
  }
  try {
    const user = JSON.parse(localStorage.getItem('smartapi_user') || '{}');
    if (user.must_change_password && location.pathname !== '/account/password') {
      return <Navigate to="/account/password" replace />;
    }
  } catch {
    return <Navigate to="/login" replace />;
  }
  return children;
}

function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route
            element={
              <RequireAuth>
                <Layout />
              </RequireAuth>
            }
          >
            <Route path="/" element={<Dashboard />} />
            <Route path="/cases" element={<Cases />} />
            <Route path="/cases/editor" element={<CaseEditor />} />
            <Route path="/execution" element={<Execution />} />
            <Route path="/reports" element={<Reports />} />
            <Route path="/reports/view/*" element={<ReportView />} />
            <Route path="/environments" element={<Environments />} />
            <Route path="/mock" element={<Mock />} />
            <Route path="/logs" element={<Logs />} />
            <Route path="/manual" element={<Manual />} />
            <Route path="/users" element={<Users />} />
            <Route path="/roles" element={<Roles />} />
            <Route path="/account/password" element={<ChangePassword />} />
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </AuthProvider>
    </BrowserRouter>
  );
}

export default App;
