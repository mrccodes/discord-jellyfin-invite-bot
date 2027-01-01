import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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

describe("Discord onboarding guidance and guild check", () => {
  it("shows Discord app setup steps and renders check results with an invite link", async () => {
    setCsrfToken("setup-csrf");
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/setup/state") {
        return {
          body: setupState({
            step: 2,
            draft: { "discord.guild_id": "123456" },
            configured_secrets: ["discord.token"],
            masked_secrets: { "discord.token": "••••oken" },
          }),
        };
      }
      if (request.method === "POST" && request.path === "/api/setup/draft") {
        return { body: { ok: true } };
      }
      if (request.method === "POST" && request.path === "/api/jobs") {
        return { body: { id: "job_discord" } };
      }
      if (request.method === "GET" && request.path === "/api/jobs/job_discord") {
        return {
          body: {
            id: "job_discord",
            kind: "check_discord_guild",
            status: "failed",
            progress: 100,
            error:
              "Discord returned Missing Access (50001): the bot is not in guild 123456 or lacks access.",
            result: {
              ok: false,
              error:
                "Discord returned Missing Access (50001): the bot is not in guild 123456 or lacks access.",
              invite_url:
                "https://discord.com/oauth2/authorize?client_id=42&scope=bot+applications.commands&permissions=1",
              checks: [
                { label: "Bot token", ok: true, detail: "Authenticated as usherr (42)." },
                {
                  label: "Guild membership/access",
                  ok: false,
                  detail: "Discord returned HTTP 403 (Missing Access / 50001).",
                },
              ],
            },
          },
        };
      }
      return undefined;
    });

    renderSetup();

    expect(await screen.findByRole("heading", { name: "Discord" })).toBeInTheDocument();
    expect(screen.getByText(/New Application/)).toBeInTheDocument();
    expect(screen.getByText(/OAuth2 → URL Generator/)).toBeInTheDocument();
    expect(screen.getAllByText(/Privileged Gateway Intents/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/applications\.commands/).length).toBeGreaterThan(0);
    expect(screen.queryByRole("button", { name: "Test Discord connection" })).not.toBeInTheDocument();

    const checkButton = screen.getByRole("button", {
      name: "Check guild access & permissions",
    });
    fireEvent.click(checkButton);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/Missing Access \(50001\)/);
    expect(screen.getByText(/Bot token/)).toBeInTheDocument();
    expect(screen.getByText(/Guild membership\/access/)).toBeInTheDocument();
    expect(screen.getByText("Pass")).toBeInTheDocument();
    expect(screen.getByText("Fail")).toBeInTheDocument();
    const invite = screen.getByRole("link", {
      name: "Invite / re-invite bot to your server",
    });
    expect(invite).toHaveAttribute(
      "href",
      "https://discord.com/oauth2/authorize?client_id=42&scope=bot+applications.commands&permissions=1",
    );
    expect(invite).toHaveAttribute("target", "_blank");
    expect(invite).toHaveAttribute("rel", "noreferrer");
  });

  it("shows the 422 bot_error message when finishing setup fails to start the bot", async () => {
    setCsrfToken("setup-csrf");
    const finishError =
      "Discord rejected slash-command sync (403 / 50001 Missing Access): the bot is not in the configured guild.";
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/setup/state") {
        return { body: setupState({ step: 8 }) };
      }
      if (request.method === "POST" && request.path === "/api/setup/draft") {
        return { body: { ok: true } };
      }
      if (request.method === "POST" && request.path === "/api/setup/finish") {
        return {
          status: 422,
          body: {
            detail: finishError,
            errors: [finishError],
            bot_state: "error",
            bot_error: finishError,
          },
        };
      }
      return undefined;
    });

    renderSetup();

    expect(
      await screen.findByRole("heading", { name: "Onboarding Rules & Finish" }),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Finish Setup & Start Bot" }));

    const alerts = await screen.findAllByRole("alert");
    expect(alerts.some((node) => node.textContent?.includes(finishError))).toBe(true);
    expect(screen.queryByText(/Setup complete/)).not.toBeInTheDocument();
  });
});

describe("Wizarr setup wizard flow", () => {
  it("splits Wizarr into connection and discovery steps within an 8-step wizard", async () => {
    setCsrfToken("setup-csrf");
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/setup/state") {
        return {
          body: setupState({
            step: 4,
            draft: {
              "wizarr.url": "http://wizarr:5690",
              "wizarr.public_url": "https://join.example.com",
            },
            configured_secrets: ["wizarr.api_key"],
            masked_secrets: { "wizarr.api_key": "••••key1" },
            sources: { "wizarr.api_key": "ui" },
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
      await screen.findByRole("heading", { name: "Wizarr connection" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/Step 4 of 8/)).toBeInTheDocument();

    const nav = screen.getByRole("navigation", { name: "Setup steps" });
    const pills = within(nav).getAllByRole("button");
    expect(pills).toHaveLength(8);
    expect(within(nav).getByRole("button", { name: /Wizarr connection/ })).toBeInTheDocument();
    expect(
      within(nav).getByRole("button", { name: /Wizarr servers & libraries/ }),
    ).toBeInTheDocument();
    expect(within(nav).getByRole("button", { name: /Jellyfin/ })).toBeInTheDocument();
    expect(within(nav).getByRole("button", { name: /Seerr & Questorr/ })).toBeInTheDocument();
    expect(
      within(nav).getByRole("button", { name: /Onboarding Rules & Finish/ }),
    ).toBeInTheDocument();

    expect(screen.getByLabelText(/Wizarr Internal URL/)).toBeInTheDocument();
    expect(screen.getByLabelText(/Wizarr Public URL/)).toBeInTheDocument();
    expect(screen.getByLabelText(/Wizarr API Key/)).toBeInTheDocument();
    expect(screen.queryByLabelText(/Wizarr Server IDs/)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/Wizarr Library IDs/)).not.toBeInTheDocument();

    fireEvent.click(within(nav).getByRole("button", { name: /Wizarr servers & libraries/ }));
    expect(
      await screen.findByRole("heading", { name: "Wizarr servers & libraries" }),
    ).toBeInTheDocument();
    expect(screen.getByLabelText(/Wizarr Server IDs/)).toBeInTheDocument();
    expect(screen.getByLabelText(/Wizarr Library IDs/)).toBeInTheDocument();
    expect(screen.queryByLabelText(/Wizarr API Key/)).not.toBeInTheDocument();
  });

  it("gates discovery until the Wizarr connection is verified", async () => {
    setCsrfToken("setup-csrf");
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/setup/state") {
        return {
          body: setupState({
            step: 5,
            draft: {
              "wizarr.url": "http://wizarr:5690",
              "wizarr.public_url": "https://join.example.com",
            },
            configured_secrets: ["wizarr.api_key"],
            masked_secrets: { "wizarr.api_key": "••••key1" },
            sources: { "wizarr.api_key": "ui" },
          }),
        };
      }
      if (request.method === "POST" && request.path === "/api/setup/draft") {
        return { body: { ok: true } };
      }
      if (request.method === "POST" && request.path === "/api/jobs") {
        return { body: { id: "job_wizarr" } };
      }
      if (request.method === "GET" && request.path === "/api/jobs/job_wizarr") {
        return {
          body: {
            id: "job_wizarr",
            kind: "test_wizarr",
            status: "done",
            progress: 100,
            result: { ok: true, invitation_count: 0 },
          },
        };
      }
      return undefined;
    });

    renderSetup();

    expect(
      await screen.findByRole("heading", { name: "Wizarr servers & libraries" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Confirm your Wizarr URL and API key on the previous step first/),
    ).toBeInTheDocument();
    const scanButton = screen.getByRole("button", { name: "Scan Wizarr servers & libraries" });
    expect(scanButton).toBeDisabled();
    expect(screen.queryByText("Connection verified")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Go to Wizarr connection" }));
    expect(
      await screen.findByRole("heading", { name: "Wizarr connection" }),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Test Wizarr connection" }));
    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: "Test Wizarr connection" }),
      ).not.toBeDisabled();
    });

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(
      await screen.findByRole("heading", { name: "Wizarr servers & libraries" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Connection verified")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Scan Wizarr servers & libraries" }),
    ).not.toBeDisabled();
  });

  it("shows discovery errors inline and suggests re-testing the connection", async () => {
    setCsrfToken("setup-csrf");
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/setup/state") {
        return {
          body: setupState({
            step: 5,
            draft: { "wizarr.server_ids": "1" },
          }),
        };
      }
      if (request.method === "POST" && request.path === "/api/setup/draft") {
        return { body: { ok: true } };
      }
      if (request.method === "POST" && request.path === "/api/jobs") {
        return { body: { id: "job_discover_fail" } };
      }
      if (request.method === "GET" && request.path === "/api/jobs/job_discover_fail") {
        return {
          body: {
            id: "job_discover_fail",
            kind: "discover_wizarr_servers",
            status: "failed",
            progress: 100,
            error: "Wizarr discovery failed: GET http://wizarr:5690/api/servers -> HTTP 401",
            result: {
              ok: false,
              error: "Wizarr discovery failed: GET http://wizarr:5690/api/servers -> HTTP 401",
            },
          },
        };
      }
      return undefined;
    });

    renderSetup();

    expect(
      await screen.findByRole("heading", { name: "Wizarr servers & libraries" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Connection verified")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Scan Wizarr servers & libraries" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/Wizarr discovery failed: GET .* HTTP 401/);
    expect(alert).toHaveTextContent(/re-test the Wizarr connection on step 4/);
  });

  it("renders discovered server and library names alongside IDs and applies selections", async () => {
    setCsrfToken("setup-csrf");
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/setup/state") {
        return {
          body: setupState({
            step: 5,
            draft: { "wizarr.server_ids": "9" },
          }),
        };
      }
      if (request.method === "POST" && request.path === "/api/setup/draft") {
        return { body: { ok: true } };
      }
      if (request.method === "POST" && request.path === "/api/jobs") {
        return { body: { id: "job_discover_ok" } };
      }
      if (request.method === "GET" && request.path === "/api/jobs/job_discover_ok") {
        return {
          body: {
            id: "job_discover_ok",
            kind: "discover_wizarr_servers",
            status: "done",
            progress: 100,
            result: {
              ok: true,
              servers: [
                { id: 1, name: "Main" },
                { id: 2, name: "Home" },
              ],
              libraries: [
                { id: 10, name: "Movies" },
                { id: 11, name: "" },
              ],
            },
          },
        };
      }
      return undefined;
    });

    renderSetup();

    expect(
      await screen.findByRole("heading", { name: "Wizarr servers & libraries" }),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Scan Wizarr servers & libraries" }));
    const main = await screen.findByRole("checkbox", { name: /1 Main/ });
    const home = screen.getByRole("checkbox", { name: /2 Home/ });
    expect(screen.getByRole("checkbox", { name: /10 Movies/ })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: /Library 11/ })).toBeChecked();

    fireEvent.click(home);
    expect(home).not.toBeChecked();
    expect(main).toBeChecked();

    fireEvent.click(screen.getByRole("button", { name: "Apply selected IDs" }));
    expect(screen.getByLabelText(/Wizarr Server IDs/)).toHaveValue("1");
    expect(screen.getByLabelText(/Wizarr Library IDs/)).toHaveValue("10, 11");
  });
});
