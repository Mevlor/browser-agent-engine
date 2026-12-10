import { Navigate, Route, Routes } from 'react-router-dom';

import TokenGate from './components/TokenGate';
import AppLayout from './layouts/AppLayout';
import Credentials from './pages/Credentials';
import Dashboard from './pages/Dashboard';
import Lib from './pages/Lib';
import Logs from './pages/Logs';
import Profiles from './pages/Profiles';
import Schedules from './pages/Schedules';
import Settings from './pages/Settings';
import Tasks from './pages/Tasks';
import Workflows from './pages/Workflows';

export default function App() {
  return (
    <>
      <TokenGate />
      <Routes>
        <Route element={<AppLayout />}>
          <Route path="/" element={<Dashboard />} />
          <Route path="/profiles" element={<Profiles />} />
          <Route path="/workflows" element={<Workflows />} />
          <Route path="/workflows/lib" element={<Lib />} />
          <Route path="/tasks" element={<Tasks />} />
          <Route path="/schedules" element={<Schedules />} />
          <Route path="/logs" element={<Logs />} />
          <Route path="/credentials" element={<Credentials />} />
          <Route path="/settings" element={<Settings />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </>
  );
}
