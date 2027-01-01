import { useState, type FormEvent } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";

import { api } from "./api/client";
import { Layout } from "./components/Layout";
import { ToastProvider } from "./components/ToastProvider";
import { SessionProvider, useSession } from "./state/SessionContext";
import { errorToMessage } from "./utils/format";
import AdvancedPage from "./pages/AdvancedPage";
import DashboardPage from "./pages/DashboardPage";
import DiscordPage from "./pages/DiscordPage";
import DocsPage from "./pages/DocsPage";
import LifecyclePage from "./pages/LifecyclePage";
import MediaStackPage from "./pages/MediaStackPage";
import SecurityPage from "./pages/SecurityPage";
import SetupPage from "./pages/SetupPage";
import TranslatePage from "./pages/TranslatePage";
import WebhooksPage from "./pages/WebhooksPage";

function PasscodeGate() {
  const { refresh } = useSession();
  const [passcode, setPasscode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    if (!passcode.trim()) {
      setError("Enter the Web UI passcode to continue.");
      return;
    }
    setSubmitting(true);
    try {
      await api.setPasscode(passcode);
      setPasscode("");
      await refresh();
    } catch (caught) {
      setError(errorToMessage(caught));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="auth-gate">
      <form className="card auth-card" onSubmit={(event) => void submit(event)}>
        <div className="sidebar-brand">
          <img
            src="/usherr-icon-white.png"
            alt=""
            className="brand-mark brand-mark-light"
            aria-hidden="true"
          />
          <img
            src="/usherr-icon.png"
            alt=""
            className="brand-mark brand-mark-dark"
            aria-hidden="true"
          />
          <div>
            <strong>usherr</strong>
            <span className="brand-sub">Media access, in order.</span>
          </div>
        </div>
        <h1>Enter Web UI passcode</h1>
        <p className="muted">
          This usherr instance has a UI passcode enabled. Sessions are long-lived and there is no
          idle timeout.
        </p>
        <div className="field">
          <label className="setting-label" htmlFor="auth-passcode">
            Passcode
          </label>
          <input
            id="auth-passcode"
            className="input"
            type="password"
            value={passcode}
            onChange={(event) => setPasscode(event.target.value)}
            autoComplete="current-password"
            autoFocus
          />
        </div>
        {error && (
          <p className="field-error" role="alert">
            {error}
          </p>
        )}
        <button type="submit" className="btn btn-primary btn-large" disabled={submitting}>
          {submitting ? "Unlocking…" : "Unlock Web UI"}
        </button>
      </form>
    </div>
  );
}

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

  if (!session.authenticated) {
    return <PasscodeGate />;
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
