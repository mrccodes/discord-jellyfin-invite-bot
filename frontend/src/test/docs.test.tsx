import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import DocsPage from "../pages/DocsPage";
import { mockFetch } from "./fetchMock";

function renderDocs(initialEntry = "/docs") {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <Routes>
        <Route path="/docs" element={<DocsPage />} />
        <Route path="/docs/:slug" element={<DocsPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

const INDEX_MARKDOWN = `# Welcome to usherr

This is **bold** text and a [commands link](/docs/commands).

## Section One

| Column A | Column B |
| --- | --- |
| alpha | beta |
`;

const COMMANDS_MARKDOWN = `# Commands

Run \`/invite\` to get an invite.
`;

const WEBHOOKS_MARKDOWN = `# Webhooks

## Response relay contract

Delivery retries follow the relay contract.
`;

describe("Documentation rendering", () => {
  it("renders markdown, GFM tables, TOC, disclaimer and filters docs", async () => {
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/docs") {
        return {
          body: [
            {
              slug: "index",
              title: "Docs Home",
              section: "Getting Started",
              lang: "en",
              base: "index",
            },
            {
              slug: "commands",
              title: "Commands",
              section: "Reference",
              lang: "en",
              base: "commands",
            },
          ],
        };
      }
      if (request.method === "GET" && request.path === "/api/docs/index") {
        return { body: { title: "Docs Home", markdown: INDEX_MARKDOWN } };
      }
      if (request.method === "GET" && request.path === "/api/docs/commands") {
        return { body: { title: "Commands", markdown: COMMANDS_MARKDOWN } };
      }
      return undefined;
    });

    renderDocs();

    const welcomeHeading = await screen.findByRole("heading", {
      level: 1,
      name: "Welcome to usherr",
    });
    expect(welcomeHeading).toBeInTheDocument();
    expect(screen.getByText("bold").tagName).toBe("STRONG");

    const commandsLink = screen.getByRole("link", { name: "commands link" });
    expect(commandsLink).toHaveAttribute("href", "/docs/commands");

    const table = screen.getByRole("table");
    expect(within(table).getByText("alpha")).toBeInTheDocument();
    expect(within(table).getByText("beta")).toBeInTheDocument();

    const toc = screen.getByRole("navigation", { name: "On this page" });
    const sectionLink = within(toc).getByRole("link", { name: "Section One" });
    expect(sectionLink).toHaveAttribute("href", "#section-one");

    const disclaimer = screen.getByRole("note");
    expect(disclaimer).toHaveTextContent("DeepSeek V4.1 Flash");
    expect(disclaimer).toHaveTextContent("GLM-5.2");
    expect(disclaimer).toHaveTextContent("Hy4.1 Flash");

    const pagesNav = screen.getByRole("navigation", { name: "Documentation pages" });
    expect(within(pagesNav).getByRole("link", { name: "Docs Home" })).toBeInTheDocument();
    expect(within(pagesNav).getByRole("link", { name: "Commands" })).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Search documentation"), {
      target: { value: "Reference" },
    });

    await waitFor(() => {
      expect(within(pagesNav).getByRole("link", { name: "Commands" })).toBeInTheDocument();
      expect(
        within(pagesNav).queryByRole("link", { name: "Docs Home" }),
      ).not.toBeInTheDocument();
    });

    fireEvent.click(within(pagesNav).getByRole("link", { name: "Commands" }));

    expect(
      await screen.findByRole("heading", { level: 1, name: "Commands" }),
    ).toBeInTheDocument();
    expect(screen.getByText("/invite")).toBeInTheDocument();
  });

  it("ignores a malformed URL fragment without crashing", async () => {
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/docs") {
        return {
          body: [
            {
              slug: "index",
              title: "Docs Home",
              section: "Getting Started",
              lang: "en",
              base: "index",
            },
          ],
        };
      }
      if (request.method === "GET" && request.path === "/api/docs/index") {
        return { body: { title: "Docs Home", markdown: INDEX_MARKDOWN } };
      }
      return undefined;
    });

    renderDocs("/docs/index#100%");

    expect(
      await screen.findByRole("heading", { level: 1, name: "Welcome to usherr" }),
    ).toBeInTheDocument();
  });

  it("scrolls to a deep-link heading once the docs index resolves", async () => {
    let resolveDocs!: (value: { body: unknown }) => void;
    const docsPromise = new Promise<{ body: unknown }>((resolve) => {
      resolveDocs = resolve;
    });
    const { calls } = mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/docs") {
        return docsPromise;
      }
      if (request.method === "GET" && request.path === "/api/docs/webhooks") {
        return { body: { title: "Webhooks", markdown: WEBHOOKS_MARKDOWN } };
      }
      return undefined;
    });
    const scrollIntoView = vi.fn();
    Object.defineProperty(Element.prototype, "scrollIntoView", {
      configurable: true,
      writable: true,
      value: scrollIntoView,
    });

    renderDocs("/docs/webhooks#response-relay-contract");

    await waitFor(() => {
      expect(
        calls.some((call) => call.method === "GET" && call.path === "/api/docs/webhooks"),
      ).toBe(true);
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(document.getElementById("response-relay-contract")).not.toBeInTheDocument();
    expect(scrollIntoView).not.toHaveBeenCalled();

    await act(async () => {
      resolveDocs({
        body: [
          {
            slug: "webhooks",
            title: "Webhooks",
            section: "Reference",
            lang: "en",
            base: "webhooks",
          },
        ],
      });
    });

    expect(
      await screen.findByRole("heading", { level: 2, name: "Response relay contract" }),
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(scrollIntoView).toHaveBeenCalledWith({ behavior: "smooth", block: "start" });
    });
  });
});
