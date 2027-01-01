import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import AccountPage from "../pages/AccountPage";
import { mockFetch } from "./fetchMock";

function renderAccount() {
  return render(
    <MemoryRouter>
      <AccountPage />
    </MemoryRouter>,
  );
}

describe("Account page", () => {
  it("validates and submits the change-password form to /api/auth/password", async () => {
    const { calls } = mockFetch((request) => {
      if (request.method === "POST" && request.path === "/api/auth/password") {
        return { body: { ok: true } };
      }
      return undefined;
    });
    renderAccount();

    expect(await screen.findByRole("heading", { name: "My account" })).toBeInTheDocument();
    const section = screen.getByRole("region", { name: "Change your password" });
    const form = section.querySelector("form");
    expect(form).toHaveClass("password-form");
    expect(form).not.toHaveClass("passcode-form");
    expect(within(section).getByText("At least 12 characters.")).toBeInTheDocument();
    const scope = within(section);

    fireEvent.change(scope.getByLabelText("Current password"), {
      target: { value: "old-password-123" },
    });
    fireEvent.change(scope.getByLabelText("New password"), {
      target: { value: "new-password-12345" },
    });
    fireEvent.change(scope.getByLabelText("Confirm new password"), {
      target: { value: "different-password-1" },
    });
    fireEvent.click(scope.getByRole("button", { name: "Change password" }));
    expect(await scope.findByRole("alert")).toHaveTextContent("do not match");
    expect(calls.some((call) => call.path === "/api/auth/password")).toBe(false);

    fireEvent.change(scope.getByLabelText("Confirm new password"), {
      target: { value: "new-password-12345" },
    });
    fireEvent.click(scope.getByRole("button", { name: "Change password" }));

    await waitFor(() => {
      const post = calls.find(
        (call) => call.method === "POST" && call.path === "/api/auth/password",
      );
      expect(post?.body).toEqual({
        current_password: "old-password-123",
        new_password: "new-password-12345",
      });
    });
    expect(await scope.findByRole("status")).toHaveTextContent("Password updated");
  });
});
