# Lifecycle rules

This page describes how a member moves through onboarding and how admin actions
change their access. Every state change is recorded in the `events` table and
emitted to matching webhooks (see [Webhooks & n8n recipes](/docs/webhooks)).

## Invite sources

A member gets an invite link by DM from one of:

- **Self-serve `/invite`** — subject to the self-serve setting, invite channel,
  allowed roles and blocklist.
- **Admin `/invite @user`** — bypasses the self-serve gates; refuses bots, users
  outside the server and blocklisted users.
- **Auto-invite on join** — when a new non-bot member joins the configured guild
  and auto-invite is on.
- **`/guestpass`** — a time-limited guest pass; either a guestpass-scoped invite or,
  if a Jellyfin account already exists, an expiry update on that account.
- **`/link-existing`** — attaches an existing Seerr user without an invite.

Every path that mints an invite runs the `onboarding.requested` webhook gate first
if a gate hook matches (failures block or continue according to the hook's
`gate_failure` setting). `onboarding.requested` is not emitted for `/link-existing`
or for a `/guestpass` on an existing Jellyfin account.

## Onboarding chain

1. **Invite created.** usherr creates a single-use [Wizarr](https://github.com/wizarrrr/wizarr)
   invitation labeled `discord:<user id> (<username>)` (guest passes use
   `guestpass:<user id> (<username>)`) and DMs the link. If the DM cannot be
   delivered (DMs closed), the Wizarr invitation is deleted and no user or invitation
   state is stored.
2. **Redeemed in Wizarr.** The member opens the link and creates their Jellyfin
   account through Wizarr's invite wizard (Wizarr creates the account on Jellyfin).
3. **Poll notices `status: "used"`.** Every poll interval (default 30 seconds) the
   scheduler checks pending/used invitations. `used_by` is normally the Jellyfin
   username, but Wizarr can return an ORM repr such as `<User 6>`; usherr resolves the
   numeric id via `GET /api/users` before looking the user up in Jellyfin.
4. **Jellyfin lookup.** usherr resolves the user in Jellyfin (`GET /Users`).
5. **Seerr import or lookup.** usherr imports the user from Jellyfin
   (`POST /api/v1/user/import-from-jellyfin`) or searches for an existing Seerr user.
6. **Questorr mapping.** usherr writes the Discord ↔ Seerr mapping in Questorr
   (`POST /api/user-mappings`) using the dashboard login cookie.
7. **Access updates.** If this was a guest-pass invite awaiting redemption, the guest
   pass becomes `active` with `expires_at = redemption time + duration`. usherr then
   swaps the member's onboarding role for the member role (see
   [Roles & channel access](/docs/roles-and-channels)).
8. **Confirmation.** The member gets a confirmation DM, the admin channel gets a
   mapping line, and `user.mapped` is emitted.

**Retries:** the poll retries mapping every poll interval. After 3 failed attempts
the admin channel is notified once for that user (the counter resets on success).
Failures keep retrying until they succeed or the user is no longer provisionable
(for example kicked, expired or blocklisted).

## One pending invite per member

- At most one `pending` invitation exists per Discord user (enforced by a unique
  partial SQLite index and by the invite service).
- Re-running `/invite` re-DMs the existing pending link. If the stored invite was
  already used but mapping is still in progress, the command says so and the poll
  keeps retrying. If the user is already mapped, the command refuses with "already
  set up".
- If Wizarr reports the pending invitation expired or missing, it is marked
  `expired` and the next `/invite` or `/guestpass` issues a fresh one.
- `/guestpass` on a pending invite replaces it (delete + create, because Wizarr has
  no invitation-update endpoint), leaving one pending invitation.
- `/link-existing` and `/kick` delete any unused pending invitation.

User statuses are `pending` → `used` → `mapped`, or `expired`, `kicked`,
`guestpass_expired`. Invitation statuses are `pending`, `used`, `expired`,
`deleted`. Invite sources are `command`, `admin`, `auto`, `manual` (`/link-existing`)
and `guestpass`.

## Auto-invite and join handling

On join of a non-bot member in the configured guild:

1. Emit `member.joined`.
2. If an onboarding role is configured, assign it **first** (regardless of
   auto-invite) so the member can see the invite channels.
3. Check the blocklist. A blocklisted rejoiner gets **no** invite and the admin
   channel is notified.
4. If auto-invite is off, stop.
5. Already-mapped or already-used users are skipped. A still-pending invite is
   re-sent instead of duplicated. Otherwise a new invite is issued with source `auto`
   (the onboarding gate still runs).
6. The invite-channel and allowed-role gates apply only to self-serve `/invite`, not
   to auto-invites. If the member has DMs closed, the invite is cleaned up and the
   admin channel is told they can run `/invite` once DMs are open.

On leave, usherr emits `member.left`. When a member loses a role listed in
**watch roles**, usherr emits `member.role_lost` with the removed and remaining role
IDs. Neither event deletes media accounts automatically — they are signals for your
automation.

The initial onboarding role assignment and the later role swap (on provisioning,
`/link-existing` and startup backfill) are described in
[Roles & channel access](/docs/roles-and-channels).

## Blocklist

- `/kick` adds the blocklist entry **before** the Discord kick so a rejoin cannot
  race auto-invite.
- Blocklisted users get no auto-invite, cannot run self-serve `/invite`, are refused
  by admin `/invite @user`, and are refused by `/guestpass`.
- `/unblock` only removes the blocklist row; media accounts, invites and history are
  not restored. Use admin `/invite` to start a fresh onboarding if desired.
- `/kick` never deletes the `users` row: it marks status `kicked` and retains
  identifiers for audit.

## Suspension and guest-pass precedence

Access state is **derived, not guessed**. `reconcile_access(discord_id)` is the
single place that computes whether the Jellyfin account should be disabled:

- Active suspension present → desired `IsDisabled = true`.
- Latest guest pass is `expired` with `action = disable` → desired
  `IsDisabled = true`.
- Otherwise → desired `IsDisabled = false` (re-enable).

It skips users with status `kicked` or without a stored `jellyfin_user_id`, reads the
current Jellyfin policy, preserves every field except `IsDisabled`, and only writes
when the state differs. A 404 is ignored; a 403 notifies the admin channel (Jellyfin
server admins/owners cannot be managed by usherr). It is called by `/suspend`,
`/unsuspend`, `/guestpass`, guest-pass expiry and suspension expiry, so suspensions
and guest passes cannot fight each other.

Rules:

- Suspensions never stack: re-running `/suspend` updates `ends_at` on the same
  active row.
- Guest passes never stack: re-running `/guestpass` replaces the expiry on the single
  open row.
- **A suspension beats a guest pass:** while a suspension is active the account
  stays disabled, even if a guest pass is active.
- Re-enabling happens only once neither condition requires disabled.
- `/suspend` refuses to take ownership of a Jellyfin account that is already
  disabled outside usherr.
- Suspension expiry marks the suspension `ended`, reconciles access, DMs the member
  (unless kicked), notifies the admin channel and emits `user.unsuspended`.

## Guest-pass expiry: `disable` vs `delete`

The configured expiry action is snapshotted onto the guest pass row when it is
granted, so changing the setting later does not change existing guest passes.

| Action | On expiry | User status | Reversible |
| --- | --- | --- | --- |
| `disable` (default) | Reconciles access so Jellyfin `IsDisabled=true`; keeps Seerr user and Questorr mapping. | Stays as it was (normally `mapped`). | Yes — a later `/guestpass` re-enables via reconciliation. |
| `delete` | Best-effort deletes the Jellyfin user, Seerr user and Questorr mapping, then marks the user's invitations deleted. | `guestpass_expired` (Jellyfin/Seerr ids cleared). | No — re-invite is needed before another guest pass. |

Both actions emit `user.guestpass.expired` and notify the admin channel. If a
pending guest-pass invitation expires before redemption, the invitation and user are
marked `expired` and the pending guest pass is `cancelled`.

## Kick and Seerr deletion

`/kick` is a preview unless `confirm:true`. When confirmed it runs every step
independently, tolerates already-gone (404) resources, and continues after failures
so one unreachable service does not leave the user half-removed. A blocklist write
failure aborts the kick before any other change. Full step order and reporting are in
the [Command reference](/docs/commands).

**Kick deletes Seerr user** (UI setting, default on): when enabled, `/kick` deletes
the Seerr user, which **also
removes their Seerr requests**. When disabled, Seerr is left untouched and the step
is recorded as skipped. Guest-pass expiry `delete` always removes the Seerr user
(stored id, else looked up by Jellyfin id) regardless of this setting.

## Other behavior worth knowing

- **Admin notifications:** mapping lines, mapping failures after retries, kick
  reports, suspension/guest-pass notices and webhook failures go to the configured
  admin channel; leave it empty to turn them off.
- **Destructive defaults:** `/kick` deletes Seerr data by default and guest-pass
  expiry defaults to reversible `disable`. Both are configurable in the Onboarding
  & Lifecycle settings.
- **SQLite state:** stored at `/data/usherr.db` with WAL mode and schema versioning.
  Legacy `state.json` is imported once into SQLite (and renamed
  `state.json.migrated`). See
  [Upgrading from the original bot (`main`)](/docs/upgrade).
