import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { api } from "../api/client";
import { errorToMessage } from "../utils/format";

export function ChangePasswordCard() {
  const { t } = useTranslation("common");
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmNewPassword, setConfirmNewPassword] = useState("");
  const [passwordError, setPasswordError] = useState<string | null>(null);
  const [passwordMessage, setPasswordMessage] = useState<string | null>(null);
  const [savingPassword, setSavingPassword] = useState(false);

  const submitPasswordChange = async (event: FormEvent) => {
    event.preventDefault();
    setPasswordError(null);
    setPasswordMessage(null);
    if (!currentPassword) {
      setPasswordError(t("changePassword.errorCurrentRequired"));
      return;
    }
    if (newPassword.length < 12) {
      setPasswordError(t("changePassword.errorLength"));
      return;
    }
    if (newPassword !== confirmNewPassword) {
      setPasswordError(t("changePassword.errorMismatch"));
      return;
    }
    setSavingPassword(true);
    try {
      await api.changePassword(currentPassword, newPassword);
      setCurrentPassword("");
      setNewPassword("");
      setConfirmNewPassword("");
      setPasswordMessage(t("changePassword.success"));
    } catch (caught) {
      setPasswordError(errorToMessage(caught));
    } finally {
      setSavingPassword(false);
    }
  };

  return (
    <section className="card" aria-labelledby="change-password-heading">
      <h2 id="change-password-heading">{t("changePassword.title")}</h2>
      <p className="muted">{t("changePassword.description")}</p>
      <form className="password-form" onSubmit={(event) => void submitPasswordChange(event)}>
        <div className="field">
          <label className="setting-label" htmlFor="current-password">
            {t("changePassword.currentPassword")}
          </label>
          <input
            id="current-password"
            className="input"
            type="password"
            value={currentPassword}
            onChange={(event) => setCurrentPassword(event.target.value)}
            autoComplete="current-password"
          />
          <p className="help-text">{t("changePassword.currentPasswordHelp")}</p>
        </div>
        <div className="field">
          <label className="setting-label" htmlFor="new-password">
            {t("changePassword.newPassword")}
          </label>
          <input
            id="new-password"
            className="input"
            type="password"
            value={newPassword}
            onChange={(event) => setNewPassword(event.target.value)}
            autoComplete="new-password"
          />
          <p className="help-text">{t("changePassword.newPasswordHelp")}</p>
        </div>
        <div className="field">
          <label className="setting-label" htmlFor="confirm-new-password">
            {t("changePassword.confirmPassword")}
          </label>
          <input
            id="confirm-new-password"
            className="input"
            type="password"
            value={confirmNewPassword}
            onChange={(event) => setConfirmNewPassword(event.target.value)}
            autoComplete="new-password"
          />
          <p className="help-text">{t("changePassword.confirmPasswordHelp")}</p>
        </div>
        {passwordError && (
          <p className="field-error" role="alert">
            {passwordError}
          </p>
        )}
        {passwordMessage && (
          <p className="help-text" role="status">
            {passwordMessage}
          </p>
        )}
        <div className="button-row">
          <button type="submit" className="btn btn-primary" disabled={savingPassword}>
            {savingPassword ? t("changePassword.updating") : t("changePassword.button")}
          </button>
        </div>
      </form>
    </section>
  );
}
