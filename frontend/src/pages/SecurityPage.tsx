import { Link } from "react-router-dom";

import { EncryptionBadge, SettingsGroup } from "../components/SettingsGroup";
import { JobActionButton } from "../components/JobActionButton";
import { useSettingsData } from "../hooks/useSettingsData";
import { envSeededFrom, groupEntries } from "../utils/settings";

export default function SecurityPage() {
  const { data, loading, error, reload } = useSettingsData();

  const entries = groupEntries(data, "webui");
  const envSeeded = envSeededFrom(data);
  const encryption = data?.encryption_status || {};

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <p className="eyebrow">Security</p>
          <h1>Encryption, access & data</h1>
          <p className="muted">
            Protect secrets at rest, review Web UI access, and make sure the data directory is
            persisted and writable.
          </p>
        </div>
        <EncryptionBadge status={encryption} />
      </div>

      <div className="grid grid-two">
        <section className="card info-card" aria-labelledby="encryption-heading">
          <h2 id="encryption-heading">Encryption at rest</h2>
          {encryption.enabled ? (
            <p>
              <span className="badge badge-success">Encryption enabled</span> Sensitive settings
              are encrypted with AES-256-GCM using your operator-supplied key.
            </p>
          ) : (
            <div className="banner banner-warn">
              <div>
                <strong>Encryption is off.</strong> Secrets are stored in plaintext until you add a
                32-character key to <code>.env</code> as <code>USHERR_ENCRYPTION_KEY</code> and
                restart the container.
              </div>
            </div>
          )}
          <p className="muted">
            Key configured: <strong>{encryption.key_configured ? "Yes" : "No"}</strong> · Encrypted
            secrets: <strong>{Number(encryption.encrypted_secrets ?? 0)}</strong> · Plaintext
            secrets: <strong>{Number(encryption.plaintext_secrets ?? 0)}</strong>
          </p>
          <p className="help-text">
            usherr never ships or generates a default key. Use the setup wizard on{" "}
            <Link to="/setup">Setup</Link> to generate a candidate key, paste it into{" "}
            <code>.env</code>, then restart the container before applying encryption.
          </p>
          <div className="button-row">
            <JobActionButton
              kind="apply_encryption"
              label="Apply encryption to stored secrets"
              successMessage="Stored secrets are now encrypted."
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
              Refresh status
            </button>
          </div>
        </section>

        <section className="card info-card" aria-labelledby="data-permissions-heading">
          <h2 id="data-permissions-heading">Data directory permissions</h2>
          <p className="muted">
            All state, settings, webhooks and the SQLite database live under{" "}
            <code>DATA_DIR</code> (default <code>/data</code>). The container runs as UID/GID{" "}
            <strong>568</strong> by default; make sure the host directory is owned by that user.
          </p>
          <pre className="code-block">
            {`mkdir -p ./data\nsudo chown -R 568:568 ./data\nsudo chmod -R u+rwX,g+rwX ./data`}
          </pre>
          <p className="help-text">
            If you changed <code>user:</code> in Compose, use that UID/GID instead. The Web UI
            listens on port <strong>8701</strong> by default (<code>WEB_UI_PORT</code>).
          </p>
        </section>
      </div>

      <section className="card info-card" aria-labelledby="accounts-heading">
        <h2 id="accounts-heading">Web UI users and sessions</h2>
        <p className="muted">
          Every Web UI account signs in with its own username and password. Sessions are stored on
          the server with a 30-day sliding expiry and there is no idle timeout, so a long setup or
          overnight browser tab will not log you out. Use <strong>Sign out</strong> in the sidebar
          to end a session immediately.
        </p>
        <p className="help-text">
          Administrators manage accounts, permission checkboxes and presets on{" "}
          <Link to="/users">Users</Link>. Any signed-in user can change their own password on{" "}
          <Link to="/account">My account</Link>; changing it revokes your other sessions.
        </p>
      </section>

      <section aria-labelledby="webui-settings-heading">
        <h2 id="webui-settings-heading">Web UI settings</h2>
        <p className="muted">
          Revealing a secret returns its plaintext once and writes an audit line to the server
          logs (see <Link to="/advanced">Advanced → Logs</Link>).
        </p>
        {loading && !data && (
          <div className="card loading-card">
            <div className="spinner" aria-hidden="true" />
            <span>Loading security settings…</span>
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
              Retry
            </button>
          </div>
        )}
        {entries.length > 0 && (
          <SettingsGroup entries={entries} envSeeded={envSeeded} onSaved={() => void reload()} />
        )}
        {data && entries.length === 0 && (
          <div className="card">
            <p className="muted">No Web UI settings are available yet.</p>
          </div>
        )}
      </section>
    </div>
  );
}
