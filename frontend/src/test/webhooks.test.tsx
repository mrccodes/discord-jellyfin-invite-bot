import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { setCsrfToken } from "../api/client";
import { ToastProvider } from "../components/ToastProvider";
import WebhooksPage from "../pages/WebhooksPage";
import { mockFetch } from "./fetchMock";

function renderWebhooks() {
  return render(
    <ToastProvider>
      <MemoryRouter>
        <WebhooksPage />
      </MemoryRouter>
    </ToastProvider>,
  );
}

describe("Webhooks editor validation and creation", () => {
  it("validates required fields and invalid URLs, then POSTs a valid payload", async () => {
    setCsrfToken("webhook-csrf");
    const { calls } = mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/webhooks") {
        return { body: { webhooks: [] } };
      }
      if (request.method === "GET" && request.path === "/api/webhooks/deliveries") {
        return { body: { deliveries: [] } };
      }
      if (request.method === "POST" && request.path === "/api/webhooks") {
        const body = (request.body || {}) as Record<string, unknown>;
        return {
          status: 201,
          body: {
            id: 7,
            ...body,
            created_at: "2026-01-01T00:00:00+00:00",
          },
        };
      }
      return undefined;
    });

    renderWebhooks();

    const createButton = await screen.findByRole("button", { name: "Create webhook" });

    fireEvent.click(createButton);
    expect(await screen.findByText("Name is required.")).toBeInTheDocument();
    expect(screen.getByText("URL is required.")).toBeInTheDocument();
    expect(
      calls.some((call) => call.method === "POST" && call.path === "/api/webhooks"),
    ).toBe(false);

    fireEvent.change(screen.getByLabelText(/^Name/), {
      target: { value: "my-hook" },
    });
    fireEvent.change(screen.getByLabelText(/^URL/), {
      target: { value: "not-a-url" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create webhook" }));
    expect(
      await screen.findByText("URL must be a valid http(s) URL."),
    ).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/^URL/), {
      target: { value: "https://example.com/hook" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create webhook" }));

    await waitFor(() => {
      expect(
        calls.some((call) => call.method === "POST" && call.path === "/api/webhooks"),
      ).toBe(true);
    });

    const post = calls.find(
      (call) => call.method === "POST" && call.path === "/api/webhooks",
    );
    expect(post?.headers["x-csrf-token"]).toBe("webhook-csrf");
    expect(post?.body).toMatchObject({
      name: "my-hook",
      enabled: true,
      url: "https://example.com/hook",
      method: "POST",
      events: ["onboarding.requested"],
      headers: {},
      timeout_seconds: 20,
      retries: 5,
      gate: false,
      gate_failure: "block",
      payload: null,
    });
    expect(post?.body).not.toHaveProperty("secret");

    expect(await screen.findByText("Webhook created.")).toBeInTheDocument();
    expect(screen.getByText("https://example.com/hook")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Edit webhook" })).toBeInTheDocument();
  });

  it("explains the gate response relay contract and links to the docs", async () => {
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/webhooks") {
        return { body: { webhooks: [] } };
      }
      if (request.method === "GET" && request.path === "/api/webhooks/deliveries") {
        return { body: { deliveries: [] } };
      }
      return undefined;
    });

    renderWebhooks();

    await screen.findByRole("button", { name: "Create webhook" });
    const note = screen.getByText(/Gate hooks/);
    expect(note).toHaveTextContent("onboarding.requested");
    expect(note).toHaveTextContent("dm_files");
    expect(note).toHaveTextContent("max 5 files / 7 MiB");
    const link = screen.getByRole("link", { name: /VPN\/n8n walkthrough/i });
    expect(link).toHaveAttribute("href", "/docs/webhooks#response-relay-contract");
  });

  it("accepts ${ENV_VAR} references in webhook URLs and explains delivery-time expansion", async () => {
    setCsrfToken("webhook-csrf");
    const { calls } = mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/webhooks") {
        return { body: { webhooks: [] } };
      }
      if (request.method === "GET" && request.path === "/api/webhooks/deliveries") {
        return { body: { deliveries: [] } };
      }
      if (request.method === "POST" && request.path === "/api/webhooks") {
        const body = (request.body || {}) as Record<string, unknown>;
        return { status: 201, body: { id: 8, ...body } };
      }
      return undefined;
    });

    renderWebhooks();

    await screen.findByRole("button", { name: "Create webhook" });
    expect(
      screen.getByText(/URL values can include/),
    ).toHaveTextContent("expanded at delivery time and never stored expanded");

    fireEvent.change(screen.getByLabelText(/^Name/), {
      target: { value: "env-hook" },
    });
    fireEvent.change(screen.getByLabelText(/^URL/), {
      target: { value: "${WEBHOOK_BASE_URL}/hook" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create webhook" }));

    await waitFor(() => {
      expect(
        calls.some((call) => call.method === "POST" && call.path === "/api/webhooks"),
      ).toBe(true);
    });
    const post = calls.find(
      (call) => call.method === "POST" && call.path === "/api/webhooks",
    );
    expect(post?.body).toMatchObject({
      name: "env-hook",
      url: "${WEBHOOK_BASE_URL}/hook",
    });
  });
});
