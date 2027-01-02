import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ChangePasswordCard } from "../components/ChangePasswordCard";
import { JobActionButton } from "../components/JobActionButton";
import { LanguageSelector } from "../components/LanguageSelector";
import { ToastProvider } from "../components/ToastProvider";
import { formatCount, formatDate } from "../utils/format";
import { mockFetch } from "./fetchMock";
import { registerFixtureLocale, setActiveLocale } from "./i18nTestUtils";

const GERMAN_META = { nativeName: "Deutsch", englishName: "German", dir: "ltr" };

function registerGermanCommon(common: Record<string, unknown>): void {
  registerFixtureLocale("de-DE", GERMAN_META, { common });
}

describe("common namespace localization", () => {
  it("renders translated common labels and falls back to English for missing keys", () => {
    registerGermanCommon({
      changePassword: {
        title: "Passwort ändern",
        currentPassword: "Aktuelles Passwort",
        errorCurrentRequired: "Gib dein aktuelles Passwort ein.",
      },
    });
    setActiveLocale("de-DE", { persist: false });

    render(<ChangePasswordCard />);

    expect(
      screen.getByRole("heading", { name: "Passwort ändern" }),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Aktuelles Passwort")).toBeInTheDocument();
    // Missing translation falls back to the English catalog value.
    expect(screen.getByLabelText("New password")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Change password" }));
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Gib dein aktuelles Passwort ein.",
    );
  });

  it("localizes the language selector label", () => {
    registerGermanCommon({ languageSelector: { label: "Sprache" } });
    setActiveLocale("de-DE", { persist: false });

    render(<LanguageSelector />);

    const select = screen.getByRole("combobox", { name: "Sprache" });
    expect(select).toHaveValue("de-DE");
    expect(screen.getByRole("option", { name: "Deutsch" })).toBeInTheDocument();
  });

  it("uses full templates with parameters for job completion toasts", async () => {
    registerGermanCommon({ job: { action: { completed: "{{label}} erledigt." } } });
    setActiveLocale("de-DE", { persist: false });
    mockFetch((request) => {
      if (request.method === "POST" && request.path === "/api/jobs") {
        return { body: { id: "job-1" } };
      }
      if (request.method === "GET" && request.path === "/api/jobs/job-1") {
        return {
          body: { id: "job-1", kind: "scan", status: "completed", progress: 1 },
        };
      }
      return undefined;
    });

    render(
      <ToastProvider>
        <JobActionButton kind="scan" label="Scan" />
      </ToastProvider>,
    );

    fireEvent.click(screen.getByRole("button", { name: "Scan" }));
    expect(await screen.findByText("Scan erledigt.")).toBeInTheDocument();
  });

  it("formats dates and Yes/No with the active locale", () => {
    registerGermanCommon({ format: { yes: "Ja", no: "Nein" } });

    const iso = "2026-01-02T03:04:05Z";
    const date = new Date(iso);
    const enDate = new Intl.DateTimeFormat("en", {
      dateStyle: "medium",
      timeStyle: "short",
    }).format(date);
    const deDate = new Intl.DateTimeFormat("de-DE", {
      dateStyle: "medium",
      timeStyle: "short",
    }).format(date);

    expect(formatCount(true)).toBe("Yes");
    expect(formatCount(false)).toBe("No");
    expect(formatDate(iso)).toBe(enDate);
    expect(formatDate("not-a-date")).toBe("not-a-date");
    expect(formatDate(null)).toBe("—");

    setActiveLocale("de-DE", { persist: false });
    expect(formatCount(true)).toBe("Ja");
    expect(formatCount(false)).toBe("Nein");
    expect(formatDate(iso)).toBe(deDate);
  });
});
