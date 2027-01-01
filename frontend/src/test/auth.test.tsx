import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { AppRoutes } from "../App";
import { ToastProvider } from "../components/ToastProvider";
import BootstrapPage from "../pages/BootstrapPage";
import LoginPage from "../pages/LoginPage";
import { SessionProvider, useSession } from "../state/SessionContext";
import { mockFetch } from "./fetchMock";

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

function sessionPayload(overrides: Record<string, unknown> = {}) {
  return {
    authenticated: false,
    bootstrapped: false,
    csrf_token: "",
    setup_complete: false,
    user: null,
    expires_at: null,
    ...overrides,
  };
}

function renderWithSession(node: ReactNode) {
  return render(
    <ToastProvider>
      <SessionProvider>
        <MemoryRouter>{node}</MemoryRouter>
      </SessionProvider>
    </ToastProvider>,
  );
}

function SessionRefreshProbe() {
  const { session, error, refresh } = useSession();
  return (
    <div>
      <p>{session?.authenticated ? "authenticated" : "signed-out"}</p>
      <p>{error}</p>
      <button type="button" onClick={() => void refresh()}>
        Refresh session
      </button>
    </div>
  );
}

describe("First-run bootstrap and login pages", () => {
  it("validates the admin password and calls bootstrapAdmin then refreshes the session", async () => {
    let bootstrapped = false;
    const { calls } = mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/session") {
        return {
          body: sessionPayload({
            bootstrapped,
            authenticated: bootstrapped,
            csrf_token: bootstrapped ? "csrf-1" : "",
            user: bootstrapped ? ADMIN_USER : null,
          }),
        };
      }
      if (request.method === "POST" && request.path === "/api/auth/bootstrap") {
        bootstrapped = true;
        return {
          body: sessionPayload({
            bootstrapped: true,
            authenticated: true,
            csrf_token: "csrf-1",
            user: ADMIN_USER,
          }),
        };
      }
      return undefined;
    });

    renderWithSession(<BootstrapPage />);

    expect(
      screen.getByRole("heading", { name: "Create admin account" }),
    ).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Username"), { target: { value: "admin" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "short" } });
    fireEvent.change(screen.getByLabelText("Confirm password"), { target: { value: "short" } });
    fireEvent.submit(screen.getByRole("button", { name: "Create admin account" }).closest("form")!);
    expect(await screen.findByRole("alert")).toHaveTextContent("at least 12 characters");
    expect(
      calls.some((call) => call.path === "/api/auth/bootstrap"),
    ).toBe(false);

    fireEvent.change(screen.getByLabelText("Password"), {
      target: { value: "long-enough-password" },
    });
    fireEvent.change(screen.getByLabelText("Confirm password"), {
      target: { value: "different-password-1" },
    });
    fireEvent.submit(screen.getByRole("button", { name: "Create admin account" }).closest("form")!);
    expect(await screen.findByRole("alert")).toHaveTextContent("do not match");

    fireEvent.change(screen.getByLabelText("Confirm password"), {
      target: { value: "long-enough-password" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create admin account" }));

    await waitFor(() => {
      const bootstrapCall = calls.find((call) => call.path === "/api/auth/bootstrap");
      expect(bootstrapCall).toBeDefined();
      expect(bootstrapCall?.method).toBe("POST");
      expect(bootstrapCall?.body).toEqual({
        username: "admin",
        password: "long-enough-password",
      });
    });
    const sessionCalls = calls.filter(
      (call) => call.method === "GET" && call.path === "/api/session",
    );
    await waitFor(() => {
      expect(sessionCalls.length).toBeGreaterThan(1);
    });
  });

  it("shows login errors and calls login then refresh on success", async () => {
    let loggedIn = false;
    const { calls } = mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/session") {
        return {
          body: sessionPayload({
            bootstrapped: true,
            authenticated: loggedIn,
            csrf_token: loggedIn ? "csrf-1" : "",
            user: loggedIn ? ADMIN_USER : null,
          }),
        };
      }
      if (request.method === "POST" && request.path === "/api/auth/login") {
        const body = (request.body || {}) as Record<string, string>;
        if (body.password !== "long-enough-password") {
          return { status: 401, body: { detail: "Invalid username or password" } };
        }
        loggedIn = true;
        return {
          body: sessionPayload({
            bootstrapped: true,
            authenticated: true,
            csrf_token: "csrf-1",
            user: ADMIN_USER,
          }),
        };
      }
      return undefined;
    });

    renderWithSession(<LoginPage />);
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Username"), { target: { value: "admin" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "wrong-password" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid username or password");

    fireEvent.change(screen.getByLabelText("Password"), {
      target: { value: "long-enough-password" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() => {
      expect(
        calls.filter((call) => call.method === "GET" && call.path === "/api/session")
          .length,
      ).toBeGreaterThan(1);
    });
  });

  it("renders the bootstrap gate when no users exist and the login gate otherwise", async () => {
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/session") {
        return { body: sessionPayload() };
      }
      return undefined;
    });
    const first = renderWithSession(<AppRoutes />);
    expect(
      await screen.findByRole("heading", { name: "Create admin account" }),
    ).toBeInTheDocument();
    first.unmount();

    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/session") {
        return { body: sessionPayload({ bootstrapped: true }) };
      }
      return undefined;
    });
    renderWithSession(<AppRoutes />);
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
  });

  it("signs out from the layout, calls logout and returns to the login screen", async () => {
    let loggedIn = true;
    const { calls } = mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/session") {
        return {
          body: sessionPayload({
            bootstrapped: true,
            authenticated: loggedIn,
            csrf_token: loggedIn ? "csrf-1" : "",
            user: loggedIn ? ADMIN_USER : null,
          }),
        };
      }
      if (request.method === "GET" && request.path === "/api/system/status") {
        return { body: { setup_complete: true, bot_running: false, web_ui_port: 8701 } };
      }
      if (request.method === "POST" && request.path === "/api/auth/logout") {
        loggedIn = false;
        return { body: { ok: true } };
      }
      return undefined;
    });

    renderWithSession(<AppRoutes />);

    expect(await screen.findByText(/Signed in as/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    expect(screen.getByRole("link", { name: /Users/ })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));

    await waitFor(() => {
      expect(
        calls.some(
          (call) => call.method === "POST" && call.path === "/api/auth/logout",
        ),
      ).toBe(true);
    });
    expect(
      await screen.findByRole("heading", { name: "Sign in" }),
    ).toBeInTheDocument();
  });

  it("hides the Users navigation item from restricted users lacking users:manage", async () => {
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/session") {
        return {
          body: sessionPayload({
            bootstrapped: true,
            authenticated: true,
            csrf_token: "csrf-1",
            user: { ...ADMIN_USER, is_admin: false, permissions: ["settings:read"] },
          }),
        };
      }
      if (request.method === "GET" && request.path === "/api/system/status") {
        return { body: { setup_complete: true, bot_running: false, web_ui_port: 8701 } };
      }
      return undefined;
    });

    renderWithSession(<AppRoutes />);
    expect(await screen.findByText(/Signed in as/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    expect(screen.queryByRole("link", { name: /Users/ })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /My account/ })).toBeInTheDocument();
  });

  it("recovers from a single 405 session response via retry instead of the unreachable screen", async () => {
    let attempts = 0;
    const { calls } = mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/session") {
        attempts += 1;
        if (attempts === 1) {
          return { status: 405, body: { detail: "Method Not Allowed" } };
        }
        return { body: sessionPayload({ bootstrapped: true }) };
      }
      return undefined;
    });

    renderWithSession(<AppRoutes />);

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "Could not reach usherr" }),
    ).not.toBeInTheDocument();
    expect(
      calls.filter((call) => call.method === "GET" && call.path === "/api/session").length,
    ).toBeGreaterThan(1);
  });

  it("shows the retry screen when /api/session keeps returning 405", async () => {
    const { calls } = mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/session") {
        return { status: 405, body: { detail: "Method Not Allowed" } };
      }
      return undefined;
    });

    renderWithSession(<AppRoutes />);

    expect(
      await screen.findByRole("heading", { name: "Could not reach usherr" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Sign in" })).not.toBeInTheDocument();
    expect(screen.getByText("Method Not Allowed")).toBeInTheDocument();
    await waitFor(() => {
      expect(
        calls.filter((call) => call.method === "GET" && call.path === "/api/session"),
      ).toHaveLength(2);
    });
  });

  it("preserves an existing session when a refresh gets 405", async () => {
    let sessionCalls = 0;
    const { calls } = mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/session") {
        sessionCalls += 1;
        if (sessionCalls === 1) {
          return {
            body: sessionPayload({
              bootstrapped: true,
              authenticated: true,
              csrf_token: "csrf-1",
              user: ADMIN_USER,
            }),
          };
        }
        return { status: 405, body: { detail: "Method Not Allowed" } };
      }
      return undefined;
    });

    render(
      <SessionProvider>
        <SessionRefreshProbe />
      </SessionProvider>,
    );

    expect(await screen.findByText("authenticated")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Refresh session" }));

    expect(await screen.findByText("Method Not Allowed")).toBeInTheDocument();
    expect(screen.getByText("authenticated")).toBeInTheDocument();
    expect(screen.queryByText("signed-out")).not.toBeInTheDocument();
    await waitFor(() => {
      expect(
        calls.filter((call) => call.method === "GET" && call.path === "/api/session"),
      ).toHaveLength(3);
    });
  });

  it("falls back to the login gate when /api/session keeps returning 401", async () => {
    const { calls } = mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/session") {
        return { status: 401, body: { detail: "Unauthorized" } };
      }
      return undefined;
    });

    renderWithSession(<AppRoutes />);

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "Could not reach usherr" }),
    ).not.toBeInTheDocument();
    await waitFor(() => {
      expect(
        calls.filter((call) => call.method === "GET" && call.path === "/api/session"),
      ).toHaveLength(2);
    });
  });

  it("surfaces logout failures via a toast", async () => {
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/session") {
        return {
          body: sessionPayload({
            bootstrapped: true,
            authenticated: true,
            csrf_token: "csrf-1",
            user: ADMIN_USER,
          }),
        };
      }
      if (request.method === "GET" && request.path === "/api/system/status") {
        return { body: { setup_complete: true, bot_running: false, web_ui_port: 8701 } };
      }
      if (request.method === "POST" && request.path === "/api/auth/logout") {
        return { status: 403, body: { detail: "Invalid CSRF token" } };
      }
      return undefined;
    });

    renderWithSession(<AppRoutes />);
    expect(await screen.findByText(/Signed in as/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(await screen.findByText("Invalid CSRF token")).toBeInTheDocument();
  });
});
