import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { ToastProvider } from "../components/ToastProvider";
import TranslatePage from "../pages/TranslatePage";
import { mockFetch } from "./fetchMock";
import { registerFixtureLocale, setActiveLocale } from "./i18nTestUtils";

const TEST_META = { nativeName: "Test", englishName: "Test", dir: "ltr" };

function renderTranslate() {
  return render(
    <ToastProvider>
      <MemoryRouter initialEntries={["/translate"]}>
        <TranslatePage />
      </MemoryRouter>
    </ToastProvider>,
  );
}

describe("Translate page", () => {
  it("shows language status and human-translation guidance from the translations doc", async () => {
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/docs") {
        return {
          body: [
            {
              slug: "translations",
              title: "Translating usherr",
              section: "Documentation",
              lang: "en",
              base: "translations",
            },
          ],
        };
      }
      if (request.method === "GET" && request.path === "/api/docs/translations") {
        return {
          body: {
            title: "Translating usherr",
            markdown: "# Translating usherr\n\nWe prefer **human-written translations**.",
          },
        };
      }
      return undefined;
    });

    renderTranslate();

    expect(await screen.findByText(/human-written translations/i)).toBeInTheDocument();
    expect(screen.getByText("English")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "All docs" })).toHaveAttribute("href", "/docs");
    expect(screen.getByText("Source language — 1 docs available")).toBeInTheDocument();
    expect(
      screen.getByText(/The same canonical locale tag covers the Web UI catalogs/),
    ).toBeInTheDocument();
  });

  it("loads the localized translations doc when it exists in the docs index", async () => {
    registerFixtureLocale("de-DE", TEST_META, { docs: {} });
    setActiveLocale("de-DE", { persist: false });
    const { calls } = mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/docs") {
        return {
          body: [
            {
              slug: "translations",
              title: "Translating usherr",
              section: "Documentation",
              lang: "en",
              base: "translations",
            },
            {
              slug: "translations.de-DE",
              title: "x-translations-title",
              section: "Documentation",
              lang: "de-DE",
              base: "translations",
            },
          ],
        };
      }
      if (request.method === "GET" && request.path === "/api/docs/translations.de-DE") {
        return {
          body: {
            title: "x-translations-title",
            markdown: "# x-translations-title\n\nx-localized-translations-guide",
          },
        };
      }
      if (request.method === "GET" && request.path === "/api/docs/translations") {
        return {
          body: { title: "Translating usherr", markdown: "x-english-only-guide" },
        };
      }
      return undefined;
    });

    renderTranslate();

    expect(await screen.findByText("x-localized-translations-guide")).toBeInTheDocument();
    expect(
      calls.some((call) => call.path === "/api/docs/translations"),
    ).toBe(false);
  });

  it("falls back to the English translations doc with a localized notice", async () => {
    registerFixtureLocale("de-DE", TEST_META, { docs: {} });
    setActiveLocale("de-DE", { persist: false });
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/docs") {
        return {
          body: [
            {
              slug: "translations",
              title: "Translating usherr",
              section: "Documentation",
              lang: "en",
              base: "translations",
            },
          ],
        };
      }
      if (request.method === "GET" && request.path === "/api/docs/translations") {
        return {
          body: { title: "Translating usherr", markdown: "x-english-only-guide" },
        };
      }
      return undefined;
    });

    renderTranslate();

    expect(await screen.findByText("x-english-only-guide")).toBeInTheDocument();
    expect(
      screen.getByText(
        "This translation guide is not yet available in Test. Showing the English version.",
      ),
    ).toBeInTheDocument();
  });
});
