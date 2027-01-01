import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { setCsrfToken } from "../api/client";
import { ToastProvider } from "../components/ToastProvider";
import SetupPage from "../pages/SetupPage";
import { mockFetch, type MockRequest } from "./fetchMock";

function renderSetup() {
  return render(
    <ToastProvider>
      <MemoryRouter initialEntries={["/setup"]}>
        <SetupPage />
      </MemoryRouter>
    </ToastProvider>,
  );
}

function draftPosts(calls: MockRequest[]) {
  return calls.filter(
    (call) => call.method === "POST" && call.path === "/api/setup/draft",
  );
}

describe("Setup wizard autosave and resume", () => {
  it("hydrates seeded values, shows env badges and posts only edited keys with CSRF", async () => {
    setCsrfToken("setup-csrf");
    const { calls } = mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/setup/state") {
        return {
          body: {
            step: 3,
            completed_steps: [1, 2],
            draft: {
              "discord.onboarding_role_id": "111111",
              "discord.member_role_id": "222222",
            },
            configured_secrets: [],
            masked_secrets: {},
            sources: {
              "discord.onboarding_role_id": "ui",
              "discord.member_role_id": "env",
            },
            seeding_summary: { env_seeded: ["MEMBER_ROLE_ID"] },
            encryption_status: { enabled: true, key_configured: true },
            checks: [],
          },
        };
      }
      if (request.method === "POST" && request.path === "/api/setup/draft") {
        return { body: { ok: true } };
      }
      return undefined;
    });

    renderSetup();

    expect(
      await screen.findByRole("heading", { name: "Roles & Channel Access" }),
    ).toBeInTheDocument();

    const onboardingInput = await screen.findByLabelText(/Onboarding Role ID/);
    const memberInput = screen.getByLabelText(/Member Role ID/);

    expect(onboardingInput).toHaveValue("111111");
    expect(memberInput).toHaveValue("222222");
    expect(screen.getByText(/Imported from environment/)).toBeInTheDocument();
    expect(screen.getByTestId("save-status")).toHaveTextContent("All changes saved");
    expect(draftPosts(calls)).toHaveLength(0);

    fireEvent.change(onboardingInput, { target: { value: "999999" } });
    expect(screen.getByTestId("save-status")).toHaveTextContent("Unsaved changes");

    await waitFor(
      () => {
        expect(draftPosts(calls).length).toBeGreaterThan(0);
      },
      { timeout: 3000 },
    );

    const post = draftPosts(calls)[0];
    expect(post.headers["x-csrf-token"]).toBe("setup-csrf");
    expect(post.body).toEqual({
      step: 3,
      values: {
        "discord.onboarding_role_id": "999999",
      },
    });

    await waitFor(
      () => {
        expect(screen.getByTestId("save-status")).toHaveTextContent(/^Saved$/);
      },
      { timeout: 3000 },
    );
  });

  it("allows blank configured secrets to resume and keeps the mask and badges visible", async () => {
    setCsrfToken("setup-csrf");
    const { calls } = mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/setup/state") {
        return {
          body: {
            step: 2,
            completed_steps: [1],
            draft: { "discord.guild_id": "123456" },
            configured_secrets: ["discord.token"],
            masked_secrets: { "discord.token": "••••oken" },
            sources: {
              "discord.token": "env",
              "discord.guild_id": "env",
            },
            seeding_summary: { env_seeded: ["DISCORD_TOKEN", "GUILD_ID"] },
            encryption_status: { enabled: true, key_configured: true },
            checks: [],
          },
        };
      }
      if (request.method === "POST" && request.path === "/api/setup/draft") {
        return { body: { ok: true } };
      }
      return undefined;
    });

    renderSetup();

    expect(
      await screen.findByRole("heading", { name: "Discord" }),
    ).toBeInTheDocument();

    const tokenInput = await screen.findByLabelText(/Discord Bot Token/);
    expect(tokenInput).toHaveAttribute("type", "password");
    expect(tokenInput).toHaveValue("");
    expect(tokenInput).toHaveAttribute("placeholder", "••••oken");
    expect(screen.getByText("Configured")).toBeInTheDocument();
    expect(screen.getByText("••••oken")).toBeInTheDocument();
    expect(screen.getAllByText(/Imported from environment/).length).toBeGreaterThan(0);
    expect(screen.getByLabelText(/Guild ID/)).toHaveValue("123456");

    fireEvent.click(screen.getByRole("button", { name: "Next" }));

    expect(
      await screen.findByRole("heading", { name: "Roles & Channel Access" }),
    ).toBeInTheDocument();
    expect(screen.queryByText("Discord Bot Token is required.")).not.toBeInTheDocument();

    await waitFor(
      () => {
        expect(draftPosts(calls).length).toBeGreaterThan(0);
      },
      { timeout: 3000 },
    );
    const post = draftPosts(calls).at(-1);
    expect(post?.headers["x-csrf-token"]).toBe("setup-csrf");
    expect(post?.body).toEqual({ step: 3, values: {} });
  });

  it("requires a non-configured secret and posts only the newly typed secret", async () => {
    setCsrfToken("setup-csrf");
    const { calls } = mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/setup/state") {
        return {
          body: {
            step: 2,
            completed_steps: [1],
            draft: { "discord.guild_id": "123456" },
            configured_secrets: [],
            masked_secrets: {},
            sources: { "discord.guild_id": "default" },
            seeding_summary: { env_seeded: [] },
            encryption_status: { enabled: false, key_configured: false },
            checks: [],
          },
        };
      }
      if (request.method === "POST" && request.path === "/api/setup/draft") {
        return { body: { ok: true } };
      }
      return undefined;
    });

    renderSetup();

    expect(
      await screen.findByRole("heading", { name: "Discord" }),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText("Discord Bot Token is required.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Discord" })).toBeInTheDocument();
    expect(draftPosts(calls)).toHaveLength(0);

    fireEvent.change(screen.getByLabelText(/Discord Bot Token/), {
      target: { value: "new-secret-token" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Next" }));

    expect(
      await screen.findByRole("heading", { name: "Roles & Channel Access" }),
    ).toBeInTheDocument();

    await waitFor(
      () => {
        expect(draftPosts(calls).length).toBeGreaterThan(0);
      },
      { timeout: 3000 },
    );
    const post = draftPosts(calls).at(-1);
    expect(post?.headers["x-csrf-token"]).toBe("setup-csrf");
    expect(post?.body).toEqual({
      step: 3,
      values: { "discord.token": "new-secret-token" },
    });
  });
});
