import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { api } from "../api/client";
import { LanguageSelector } from "../components/LanguageSelector";
import { useSession } from "../state/SessionContext";
import { errorToMessage } from "../utils/format";

export default function LoginPage() {
  const { t } = useTranslation("common");
  const { refresh } = useSession();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    if (!username.trim() || !password) {
      setError(t("login.errorRequired"));
      return;
    }
    setSubmitting(true);
    try {
      await api.login(username.trim(), password);
      setPassword("");
      await refresh();
    } catch (caught) {
      setError(errorToMessage(caught));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="auth-gate">
      <div className="auth-locale">
        <LanguageSelector />
      </div>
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
            <span className="brand-sub">{t("brand.tagline")}</span>
          </div>
        </div>
        <h1>{t("login.title")}</h1>
        <p className="muted">{t("login.description")}</p>
        <div className="field">
          <label className="setting-label" htmlFor="login-username">
            {t("login.username")}
          </label>
          <input
            id="login-username"
            className="input"
            type="text"
            value={username}
            onChange={(event) => setUsername(event.target.value)}
            autoComplete="username"
            autoFocus
          />
        </div>
        <div className="field">
          <label className="setting-label" htmlFor="login-password">
            {t("login.password")}
          </label>
          <input
            id="login-password"
            className="input"
            type="password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            autoComplete="current-password"
          />
        </div>
        {error && (
          <p className="field-error" role="alert">
            {error}
          </p>
        )}
        <button type="submit" className="btn btn-primary btn-large" disabled={submitting}>
          {submitting ? t("login.submitting") : t("login.submit")}
        </button>
      </form>
    </div>
  );
}
