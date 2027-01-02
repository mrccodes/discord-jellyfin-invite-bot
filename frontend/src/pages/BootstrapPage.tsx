import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { api } from "../api/client";
import { LanguageSelector } from "../components/LanguageSelector";
import { useSession } from "../state/SessionContext";
import { errorToMessage } from "../utils/format";

export default function BootstrapPage() {
  const { t } = useTranslation("common");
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
      setError(t("bootstrap.errorUsername"));
      return;
    }
    if (password.length < 12) {
      setError(t("bootstrap.errorPasswordLength"));
      return;
    }
    if (password !== confirmPassword) {
      setError(t("bootstrap.errorMismatch"));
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
        <h1>{t("bootstrap.title")}</h1>
        <p className="muted">{t("bootstrap.description")}</p>
        <div className="field">
          <label className="setting-label" htmlFor="bootstrap-username">
            {t("bootstrap.username")}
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
          <p className="help-text">{t("bootstrap.usernameHelp")}</p>
        </div>
        <div className="field">
          <label className="setting-label" htmlFor="bootstrap-password">
            {t("bootstrap.password")}
          </label>
          <input
            id="bootstrap-password"
            className="input"
            type="password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            autoComplete="new-password"
          />
          <p className="help-text">{t("bootstrap.passwordHelp")}</p>
        </div>
        <div className="field">
          <label className="setting-label" htmlFor="bootstrap-password-confirm">
            {t("bootstrap.confirmPassword")}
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
          {submitting ? t("bootstrap.submitting") : t("bootstrap.submit")}
        </button>
      </form>
    </div>
  );
}
