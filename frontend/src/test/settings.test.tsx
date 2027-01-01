import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { ToastProvider } from "../components/ToastProvider";
import DiscordPage from "../pages/DiscordPage";
import SecurityPage from "../pages/SecurityPage";
import { mockFetch } from "./fetchMock";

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
