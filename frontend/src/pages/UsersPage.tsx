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
import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";

import { api } from "../api/client";
import type { Permission, User, UserPreset } from "../api/types";
import { ChangePasswordCard } from "../components/ChangePasswordCard";
import i18n, { getActiveLocale } from "../i18n";
import { errorToMessage } from "../utils/format";

const PERMISSIONS: Permission[] = [
  "settings:read",
  "settings:write",
  "webhooks:read",
  "webhooks:write",
  "security:reveal",
  "security:manage",
  "users:manage",
  "setup:manage",
];

const ALL_PERMISSION_IDS = PERMISSIONS;

function permissionLabel(t: TFunction<"users">, permission: Permission): string {
  switch (permission) {
    case "settings:read":
      return t("permissions.settings.read.label");
    case "settings:write":
      return t("permissions.settings.write.label");
    case "webhooks:read":
      return t("permissions.webhooks.read.label");
    case "webhooks:write":
      return t("permissions.webhooks.write.label");
    case "security:reveal":
      return t("permissions.security.reveal.label");
    case "security:manage":
      return t("permissions.security.manage.label");
    case "users:manage":
      return t("permissions.users.manage.label");
    case "setup:manage":
      return t("permissions.setup.manage.label");
    default:
      return permission;
  }
}

function permissionDescription(t: TFunction<"users">, permission: Permission): string {
  switch (permission) {
    case "settings:read":
      return t("permissions.settings.read.description");
    case "settings:write":
      return t("permissions.settings.write.description");
    case "webhooks:read":
      return t("permissions.webhooks.read.description");
    case "webhooks:write":
      return t("permissions.webhooks.write.description");
    case "security:reveal":
      return t("permissions.security.reveal.description");
    case "security:manage":
      return t("permissions.security.manage.description");
    case "users:manage":
      return t("permissions.users.manage.description");
    case "setup:manage":
      return t("permissions.setup.manage.description");
    default:
      return "";
  }
}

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
  if (!value) return i18n.t("users:lastLogin.never");
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat(getActiveLocale(), {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(date);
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
  const { t } = useTranslation("users");
  return (
    <div className="permission-grid">
      {PERMISSIONS.map((permission) => (
        <label key={permission} className="checkbox-row" htmlFor={`${idPrefix}-${permission}`}>
          <input
            id={`${idPrefix}-${permission}`}
            type="checkbox"
            checked={selected.includes(permission)}
            disabled={disabled}
            onChange={(event) => onToggle(permission, event.target.checked)}
          />
          <span>
            {permissionLabel(t, permission)} <code>{permission}</code>
            <span className="help-text">{permissionDescription(t, permission)}</span>
          </span>
        </label>
      ))}
    </div>
  );
}

export default function UsersPage() {
  const { t } = useTranslation("users");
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

  const presetOptions: Array<{ id: UserPreset; label: string }> = [
    { id: "read_only", label: t("presets.readOnly") },
    { id: "operator", label: t("presets.operator") },
    { id: "custom", label: t("presets.custom") },
  ];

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
      setAddError(t("validation.usernameRequired"));
      return;
    }
    if (password.length < 12) {
      setAddError(t("validation.passwordMinLength"));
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
      setEditError(t("validation.newPasswordMinLength"));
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
      !window.confirm(
        t("confirm.deleteUser", { username: user.username }),
      )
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
          <p className="eyebrow">{t("page.eyebrow")}</p>
          <h1>{t("page.title")}</h1>
          <p className="muted">
            {t("page.description")}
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
            {t("actions.retry")}
          </button>
        </div>
      )}

      <section className="card" aria-labelledby="users-list-heading">
        <h2 id="users-list-heading">{t("list.heading")}</h2>
        {loading && users.length === 0 && (
          <div className="loading-row">
            <div className="spinner" aria-hidden="true" />
            <span>{t("list.loading")}</span>
          </div>
        )}
        {!loading && users.length === 0 && !error && (
          <p className="muted">{t("list.empty")}</p>
        )}
        {users.length > 0 && (
          <div className="table-wrap users-table-wrap">
            <table className="table users-table">
              <caption className="sr-only">{t("list.caption")}</caption>
              <thead>
                <tr>
                  <th scope="col">{t("list.columns.username")}</th>
                  <th scope="col">{t("list.columns.role")}</th>
                  <th scope="col">{t("list.columns.permissions")}</th>
                  <th scope="col">{t("list.columns.status")}</th>
                  <th scope="col">{t("list.columns.lastLogin")}</th>
                  <th scope="col" className="actions-cell">
                    {t("list.columns.actions")}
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
                            {user.is_admin
                              ? t("list.role.admin")
                              : t("list.role.restricted")}
                          </span>
                        </td>
                        <td>
                          {user.is_admin ? (
                            <span className="muted">{t("list.allPermissions")}</span>
                          ) : user.permissions.length > 0 ? (
                            <div className="chips permission-chips">
                              {user.permissions.map((permission) => (
                                <span className="chip" key={permission} title={permission}>
                                  {permissionLabel(t, permission)}
                                </span>
                              ))}
                            </div>
                          ) : (
                            <span className="muted">{t("list.none")}</span>
                          )}
                        </td>
                        <td>
                          <span
                            className={`badge ${user.disabled ? "badge-warn" : "badge-success"}`}
                          >
                            {user.disabled
                              ? t("list.status.disabled")
                              : t("list.status.enabled")}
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
                              aria-label={t("list.actionsFor", {
                                username: user.username,
                              })}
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
                                  {t("actions.edit")}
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
                                      ? t("list.menuTitles.closeEditor")
                                      : lastAdmin
                                        ? t("list.menuTitles.cannotDisableLastAdmin")
                                        : undefined
                                  }
                                >
                                  {user.disabled
                                    ? t("actions.enable")
                                    : t("actions.disable")}
                                </button>
                                <button
                                  type="button"
                                  className="actions-menu-item actions-menu-danger"
                                  onClick={() => void removeUser(user)}
                                  disabled={lastAdmin || editingId === user.id}
                                  title={
                                    editingId === user.id
                                      ? t("list.menuTitles.closeEditor")
                                      : lastAdmin
                                        ? t("list.menuTitles.cannotDeleteLastAdmin")
                                        : undefined
                                  }
                                >
                                  {t("actions.delete")}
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
                              <h3>
                                {t("edit.title", { username: user.username })}
                              </h3>
                              {user.is_admin ? (
                                <p className="help-text">
                                  {t("edit.adminAllPermissions")}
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
                                    {t("list.status.disabled")}
                                    <span className="help-text">
                                      {lastAdmin && !user.disabled
                                        ? t("edit.lastAdminDisabled")
                                        : t("edit.disabledCannotSignIn")}
                                    </span>
                                  </span>
                                </label>
                              </div>
                              <div className="field">
                                <label
                                  className="setting-label"
                                  htmlFor={`edit-password-${user.id}`}
                                >
                                  {t("edit.newPasswordLabel")}
                                </label>
                                <input
                                  id={`edit-password-${user.id}`}
                                  className="input"
                                  type="password"
                                  value={editPassword}
                                  onChange={(event) => setEditPassword(event.target.value)}
                                  autoComplete="new-password"
                                />
                                <p className="help-text">{t("edit.passwordHelp")}</p>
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
                                  {savingEdit
                                    ? t("actions.saving")
                                    : t("actions.saveChanges")}
                                </button>
                                <button
                                  type="button"
                                  className="btn btn-secondary btn-small"
                                  onClick={cancelEdit}
                                  disabled={savingEdit}
                                >
                                  {t("actions.cancel")}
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
          <h2 id="add-user-heading">{t("add.heading")}</h2>
          <p className="muted">
            {t("add.description")}
          </p>
          <form className="user-add-form" onSubmit={(event) => void submitAdd(event)}>
            <div className="field">
              <label className="setting-label" htmlFor="new-user-username">
                {t("fields.username")}
              </label>
              <input
                id="new-user-username"
                className="input"
                type="text"
                value={username}
                onChange={(event) => setUsername(event.target.value)}
                autoComplete="off"
              />
              <p className="help-text">{t("add.usernameHelp")}</p>
            </div>
            <div className="field">
              <label className="setting-label" htmlFor="new-user-password">
                {t("fields.password")}
              </label>
              <input
                id="new-user-password"
                className="input"
                type="password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                autoComplete="new-password"
              />
              <p className="help-text">{t("edit.passwordHelp")}</p>
            </div>
            <div className="field">
              <span className="setting-label">{t("add.permissionPresets")}</span>
              <div className="button-row">
                {presetOptions.map((option) => (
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
                {adding ? t("add.adding") : t("add.submit")}
              </button>
            </div>
          </form>
        </section>

        <ChangePasswordCard />
      </div>
    </div>
  );
}
