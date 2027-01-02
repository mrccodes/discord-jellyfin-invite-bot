import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { EncryptionBadge, SettingsGroup } from "../components/SettingsGroup";
import { JobActionButton } from "../components/JobActionButton";
import { useSettingsData } from "../hooks/useSettingsData";
import { envSeededFrom, groupEntries } from "../utils/settings";

export default function SecurityPage() {
  const { t } = useTranslation("settings");
  const { data, loading, error, reload } = useSettingsData();

  const entries = groupEntries(data, "webui");
  const envSeeded = envSeededFrom(data);
  const encryption = data?.encryption_status || {};

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <p className="eyebrow">{t("pages.security.eyebrow")}</p>
          <h1>{t("pages.security.title")}</h1>
          <p className="muted">{t("pages.security.description")}</p>
        </div>
        <EncryptionBadge status={encryption} />
      </div>

      <div className="grid grid-two">
        <section className="card info-card" aria-labelledby="encryption-heading">
          <h2 id="encryption-heading">{t("pages.security.encryptionHeading")}</h2>
          {encryption.enabled ? (
            <p>
              <span className="badge badge-success">{t("badges.encryptionEnabled")}</span>{" "}
              {t("pages.security.encryptionEnabledDetail")}
            </p>
          ) : (
            <div className="banner banner-warn">
              <div>
                <strong>{t("pages.security.encryptionOffTitle")}</strong>{" "}
                {t("pages.security.encryptionOffDetail", {
                  file: ".env",
                  variable: "USHERR_ENCRYPTION_KEY",
                })}
              </div>
            </div>
          )}
          <p className="muted">
            {t("pages.security.keyConfigured", {
              value: encryption.key_configured ? t("values.yes") : t("values.no"),
            })}
            {" · "}
            {t("pages.security.encryptedSecrets", {
              value: String(Number(encryption.encrypted_secrets ?? 0)),
            })}
            {" · "}
            {t("pages.security.plaintextSecrets", {
              value: String(Number(encryption.plaintext_secrets ?? 0)),
            })}
          </p>
          <p className="help-text">
            {t("pages.security.encryptionHelpPrefix")}{" "}
            <Link to="/setup">{t("links.setup")}</Link>{" "}
            {t("pages.security.encryptionHelpAfterLink", { file: ".env" })}
          </p>
          <div className="button-row">
            <JobActionButton
              kind="apply_encryption"
              label={t("pages.security.applyEncryption")}
              successMessage={t("pages.security.applyEncryptionSuccess")}
              disabled={
                !encryption.enabled || Number(encryption.plaintext_secrets ?? 0) === 0
              }
              onComplete={() => void reload()}
            />
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => void reload()}
              disabled={loading}
            >
              {t("actions.refreshStatus")}
            </button>
          </div>
        </section>

        <section className="card info-card" aria-labelledby="data-permissions-heading">
          <h2 id="data-permissions-heading">{t("pages.security.dataPermissionsTitle")}</h2>
          <p className="muted">
            {t("pages.security.dataPermissionsDescription", {
              dataDir: "DATA_DIR",
              defaultDir: "/data",
              uid: "568",
            })}
          </p>
          <pre className="code-block">
            {`mkdir -p ./data\nsudo chown -R 568:568 ./data\nsudo chmod -R u+rwX,g+rwX ./data`}
          </pre>
          <p className="help-text">
            {t("pages.security.dataPermissionsHelp", {
              composeUser: "user:",
              port: "8701",
              envVar: "WEB_UI_PORT",
            })}
          </p>
        </section>
      </div>

      <section className="card info-card" aria-labelledby="accounts-heading">
        <h2 id="accounts-heading">{t("pages.security.usersSessionsTitle")}</h2>
        <p className="muted">
          {t("pages.security.usersSessionsDetail", { action: t("links.signOut") })}
        </p>
        <p className="help-text">
          {t("pages.security.usersSessionsHelpPrefix")}{" "}
          <Link to="/users">{t("links.users")}</Link>.{" "}
          {t("pages.security.usersSessionsHelpAfterUsers")}{" "}
          <Link to="/account">{t("links.myAccount")}</Link>
          {t("pages.security.usersSessionsHelpSuffix")}
        </p>
      </section>

      <section aria-labelledby="webui-settings-heading">
        <h2 id="webui-settings-heading">{t("pages.security.webUiSettingsTitle")}</h2>
        <p className="muted">
          {t("pages.security.revealAuditPrefix")}{" "}
          <Link to="/advanced">{t("links.advancedLogs")}</Link>).
        </p>
        {loading && !data && (
          <div className="card loading-card">
            <div className="spinner" aria-hidden="true" />
            <span>{t("pages.security.loading")}</span>
          </div>
        )}
        {error && (
          <div className="banner banner-error" role="alert">
            <span>{error}</span>
            <button
              type="button"
              className="btn btn-secondary btn-small"
              onClick={() => void reload()}
            >
              {t("actions.retry")}
            </button>
          </div>
        )}
        {entries.length > 0 && (
          <SettingsGroup entries={entries} envSeeded={envSeeded} onSaved={() => void reload()} />
        )}
        {data && entries.length === 0 && (
          <div className="card">
            <p className="muted">{t("pages.security.empty")}</p>
          </div>
        )}
      </section>
    </div>
  );
}
