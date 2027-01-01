import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { AppRoutes } from "../App";
import { ToastProvider } from "../components/ToastProvider";
import { SessionProvider } from "../state/SessionContext";
import { mockFetch, type MockRequest } from "./fetchMock";

const ADMIN_USER = {
  id: 1,
  username: "admin",
  is_admin: true,
  permissions: [
    "settings:read",
    "settings:write",
    "webhooks:read",
    "webhooks:write",
    "security:reveal",
    "security:manage",
    "users:manage",
    "setup:manage",
  ],
  disabled: false,
};

const RESTRICTED_USER = {
  ...ADMIN_USER,
  id: 2,
  username: "viewer",
  is_admin: false,
  permissions: ["settings:read"],
};

const EMOJI_PATTERN =
  /[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}\u{2630}]/u;

function sessionPayload(overrides: Record<string, unknown> = {}) {
  return {
    authenticated: true,
    bootstrapped: true,
    csrf_token: "csrf-1",
    setup_complete: true,
    user: ADMIN_USER,
    expires_at: null,
    ...overrides,
  };
}

function renderApp(
  {
    user = ADMIN_USER,
    setupComplete = true,
  }: { user?: typeof ADMIN_USER; setupComplete?: boolean } = {},
  initialPath = "/account",
) {
  mockFetch((request: MockRequest) => {
    if (request.method === "GET" && request.path === "/api/session") {
      return {
        body: sessionPayload({
          user,
          setup_complete: setupComplete,
        }),
      };
    }
    if (request.method === "GET" && request.path === "/api/system/status") {
      return {
        body: {
          setup_complete: setupComplete,
          bot_running: false,
          bot_state: "stopped",
          web_ui_port: 8701,
          encryption: { enabled: false },
          counts: {},
          last_events: [],
        },
      };
    }
    return undefined;
  });
  return render(
    <ToastProvider>
      <SessionProvider>
        <MemoryRouter initialEntries={[initialPath]}>
          <AppRoutes />
        </MemoryRouter>
      </SessionProvider>
    </ToastProvider>,
  );
}

describe("Navigation layout", () => {
  it("renders the restructured nav, hides setup when complete, links the brand to / and uses no emojis", async () => {
    renderApp();

    expect(
      await screen.findByRole("heading", { level: 1, name: "My account" }),
    ).toBeInTheDocument();

    const brand = screen.getByRole("link", { name: "usherr" });
    expect(brand).toHaveAttribute("href", "/");

    expect(screen.queryByRole("link", { name: "Setup" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Dashboard" })).toHaveAttribute("href", "/");
    expect(screen.getByRole("link", { name: "Documentation" })).toHaveAttribute(
      "href",
      "/docs",
    );
    expect(screen.getByRole("link", { name: "Translate" })).toHaveAttribute(
      "href",
      "/translate",
    );

    const externalGithub = screen
      .getAllByRole("link", { name: "GitHub" })
      .find((link) => link.getAttribute("href") === "https://github.com/mrccodes/usherr");
    expect(externalGithub).toBeDefined();
    expect(externalGithub).toHaveAttribute("target", "_blank");
    expect(externalGithub).toHaveAttribute("rel", "noreferrer");
    expect(externalGithub?.querySelector("svg.nav-icon")).not.toBeNull();
    expect(
      screen.getByRole("link", { name: "Dashboard" }).querySelector("svg.nav-icon"),
    ).not.toBeNull();

    const settingsToggle = screen.getByRole("button", { name: "Settings" });
    expect(settingsToggle).toHaveAttribute("aria-expanded", "true");
    const subnav = document.getElementById("settings-subnav");
    expect(subnav).not.toBeNull();
    const subnavScope = within(subnav as HTMLElement);
    expect(subnavScope.getByText("Configuration")).toBeInTheDocument();
    expect(subnavScope.getByRole("link", { name: "Discord" })).toHaveAttribute(
      "href",
      "/discord",
    );
    expect(subnavScope.getByRole("link", { name: "Media Stack" })).toHaveAttribute(
      "href",
      "/media",
    );
    expect(
      subnavScope.getByRole("link", { name: "Onboarding & Lifecycle" }),
    ).toHaveAttribute("href", "/lifecycle");
    expect(subnavScope.getByRole("link", { name: "Webhooks" })).toHaveAttribute(
      "href",
      "/webhooks",
    );
    expect(subnavScope.getByRole("link", { name: "Security" })).toHaveAttribute(
      "href",
      "/security",
    );
    expect(subnavScope.getByRole("link", { name: "Users" })).toHaveAttribute(
      "href",
      "/users",
    );
    expect(subnavScope.getByRole("link", { name: "My account" })).toHaveAttribute(
      "href",
      "/account",
    );
    expect(subnavScope.getByRole("link", { name: "Advanced" })).toHaveAttribute(
      "href",
      "/advanced",
    );

    expect(screen.queryByText(/Default port 8701/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Port 8701/)).not.toBeInTheDocument();

    const themeToggle = screen.getByRole("button", { name: "Toggle color theme" });
    expect(themeToggle.textContent).toMatch(/^(Light|Dark)$/);
    expect(screen.getByRole("button", { name: "Sign out" })).toHaveClass("btn-outline");

    expect(document.body.textContent || "").not.toMatch(EMOJI_PATTERN);
  });

  it("shows Setup only when setup is incomplete", async () => {
    renderApp({ setupComplete: false });

    expect(await screen.findByText(/Signed in as/)).toBeInTheDocument();
    const setupLink = screen.getByRole("link", { name: "Setup" });
    expect(setupLink).toHaveAttribute("href", "/setup");
  });

  it("filters settings sub-nav by permissions and toggles on click", async () => {
    renderApp({ user: RESTRICTED_USER });

    expect(await screen.findByText(/Signed in as/)).toBeInTheDocument();
    const settingsToggle = screen.getByRole("button", { name: "Settings" });
    expect(settingsToggle).toHaveAttribute("aria-expanded", "true");

    const subnav = document.getElementById("settings-subnav") as HTMLElement;
    const subnavScope = within(subnav);
    expect(subnavScope.getByRole("link", { name: "Discord" })).toBeInTheDocument();
    expect(subnavScope.getByRole("link", { name: "Media Stack" })).toBeInTheDocument();
    expect(
      subnavScope.getByRole("link", { name: "Onboarding & Lifecycle" }),
    ).toBeInTheDocument();
    expect(subnavScope.getByRole("link", { name: "Security" })).toBeInTheDocument();
    expect(subnavScope.getByRole("link", { name: "My account" })).toBeInTheDocument();
    expect(subnavScope.getByRole("link", { name: "Advanced" })).toBeInTheDocument();
    expect(subnavScope.queryByRole("link", { name: "Webhooks" })).not.toBeInTheDocument();
    expect(subnavScope.queryByRole("link", { name: "Users" })).not.toBeInTheDocument();

    fireEvent.click(settingsToggle);
    expect(settingsToggle).toHaveAttribute("aria-expanded", "false");
    expect(document.getElementById("settings-subnav")).toBeNull();

    fireEvent.click(settingsToggle);
    expect(settingsToggle).toHaveAttribute("aria-expanded", "true");
    expect(document.getElementById("settings-subnav")).not.toBeNull();
  });
});
