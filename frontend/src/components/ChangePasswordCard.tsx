import { useState, type FormEvent } from "react";

import { api } from "../api/client";
import { errorToMessage } from "../utils/format";

export function ChangePasswordCard() {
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
      setPasswordError("Enter your current password.");
      return;
    }
    if (newPassword.length < 12) {
      setPasswordError("New password must be at least 12 characters long.");
      return;
    }
    if (newPassword !== confirmNewPassword) {
      setPasswordError("The new passwords do not match.");
      return;
    }
    setSavingPassword(true);
    try {
      await api.changePassword(currentPassword, newPassword);
      setCurrentPassword("");
      setNewPassword("");
      setConfirmNewPassword("");
      setPasswordMessage("Password updated. Other sessions were signed out.");
    } catch (caught) {
      setPasswordError(errorToMessage(caught));
    } finally {
      setSavingPassword(false);
    }
  };

  return (
    <section className="card" aria-labelledby="change-password-heading">
      <h2 id="change-password-heading">Change your password</h2>
      <p className="muted">
        Changing your password keeps this session signed in and revokes your other sessions.
      </p>
      <form className="password-form" onSubmit={(event) => void submitPasswordChange(event)}>
        <div className="field">
          <label className="setting-label" htmlFor="current-password">
            Current password
          </label>
          <input
            id="current-password"
            className="input"
            type="password"
            value={currentPassword}
            onChange={(event) => setCurrentPassword(event.target.value)}
            autoComplete="current-password"
          />
          <p className="help-text">Enter the password you currently sign in with.</p>
        </div>
        <div className="field">
          <label className="setting-label" htmlFor="new-password">
            New password
          </label>
          <input
            id="new-password"
            className="input"
            type="password"
            value={newPassword}
            onChange={(event) => setNewPassword(event.target.value)}
            autoComplete="new-password"
          />
          <p className="help-text">At least 12 characters.</p>
        </div>
        <div className="field">
          <label className="setting-label" htmlFor="confirm-new-password">
            Confirm new password
          </label>
          <input
            id="confirm-new-password"
            className="input"
            type="password"
            value={confirmNewPassword}
            onChange={(event) => setConfirmNewPassword(event.target.value)}
            autoComplete="new-password"
          />
          <p className="help-text">Type the new password again to confirm it.</p>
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
            {savingPassword ? "Updating…" : "Change password"}
          </button>
        </div>
      </form>
    </section>
  );
}
