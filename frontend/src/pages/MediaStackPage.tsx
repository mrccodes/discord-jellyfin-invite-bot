import { useState } from "react";

import { JobActionButton } from "../components/JobActionButton";
import { SettingsGroup } from "../components/SettingsGroup";
import { useSettingsData } from "../hooks/useSettingsData";
import { envSeededFrom, groupEntries } from "../utils/settings";

const TABS = [
  { id: "wizarr", label: "Wizarr", testKind: "test_wizarr" },
  { id: "jellyfin", label: "Jellyfin", testKind: "test_jellyfin" },
  { id: "seerr", label: "Seerr", testKind: "test_seerr" },
  { id: "questorr", label: "Questorr", testKind: "test_questorr" },
];

export default function MediaStackPage() {
  const { data, loading, error, reload } = useSettingsData();
  const [activeTab, setActiveTab] = useState("wizarr");
  const envSeeded = envSeededFrom(data);
  const entries = groupEntries(data, activeTab);
  const currentTab = TABS.find((tab) => tab.id === activeTab) || TABS[0];

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <p className="eyebrow">Media stack</p>
          <h1>Media services</h1>
          <p className="muted">
            Configure Wizarr, Jellyfin, Seerr and Questorr. Connection tests run as background jobs.
          </p>
        </div>
      </div>

      <div className="tabs" role="tablist" aria-label="Media service settings">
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
            {tab.label}
          </button>
        ))}
      </div>

      <div className="card test-row" id={`panel-${activeTab}`} role="tabpanel" aria-labelledby={`tab-${activeTab}`}>
        <div>
          <h2>{currentTab.label} connection</h2>
          <p className="muted">Save the URL and API key first, then run a non-blocking connection test.</p>
        </div>
        <JobActionButton
          kind={currentTab.testKind}
          label={`Test ${currentTab.label} connection`}
          successMessage={`${currentTab.label} connection succeeded.`}
        />
      </div>

      {loading && !data && (
        <div className="card loading-card">
          <div className="spinner" aria-hidden="true" />
          <span>Loading media stack settings…</span>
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
        <SettingsGroup
          key={activeTab}
          entries={entries}
          envSeeded={envSeeded}
          onSaved={() => void reload()}
        />
      )}
      {data && entries.length === 0 && (
        <div className="card">
          <p className="muted">No {currentTab.label} settings are available yet.</p>
        </div>
      )}
    </div>
  );
}
