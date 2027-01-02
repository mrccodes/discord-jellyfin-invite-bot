import { useState } from "react";
import { useTranslation } from "react-i18next";

import { JobActionButton } from "../components/JobActionButton";
import { SettingsGroup } from "../components/SettingsGroup";
import { useSettingsData } from "../hooks/useSettingsData";
import { envSeededFrom, groupEntries } from "../utils/settings";

const TABS = [
  { id: "wizarr", labelKey: "pages.mediaStack.tabs.wizarr", testKind: "test_wizarr" },
  { id: "jellyfin", labelKey: "pages.mediaStack.tabs.jellyfin", testKind: "test_jellyfin" },
  { id: "seerr", labelKey: "pages.mediaStack.tabs.seerr", testKind: "test_seerr" },
  { id: "questorr", labelKey: "pages.mediaStack.tabs.questorr", testKind: "test_questorr" },
] as const;

export default function MediaStackPage() {
  const { t } = useTranslation("settings");
  const { data, loading, error, reload } = useSettingsData();
  const [activeTab, setActiveTab] = useState("wizarr");
  const envSeeded = envSeededFrom(data);
  const entries = groupEntries(data, activeTab);
  const currentTab = TABS.find((tab) => tab.id === activeTab) || TABS[0];
  const currentLabel = t(currentTab.labelKey);

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <p className="eyebrow">{t("pages.mediaStack.eyebrow")}</p>
          <h1>{t("pages.mediaStack.title")}</h1>
          <p className="muted">{t("pages.mediaStack.description")}</p>
        </div>
      </div>

      <div className="tabs" role="tablist" aria-label={t("pages.mediaStack.tabsAriaLabel")}>
        {TABS.map((tab) => (
          <button
            key={tab.id}
            type="button"
            role="tab"
            id={`tab-${tab.id}`}
            aria-selected={activeTab === tab.id}
            aria-controls={`panel-${tab.id}`}
            className={`tab ${activeTab === tab.id ? "tab-active" : ""}`}
            onClick={() => setActiveTab(tab.id)}
          >
            {t(tab.labelKey)}
          </button>
        ))}
      </div>

      <div className="card test-row" id={`panel-${activeTab}`} role="tabpanel" aria-labelledby={`tab-${activeTab}`}>
        <div>
          <h2>{t("pages.mediaStack.connectionTitle", { service: currentLabel })}</h2>
          <p className="muted">{t("pages.mediaStack.connectionHint")}</p>
        </div>
        <JobActionButton
          kind={currentTab.testKind}
          label={t("pages.mediaStack.testConnection", { service: currentLabel })}
          successMessage={t("pages.mediaStack.connectionSucceeded", { service: currentLabel })}
        />
      </div>

      {loading && !data && (
        <div className="card loading-card">
          <div className="spinner" aria-hidden="true" />
          <span>{t("pages.mediaStack.loading")}</span>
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
        <SettingsGroup
          key={activeTab}
          entries={entries}
          envSeeded={envSeeded}
          onSaved={() => void reload()}
        />
      )}
      {data && entries.length === 0 && (
        <div className="card">
          <p className="muted">{t("pages.mediaStack.empty", { service: currentLabel })}</p>
        </div>
      )}
    </div>
  );
}
