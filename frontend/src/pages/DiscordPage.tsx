import { SettingsGroup } from "../components/SettingsGroup";
import { useSettingsData } from "../hooks/useSettingsData";
import { envSeededFrom, groupEntries } from "../utils/settings";

export default function DiscordPage() {
  const { data, loading, error, reload } = useSettingsData();
  const entries = [...groupEntries(data, "discord"), ...groupEntries(data, "roles")];
  const envSeeded = envSeededFrom(data);

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <p className="eyebrow">Discord</p>
          <h1>Discord connection & roles</h1>
          <p className="muted">
            Bot token, guild, channels and roles. Changes that affect the Discord gateway are
            applied when the bot restarts.
          </p>
        </div>
      </div>

      <div className="card info-card">
        <h2>Permissions & intents checklist</h2>
        <ul className="checklist">
          <li>
            <strong>Server Members Intent</strong> — enable under Discord Developer Portal → Bot →
            Privileged Gateway Intents (required for joins, role swaps and blocklist checks).
          </li>
          <li>
            <strong>Manage Roles</strong> — required to assign onboarding/member roles and swap
            them after onboarding.
          </li>
          <li>
            <strong>Kick Members</strong> — required for <code>/kick</code>.
          </li>
          <li>
            <strong>View Channels + Send Messages</strong> — needed in the invites and admin
            channels.
          </li>
          <li>Keep the bot role above the onboarding and member roles in the role hierarchy.</li>
        </ul>
      </div>

      {loading && !data && (
        <div className="card loading-card">
          <div className="spinner" aria-hidden="true" />
          <span>Loading Discord settings…</span>
        </div>
      )}
      {error && (
        <div className="banner banner-error" role="alert">
          <span>{error}</span>
          <button type="button" className="btn btn-secondary btn-small" onClick={() => void reload()}>
            Retry
          </button>
        </div>
      )}
      {entries.length > 0 && (
        <SettingsGroup entries={entries} envSeeded={envSeeded} onSaved={() => void reload()} />
      )}
      {data && entries.length === 0 && (
        <div className="card">
          <p className="muted">No Discord settings are available yet. Complete the setup wizard first.</p>
        </div>
      )}
    </div>
  );
}
