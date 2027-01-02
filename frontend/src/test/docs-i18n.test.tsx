import { act, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { ToastProvider } from "../components/ToastProvider";
import DocsPage from "../pages/DocsPage";
import TranslatePage from "../pages/TranslatePage";
import { mockFetch } from "./fetchMock";
import { registerFixtureLocale, setActiveLocale } from "./i18nTestUtils";

const GERMAN_META = { nativeName: "Deutsch", englishName: "German", dir: "ltr" };
const TEST_META = { nativeName: "Testlocale", englishName: "TestEnglish", dir: "ltr" };
const OTHER_META = { nativeName: "Testother", englishName: "Testother", dir: "ltr" };

function LocationProbe() {
  const location = useLocation();
  return (
    <div data-testid="location">
      {location.pathname}
      {"|"}
      {JSON.stringify(location.state ?? null)}
    </div>
  );
}

function renderDocs(initialEntry: string | { pathname: string; state?: unknown }) {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <Routes>
        <Route path="/docs" element={<DocsPage />} />
        <Route path="/docs/:slug" element={<DocsPage />} />
      </Routes>
      <LocationProbe />
    </MemoryRouter>,
  );
}

describe("Docs namespace and locale-aware docs", () => {
  it("groups docs by base and selects the active locale's localized entry", async () => {
    registerFixtureLocale("de-DE", GERMAN_META, {
      docs: {
        sections: {
          overview: "x-overview",
          reference: "x-reference",
        },
      },
    });
    setActiveLocale("de-DE", { persist: false });
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/docs") {
        return {
          body: [
            {
              slug: "index",
              title: "Docs Home",
              section: "Overview",
              lang: "en",
              base: "index",
            },
            {
              slug: "index.de-DE",
              title: "x-index-title",
              section: "Overview",
              lang: "de-DE",
              base: "index",
            },
            {
              slug: "commands",
              title: "Commands",
              section: "Reference",
              lang: "en",
              base: "commands",
            },
            {
              slug: "commands.de-DE",
              title: "x-commands-title",
              section: "Reference",
              lang: "de-DE",
              base: "commands",
            },
            {
              slug: "webhooks",
              title: "Webhooks",
              section: "Reference",
              lang: "en",
              base: "webhooks",
            },
            {
              slug: "notes",
              title: "Notes",
              section: "Custom",
              lang: "en",
              base: "notes",
            },
          ],
        };
      }
      if (request.method === "GET" && request.path === "/api/docs/index.de-DE") {
        return {
          body: { title: "x-index-title", markdown: "# x-index-heading" },
        };
      }
      return undefined;
    });

    renderDocs("/docs");

    expect(
      await screen.findByRole("heading", { name: "x-index-heading" }),
    ).toBeInTheDocument();

    const pagesNav = screen.getByRole("navigation", { name: "Documentation pages" });
    const navLinks = within(pagesNav).getAllByRole("link");
    expect(navLinks).toHaveLength(4);

    expect(within(pagesNav).getByRole("link", { name: "x-index-title" })).toHaveAttribute(
      "href",
      "/docs/index.de-DE",
    );
    expect(within(pagesNav).getByRole("link", { name: "x-commands-title" })).toHaveAttribute(
      "href",
      "/docs/commands.de-DE",
    );
    expect(within(pagesNav).getByRole("link", { name: "Webhooks" })).toHaveAttribute(
      "href",
      "/docs/webhooks",
    );
    expect(within(pagesNav).getByRole("link", { name: "Notes" })).toHaveAttribute(
      "href",
      "/docs/notes",
    );
    expect(within(pagesNav).queryByRole("link", { name: "Commands" })).not.toBeInTheDocument();
    expect(within(pagesNav).getAllByText("x-reference")).toHaveLength(1);
    expect(within(pagesNav).getByText("Custom")).toBeInTheDocument();
    expect(within(pagesNav).getByText("x-overview")).toBeInTheDocument();
  });

  it("shows a localized fallback notice and rewrites internal doc links preserving hash and query", async () => {
    registerFixtureLocale("de-DE", GERMAN_META, {
      docs: {
        fallbackNotice: {
          before: "x-fallback-before {{language}}",
          link: "x-fallback-link",
          after: "!",
        },
      },
    });
    setActiveLocale("de-DE", { persist: false });
    const markdown = `# Getting Started

See [hooks](/docs/webhooks#retries), [query](/docs/webhooks?tab=1#retries),
[plain](/docs/getting-started#intro), [users](/users), and
[external](https://example.com/docs/webhooks).
`;
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/docs") {
        return {
          body: [
            {
              slug: "getting-started",
              title: "Getting Started",
              section: "Getting Started",
              lang: "en",
              base: "getting-started",
            },
            {
              slug: "webhooks",
              title: "Webhooks",
              section: "Reference",
              lang: "en",
              base: "webhooks",
            },
            {
              slug: "webhooks.de-DE",
              title: "x-webhooks-de",
              section: "Reference",
              lang: "de-DE",
              base: "webhooks",
            },
          ],
        };
      }
      if (request.method === "GET" && request.path === "/api/docs/getting-started") {
        return { body: { title: "Getting Started", markdown } };
      }
      return undefined;
    });

    renderDocs("/docs/getting-started");

    expect(
      await screen.findByRole("heading", { level: 1, name: "Getting Started" }),
    ).toBeInTheDocument();

    const notice = await screen.findByRole("status");
    expect(notice).toHaveTextContent("x-fallback-before Deutsch");
    expect(within(notice).getByRole("link", { name: "x-fallback-link" })).toHaveAttribute(
      "href",
      "/translate",
    );

    expect(await screen.findByRole("link", { name: "hooks" })).toHaveAttribute(
      "href",
      "/docs/webhooks.de-DE#retries",
    );
    expect(screen.getByRole("link", { name: "query" })).toHaveAttribute(
      "href",
      "/docs/webhooks.de-DE?tab=1#retries",
    );
    expect(screen.getByRole("link", { name: "plain" })).toHaveAttribute(
      "href",
      "/docs/getting-started#intro",
    );
    expect(screen.getByRole("link", { name: "users" })).toHaveAttribute("href", "/users");
    const external = screen.getByRole("link", { name: "external" });
    expect(external).toHaveAttribute("href", "https://example.com/docs/webhooks");
    expect(external).toHaveAttribute("target", "_blank");
  });

  it("navigates to the new locale's doc on language change while preserving route state", async () => {
    registerFixtureLocale("de-DE", GERMAN_META, { docs: {} });
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/docs") {
        return {
          body: [
            {
              slug: "getting-started",
              title: "Getting Started",
              section: "Getting Started",
              lang: "en",
              base: "getting-started",
            },
            {
              slug: "getting-started.de-DE",
              title: "x-de-title",
              section: "Getting Started",
              lang: "de-DE",
              base: "getting-started",
            },
          ],
        };
      }
      if (request.method === "GET" && request.path === "/api/docs/getting-started") {
        return { body: { title: "Getting Started", markdown: "# English Guide" } };
      }
      if (request.method === "GET" && request.path === "/api/docs/getting-started.de-DE") {
        return { body: { title: "x-de-title", markdown: "# x-de-guide" } };
      }
      return undefined;
    });

    renderDocs({ pathname: "/docs/getting-started", state: { from: "probe" } });

    expect(
      await screen.findByRole("heading", { level: 1, name: "English Guide" }),
    ).toBeInTheDocument();
    expect(screen.getByTestId("location")).toHaveTextContent(
      '/docs/getting-started|{"from":"probe"}',
    );

    await act(async () => {
      setActiveLocale("de-DE", { persist: false });
    });

    await waitFor(() => {
      expect(screen.getByTestId("location")).toHaveTextContent(
        '/docs/getting-started.de-DE|{"from":"probe"}',
      );
    });
    expect(
      await screen.findByRole("heading", { level: 1, name: "x-de-guide" }),
    ).toBeInTheDocument();
  });

  it("renders a direct localized deep link on load and falls back to English base on language change", async () => {
    registerFixtureLocale("de-DE", GERMAN_META, { docs: {} });
    registerFixtureLocale("fr", OTHER_META, { docs: {} });
    setActiveLocale("de-DE", { persist: false });
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/docs") {
        return {
          body: [
            {
              slug: "commands",
              title: "Commands",
              section: "Reference",
              lang: "en",
              base: "commands",
            },
            {
              slug: "commands.de-DE",
              title: "x-de-commands",
              section: "Reference",
              lang: "de-DE",
              base: "commands",
            },
          ],
        };
      }
      if (request.method === "GET" && request.path === "/api/docs/commands.de-DE") {
        return { body: { title: "x-de-commands", markdown: "# x-de-commands-guide" } };
      }
      if (request.method === "GET" && request.path === "/api/docs/commands") {
        return { body: { title: "Commands", markdown: "# English commands guide" } };
      }
      return undefined;
    });

    renderDocs("/docs/commands.de-DE");

    expect(
      await screen.findByRole("heading", { level: 1, name: "x-de-commands-guide" }),
    ).toBeInTheDocument();
    expect(screen.getByTestId("location")).toHaveTextContent("/docs/commands.de-DE|null");

    await act(async () => {
      setActiveLocale("fr", { persist: false });
    });

    await waitFor(() => {
      expect(screen.getByTestId("location")).toHaveTextContent("/docs/commands|null");
    });
    expect(
      await screen.findByRole("heading", { level: 1, name: "English commands guide" }),
    ).toBeInTheDocument();
    expect(screen.getByTestId("location")).toHaveTextContent("/docs/commands|null");
  });

  it("generates Translate page language rows from locale metadata and docs coverage", async () => {
    registerFixtureLocale("de-DE", TEST_META, {
      docs: {
        translate: {
          title: "x-translate-title",
          languages: {
            title: "x-languages-title",
            docsCoverage: "x-docs {{translated}}/{{total}}",
            docsFallback: "x-fallback-docs {{total}}",
            sourceDocs: "x-source {{total}}",
            docsUnknown: "x-unknown",
          },
        },
      },
    });
    registerFixtureLocale("fr", OTHER_META, { docs: {} });
    setActiveLocale("de-DE", { persist: false });
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/docs") {
        return {
          body: [
            {
              slug: "index",
              title: "Docs Home",
              section: "Overview",
              lang: "en",
              base: "index",
            },
            {
              slug: "getting-started",
              title: "Getting Started",
              section: "Getting Started",
              lang: "en",
              base: "getting-started",
            },
            {
              slug: "getting-started.de-DE",
              title: "x-de-start",
              section: "Getting Started",
              lang: "de-DE",
              base: "getting-started",
            },
            {
              slug: "translations",
              title: "Translating usherr",
              section: "Documentation",
              lang: "en",
              base: "translations",
            },
            {
              slug: "translations.de-DE",
              title: "x-de-translations",
              section: "Documentation",
              lang: "de-DE",
              base: "translations",
            },
          ],
        };
      }
      if (request.method === "GET" && request.path === "/api/docs/translations.de-DE") {
        return {
          body: { title: "x-de-translations", markdown: "# x-localized-guide" },
        };
      }
      if (request.method === "GET" && request.path === "/api/docs/translations") {
        return { body: { title: "Translating usherr", markdown: "# x-english-guide" } };
      }
      return undefined;
    });

    render(
      <ToastProvider>
        <MemoryRouter initialEntries={["/translate"]}>
          <TranslatePage />
        </MemoryRouter>
      </ToastProvider>,
    );

    expect(await screen.findByRole("heading", { level: 1, name: "x-translate-title" }))
      .toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "x-languages-title" })).toBeInTheDocument();
    expect(await screen.findByText("x-localized-guide")).toBeInTheDocument();
    expect(
      screen.getByText(
        "The same canonical locale tag covers the Web UI catalogs, the backend and Discord message catalogs and the in-app docs for that language.",
      ),
    ).toBeInTheDocument();

    const englishRow = screen.getByText("English").closest("tr");
    expect(englishRow).not.toBeNull();
    expect(within(englishRow as HTMLElement).getByText("x-source 3")).toBeInTheDocument();

    const germanRow = screen.getByText("Testlocale").closest("tr");
    expect(germanRow).not.toBeNull();
    expect(within(germanRow as HTMLElement).getByText("x-docs 2/3")).toBeInTheDocument();
    expect(germanRow).toHaveTextContent("de-DE");
    expect(germanRow).toHaveTextContent("ltr");
    expect(germanRow).toHaveTextContent("TestEnglish");

    const otherRow = screen.getByText("Testother").closest("tr");
    expect(otherRow).not.toBeNull();
    expect(within(otherRow as HTMLElement).getByText("x-fallback-docs 3")).toBeInTheDocument();
  });
});
