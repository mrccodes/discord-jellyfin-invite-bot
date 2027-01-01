import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import DashboardPage from "../pages/DashboardPage";
import { mockFetch, type MockRequest } from "./fetchMock";

function renderDashboard() {
  return render(
    <MemoryRouter initialEntries={["/"]}>
      <DashboardPage />
    </MemoryRouter>,
  );
}

function systemStatus(overrides: Record<string, unknown> = {}) {
  return {
    version: "1.0.0",
    setup_complete: true,
    bot_running: false,
    bot_state: "stopped",
    bot_error: null,
    web_ui_port: 8701,
    encryption: { enabled: false },
    counts: {},
    last_events: [],
    ...overrides,
  };
}

function baseHandler(statusOverride: Record<string, unknown>) {
  return (request: MockRequest) => {
    if (request.method === "GET" && request.path === "/api/system/status") {
      return { body: systemStatus(statusOverride) };
    }
    if (request.method === "GET" && request.path === "/api/setup/state") {
      return {
        body: {
          step: 1,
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
    if (request.method === "POST" && request.path === "/api/system/bot/restart") {
      return { body: { ok: true, bot_state: "starting" } };
    }
    return undefined;
  };
}

describe("Dashboard bot failure banner", () => {
  it("shows bot_error with setup link and restart action", async () => {
    const errorText =
      "Discord rejected slash-command sync (403 / 50001 Missing Access): the bot is not in the configured guild.";
    const { calls } = mockFetch(baseHandler({ bot_state: "error", bot_error: errorText }));

    renderDashboard();

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Discord bot problem");
    expect(alert).toHaveTextContent(errorText);

    const setupLink = screen.getByRole("link", { name: "Open Discord setup" });
    expect(setupLink).toHaveAttribute("href", "/setup");

    const restart = screen.getByRole("button", { name: "Restart bot" });
    fireEvent.click(restart);

    await waitFor(() => {
      expect(
        calls.some(
          (call) =>
            call.method === "POST" && call.path === "/api/system/bot/restart",
        ),
      ).toBe(true);
    });
  });

  it("shows a failure banner for the needs_intents state even without bot_error", async () => {
    mockFetch(baseHandler({ bot_state: "needs_intents", bot_error: null }));

    renderDashboard();

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/Server Members Intent/);
    expect(screen.getByRole("link", { name: "Open Discord setup" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Restart bot" })).toBeInTheDocument();
  });
});
