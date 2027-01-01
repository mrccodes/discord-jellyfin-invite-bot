# Command reference

All usherr commands are **guild-only** slash commands. Responses are **ephemeral**
(only the invoking user sees them). The invite link, relayed files, and lifecycle
notices are sent to the target member by **DM**.

Admin commands are registered with `default_permissions(manage_guild=True)`
(Manage Server; `Administrator` also passes). Discord server admins can override
per-command permissions in **Server Settings → Integrations**. `/invite` is open to
everyone by default; when the optional `user` target is supplied, usherr checks
`manage_guild` (or `administrator`) in the handler and refuses others.

If a command raises an unexpected error, usherr logs it, posts a notice to the admin
channel (if configured), and replies with
`Something went wrong with /<command> — an admin has been notified.`

Webhooks are configured in the Web UI on the `/webhooks` page; see
[Webhooks & n8n recipes](/docs/webhooks).

## Duration syntax

`/suspend` and `/guestpass` take a duration string:

- Units: `w` (weeks), `d` (days), `h` (hours), `m` (minutes), case-insensitive.
- Examples: `30m`, `12h`, `7d`, `2w`, `1d12h`.
- Whitespace around and between tokens is accepted (`1d 12h`); repeated units
  accumulate.
- Minimum: **1 minute** (`0m` is rejected with "Duration must be at least 1
  minute.").
- Maximum: the configured **maximum duration** in days (default 365), rejected with
  "Duration must be at most N days."
- Empty, malformed, or unsupported input (including seconds or bare numbers) is
  rejected with examples: `Examples: 30m, 12h, 7d, 2w, 1d12h.`

Invalid durations are reported ephemerally and the command does nothing.

## State and invariants

| Record | Statuses | Invariants |
| --- | --- | --- |
| `users` | `pending`, `used`, `mapped`, `expired`, `kicked`, `guestpass_expired` | One row per Discord user. `/kick` retains the row with status `kicked`. |
| `invitations` | `pending`, `used`, `expired`, `deleted` | **At most one `pending` invitation per Discord user** (enforced by a unique partial index). Sources: `command`, `admin`, `auto`, `guestpass`; `/link-existing` marks users `source: "manual"`. |
| `suspensions` | `active`, `ended`, `cancelled` | At most one `active` suspension per user; re-running `/suspend` updates the same row. |
| `guestpasses` | `pending_redemption`, `active`, `expired`, `cancelled` | At most one `active`/`pending_redemption` guest pass per user; re-running `/guestpass` replaces the expiry on the same open row. |
| `blocklist` | — | Keyed by Discord user ID; orthogonal to `users` (a kicked user stays blocked until `/unblock`). |

Every state change also records an event in the `events` table and emits it to
matching outbound webhooks.

## `/invite [user]`

One command with two modes (Discord cannot register two `/invite` commands). Both
modes run the `onboarding.requested` webhook gate (if a hook matches that event)
**before** minting an invite; if a gate with `gate_failure: block` fails, no invite is
created, the admin channel is notified, and the response is
`Onboarding is temporarily unavailable — an admin has been notified.`

### No `user` — self-serve

Who: any guild member, subject to:

1. Self-serve must not be disabled. When disabled:
   `Self-serve invites are disabled — ask an admin.`
2. If an invite channel is configured, the command must be used in that channel:
   `Please use /invite in #<channel>.`
3. If allowed roles are configured, the caller must have at least one listed role:
   `You don't have the role required to request an invite.`
4. The caller must not be on the blocklist:
   `You are blocklisted and cannot request an invite.`

Existing-record behaviour (same for both modes):

- User status `mapped`: refuses with "already set up" (`You're already set up and
  linked to Seerr...`; admin mode: `<name> is already set up and linked to Seerr.`).
- User status `used`: replies that the invite was already used and the link is still
  being finished; the poll keeps retrying.
- Pending invitation that is still live in Wizarr (`status: pending`): re-DMs the same
  link rather than minting a new one. If the DM fails, the response tells the user to
  enable DMs; the pending invitation is kept.
- Pending invitation that Wizarr reports `used`: marks the invitation and user
  `used`, emits `invite.redeemed`, and replies that the link is being finished.
- Pending invitation Wizarr reports `expired` or missing: falls through to issue a
  fresh invitation.
- Any user with status `expired`, `kicked` (if they rejoined and were unblocked), or
  `guestpass_expired` falls through to a fresh invite (when not blocked; blocklisted
  users are refused above).

Issuing: creates a single-use Wizarr invitation with label
`discord:<user id> (<username>)`, DMs the link, and stores the user (`source:
"command"`) and invitation rows. On success the response is
`Sent! Check your DMs for your personal invite link.` If the DM cannot be delivered,
the Wizarr invitation is deleted, no user/invitation state is stored, and the response
asks the member to enable DMs and run `/invite` again.

### With `user` — admin mode

Who: invoker needs Manage Server (`manage_guild`) or `Administrator`; otherwise
refused with `You need the Manage Server permission to invite another member.`

Guards, checked before anything else:

- Target is a bot → `That's a bot account.`
- Target is not in this server → `That user is not in this server.`
- Target is blocklisted → `User is blocklisted; run /unblock first.`

Admin mode bypasses the self-serve setting, invite channel and allowed roles.
Otherwise it follows the same existing-record logic above (re-DM a pending link,
handle used/mapped states, re-invite `expired` / `kicked` / `guestpass_expired`
users). On a new invite, the admin channel is notified
(`✉️ Admin invite sent to <@id> (<username>) via DM.`), and the invoker gets
`Invite sent to <name> via DM.` The `onboarding.requested` event carries `source:
"admin"`.

Events: `onboarding.requested` (when a hook matches), `invite.created` (new
invitation), `invite.redeemed` (when an already-used pending invitation is observed in
the handler).

## `/link-existing member seerr_user`

Who: Manage Server (default). Links a Discord member to an **existing** Seerr user
without an invite.

1. Refuses bots and members not in the guild.
2. Lists Seerr users through Questorr (`GET /api/seerr-users`).
3. Matches `seerr_user` by numeric Seerr id first; otherwise exact,
   case-insensitive match on `username`, `displayName`, or `email`. Zero matches
   produces guidance (they may need to log into Seerr once first); multiple matches
   list candidates and ask for the numeric id.
4. Writes the Questorr mapping (`POST /api/user-mappings`).
5. Deletes any unused pending Wizarr invitation for the member (best effort; 404
   tolerated) and marks the invitation row `deleted`.
6. Stores the user as `mapped`, `source: "manual"`, with `seerr_user_id`; swaps the
   onboarding role to the member role (see [Roles & channel access](/docs/roles-and-channels));
   DMs the member the "all set" message; logs a line to the admin channel; emits
   `user.mapped`.
7. Reports the linked Seerr display name/id and whether the role swap succeeded
   ephemerally.

It does not create or look up a Jellyfin user and does not run the onboarding gate.

## `/kick member [reason] [confirm]`

Who: Manage Server (default). Full offboarding of a Discord member.

- Without `confirm:true` (the default `false`), the command only returns a preview
  (`Preview: would blocklist, delete pending invite, remove
  Jellyfin/Seerr/Questorr accounts, and kick from Discord. Re-run with confirm: true
  to execute.`) and changes nothing. Nothing is emitted.
- With `confirm:true`, the ordered steps below all run. Each step is independently
  idempotent and failures are recorded rather than aborting the workflow, so one
  unreachable service does not leave the user half-removed. **Exception:** if writing
  the blocklist entry fails, the kick aborts immediately with
  `Kick aborted for <username>: could not record blocklist entry; no changes were
  made` and nothing else runs.

Ordered steps:

1. **Blocklist** the Discord user ID, recording username snapshot, reason, actor and
   timestamp. This happens **before** the Discord kick so a rejoin cannot race
   auto-invite. Emits `user.blocklisted` (`discord`, `reason`, `by`).
2. **Pending Wizarr invitation:** delete it from Wizarr (404 tolerated) and mark the
   invitation row `deleted`. A non-404 Wizarr error is recorded as a failed step
   and leaves the local row pending. Skipped if there is no pending invitation.
3. **Jellyfin:** resolve the stored `jellyfin_user_id`, else look up the user by
   stored `jellyfin_username` or Discord username; delete with `DELETE /Users/{id}`.
   404 counts as "already gone"; no account found is recorded as skipped.
4. **Seerr:** if Seerr deletion is enabled (default), delete the Seerr user
   (`DELETE /api/v1/user/{id}`), resolving by stored `seerr_user_id` or by looking up
   stored Jellyfin id, Jellyfin username, then Discord username via `GET /user/{id}`.
   404 counts as already gone. **This also removes the user's Seerr requests.**
   If Seerr deletion is disabled in settings, the step is recorded as skipped and
   Seerr is left untouched.
5. **Questorr:** delete the mapping for the Discord user ID
   (`DELETE /api/user-mappings/{discordUserId}`); 404 counts as already gone.
6. **Wizarr user cleanup (best effort):** if a Wizarr numeric user id can be parsed
   (`<User N>` in the invitation's `used_by` or the stored `jellyfin_username`),
   delete the Wizarr user (`DELETE /api/users/{id}`). Any failure is logged and
   recorded as skipped — it never fails the kick.
7. **Discord kick** (`Kick Members` + bot role above the target). If the member
   already left, the step succeeds. A missing permission or role-hierarchy failure
   is recorded as a failed `discord` step but does not stop the remaining steps.
8. **State:** cancel any open guest pass for the user (status `cancelled`), mark
   the user's historical (non-pending) invitations `deleted`, cancel any active
   suspension (status `cancelled`), and upsert the user row with status `kicked`,
   `kicked_at`, `kicked_by` and `kick_reason`. The `users` row is retained for
   audit. Emits
   `user.kicked` with `discord`, `reason`, and the per-step list
   (`{name, ok, detail}`).
9. **Reporting:** no DM is sent to the kicked user. The per-step report is posted to
   the admin channel; the invoking admin receives an ephemeral summary
   (`Kick completed for <name>` or `Kick completed with issues for <name>`).

Seerr lookup/deletion errors, Questorr errors, Jellyfin errors, and Discord failures
each appear as failed steps in the report; skipped steps (no account, disabled Seerr
deletion, unresolvable Wizarr cleanup) do not make the kick fail.

Events: `user.blocklisted`, `user.kicked` (and `member.left` if Discord delivers the
member-removal gateway event for the kick).

## `/suspend member duration [reason]`

Who: Manage Server (default). Disables a member's **Jellyfin** access until the
duration elapses or `/unsuspend` is used. Seerr, Questorr and Discord membership are
unchanged.

1. Resolve the Jellyfin user from stored `jellyfin_user_id`, else look up by stored
   `jellyfin_username` or Discord username. If none exists:
   `No Jellyfin account found for this user.`
2. **If an active suspension already exists:** update its `ends_at` to
   `now + duration` (extend or shorten) on the same row (never stack rows), update
   `reason`/`created_by` when supplied, run `reconcile_access`, then DM/admin/emit.
3. **If no active suspension exists:** read the current Jellyfin policy
   (`GET /Users/{id}`).
   - If Jellyfin reports `IsDisabled` already true, usherr **refuses** with
     `Jellyfin account is already disabled outside usherr; refusing to claim
     ownership.` It will not take over an admin's manual disable.
   - Otherwise store the suspension with `original_disabled=false`, then write the
     policy back with `IsDisabled=true` (the full policy object is preserved).
     Jellyfin revokes active tokens on disable.
   - A 403 reading or writing the policy is surfaced clearly (Jellyfin server
     admins/owners cannot be disabled by usherr).
4. On success: DM the member the end time (non-fatal if DMs are closed), notify the
   admin channel, emit `user.suspended` (`discord`, `jellyfin_user_id`, `until`,
   `reason`), and reply with `Suspended <name> until <timestamp>`.

A suspended account stays disabled even if a guest pass is active. The suspension
does not delete anything.

**Automatic expiry:** the scheduler checks active suspensions each poll; when
`ends_at <= now`, it marks the suspension `ended`, calls `reconcile_access` (which
re-enables Jellyfin only if no expired `disable` guest pass requires it disabled,
preserving any other policy changes made in the meantime), DMs the member that access
was restored (unless the user was kicked), notifies the admin channel, and emits
`user.unsuspended`. If the user was kicked/deleted, the suspension is closed without
touching Jellyfin.

Events: `user.suspended`.

## `/unsuspend member`

Who: Manage Server (default). Ends the member's active suspension early.

- With no active suspension: refuses (`No active suspension.`), emits nothing.
- Otherwise marks the suspension `cancelled` with `ended_at=now` (CAS-style: if it
  was already ended concurrently, refuses with "Suspension was already ended."), then
  calls `reconcile_access`, DMs the member they were restored, notifies the admin
  channel, and emits `user.unsuspended` (`discord`, `jellyfin_user_id`, `until`
  = the suspension's `ends_at` or end time, `reason`).
- If the account still has an active expired-`disable` guest pass, reconciliation
  keeps Jellyfin disabled.

Events: `user.unsuspended`.

## `/guestpass member duration [reason]`

Who: Manage Server (default). Grants temporary access for `duration`. The configured
guest-pass expiry action (`disable` or `delete`) is snapshotted onto the guest pass
row when granted.

Refusals checked first:

- User is blocklisted → `User is blocklisted; run /unblock first.`
- User status is `kicked` or `guestpass_expired` → `<name> was kicked or their guest
  pass expired; re-invite them first.`
- User is `mapped` but no Jellyfin account can be resolved → `No Jellyfin account
  found for this user; re-invite them first.`

### Scenario 1 — no Jellyfin account

Applies when no Jellyfin account exists (no account at all, or only an unredeemed
invite from any source):

1. The `onboarding.requested` gate runs with `source: "guestpass"`, `guestpass:
   true`, `duration_seconds: <seconds>`. A blocking gate failure returns the
   "temporarily unavailable" failure and changes nothing (an existing pending
   invitation is preserved).
2. Creates a guestpass-scoped Wizarr invitation:
   - label `guestpass:<user id> (<username>)`,
   - Wizarr `duration` = `ceil(days)` as a safety net,
   - link expiry = the smallest Wizarr option (`1`, `7`, `30` days) that is ≥ the
     `ceil(days)` duration, else the configured invitation expiry value (which may be
     no expiry); single-use is always enforced.
3. DMs the invite link (with any gate-relayed message/files) explaining that the
   guest pass clock starts when the invite is redeemed. If the DM fails, the
   invitation is deleted and the invoker gets
   `Couldn't DM the member — ask them to enable DMs and re-run /guestpass.`
4. Stores a `guestpasses` row with status `pending_redemption`,
   `duration_seconds`, `expires_at = NULL`, and the `action` snapshot. Emits
   `user.guestpass.granted` with `expires_at: null`, `duration_seconds`, `action`.
5. Reply: `Guest pass invite sent to <name>. The <duration> guest pass clock starts
   when the invite is redeemed.`

**Redemption:** when the poll sees the invitation was used and completes the
Jellyfin → Seerr → Questorr chain, a `pending_redemption` guest pass is converted to
`active` with `expires_at = redemption-processed time + duration_seconds` and the
Jellyfin user id. It emits `user.guestpass.granted` again with the real `expires_at`
and `action`. If the invitation expires before redemption, the poll marks the
invitation and user `expired` and marks the pending guest pass `cancelled`.

### Scenario 2 — pending (unredeemed) invite exists

Same as Scenario 1, except the old pending invitation is replaced: Wizarr has no
invitation update endpoint, so usherr deletes the old Wizarr invitation (404
tolerated, other failures propagate as a command failure), marks the old invitation
row `deleted`, creates the fresh guestpass-scoped invitation, and updates the single
open guest pass row. At most one pending invitation remains after the command.

### Scenario 3 — Jellyfin account exists

Applies when the user is mapped, used, or has an in-flight invite whose Jellyfin
account is resolvable (stored `jellyfin_user_id`, else lookup by stored
`jellyfin_username` or Discord username):

1. No invite is created and the onboarding gate is **not** run.
2. Any unused pending invitation is cancelled/deleted (best effort; if Wizarr
   refuses with a non-404 error the invitation row is left pending and the command
   still proceeds).
3. The user's single guest pass row is set/replaced with status `active`,
   `expires_at = now + duration`, `duration_seconds`, the current `action` snapshot,
   and `jellyfin_user_id`; the user row stores `jellyfin_user_id`.
4. `reconcile_access` runs, re-enabling Jellyfin if a previous guest-pass expiry had
   disabled it — **unless an active suspension exists**, in which case the account
   stays disabled.
5. Best-effort `PUT /api/users/{wizarrUserId}/update-expiry` with the ISO expiry so
   Wizarr's own expiry display/job agrees (only when a `<User N>` Wizarr id is
   resolvable from the invitation's `used_by` or stored `jellyfin_username`);
   failures are logged and non-fatal. usherr's scheduler remains authoritative.
6. DMs the member the new expiry, notifies the admin channel, emits
   `user.guestpass.granted` (`discord`, `jellyfin_user_id`, `expires_at`, `action`),
   and replies `Guest pass granted to <name> until <timestamp>`.

### Re-running on an active guest pass

Any invitation runs the same path: an active guest pass's `expires_at` is replaced
with the new `now + duration` (extend or shorten) on the same row (never a second
open row); the action snapshot updates to the current expiry action. Scenario 1/2 still
replaces the pending invitation; Scenario 3 still updates Wizarr expiry best-effort
and reconciles access.

### Expiry

The scheduler processes active guest passes each poll. When `expires_at <= now`, it
atomically marks the guest pass `expired`, then applies the **action snapshot stored
on the row**:

- `disable` (default): `reconcile_access` sets Jellyfin `IsDisabled=true` (unless
  that is already the state); Seerr user and Questorr mapping are kept; user status
  stays as it was (normally `mapped`). Re-running `/guestpass` later re-enables the
  account through reconciliation. DM: `Your guest pass has expired. Your media
  server access has been disabled.` Admin notice: `(access disabled)`.
- `delete`: deletes the Jellyfin user (404 tolerated), deletes the Seerr user
  (stored `seerr_user_id`, else lookup by Jellyfin id; 404 tolerated), deletes the
  Questorr mapping (404 tolerated) — all best-effort, logging failures — then marks
  the user `guestpass_expired` with `jellyfin_user_id`/`seerr_user_id` cleared and
  marks the user's invitations `deleted`. DM: `Your guest pass has expired and your
  media server account has been removed.` Admin notice: `(accounts deleted)`.

Both actions emit `user.guestpass.expired` (`discord`, `jellyfin_user_id`,
`expires_at`, `action`) and notify the admin channel.

## `/unblock member`

Who: Manage Server (default). Removes the member from the `blocklist`.

- If the user was not blocklisted: replies `User was not blocklisted.` and emits
  nothing.
- Otherwise deletes the blocklist row, emits `user.unblocked` (`discord`, `reason:
  ""`, `by`), notifies the admin channel, and replies
  `Unblocked <name> (media accounts are not restored).` Accounts, invites and
  history are not restored by unblocking; use `/invite` (admin) to start a fresh
  onboarding if desired.

Events: `user.unblocked`.

## Access reconciliation

`reconcile_access(discord_id)` is the single place that derives Jellyfin enabled
state:

- Active suspension present → desired `IsDisabled = true`.
- Latest guest pass is `expired` with `action = disable` → desired
  `IsDisabled = true`.
- Otherwise → desired `IsDisabled = false` (re-enable).

It skips users with status `kicked` or without a stored `jellyfin_user_id`, reads
the current Jellyfin policy, preserves every field except `IsDisabled`, and only
writes when the state differs. A 404 is ignored; a 403 notifies the admin channel
(server admins/owners cannot be managed). It is called by `/suspend`, `/unsuspend`,
`/guestpass`, guest-pass expiry, and suspension expiry so suspensions and guest
passes cannot fight each other.

## Events emitted per command

| Command | Events (when the action occurs) |
| --- | --- |
| `/invite` (either mode) | `onboarding.requested` (gate, if hook matches), `invite.created`, `invite.redeemed` (if an already-used pending invite is observed) |
| `/link-existing` | `user.mapped` |
| `/kick` | `user.blocklisted`, `user.kicked` (plus `member.left` from the gateway event) |
| `/suspend` | `user.suspended` |
| `/unsuspend` | `user.unsuspended` |
| `/guestpass` | `onboarding.requested` (gate, only when issuing an invite), `invite.created` (when issuing an invite), `user.guestpass.granted` (twice on pending redemption: once at grant with `expires_at: null`, once when activated; once when granting on an existing account) |
| `/unblock` | `user.unblocked` (only when a blocklist row was actually removed) |

Automatic events: `member.joined`, `member.left`, `member.role_lost` (when a watched
role is removed), `user.guestpass.granted` (on redemption),
`user.guestpass.expired` (guest-pass expiry), `user.unsuspended` (suspension expiry),
and the provisioning events `invite.redeemed` / `user.mapped` from the poll.
