import { useState, type FormEvent } from "react";

import { api } from "../api/client";
import { useSession } from "../state/SessionContext";
import { errorToMessage } from "../utils/format";

export default function BootstrapPage() {
  const { refresh } = useSession();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    const cleanUsername = username.trim();
    if (!cleanUsername) {
      setError("Enter a username for the admin account.");
      return;
    }
    if (password.length < 12) {
      setError("Password must be at least 12 characters long.");
      return;
    }
    if (password !== confirmPassword) {
      setError("The passwords do not match.");
      return;
    }
    setSubmitting(true);
    try {
      await api.bootstrapAdmin(cleanUsername, password);
      setPassword("");
      setConfirmPassword("");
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
        <h1>Create admin account</h1>
        <p className="muted">
          This usherr instance has no Web UI users yet. Create the first administrator account to
          continue. You will be signed in automatically.
        </p>
        <div className="field">
          <label className="setting-label" htmlFor="bootstrap-username">
            Username
          </label>
          <input
            id="bootstrap-username"
            className="input"
            type="text"
            value={username}
            onChange={(event) => setUsername(event.target.value)}
            autoComplete="username"
            autoFocus
          />
          <p className="help-text">2–32 characters: letters, digits, ".", "_" or "-".</p>
        </div>
        <div className="field">
          <label className="setting-label" htmlFor="bootstrap-password">
            Password
          </label>
          <input
            id="bootstrap-password"
            className="input"
            type="password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            autoComplete="new-password"
          />
          <p className="help-text">At least 12 characters.</p>
        </div>
        <div className="field">
          <label className="setting-label" htmlFor="bootstrap-password-confirm">
            Confirm password
          </label>
          <input
            id="bootstrap-password-confirm"
            className="input"
            type="password"
            value={confirmPassword}
            onChange={(event) => setConfirmPassword(event.target.value)}
            autoComplete="new-password"
          />
        </div>
        {error && (
          <p className="field-error" role="alert">
            {error}
          </p>
        )}
        <button type="submit" className="btn btn-primary btn-large" disabled={submitting}>
          {submitting ? "Creating account…" : "Create admin account"}
        </button>
      </form>
    </div>
  );
}
