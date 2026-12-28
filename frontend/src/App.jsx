import { Navigate, Route, Routes } from "react-router-dom";
import AppShell from "./components/AppShell.jsx";
import AccountsPage from "./pages/AccountsPage.jsx";
import BudgetPage from "./pages/BudgetPage.jsx";
import DebtsPage from "./pages/DebtsPage.jsx";
import LedgerPage from "./pages/LedgerPage.jsx";
import LoginPage from "./pages/LoginPage.jsx";
import NotebookPage from "./pages/NotebookPage.jsx";
import BillsPage from "./pages/BillsPage.jsx";
import CashFlowPage from "./pages/CashFlowPage.jsx";
import PrivacyGateOnboardingPage from "./pages/PrivacyGateOnboardingPage.jsx";
import PulsePage from "./pages/PulsePage.jsx";
import SettingsPage from "./pages/SettingsPage.jsx";
import { RUNWAY_RANGE_KEY } from "./projectionRange.js";

function RunwayRedirect() {
  return <Navigate to="/" replace />;
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route element={<AppShell />}>
        <Route path="/onboarding" element={<PrivacyGateOnboardingPage />} />
        <Route path="/" element={<PulsePage />} />
        <Route path="/cash-flow" element={<CashFlowPage />} />
        <Route path="/spending" element={<Navigate to="/budget" replace />} />
        <Route path="/bills" element={<Navigate to="/scheduled" replace />} />
        <Route path="/schedules" element={<Navigate to="/scheduled" replace />} />
        <Route path="/scheduled" element={<BillsPage />} />
        <Route path="/books" element={<Navigate to="/accounts" replace />} />
        <Route path="/calendar" element={<Navigate to="/scheduled" replace />} />
        <Route path="/ledger" element={<LedgerPage />} />
        <Route path="/budget" element={<BudgetPage />} />
        <Route path="/runway" element={<RunwayRedirect />} />
        <Route path="/accounts" element={<AccountsPage />} />
        <Route path="/debts" element={<DebtsPage />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="/notebook" element={<NotebookPage />} />
        <Route path="/notebook/:slug" element={<NotebookPage />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
