import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import type { SettingEntry } from "../api/types";
import { ToastProvider } from "../components/ToastProvider";
import DiscordPage from "../pages/DiscordPage";
import SecurityPage from "../pages/SecurityPage";
import {
  settingHelp,
  settingLabel,
  validateSettingValue,
} from "../utils/settings";
import { mockFetch } from "./fetchMock";
import {
  registerGermanFixture,
  setActiveLocale,
} from "./i18nTestUtils";

describe("Settings secret masking and reveal", () => {
  it("never renders plaintext secrets until Reveal is clicked, and toggles back to hidden", async () => {
    const { calls } = mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/settings") {
        return {
          body: {
            groups: {
              discord: [
                {
                  key: "discord.token",
                  label: "Discord Bot Token",
                  value: "••••abcd",
                  masked: "••••abcd",
                  configured: true,
                  encrypted: true,
                  source: "env",
                  type: "secret",
                  help: "From the Discord Developer Portal.",
                  required: true,
                },
              ],
            },
            encryption_status: { enabled: true, key_configured: true },
            seeding_summary: { env_seeded: ["DISCORD_TOKEN"] },
          },
        };
      }
      if (
        request.method === "GET" &&
        request.path === "/api/settings/discord.token/reveal"
      ) {
        return { body: { value: "super-secret-token" } };
      }
      return undefined;
    });

    render(
      <ToastProvider>
        <MemoryRouter>
          <DiscordPage />
        </MemoryRouter>
      </ToastProvider>,
    );

    const input = await screen.findByLabelText(/Discord Bot Token/);
    expect(input).toHaveAttribute("type", "password");
    expect(input).toHaveValue("");
    expect(input).toHaveAttribute("placeholder", "••••abcd");
    expect(screen.queryByText("super-secret-token")).not.toBeInTheDocument();
    expect(screen.getByText("Encrypted")).toBeInTheDocument();
    expect(screen.getByText("Imported from environment")).toBeInTheDocument();

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Reveal" }));
    });
    const revealed = await screen.findByTestId(
      "revealed-discord.token",
      {},
      { timeout: 10000 },
    );
    expect(revealed).toHaveTextContent("super-secret-token");
    expect(input).toHaveValue("");
    expect(input).toHaveAttribute("type", "password");
    expect(
      calls.some(
        (call) =>
          call.method === "GET" &&
          call.path === "/api/settings/discord.token/reveal",
      ),
    ).toBe(true);

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Hide" }));
    });
    await waitFor(
      () => {
        expect(screen.queryByTestId("revealed-discord.token")).not.toBeInTheDocument();
      },
      { timeout: 10000 },
    );
  });

  it("disables readonly settings and hides Reveal", async () => {
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/settings") {
        return {
          body: {
            groups: {
              webui: [
                {
                  key: "security.encryption_key",
                  label: "Encryption Key",
                  value: "••••key1",
                  masked: "••••key1",
                  configured: true,
                  encrypted: false,
                  source: "env",
                  type: "secret",
                  help: "Bootstrap key.",
                  required: false,
                  readonly: true,
                },
              ],
            },
            encryption_status: { enabled: true, key_configured: true },
            seeding_summary: { env_seeded: [] },
          },
        };
      }
      return undefined;
    });

    render(
      <ToastProvider>
        <MemoryRouter>
          <SecurityPage />
        </MemoryRouter>
      </ToastProvider>,
    );

    const input = await screen.findByLabelText(/Encryption Key/);
    expect(input).toBeDisabled();
    expect(screen.getByText("Read-only")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reveal" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save" })).toBeDisabled();
  });
});

describe("Settings catalog labels, fallbacks and validation", () => {
  it("prefers catalog label and help while falling back to backend fields for unknown keys", async () => {
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/settings") {
        return {
          body: {
            groups: {
              discord: [
                {
                  key: "discord.locale",
                  label: "Backend Locale Label",
                  value: "en",
                  source: "ui",
                  type: "str",
                  help: "Backend locale help.",
                },
                {
                  key: "custom.unknown",
                  label: "Backend Custom Label",
                  value: "value",
                  source: "ui",
                  type: "str",
                  help: "Backend custom help.",
                },
              ],
            },
            encryption_status: { enabled: true, key_configured: true },
            seeding_summary: { env_seeded: [] },
          },
        };
      }
      return undefined;
    });

    render(
      <ToastProvider>
        <MemoryRouter>
          <DiscordPage />
        </MemoryRouter>
      </ToastProvider>,
    );

    expect(await screen.findByLabelText("Discord Bot Language")).toBeInTheDocument();
    expect(
      screen.getByText(
        "Default language for Discord bot replies, direct messages and admin notices (e.g. en, de-DE). Independent of the Web UI language.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Backend Custom Label")).toBeInTheDocument();
    expect(screen.getByText("Backend custom help.")).toBeInTheDocument();
  });

  it("renders both locale settings from the English catalog", () => {
    const discordLocale = {
      key: "discord.locale",
      label: "Backend label",
      value: "en",
      source: "ui",
      type: "str",
      help: "Backend help",
    } satisfies SettingEntry;
    const webuiLocale = {
      key: "webui.default_locale",
      label: "Backend label",
      value: "en",
      source: "ui",
      type: "str",
      help: "Backend help",
    } satisfies SettingEntry;

    expect(settingLabel(discordLocale)).toBe("Discord Bot Language");
    expect(settingHelp(discordLocale)).toMatch(/independent of the Web UI language/i);
    expect(settingLabel(webuiLocale)).toBe("Default Web UI Language");
    expect(settingHelp(webuiLocale)).toMatch(/independent of the Discord bot language/i);
  });

  it("localizes field labels and interpolates validation messages", () => {
    registerGermanFixture();
    setActiveLocale("de-DE", { persist: false });

    const entry = {
      key: "discord.locale",
      label: "Backend label",
      value: "en",
      source: "ui",
      type: "str",
      help: "Backend help",
      required: true,
    } satisfies SettingEntry;

    expect(settingLabel(entry)).toBe("Bot-Sprache");
    expect(settingHelp(entry)).toBe("Sprache für Bot-Nachrichten.");
    expect(validateSettingValue(entry, "", false)).toBe("Bot-Sprache is required.");

    const unknown = {
      key: "custom.unknown",
      label: "Custom Field",
      value: "",
      required: true,
    } satisfies SettingEntry;
    expect(settingLabel(unknown)).toBe("Custom Field");
    expect(validateSettingValue(unknown, "", false)).toBe("Custom Field is required.");
  });

  it("keeps English validation copy for type-specific rules", () => {
    const urlEntry = {
      key: "jellyfin.url",
      label: "Jellyfin URL",
      value: "ftp://example.test",
      type: "str",
    } satisfies SettingEntry;
    expect(validateSettingValue(urlEntry, "ftp://example.test", false)).toBe(
      "Jellyfin URL must be an http(s) URL.",
    );

    const numberEntry = {
      key: "lifecycle.poll_interval",
      label: "Poll Interval (seconds)",
      value: "abc",
      type: "int",
    } satisfies SettingEntry;
    expect(validateSettingValue(numberEntry, "abc", false)).toBe(
      "Poll Interval (seconds) must be an integer.",
    );

    const listEntry = {
      key: "roles.allowed_role_ids",
      label: "Allowed Role IDs",
      value: "abc",
      type: "int_list",
    } satisfies SettingEntry;
    expect(validateSettingValue(listEntry, "abc, 123", false)).toBe(
      "Allowed Role IDs must be a comma-separated list of numeric IDs.",
    );
  });
});
