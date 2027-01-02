import { useTranslation } from "react-i18next";

import { SettingsGroup } from "../components/SettingsGroup";
import { useSettingsData } from "../hooks/useSettingsData";
import { envSeededFrom, groupEntries } from "../utils/settings";

export default function DiscordPage() {
  const { t } = useTranslation("settings");
  const { data, loading, error, reload } = useSettingsData();
  const entries = [...groupEntries(data, "discord"), ...groupEntries(data, "roles")];
  const envSeeded = envSeededFrom(data);

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <p className="eyebrow">{t("pages.discord.eyebrow")}</p>
          <h1>{t("pages.discord.title")}</h1>
          <p className="muted">{t("pages.discord.description")}</p>
        </div>
      </div>

      <div className="card info-card">
        <h2>{t("pages.discord.checklistTitle")}</h2>
        <ul className="checklist">
          <li>
            <strong>{t("pages.discord.checklist.membersIntent.label")}</strong> —{" "}
            {t("pages.discord.checklist.membersIntent.detail")}
          </li>
          <li>
            <strong>{t("pages.discord.checklist.manageRoles.label")}</strong> —{" "}
            {t("pages.discord.checklist.manageRoles.detail")}
          </li>
          <li>
            <strong>{t("pages.discord.checklist.kickMembers.label")}</strong> —{" "}
            {t("pages.discord.checklist.kickMembers.detail", { command: "/kick" })}
          </li>
          <li>
            <strong>{t("pages.discord.checklist.viewChannels.label")}</strong> —{" "}
            {t("pages.discord.checklist.viewChannels.detail")}
          </li>
          <li>{t("pages.discord.keepRoleHierarchy")}</li>
        </ul>
      </div>

      {loading && !data && (
        <div className="card loading-card">
          <div className="spinner" aria-hidden="true" />
          <span>{t("pages.discord.loading")}</span>
        </div>
      )}
      {error && (
        <div className="banner banner-error" role="alert">
          <span>{error}</span>
          <button type="button" className="btn btn-secondary btn-small" onClick={() => void reload()}>
            {t("actions.retry")}
          </button>
        </div>
      )}
      {entries.length > 0 && (
        <SettingsGroup entries={entries} envSeeded={envSeeded} onSaved={() => void reload()} />
      )}
      {data && entries.length === 0 && (
        <div className="card">
          <p className="muted">{t("pages.discord.empty")}</p>
        </div>
      )}
    </div>
  );
}
