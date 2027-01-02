import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { ToastProvider } from "../components/ToastProvider";
import AdvancedPage from "../pages/AdvancedPage";
import DashboardPage from "../pages/DashboardPage";
import { mockFetch, type MockRequest } from "./fetchMock";
import { registerFixtureLocale, setActiveLocale } from "./i18nTestUtils";

const TEST_META = { nativeName: "Pseudo", englishName: "Pseudo", dir: "ltr" };

function renderDashboard() {
  return render(
    <MemoryRouter initialEntries={["/"]}>
      <DashboardPage />
    </MemoryRouter>,
  );
}

function renderAdvanced() {
  return render(
    <ToastProvider>
      <MemoryRouter initialEntries={["/advanced"]}>
        <AdvancedPage />
      </MemoryRouter>
    </ToastProvider>,
  );
}

describe("dashboard namespace localization", () => {
  it("renders translated dashboard copy and falls back to English for missing keys", async () => {
    registerFixtureLocale("qps", TEST_META, {
      dashboard: {
        actions: { refresh: "x-refresh" },
        counts: { users: "x-users" },
        header: { title: "x-overview" },
        setup: {
          description: { step: "x-step {{step}}" },
          title: "x-setup-title",
        },
      },
    });
    setActiveLocale("qps", { persist: false });

    mockFetch((request: MockRequest) => {
      if (request.method === "GET" && request.path === "/api/system/status") {
        return {
          body: {
            version: "1.0.0",
            setup_complete: false,
            bot_running: false,
            bot_state: "stopped",
            bot_error: null,
            web_ui_port: 8701,
            encryption: { enabled: false },
            counts: { users: 2 },
            last_events: [],
          },
        };
      }
      if (request.method === "GET" && request.path === "/api/setup/state") {
        return {
          body: {
            step: 3,
            completed_steps: [],
            draft: {},
            configured_secrets: [],
            masked_secrets: {},
            sources: {},
            seeding_summary: {},
            encryption_status: {},
            checks: [],
          },
        };
      }
      return undefined;
    });

    renderDashboard();

    expect(await screen.findByRole("heading", { name: "x-overview" })).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "x-setup-title" })).toBeInTheDocument();
    expect(await screen.findByText("x-step 3")).toBeInTheDocument();
    expect(screen.getByText("x-users")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "x-refresh" })).toBeInTheDocument();
    // Missing translations fall back to the English catalog values.
    expect(screen.getByRole("heading", { name: "Counts" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Bot status" })).toBeInTheDocument();
  });
});

describe("advanced namespace localization", () => {
  it("renders translated advanced copy and falls back to English for missing keys", async () => {
    registerFixtureLocale("qps", TEST_META, {
      advanced: {
        actions: { refreshLogs: "x-refresh-logs" },
        header: { eyebrow: "x-advanced-eyebrow", title: "x-advanced-title" },
        logs: { title: "x-logs-title", updated: "x-updated {{date}}" },
      },
    });
    setActiveLocale("qps", { persist: false });

    mockFetch((request: MockRequest) => {
      if (request.method === "GET" && request.path === "/api/settings") {
        return {
          body: {
            groups: {},
            encryption_status: {},
            seeding_summary: { legacy_hide_compat: false },
          },
        };
      }
      if (request.method === "GET" && request.path === "/api/system/logs") {
        return { body: { lines: ["line-1"] } };
      }
      return undefined;
    });

    renderAdvanced();

    expect(
      await screen.findByRole("heading", { name: "x-advanced-title" }),
    ).toBeInTheDocument();
    expect(screen.getByText("x-advanced-eyebrow")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "x-logs-title" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "x-refresh-logs" })).toBeInTheDocument();
    expect(await screen.findByText(/^x-updated /)).toBeInTheDocument();
    // Missing translations fall back to the English catalog values.
    expect(
      screen.getByRole("heading", { name: "Environment import status" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Legacy settings" })).toBeInTheDocument();
  });
});
