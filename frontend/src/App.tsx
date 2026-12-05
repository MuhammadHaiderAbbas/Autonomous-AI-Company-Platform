import { Navigate, Route, Routes } from "react-router";
import { useAuth } from "./lib/auth";
import Layout from "./components/Layout";
import CompanyLayout from "./components/CompanyLayout";
import Login from "./pages/Login";
import ServerlessLogin from "./pages/ServerlessLogin";
import { SERVERLESS } from "./lib/supabase";
import Overview from "./pages/Overview";
import Approvals from "./pages/Approvals";
import System from "./pages/System";
import Integrations from "./pages/Integrations";
import CompanyOverview from "./pages/company/CompanyOverview";
import Organisation from "./pages/company/Organisation";
import Tasks from "./pages/company/Tasks";
import Research from "./pages/company/Research";
import Decisions from "./pages/company/Decisions";
import Products from "./pages/company/Products";
import Launch from "./pages/company/Launch";
import Finance from "./pages/company/Finance";
import Revenue from "./pages/company/Revenue";
import MemoryPage from "./pages/company/Memory";
import Activity from "./pages/company/Activity";
import Settings from "./pages/company/Settings";

export default function App() {
  const { token } = useAuth();
  if (!token) return SERVERLESS ? <ServerlessLogin /> : <Login />;
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Overview />} />
        <Route path="approvals" element={<Approvals />} />
        <Route path="system" element={<System />} />
        <Route path="integrations" element={<Integrations />} />
        <Route path="companies/:companyId" element={<CompanyLayout />}>
          <Route index element={<CompanyOverview />} />
          <Route path="organisation" element={<Organisation />} />
          <Route path="tasks" element={<Tasks />} />
          <Route path="research" element={<Research />} />
          <Route path="decisions" element={<Decisions />} />
          <Route path="products" element={<Products />} />
          <Route path="launch" element={<Launch />} />
          <Route path="revenue" element={<Revenue />} />
          <Route path="memory" element={<MemoryPage />} />
          <Route path="finance" element={<Finance />} />
          <Route path="activity" element={<Activity />} />
          <Route path="settings" element={<Settings />} />
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}
