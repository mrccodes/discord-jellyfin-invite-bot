import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import UsersPage from "../pages/UsersPage";
import { mockFetch, type MockRequest } from "./fetchMock";

const ADMIN = {
  id: 1,
  username: "admin",
  is_admin: true,
  permissions: [
    "settings:read",
    "settings:write",
    "webhooks:read",
    "webhooks:write",
    "security:reveal",
    "security:manage",
    "users:manage",
    "setup:manage",
  ],
  disabled: false,
  created_at: "2026-01-01T00:00:00+00:00",
  last_login_at: "2026-01-02T03:04:05+00:00",
};

const VIEWER = {
  id: 2,
  username: "viewer",
  is_admin: false,
  permissions: ["settings:read", "webhooks:read"],
  disabled: false,
  created_at: "2026-01-01T00:00:00+00:00",
  last_login_at: null,
};

function renderUsers() {
  return render(
    <MemoryRouter>
      <UsersPage />
    </MemoryRouter>,
  );
}

function usersHandler(
  overrides: {
    onPost?: (body: Record<string, unknown>) => { status?: number; body?: unknown };
    onPut?: (id: string, body: Record<string, unknown>) => { status?: number; body?: unknown };
    onDelete?: (id: string) => { status?: number; body?: unknown };
    onPassword?: (body: Record<string, unknown>) => { status?: number; body?: unknown };
  } = {},
) {
  return (request: MockRequest) => {
    if (request.method === "GET" && request.path === "/api/users") {
      return { body: [ADMIN, VIEWER] };
    }
    if (request.method === "POST" && request.path === "/api/users") {
      const body = (request.body || {}) as Record<string, unknown>;
      if (overrides.onPost) return overrides.onPost(body);
      return { status: 201, body: { ...VIEWER, id: 3, username: body.username } };
    }
    if (request.method === "PUT" && request.path.startsWith("/api/users/")) {
      const id = request.path.split("/").pop() || "";
      const body = (request.body || {}) as Record<string, unknown>;
      if (overrides.onPut) return overrides.onPut(id, body);
      return { body: { ...VIEWER, id: Number(id), ...body } };
    }
    if (request.method === "DELETE" && request.path.startsWith("/api/users/")) {
      const id = request.path.split("/").pop() || "";
      if (overrides.onDelete) return overrides.onDelete(id);
      return { body: { ok: true, id: Number(id) } };
    }
    if (request.method === "POST" && request.path === "/api/auth/password") {
      const body = (request.body || {}) as Record<string, unknown>;
      if (overrides.onPassword) return overrides.onPassword(body);
      return { body: { ok: true } };
    }
    return undefined;
  };
}

describe("Users page", () => {
  it("lists users, protects the last admin and supports presets plus permission checkboxes", async () => {
    const { calls } = mockFetch(usersHandler());
    renderUsers();

    expect(await screen.findByText("viewer")).toBeInTheDocument();
    const table = screen.getByRole("table");
    expect(within(table).getByText("Admin")).toBeInTheDocument();
    expect(within(table).getByText("Restricted")).toBeInTheDocument();
    expect(within(table).getByText("Never")).toBeInTheDocument();

    const adminRow = within(table).getByText("admin").closest("tr")!;
    const adminTrigger = within(adminRow).getByRole("button", {
      name: "Actions for admin",
    });
    expect(adminTrigger).toHaveAttribute("aria-expanded", "false");
    expect(adminTrigger).toHaveAttribute("aria-controls", "user-actions-menu-1");
    expect(adminTrigger).not.toHaveAttribute("aria-haspopup");
    fireEvent.click(adminTrigger);
    expect(adminTrigger).toHaveAttribute("aria-expanded", "true");
    const adminMenu = document.getElementById("user-actions-menu-1")!;
    expect(adminMenu).toBeInTheDocument();
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    const adminDelete = within(adminMenu).getByRole("button", { name: "Delete" });
    expect(adminDelete).toBeDisabled();
    expect(adminDelete).toHaveAttribute("title", "Cannot delete the last active admin");
    const adminDisable = within(adminMenu).getByRole("button", { name: "Disable" });
    expect(adminDisable).toBeDisabled();
    expect(adminDisable).toHaveAttribute("title", "Cannot disable the last active admin");
    fireEvent.keyDown(document, { key: "Escape" });
    expect(document.getElementById("user-actions-menu-1")).not.toBeInTheDocument();
    expect(adminTrigger).toHaveFocus();

    const addSection = screen.getByRole("region", { name: "Add user" });
    const readOnly = within(addSection).getByRole("button", { name: "Read-only" });
    const operator = within(addSection).getByRole("button", { name: "Operator" });
    const custom = within(addSection).getByRole("button", { name: "Custom" });
    expect(readOnly).toHaveAttribute("aria-pressed", "true");

    const readPerm = within(addSection).getByLabelText(/View settings/);
    const writePerm = within(addSection).getByLabelText(/Edit settings/);
    const hookWrite = within(addSection).getByLabelText(/Manage webhooks/);
    expect(readPerm).toBeChecked();
    expect(writePerm).not.toBeChecked();
    expect(hookWrite).not.toBeChecked();

    fireEvent.click(operator);
    expect(operator).toHaveAttribute("aria-pressed", "true");
    expect(readPerm).toBeChecked();
    expect(writePerm).toBeChecked();
    expect(hookWrite).toBeChecked();

    fireEvent.click(readOnly);
    expect(writePerm).not.toBeChecked();
    expect(hookWrite).not.toBeChecked();

    fireEvent.click(custom);
    expect(custom).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(writePerm);
    expect(writePerm).toBeChecked();

    fireEvent.change(within(addSection).getByLabelText("Username"), {
      target: { value: "newuser" },
    });
    fireEvent.change(within(addSection).getByLabelText("Password"), {
      target: { value: "short" },
    });
    fireEvent.click(within(addSection).getByRole("button", { name: "Add user" }));
    expect(await within(addSection).findByRole("alert")).toHaveTextContent(
      "at least 12 characters",
    );
    expect(calls.some((call) => call.method === "POST" && call.path === "/api/users")).toBe(
      false,
    );

    fireEvent.change(within(addSection).getByLabelText("Password"), {
      target: { value: "long-enough-password" },
    });
    fireEvent.click(within(addSection).getByRole("button", { name: "Add user" }));

    await waitFor(() => {
      const post = calls.find(
        (call) => call.method === "POST" && call.path === "/api/users",
      );
      expect(post).toBeDefined();
      expect(post?.headers["x-csrf-token"]).toBeUndefined();
      expect(post?.body).toMatchObject({
        username: "newuser",
        password: "long-enough-password",
        preset: "custom",
      });
      expect((post?.body as { permissions?: string[] }).permissions).toEqual(
        expect.arrayContaining(["settings:read", "settings:write", "webhooks:read"]),
      );
    });
  });

  it("edits permissions, disabled state and password, and deletes with confirmation", async () => {
    const { calls } = mockFetch(usersHandler());
    vi.spyOn(window, "confirm").mockReturnValue(true);
    renderUsers();

    const table = await screen.findByRole("table");
    const viewerRow = within(table).getByText("viewer").closest("tr")!;
    fireEvent.click(within(viewerRow).getByRole("button", { name: "Actions for viewer" }));
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));

    const editHeading = await within(table).findByRole("heading", {
      name: "Edit viewer",
    });
    const editPanel = editHeading.closest(".user-edit-panel") as HTMLElement;
    const editScope = within(editPanel);
    const settingsRead = editScope.getByLabelText(/View settings/);
    const hookRead = editScope.getByLabelText(/View webhooks/);
    expect(settingsRead).toBeChecked();
    expect(hookRead).toBeChecked();

    fireEvent.click(hookRead);
    fireEvent.click(editScope.getByLabelText(/Disabled/));
    fireEvent.change(editScope.getByLabelText("New password (optional)"), {
      target: { value: "new-password-12345" },
    });
    fireEvent.click(editScope.getByRole("button", { name: "Save changes" }));

    await waitFor(() => {
      const put = calls.find(
        (call) => call.method === "PUT" && call.path === "/api/users/2",
      );
      expect(put).toBeDefined();
      expect(put?.body).toEqual({
        disabled: true,
        permissions: ["settings:read"],
        password: "new-password-12345",
      });
    });

    await waitFor(() => {
      expect(
        screen.queryByRole("heading", { name: "Edit viewer" }),
      ).not.toBeInTheDocument();
    });

    const viewerRowAfter = within(screen.getByRole("table"))
      .getByText("viewer")
      .closest("tr")!;
    fireEvent.click(
      within(viewerRowAfter).getByRole("button", { name: "Actions for viewer" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));

    await waitFor(() => {
      expect(
        calls.some((call) => call.method === "DELETE" && call.path === "/api/users/2"),
      ).toBe(true);
    });
    expect(window.confirm).toHaveBeenCalledWith(
      'Delete user "viewer"? This cannot be undone.',
    );
  });

  it("disables editing the last active admin and changes the current password", async () => {
    const { calls } = mockFetch(usersHandler());
    renderUsers();

    const table = await screen.findByRole("table");
    const adminRow = within(table).getByText("admin").closest("tr")!;
    fireEvent.click(within(adminRow).getByRole("button", { name: "Actions for admin" }));
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));

    const editHeading = await within(table).findByRole("heading", {
      name: "Edit admin",
    });
    const editPanel = editHeading.closest(".user-edit-panel") as HTMLElement;
    expect(within(editPanel).getByLabelText(/Disabled/)).toBeDisabled();
    expect(
      within(editPanel).queryByLabelText(/View settings/),
    ).not.toBeInTheDocument();

    const passwordSection = screen.getByRole("region", {
      name: "Change your password",
    });
    const passwordScope = within(passwordSection);
    fireEvent.change(passwordScope.getByLabelText("Current password"), {
      target: { value: "old-password-123" },
    });
    fireEvent.change(passwordScope.getByLabelText("New password"), {
      target: { value: "new-password-12345" },
    });
    fireEvent.change(passwordScope.getByLabelText("Confirm new password"), {
      target: { value: "different-password-1" },
    });
    fireEvent.click(passwordScope.getByRole("button", { name: "Change password" }));
    expect(await passwordScope.findByRole("alert")).toHaveTextContent("do not match");

    fireEvent.change(passwordScope.getByLabelText("Confirm new password"), {
      target: { value: "new-password-12345" },
    });
    fireEvent.click(passwordScope.getByRole("button", { name: "Change password" }));

    await waitFor(() => {
      const post = calls.find(
        (call) => call.method === "POST" && call.path === "/api/auth/password",
      );
      expect(post?.body).toEqual({
        current_password: "old-password-123",
        new_password: "new-password-12345",
      });
    });
    expect(
      await passwordScope.findByRole("status"),
    ).toHaveTextContent("Password updated");
  });

  it("opens one three-dots actions menu at a time, toggles disabled state and closes on outside click", async () => {
    let viewerDisabled = false;
    const { calls } = mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/users") {
        return { body: [ADMIN, { ...VIEWER, disabled: viewerDisabled }] };
      }
      if (request.method === "PUT" && request.path === "/api/users/2") {
        viewerDisabled = true;
        return { body: { ...VIEWER, disabled: true } };
      }
      return undefined;
    });
    renderUsers();

    const table = await screen.findByRole("table");
    expect(within(table).getByText("View settings")).toBeInTheDocument();
    expect(within(table).getByText("View webhooks")).toBeInTheDocument();

    const viewerRow = within(table).getByText("viewer").closest("tr")!;
    const adminRow = within(table).getByText("admin").closest("tr")!;
    const viewerTrigger = within(viewerRow).getByRole("button", {
      name: "Actions for viewer",
    });
    fireEvent.click(viewerTrigger);
    expect(document.getElementById("user-actions-menu-2")).toBeInTheDocument();

    fireEvent.click(within(adminRow).getByRole("button", { name: "Actions for admin" }));
    expect(document.getElementById("user-actions-menu-1")).toBeInTheDocument();
    expect(document.getElementById("user-actions-menu-2")).not.toBeInTheDocument();

    fireEvent.mouseDown(document.body);
    expect(document.getElementById("user-actions-menu-1")).not.toBeInTheDocument();

    fireEvent.click(viewerTrigger);
    fireEvent.click(screen.getByRole("button", { name: "Disable" }));

    await waitFor(() => {
      const put = calls.find(
        (call) => call.method === "PUT" && call.path === "/api/users/2",
      );
      expect(put?.body).toEqual({ disabled: true });
    });
    expect(document.getElementById("user-actions-menu-2")).not.toBeInTheDocument();
  });

  it("keeps the toggle unavailable while editing and does not silently re-enable", async () => {
    const disabledViewer = { ...VIEWER, disabled: true };
    const { calls } = mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/users") {
        return { body: [ADMIN, disabledViewer] };
      }
      if (request.method === "PUT" && request.path === "/api/users/2") {
        return { body: { ...disabledViewer, ...((request.body || {}) as object) } };
      }
      return undefined;
    });
    renderUsers();

    const table = await screen.findByRole("table");
    const viewerRow = within(table).getByText("viewer").closest("tr")!;
    const viewerTrigger = within(viewerRow).getByRole("button", {
      name: "Actions for viewer",
    });
    fireEvent.click(viewerTrigger);
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));

    const editHeading = await within(table).findByRole("heading", {
      name: "Edit viewer",
    });
    const editPanel = editHeading.closest(".user-edit-panel") as HTMLElement;
    expect(within(editPanel).getByLabelText(/Disabled/)).toBeChecked();

    fireEvent.click(viewerTrigger);
    const menu = document.getElementById("user-actions-menu-2")!;
    const enable = within(menu).getByRole("button", { name: "Enable" });
    const remove = within(menu).getByRole("button", { name: "Delete" });
    expect(enable).toBeDisabled();
    expect(enable).toHaveAttribute("title", "Close the editor first");
    expect(remove).toBeDisabled();
    expect(remove).toHaveAttribute("title", "Close the editor first");
    fireEvent.click(enable);
    expect(
      calls.some((call) => call.method === "PUT" && call.path === "/api/users/2"),
    ).toBe(false);

    fireEvent.click(within(editPanel).getByRole("button", { name: "Save changes" }));
    await waitFor(() => {
      const put = calls.find(
        (call) => call.method === "PUT" && call.path === "/api/users/2",
      );
      expect(put?.body).toEqual({
        disabled: true,
        permissions: ["settings:read", "webhooks:read"],
      });
    });
  });

  it("prevents opening the editor while a toggle is in flight", async () => {
    let resolvePut!: (value: { body: unknown }) => void;
    const putPromise = new Promise<{ body: unknown }>((resolve) => {
      resolvePut = resolve;
    });
    let viewerDisabled = false;
    const { calls } = mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/users") {
        return { body: [ADMIN, { ...VIEWER, disabled: viewerDisabled }] };
      }
      if (request.method === "PUT" && request.path === "/api/users/2") {
        return putPromise;
      }
      return undefined;
    });
    renderUsers();

    const table = await screen.findByRole("table");
    const viewerRow = within(table).getByText("viewer").closest("tr")!;
    const viewerTrigger = within(viewerRow).getByRole("button", {
      name: "Actions for viewer",
    });
    fireEvent.click(viewerTrigger);
    fireEvent.click(screen.getByRole("button", { name: "Disable" }));

    fireEvent.click(viewerTrigger);
    const edit = screen.getByRole("button", { name: "Edit" });
    expect(edit).toBeDisabled();
    fireEvent.click(edit);
    expect(
      screen.queryByRole("heading", { name: "Edit viewer" }),
    ).not.toBeInTheDocument();

    viewerDisabled = true;
    await act(async () => {
      resolvePut({ body: { ...VIEWER, disabled: true } });
    });
    await waitFor(() => {
      expect(
        calls.filter((call) => call.method === "GET" && call.path === "/api/users").length,
      ).toBeGreaterThan(1);
    });
  });

  it("serializes status toggles across different users", async () => {
    const extra = { ...VIEWER, id: 3, username: "editor" };
    let resolvePut: (() => void) | null = null;
    const putStarted = new Promise<void>((resolve) => {
      resolvePut = resolve;
    });
    const { calls } = mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/users") {
        return { body: [ADMIN, VIEWER, extra] };
      }
      if (request.method === "PUT" && request.path === "/api/users/2") {
        return putStarted.then(() => ({ body: { ...VIEWER, disabled: true } }));
      }
      if (request.method === "PUT" && request.path === "/api/users/3") {
        return { body: { ...extra, disabled: true } };
      }
      return undefined;
    });
    renderUsers();

    const viewerRow = (await screen.findByText("viewer")).closest("tr")!;
    fireEvent.click(within(viewerRow).getByRole("button", { name: "Actions for viewer" }));
    fireEvent.click(screen.getByRole("button", { name: "Disable" }));

    const editorRow = screen.getByText("editor").closest("tr")!;
    fireEvent.click(within(editorRow).getByRole("button", { name: "Actions for editor" }));
    expect(screen.getByRole("button", { name: "Disable" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Edit" })).toBeDisabled();
    expect(
      calls.filter((call) => call.method === "PUT" && call.path === "/api/users/3"),
    ).toHaveLength(0);

    await act(async () => {
      resolvePut?.();
      await putStarted;
    });
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Disable" })).not.toBeDisabled();
    });
  });

  it("shows a server error banner when loading users fails", async () => {
    mockFetch((request) => {
      if (request.method === "GET" && request.path === "/api/users") {
        return { status: 403, body: { detail: "Insufficient permissions" } };
      }
      return undefined;
    });
    renderUsers();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Insufficient permissions",
    );
  });
});
