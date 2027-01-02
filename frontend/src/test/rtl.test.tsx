import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { Layout } from "../components/Layout";
import { ToastProvider } from "../components/ToastProvider";
import LoginPage from "../pages/LoginPage";
import { SessionProvider } from "../state/SessionContext";
import { mockFetch } from "./fetchMock";
import {
  getActiveLocale,
  registerArabicFixture,
  setActiveLocale,
} from "./i18nTestUtils";

const ADMIN_USER = {
  id: 1,
  username: "admin",
  is_admin: true,
  permissions: ["settings:read", "setup:manage"],
  disabled: false,
};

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

const stylesPath = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "../styles.css",
);

describe("RTL readiness with the test-only ar fixture", () => {
  it("renders the shell in dir=rtl with translated direction, skip link and selector", async () => {
    registerArabicFixture();
    setActiveLocale("ar", { persist: false });
    expect(getActiveLocale()).toBe("ar");
    expect(document.documentElement.lang).toBe("ar");
    expect(document.documentElement.dir).toBe("rtl");

    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/session") {
        return { body: sessionPayload() };
      }
      if (request.method === "GET" && request.path === "/api/system/status") {
        return { body: { setup_complete: true, bot_running: false, web_ui_port: 8701 } };
      }
      return undefined;
    });

    render(
      <ToastProvider>
        <SessionProvider>
          <MemoryRouter initialEntries={["/"]}>
            <Routes>
              <Route element={<Layout />}>
                <Route index element={<div>Home</div>} />
              </Route>
            </Routes>
          </MemoryRouter>
        </SessionProvider>
      </ToastProvider>,
    );

    expect(await screen.findByText(/Signed in as/)).toBeInTheDocument();
    const skip = screen.getByRole("link", { name: "Skip to content" });
    expect(skip).toHaveAttribute("href", "#main-content");
    expect(document.getElementById("main-content")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Toggle navigation" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Toggle color theme" })).toBeInTheDocument();
    expect(screen.getByRole("complementary", { name: "Main navigation" })).toBeInTheDocument();

    const select = screen.getByRole("combobox", { name: "Language" });
    expect(select).toHaveValue("ar");
    expect(screen.getByRole("option", { name: "العربية" })).toHaveAttribute("lang", "ar");
    expect(screen.getByRole("option", { name: "English" })).toHaveAttribute("lang", "en");

    select.focus();
    fireEvent.change(select, { target: { value: "en" } });
    expect(select).toHaveFocus();
    expect(document.documentElement.dir).toBe("ltr");
    expect(document.documentElement.lang).toBe("en");
    expect(window.localStorage.getItem("usherr-locale")).toBe("en");
    expect(screen.getByRole("status")).toHaveTextContent("Language changed to English");
  });

  it("renders the login screen in dir=rtl with labelled controls and selector", async () => {
    registerArabicFixture();
    setActiveLocale("ar", { persist: false });
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/session") {
        return {
          body: sessionPayload({ authenticated: false, user: null, setup_complete: false }),
        };
      }
      return undefined;
    });

    render(
      <ToastProvider>
        <SessionProvider>
          <MemoryRouter initialEntries={["/login"]}>
            <LoginPage />
          </MemoryRouter>
        </SessionProvider>
      </ToastProvider>,
    );

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(document.documentElement.dir).toBe("rtl");
    expect(screen.getByRole("combobox", { name: "Language" })).toHaveValue("ar");
    expect(screen.getByLabelText("Username")).toHaveFocus();
    expect(screen.getByLabelText("Password")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign in" })).toBeInTheDocument();
  });

  it("keeps styles.css free of physical directional declarations", () => {
    const css = fs.readFileSync(stylesPath, "utf8");
    expect(css).not.toMatch(/(^|[;{\s])(margin|padding)-(left|right)(-[a-z]+)?\s*:/m);
    expect(css).not.toMatch(/(^|[;{\s])border-(left|right)(-[a-z]+)?\s*:/m);
    expect(css).not.toMatch(/text-align\s*:\s*(left|right)\b/);
    expect(css).not.toMatch(/(^|[;{\s])(left|right)\s*:\s*[^;]+;/m);
    expect(css).toContain("inset-inline-start");
    expect(css).toContain("inset-inline-end");
    expect(css).toContain("margin-inline-end");
    expect(css).toContain("margin-inline-start");
    expect(css).toContain("padding-inline-start");
    expect(css).toContain("border-inline-start");
    expect(css).toContain("border-inline-start-color");
    expect(css).toContain("text-align: start");
    expect(css).toContain("text-align: end");
    expect(css).toContain('html[dir="rtl"]');
  });
});
