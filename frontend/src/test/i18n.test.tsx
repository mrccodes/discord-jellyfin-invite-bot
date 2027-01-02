import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { api } from "../api/client";
import type { DocIndexEntry } from "../api/types";
import { LanguageSelector } from "../components/LanguageSelector";
import { Layout } from "../components/Layout";
import { ToastProvider } from "../components/ToastProvider";
import { i18n, translateRaw } from "../i18n";
import LoginPage from "../pages/LoginPage";
import { SessionProvider } from "../state/SessionContext";
import { mockFetch } from "./fetchMock";
import {
  getActiveLocale,
  getSupportedLocales,
  registerArabicFixture,
  registerEnglishFixture,
  registerGermanFixture,
  resetI18n,
  resolveLocale,
  resolveMatrixCases,
  setActiveLocale,
} from "./i18nTestUtils";

function sessionPayload(overrides: Record<string, unknown> = {}) {
  return {
    authenticated: false,
    bootstrapped: true,
    csrf_token: "",
    setup_complete: false,
    user: null,
    expires_at: null,
    ...overrides,
  };
}

const ADMIN_USER = {
  id: 1,
  username: "admin",
  is_admin: true,
  permissions: ["settings:read", "setup:manage"],
  disabled: false,
};

describe("resolveLocale", () => {
  it.each(resolveMatrixCases)("$name", ({ preferred, supported, expected }) => {
    expect(resolveLocale(preferred, supported)).toBe(expected);
  });

  it("accepts string input and ignores non-string entries", () => {
    expect(resolveLocale("de-AT", ["en", "de-DE"])).toBe("de-DE");
    expect(resolveLocale(null, ["en", "de-DE"])).toBe("en");
    expect(
      resolveLocale([42 as unknown as string, "pt-PT"], ["en", "pt-BR", "pt-PT"]),
    ).toBe("pt-PT");
  });
});

describe("i18n initialization, fallback, and persistence", () => {
  it("starts with production discovery only containing English and no fixtures", () => {
    expect(getSupportedLocales().map((locale) => locale.code)).toEqual(["en"]);
    expect(getActiveLocale()).toBe("en");
    expect(i18n.language).toBe("en");
  });

  it("falls back to English for missing keys and empty or whitespace-only values", () => {
    registerEnglishFixture();
    registerGermanFixture();
    setActiveLocale("de-DE", { persist: false });

    expect(getActiveLocale()).toBe("de-DE");
    expect(translateRaw("greeting")).toBe("Hallo");
    expect(translateRaw("missingInGerman")).toBe("English fallback");
    expect(translateRaw("emptyValue")).toBe("English source value");
    expect(translateRaw("whitespaceValue")).toBe("English whitespace fallback");
    expect(translateRaw("interpolated", { name: "Ada" })).toBe("Hallo Ada");
    expect(translateRaw("items", { count: 1 })).toBe("1 Eintrag");
    expect(translateRaw("items", { count: 2 })).toBe("2 Einträge");
    expect(translateRaw("title", { ns: "dashboard" })).toBe("Übersicht");
    expect(translateRaw("fields.discord.locale.label", { ns: "settings" })).toBe(
      "Bot-Sprache",
    );
  });

  it("persists only explicit language selections in localStorage", () => {
    registerGermanFixture();
    setActiveLocale("de-DE", { persist: false });
    expect(window.localStorage.getItem("usherr-locale")).toBeNull();

    setActiveLocale("de-DE");
    expect(window.localStorage.getItem("usherr-locale")).toBe("de-DE");
    expect(getActiveLocale()).toBe("de-DE");

    window.localStorage.setItem("usherr-theme", "dark");
    setActiveLocale("en");
    expect(window.localStorage.getItem("usherr-locale")).toBe("en");
    expect(window.localStorage.getItem("usherr-theme")).toBe("dark");
  });

  it("updates html lang/dir and document title, including RTL", () => {
    registerEnglishFixture();
    registerGermanFixture();
    registerArabicFixture();

    setActiveLocale("de-DE", { persist: false });
    expect(document.documentElement.lang).toBe("de-DE");
    expect(document.documentElement.dir).toBe("ltr");
    expect(document.title).toBe("usherr — Einrichtung & Web UI");

    setActiveLocale("ar", { persist: false });
    expect(document.documentElement.lang).toBe("ar");
    expect(document.documentElement.dir).toBe("rtl");
    expect(document.title).toBe("usherr — الإعداد وواجهة الويب");
    expect(translateRaw("greeting")).toBe("مرحبا");
  });

  it("removes fixture locales and resources after resetI18n", () => {
    registerEnglishFixture();
    registerGermanFixture();
    registerArabicFixture();
    setActiveLocale("de-DE", { persist: false });
    expect(getSupportedLocales().map((locale) => locale.code)).toEqual([
      "en",
      "ar",
      "de-DE",
    ]);
    expect(i18n.hasResourceBundle("de-DE", "common")).toBe(true);

    resetI18n();

    expect(getSupportedLocales().map((locale) => locale.code)).toEqual(["en"]);
    expect(getActiveLocale()).toBe("en");
    expect(i18n.language).toBe("en");
    expect(i18n.hasResourceBundle("de-DE", "common")).toBe(false);
    expect(i18n.hasResourceBundle("ar", "common")).toBe(false);
    expect(translateRaw("greeting")).not.toBe("Hallo");
    expect(document.documentElement.lang).toBe("en");
    expect(document.documentElement.dir).toBe("ltr");
  });
});

describe("LanguageSelector", () => {
  it("is hidden when only English is available", () => {
    const { container } = render(<LanguageSelector />);
    expect(container).toBeEmptyDOMElement();
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
  });

  it("renders a labelled native select with autonym options and lang attributes", () => {
    registerGermanFixture();
    registerArabicFixture();
    render(<LanguageSelector />);

    const select = screen.getByRole("combobox", { name: "Language" });
    expect(select.tagName).toBe("SELECT");
    const options = screen.getAllByRole("option");
    expect(options.map((option) => option.getAttribute("value"))).toEqual(["en", "ar", "de-DE"]);
    const english = screen.getByRole("option", { name: "English" });
    const german = screen.getByRole("option", { name: "Deutsch" });
    const arabic = screen.getByRole("option", { name: "العربية" });
    expect(english).toHaveAttribute("lang", "en");
    expect(german).toHaveAttribute("lang", "de-DE");
    expect(arabic).toHaveAttribute("lang", "ar");
  });

  it("switches language without reload, persists, announces, and preserves focus", () => {
    registerGermanFixture();
    render(<LanguageSelector />);
    const select = screen.getByRole("combobox", { name: "Language" });

    const status = screen.getByRole("status");
    expect(status).toHaveAttribute("aria-live", "polite");
    expect(status).toHaveClass("sr-only");
    expect(status).toHaveTextContent("");

    select.focus();
    expect(select).toHaveFocus();
    fireEvent.change(select, { target: { value: "de-DE" } });

    expect(screen.getByRole("combobox", { name: "Language" })).toBe(select);
    expect(select).toHaveFocus();
    expect(getActiveLocale()).toBe("de-DE");
    expect(i18n.language).toBe("de-DE");
    expect(window.localStorage.getItem("usherr-locale")).toBe("de-DE");
    expect(document.documentElement.lang).toBe("de-DE");
    expect(status).toHaveTextContent("Language changed to Deutsch");
  });

  it("is integrated into the login screen when multiple locales exist", async () => {
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/session") {
        return { body: sessionPayload() };
      }
      return undefined;
    });

    const first = render(
      <ToastProvider>
        <SessionProvider>
          <MemoryRouter>
            <LoginPage />
          </MemoryRouter>
        </SessionProvider>
      </ToastProvider>,
    );
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: "Language" })).not.toBeInTheDocument();
    first.unmount();

    registerGermanFixture();
    render(
      <ToastProvider>
        <SessionProvider>
          <MemoryRouter>
            <LoginPage />
          </MemoryRouter>
        </SessionProvider>
      </ToastProvider>,
    );
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Language" })).toBeInTheDocument();
  });

  it("is integrated into the Layout topbar when multiple locales exist", async () => {
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/session") {
        return {
          body: sessionPayload({
            authenticated: true,
            bootstrapped: true,
            setup_complete: true,
            user: ADMIN_USER,
          }),
        };
      }
      if (request.method === "GET" && request.path === "/api/system/status") {
        return { body: { setup_complete: true, bot_running: false, web_ui_port: 8701 } };
      }
      return undefined;
    });
    registerGermanFixture();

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
    expect(screen.getByRole("combobox", { name: "Language" })).toBeInTheDocument();
  });
});

describe("API client locale header", () => {
  it("sends the active locale as X-Usherr-Locale and updates after a language change", async () => {
    registerGermanFixture();
    const { calls } = mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/session") {
        return { body: sessionPayload() };
      }
      return undefined;
    });

    setActiveLocale("de-DE", { persist: false });
    await api.getSession();
    expect(calls.at(-1)?.headers["x-usherr-locale"]).toBe("de-DE");

    setActiveLocale("en", { persist: false });
    await api.getSession();
    expect(calls.at(-1)?.headers["x-usherr-locale"]).toBe("en");
  });

  it("exposes optional lang/base metadata on DocIndexEntry", () => {
    const entry: DocIndexEntry = {
      slug: "getting-started.de-DE",
      title: "Erste Schritte",
      section: "Getting Started",
      lang: "de-DE",
      base: "getting-started",
    };
    expect(entry.lang).toBe("de-DE");
    expect(entry.base).toBe("getting-started");
  });
});
