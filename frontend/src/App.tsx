import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";

import { Layout } from "./components/Layout";
import { ToastProvider } from "./components/ToastProvider";
import { SessionProvider, useSession } from "./state/SessionContext";
import AccountPage from "./pages/AccountPage";
import BootstrapPage from "./pages/BootstrapPage";
import AdvancedPage from "./pages/AdvancedPage";
import DashboardPage from "./pages/DashboardPage";
import DiscordPage from "./pages/DiscordPage";
import DocsPage from "./pages/DocsPage";
import LifecyclePage from "./pages/LifecyclePage";
import LoginPage from "./pages/LoginPage";
import MediaStackPage from "./pages/MediaStackPage";
import SecurityPage from "./pages/SecurityPage";
import SetupPage from "./pages/SetupPage";
import TranslatePage from "./pages/TranslatePage";
import UsersPage from "./pages/UsersPage";
import WebhooksPage from "./pages/WebhooksPage";

export function AppRoutes() {
  const { session, loading, error, refresh } = useSession();

  if (loading && !session) {
    return (
      <div className="fullscreen-loader" role="status">
        <div className="spinner" aria-hidden="true" />
        <span>Connecting to usherr…</span>
      </div>
    );
  }

  if (!session) {
    return (
      <div className="auth-gate">
        <div className="card auth-card">
          <h1>Could not reach usherr</h1>
          <p className="muted">{error || "The Web UI server did not respond."}</p>
          <p className="help-text">
            Your configuration and setup progress are stored on the server. Retrying is safe — the
            client also automatically retries transient network errors.
          </p>
          <button type="button" className="btn btn-primary" onClick={() => void refresh()}>
            Retry connection
          </button>
        </div>
      </div>
    );
  }

  if (!session.bootstrapped) {
    return <BootstrapPage />;
  }

  if (!session.authenticated) {
    return <LoginPage />;
  }

  return (
    <Routes>
      <Route element={<Layout />}>
        <Route path="/" element={<DashboardPage />} />
        <Route path="/dashboard" element={<Navigate to="/" replace />} />
        <Route path="/setup" element={<SetupPage />} />
        <Route path="/discord" element={<DiscordPage />} />
        <Route path="/media" element={<MediaStackPage />} />
        <Route path="/lifecycle" element={<LifecyclePage />} />
        <Route path="/webhooks" element={<WebhooksPage />} />
        <Route path="/security" element={<SecurityPage />} />
        <Route path="/users" element={<UsersPage />} />
        <Route path="/account" element={<AccountPage />} />
        <Route path="/docs" element={<DocsPage />} />
        <Route path="/docs/:slug" element={<DocsPage />} />
        <Route path="/translate" element={<TranslatePage />} />
        <Route path="/advanced" element={<AdvancedPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}

export default function App() {
  return (
    <ToastProvider>
      <SessionProvider>
        <BrowserRouter>
          <AppRoutes />
        </BrowserRouter>
      </SessionProvider>
    </ToastProvider>
  );
}
