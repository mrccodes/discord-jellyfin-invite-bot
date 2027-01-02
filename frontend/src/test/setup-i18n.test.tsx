import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { setCsrfToken } from "../api/client";
import { ToastProvider } from "../components/ToastProvider";
import setupEn from "../i18n/locales/en/setup.json";
import SetupPage from "../pages/SetupPage";
import { mockFetch } from "./fetchMock";
import { registerFixtureLocale, setActiveLocale } from "./i18nTestUtils";

const TEST_META = { nativeName: "Test", englishName: "Test", dir: "ltr" };

const WIZARD_FIELD_KEYS = [
  "discord.token",
  "discord.guild_id",
  "discord.admin_channel_id",
  "discord.invites_channel_id",
  "discord.onboarding_role_id",
  "discord.member_role_id",
  "wizarr.url",
  "wizarr.public_url",
  "wizarr.api_key",
  "wizarr.server_ids",
  "wizarr.library_ids",
  "wizarr.expires_days",
  "wizarr.duration",
  "wizarr.allow_downloads",
  "wizarr.allow_live_tv",
  "jellyfin.url",
  "jellyfin.api_key",
  "seerr.url",
  "seerr.api_key",
  "questorr.url",
  "questorr.username",
  "questorr.password",
  "onboarding.auto_invite",
  "onboarding.self_serve",
  "roles.allowed_role_ids",
  "roles.watch_role_ids",
  "lifecycle.max_duration_days",
  "lifecycle.guestpass_expiry_action",
  "lifecycle.kick_delete_seerr",
];

function renderSetup() {
  return render(
    <ToastProvider>
      <MemoryRouter initialEntries={["/setup"]}>
        <SetupPage />
      </MemoryRouter>
    </ToastProvider>,
  );
}

function setupState(overrides: Record<string, unknown> = {}) {
  return {
    step: 1,
    completed_steps: [],
    draft: {},
    configured_secrets: [],
    masked_secrets: {},
    sources: {},
    seeding_summary: { env_seeded: [] },
    encryption_status: { enabled: true, key_configured: true },
    checks: [],
    ...overrides,
  };
}

function getPath(source: unknown, path: string): unknown {
  return path.split(".").reduce<unknown>((current, part) => {
    if (current && typeof current === "object" && part in (current as Record<string, unknown>)) {
      return (current as Record<string, unknown>)[part];
    }
    return undefined;
  }, source);
}

describe("setup namespace localization", () => {
  it("resolves translated step copy, field labels, placeholders and help text", async () => {
    registerFixtureLocale("de-DE", TEST_META, {
      setup: {
        steps: { "3": { title: "x-step3-title" } },
        nav: { stepsAria: "x-nav" },
        badges: { importedFromEnv: "x-imported" },
        fields: {
          discord: {
            onboarding_role_id: {
              label: "x-onboarding-label",
              help: "x-onboarding-help",
              placeholder: "x-onboarding-placeholder",
            },
          },
        },
      },
    });
    setActiveLocale("de-DE", { persist: false });
    setCsrfToken("setup-csrf");
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/setup/state") {
        return {
          body: setupState({
            step: 3,
            draft: { "discord.onboarding_role_id": "111" },
            sources: { "discord.onboarding_role_id": "env" },
            seeding_summary: { env_seeded: ["USER_DEFAULT_DISCORD_ROLE_ID"] },
          }),
        };
      }
      if (request.method === "POST" && request.path === "/api/setup/draft") {
        return { body: { ok: true } };
      }
      return undefined;
    });

    renderSetup();

    expect(
      await screen.findByRole("heading", { name: "x-step3-title" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "x-nav" })).toBeInTheDocument();
    const input = await screen.findByLabelText(/x-onboarding-label/);
    expect(input).toHaveAttribute("placeholder", "x-onboarding-placeholder");
    expect(screen.getByText("x-onboarding-help")).toBeInTheDocument();
    expect(screen.getAllByText(/x-imported/).length).toBeGreaterThan(0);
    // Untranslated keys fall back to the English source catalog.
    expect(
      screen.getByText(/Onboard new members with an onboarding role/),
    ).toBeInTheDocument();
  });

  it("uses the translated field label in validation errors and resolves known setup checks", async () => {
    registerFixtureLocale("de-DE", TEST_META, {
      setup: {
        actions: { next: "x-next" },
        checks: {
          configuration: {
            label: "x-config-label",
            detail: "x-config-detail",
          },
        },
        fields: {
          discord: {
            token: { label: "x-token-label" },
          },
        },
      },
    });
    setActiveLocale("de-DE", { persist: false });
    setCsrfToken("setup-csrf");
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/setup/state") {
        return {
          body: setupState({
            step: 2,
            checks: [
              {
                label: "Configuration",
                name: "configuration",
                ok: true,
                status: "ok",
                detail: "All required settings are present",
              },
              {
                label: "Encryption",
                name: "encryption",
                ok: false,
                status: "warning",
                detail: "backend detail",
              },
            ],
          }),
        };
      }
      if (request.method === "POST" && request.path === "/api/setup/draft") {
        return { body: { ok: true } };
      }
      return undefined;
    });

    renderSetup();

    expect(
      await screen.findByText(/x-config-label: ok — x-config-detail/),
    ).toBeInTheDocument();
    expect(screen.getByText(/Encryption: warning — backend detail/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "x-next" }));
    expect(await screen.findByText("x-token-label is required.")).toBeInTheDocument();
  });

  it("has English label and help entries for every wizard field and preserved setup checks", () => {
    for (const key of WIZARD_FIELD_KEYS) {
      expect(typeof getPath(setupEn, `fields.${key}.label`)).toBe("string");
      expect(typeof getPath(setupEn, `fields.${key}.help`)).toBe("string");
    }
    expect(getPath(setupEn, "fields.wizarr.expires_days.options.oneDay")).toBe("1 day");
    expect(
      getPath(setupEn, "fields.lifecycle.guestpass_expiry_action.options.disable"),
    ).toBe("Disable Jellyfin access (reversible)");
    expect(setupEn.checks.configuration).toEqual({
      detail: "All required settings are present",
      label: "Configuration",
    });
    expect(setupEn.checks.encryption).toEqual({
      detail: "Secrets are encrypted at rest",
      label: "Encryption",
    });
  });
});
