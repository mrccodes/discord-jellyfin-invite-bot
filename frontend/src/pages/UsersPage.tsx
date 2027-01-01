import { createPortal } from "react-dom";
import {
  Fragment,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from "react";

import { api } from "../api/client";
import type { Permission, User, UserPreset } from "../api/types";
import { ChangePasswordCard } from "../components/ChangePasswordCard";
import { errorToMessage } from "../utils/format";

const PERMISSIONS: Array<{ id: Permission; label: string; description: string }> = [
  {
    id: "settings:read",
    label: "View settings",
    description: "Read settings, status, logs and connection results.",
  },
  {
    id: "settings:write",
    label: "Edit settings",
    description: "Change settings and run connection tests.",
  },
  {
    id: "webhooks:read",
    label: "View webhooks",
    description: "Read webhooks and delivery history.",
  },
  {
    id: "webhooks:write",
    label: "Manage webhooks",
    description: "Create, edit, delete, test and retry webhooks.",
  },
  {
    id: "security:reveal",
    label: "Reveal secrets",
    description: "Reveal secret values and export configuration with secrets.",
  },
  {
    id: "security:manage",
    label: "Manage security",
    description: "Apply encryption to stored secrets.",
  },
  {
    id: "users:manage",
    label: "Manage users",
    description: "Create, edit and delete Web UI users.",
  },
  {
    id: "setup:manage",
    label: "Manage setup",
    description: "Use the setup wizard and restart the bot.",
  },
];

const ALL_PERMISSION_IDS = PERMISSIONS.map((permission) => permission.id);

function permissionLabel(permission: Permission): string {
  return PERMISSIONS.find((entry) => entry.id === permission)?.label ?? permission;
}

const PRESETS: Array<{ id: UserPreset; label: string }> = [
  { id: "read_only", label: "Read-only" },
  { id: "operator", label: "Operator" },
  { id: "custom", label: "Custom" },
];

const PRESET_PERMISSIONS: Record<Exclude<UserPreset, "custom">, Permission[]> = {
  read_only: ["settings:read", "webhooks:read"],
  operator: [
    "settings:read",
    "settings:write",
    "webhooks:read",
    "webhooks:write",
    "setup:manage",
  ],
};

function permissionsForPreset(preset: UserPreset, current: Permission[]): Permission[] {
  if (preset === "custom") return current;
  return [...PRESET_PERMISSIONS[preset]];
}

function formatLastLogin(value?: string | null): string {
  if (!value) return "Never";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString();
}

function PermissionCheckboxes({
  idPrefix,
  selected,
  disabled,
  onToggle,
}: {
  idPrefix: string;
  selected: Permission[];
  disabled?: boolean;
  onToggle: (permission: Permission, checked: boolean) => void;
}) {
  return (
    <div className="permission-grid">
      {PERMISSIONS.map((permission) => (
        <label key={permission.id} className="checkbox-row" htmlFor={`${idPrefix}-${permission.id}`}>
          <input
            id={`${idPrefix}-${permission.id}`}
            type="checkbox"
            checked={selected.includes(permission.id)}
            disabled={disabled}
            onChange={(event) => onToggle(permission.id, event.target.checked)}
          />
          <span>
            {permission.label} <code>{permission.id}</code>
            <span className="help-text">{permission.description}</span>
          </span>
        </label>
      ))}
    </div>
  );
}

export default function UsersPage() {
  const [users, setUsers] = useState<User[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [preset, setPreset] = useState<UserPreset>("read_only");
  const [newPermissions, setNewPermissions] = useState<Permission[]>(
    PRESET_PERMISSIONS.read_only,
  );
  const [addError, setAddError] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);

  const [editingId, setEditingId] = useState<number | null>(null);
  const [editPermissions, setEditPermissions] = useState<Permission[]>([]);
  const [editDisabled, setEditDisabled] = useState(false);
  const [editPassword, setEditPassword] = useState("");
  const [editError, setEditError] = useState<string | null>(null);
  const [savingEdit, setSavingEdit] = useState(false);
  const [openMenuId, setOpenMenuId] = useState<number | null>(null);
  const [menuPos, setMenuPos] = useState<{ top: number; right: number } | null>(null);
  const [togglingIds, setTogglingIds] = useState<number[]>([]);
  const togglingRef = useRef<Set<number>>(new Set());
    const triggerRefs = useRef<Record<number, HTMLButtonElement | null>>({});

  const loadUsers = useCallback(async () => {
    setLoading(true);
    try {
      const next = await api.listUsers();
      setUsers(next);
      setError(null);
    } catch (caught) {
      setError(errorToMessage(caught));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadUsers();
  }, [loadUsers]);

  useEffect(() => {
    if (openMenuId === null) return;
    const closeIfOutside = (event: MouseEvent) => {
      const target = event.target;
      if (target instanceof Element && target.closest("[data-user-actions]")) {
        return;
      }
      setOpenMenuId(null);
      setMenuPos(null);
    };
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        triggerRefs.current[openMenuId]?.focus();
        setOpenMenuId(null);
        setMenuPos(null);
      }
    };
    const closeOnViewportChange = () => setOpenMenuId(null);
    document.addEventListener("mousedown", closeIfOutside);
    document.addEventListener("click", closeIfOutside);
    document.addEventListener("keydown", closeOnEscape);
    window.addEventListener("scroll", closeOnViewportChange, true);
    window.addEventListener("resize", closeOnViewportChange);
    return () => {
      document.removeEventListener("mousedown", closeIfOutside);
      document.removeEventListener("click", closeIfOutside);
      document.removeEventListener("keydown", closeOnEscape);
      window.removeEventListener("scroll", closeOnViewportChange, true);
      window.removeEventListener("resize", closeOnViewportChange);
    };
  }, [openMenuId]);

  const activeAdmins = useMemo(
    () => users.filter((user) => user.is_admin && !user.disabled),
    [users],
  );

  const isLastActiveAdmin = useCallback(
    (user: User) => user.is_admin && !user.disabled && activeAdmins.length <= 1,
    [activeAdmins.length],
  );

  const applyPreset = (next: UserPreset) => {
    setPreset(next);
    setNewPermissions((current) => permissionsForPreset(next, current));
  };

  const toggleNewPermission = (permission: Permission, checked: boolean) => {
    setPreset("custom");
    setNewPermissions((current) =>
      checked
        ? current.includes(permission)
          ? current
          : [...current, permission]
        : current.filter((item) => item !== permission),
    );
  };

  const submitAdd = async (event: FormEvent) => {
    event.preventDefault();
    setAddError(null);
    const cleanUsername = username.trim();
    if (!cleanUsername) {
      setAddError("Enter a username.");
      return;
    }
    if (password.length < 12) {
      setAddError("Password must be at least 12 characters long.");
      return;
    }
    setAdding(true);
    try {
      await api.createUser({
        username: cleanUsername,
        password,
        permissions: newPermissions,
        preset,
      });
      setUsername("");
      setPassword("");
      setPreset("read_only");
      setNewPermissions([...PRESET_PERMISSIONS.read_only]);
      await loadUsers();
    } catch (caught) {
      setAddError(errorToMessage(caught));
    } finally {
      setAdding(false);
    }
  };

  const startEdit = (user: User) => {
    if (togglingRef.current.size > 0) return;
    setOpenMenuId(null);
    setEditingId(user.id);
    setEditPermissions(user.is_admin ? [...ALL_PERMISSION_IDS] : [...user.permissions]);
    setEditDisabled(user.disabled);
    setEditPassword("");
    setEditError(null);
  };

  const cancelEdit = () => {
    setEditingId(null);
    setEditError(null);
  };

  const toggleEditPermission = (permission: Permission, checked: boolean) => {
    setEditPermissions((current) =>
      checked
        ? current.includes(permission)
          ? current
          : [...current, permission]
        : current.filter((item) => item !== permission),
    );
  };

  const saveEdit = async (user: User) => {
    setEditError(null);
    if (editPassword && editPassword.length < 12) {
      setEditError("New password must be at least 12 characters long.");
      return;
    }
    setSavingEdit(true);
    try {
      const update: {
        disabled: boolean;
        permissions?: Permission[];
        password?: string;
      } = { disabled: editDisabled };
      if (!user.is_admin) update.permissions = editPermissions;
      if (editPassword) update.password = editPassword;
      await api.updateUser(user.id, update);
      setEditingId(null);
      setEditPassword("");
      await loadUsers();
    } catch (caught) {
      setEditError(errorToMessage(caught));
    } finally {
      setSavingEdit(false);
    }
  };

  const toggleUserDisabled = async (user: User) => {
    if (togglingRef.current.size > 0) return; // serialize toggles
    setOpenMenuId(null);
    setError(null);
    togglingRef.current.add(user.id);
    setTogglingIds([...togglingRef.current]);
    try {
      await api.updateUser(user.id, { disabled: !user.disabled });
      await loadUsers();
    } catch (caught) {
      setError(errorToMessage(caught));
    } finally {
      togglingRef.current.delete(user.id);
      setTogglingIds([...togglingRef.current]);
    }
  };

  const openActionsMenu = (user: User) => {
    if (openMenuId === user.id) {
      setOpenMenuId(null);
      setMenuPos(null);
      return;
    }
    const rect = triggerRefs.current[user.id]?.getBoundingClientRect();
    if (!rect) return;
    const flipUp = rect.bottom + 180 > window.innerHeight;
    setMenuPos({
      top: flipUp ? Math.max(8, rect.top - 180) : rect.bottom + 4,
      right: Math.max(8, window.innerWidth - rect.right),
    });
    setOpenMenuId(user.id);
  };

  const removeUser = async (user: User) => {
    setOpenMenuId(null);
    if (
      typeof window !== "undefined" &&
      !window.confirm(`Delete user "${user.username}"? This cannot be undone.`)
    ) {
      return;
    }
    setError(null);
    try {
      await api.deleteUser(user.id);
      await loadUsers();
    } catch (caught) {
      setError(errorToMessage(caught));
    }
  };

  return (
    <div className="page users-page">
      <div className="page-header">
        <div>
          <p className="eyebrow">Access control</p>
          <h1>Users</h1>
          <p className="muted">
            Create Web UI accounts and choose exactly what each restricted user can see or change.
            Administrators always have every permission.
          </p>
        </div>
      </div>

      {error && (
        <div className="banner banner-error" role="alert">
          <span>{error}</span>
          <button
            type="button"
            className="btn btn-secondary btn-small"
            onClick={() => void loadUsers()}
          >
            Retry
          </button>
        </div>
      )}

      <section className="card" aria-labelledby="users-list-heading">
        <h2 id="users-list-heading">Accounts</h2>
        {loading && users.length === 0 && (
          <div className="loading-row">
            <div className="spinner" aria-hidden="true" />
            <span>Loading users…</span>
          </div>
        )}
        {!loading && users.length === 0 && !error && (
          <p className="muted">No Web UI users found.</p>
        )}
        {users.length > 0 && (
          <div className="table-wrap users-table-wrap">
            <table className="table users-table">
              <caption className="sr-only">Web UI user accounts</caption>
              <thead>
                <tr>
                  <th scope="col">Username</th>
                  <th scope="col">Role</th>
                  <th scope="col">Permissions</th>
                  <th scope="col">Status</th>
                  <th scope="col">Last login</th>
                  <th scope="col" className="actions-cell">
                    Actions
                  </th>
                </tr>
              </thead>
              <tbody>
                {users.map((user) => {
                  const lastAdmin = isLastActiveAdmin(user);
                  const menuOpen = openMenuId === user.id;
                  return (
                    <Fragment key={user.id}>
                      <tr>
                        <td>
                          <strong>{user.username}</strong>
                        </td>
                        <td>
                          <span
                            className={`badge ${user.is_admin ? "badge-success" : "badge-muted"}`}
                          >
                            {user.is_admin ? "Admin" : "Restricted"}
                          </span>
                        </td>
                        <td>
                          {user.is_admin ? (
                            <span className="muted">All permissions</span>
                          ) : user.permissions.length > 0 ? (
                            <div className="chips permission-chips">
                              {user.permissions.map((permission) => (
                                <span className="chip" key={permission} title={permission}>
                                  {permissionLabel(permission)}
                                </span>
                              ))}
                            </div>
                          ) : (
                            <span className="muted">None</span>
                          )}
                        </td>
                        <td>
                          <span
                            className={`badge ${user.disabled ? "badge-warn" : "badge-success"}`}
                          >
                            {user.disabled ? "Disabled" : "Enabled"}
                          </span>
                        </td>
                        <td>{formatLastLogin(user.last_login_at)}</td>
                        <td className="actions-cell">
                          <div className="user-actions" data-user-actions={user.id}>
                            <button
                              type="button"
                              className="btn btn-ghost btn-small user-actions-trigger"
                              ref={(node) => {
                                triggerRefs.current[user.id] = node;
                              }}
                              aria-label={`Actions for ${user.username}`}
                              aria-expanded={menuOpen}
                              aria-controls={`user-actions-menu-${user.id}`}
                              onClick={() => openActionsMenu(user)}
                            >
                              ⋯
                            </button>
                            {menuOpen && menuPos && createPortal(
                              <div
                                id={`user-actions-menu-${user.id}`}
                                className="actions-menu actions-menu-portal"
                                data-user-actions={user.id}
                                style={{ top: menuPos.top, right: menuPos.right }}
                              >
                                <button
                                  type="button"
                                  className="actions-menu-item"
                                  onClick={() => startEdit(user)}
                                  disabled={
                                    editingId === user.id || togglingIds.length > 0
                                  }
                                >
                                  Edit
                                </button>
                                <button
                                  type="button"
                                  className="actions-menu-item"
                                  onClick={() => void toggleUserDisabled(user)}
                                  disabled={
                                    lastAdmin ||
                                    togglingIds.length > 0 ||
                                    editingId === user.id
                                  }
                                  title={
                                    editingId === user.id
                                      ? "Close the editor first"
                                      : lastAdmin
                                        ? "Cannot disable the last active admin"
                                        : undefined
                                  }
                                >
                                  {user.disabled ? "Enable" : "Disable"}
                                </button>
                                <button
                                  type="button"
                                  className="actions-menu-item actions-menu-danger"
                                  onClick={() => void removeUser(user)}
                                  disabled={lastAdmin || editingId === user.id}
                                  title={
                                    editingId === user.id
                                      ? "Close the editor first"
                                      : lastAdmin
                                        ? "Cannot delete the last active admin"
                                        : undefined
                                  }
                                >
                                  Delete
                                </button>
                              </div>,
                              document.body,
                            )}
                          </div>
                        </td>
                      </tr>
                      {editingId === user.id && (
                        <tr className="user-edit-row">
                          <td colSpan={6}>
                            <div className="user-edit-panel">
                              <h3>Edit {user.username}</h3>
                              {user.is_admin ? (
                                <p className="help-text">
                                  Administrators have every permission.
                                </p>
                              ) : (
                                <PermissionCheckboxes
                                  idPrefix={`edit-permission-${user.id}`}
                                  selected={editPermissions}
                                  onToggle={toggleEditPermission}
                                />
                              )}
                              <div className="field">
                                <label
                                  className="checkbox-row"
                                  htmlFor={`edit-disabled-${user.id}`}
                                >
                                  <input
                                    id={`edit-disabled-${user.id}`}
                                    type="checkbox"
                                    checked={editDisabled}
                                    disabled={lastAdmin && !user.disabled}
                                    onChange={(event) => setEditDisabled(event.target.checked)}
                                  />
                                  <span>
                                    Disabled
                                    <span className="help-text">
                                      {lastAdmin && !user.disabled
                                        ? "The last active admin cannot be disabled."
                                        : "Disabled users cannot sign in."}
                                    </span>
                                  </span>
                                </label>
                              </div>
                              <div className="field">
                                <label
                                  className="setting-label"
                                  htmlFor={`edit-password-${user.id}`}
                                >
                                  New password (optional)
                                </label>
                                <input
                                  id={`edit-password-${user.id}`}
                                  className="input"
                                  type="password"
                                  value={editPassword}
                                  onChange={(event) => setEditPassword(event.target.value)}
                                  autoComplete="new-password"
                                />
                                <p className="help-text">At least 12 characters.</p>
                              </div>
                              {editError && (
                                <p className="field-error" role="alert">
                                  {editError}
                                </p>
                              )}
                              <div className="button-row">
                                <button
                                  type="button"
                                  className="btn btn-primary btn-small"
                                  onClick={() => void saveEdit(user)}
                                  disabled={savingEdit}
                                >
                                  {savingEdit ? "Saving…" : "Save changes"}
                                </button>
                                <button
                                  type="button"
                                  className="btn btn-secondary btn-small"
                                  onClick={cancelEdit}
                                  disabled={savingEdit}
                                >
                                  Cancel
                                </button>
                              </div>
                            </div>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <div className="grid grid-two">
        <section className="card" aria-labelledby="add-user-heading">
          <h2 id="add-user-heading">Add user</h2>
          <p className="muted">
            Restricted users never have administrator access. Pick a preset or tick individual
            permissions.
          </p>
          <form className="user-add-form" onSubmit={(event) => void submitAdd(event)}>
            <div className="field">
              <label className="setting-label" htmlFor="new-user-username">
                Username
              </label>
              <input
                id="new-user-username"
                className="input"
                type="text"
                value={username}
                onChange={(event) => setUsername(event.target.value)}
                autoComplete="off"
              />
              <p className="help-text">2–32 characters: letters, digits, ".", "_" or "-".</p>
            </div>
            <div className="field">
              <label className="setting-label" htmlFor="new-user-password">
                Password
              </label>
              <input
                id="new-user-password"
                className="input"
                type="password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                autoComplete="new-password"
              />
              <p className="help-text">At least 12 characters.</p>
            </div>
            <div className="field">
              <span className="setting-label">Permission presets</span>
              <div className="button-row">
                {PRESETS.map((option) => (
                  <button
                    key={option.id}
                    type="button"
                    className={`btn btn-small ${
                      preset === option.id ? "btn-primary" : "btn-secondary"
                    }`}
                    aria-pressed={preset === option.id}
                    onClick={() => applyPreset(option.id)}
                  >
                    {option.label}
                  </button>
                ))}
              </div>
            </div>
            <PermissionCheckboxes
              idPrefix="new-permission"
              selected={newPermissions}
              onToggle={toggleNewPermission}
            />
            {addError && (
              <p className="field-error" role="alert">
                {addError}
              </p>
            )}
            <div className="button-row">
              <button type="submit" className="btn btn-primary" disabled={adding}>
                {adding ? "Adding…" : "Add user"}
              </button>
            </div>
          </form>
        </section>

        <ChangePasswordCard />
      </div>
    </div>
  );
}
