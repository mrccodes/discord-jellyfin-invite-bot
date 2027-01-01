import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { ToastProvider } from "../components/ToastProvider";
import TranslatePage from "../pages/TranslatePage";
import { mockFetch } from "./fetchMock";

describe("Translate page", () => {
  it("shows language status and human-translation guidance from the translations doc", async () => {
    mockFetch((request) => {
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

    render(
      <ToastProvider>
        <MemoryRouter initialEntries={["/translate"]}>
          <TranslatePage />
        </MemoryRouter>
      </ToastProvider>,
    );

    expect(await screen.findByText(/human-written translations/i)).toBeInTheDocument();
    expect(screen.getByText("English")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "All docs" })).toHaveAttribute("href", "/docs");
  });
});
