# Roles & channel access

usherr uses a **role swap** to control what members can see in Discord. Instead of
editing per-member channel permissions after onboarding, usherr swaps the member from
an **onboarding role** to a **member role**, and Discord's normal channel permissions
for those roles do the rest.

## The role swap model

1. **On join:** every new non-bot member gets the **onboarding role** — regardless of
   whether auto-invite is enabled. On upgraded installs this role is pre-filled from
   `USER_DEFAULT_DISCORD_ROLE_ID` (`discord.onboarding_role_id`).
2. **While onboarding:** the member has the onboarding role and can see your invite
   / onboarding channels.
3. **After mapping:** when the invite is redeemed and the Wizarr → Jellyfin → Seerr →
   Questorr chain completes — or when an admin runs `/link-existing` — usherr removes
   the onboarding role and adds the **member role** (`discord.member_role_id`).
4. **From then on:** the member has the member role and sees your member channels.
   Members who never finish onboarding keep the onboarding role and keep seeing the
   invite channels.

The swap is applied during provisioning, during `/link-existing`, and by a startup
backfill for already-mapped members. If the swap fails (for example because of role
hierarchy or a missing permission), the mapping itself is still recorded and the
admin channel is notified; fix the Discord role setup and the backfill can re-apply
the swap.

## Required Discord permissions

| Requirement | Why |
| --- | --- |
| **Manage Roles** | Assign the onboarding role on join, remove it on swap, and add the member role. |
| Bot's highest role **above both roles** | Discord only lets a bot manage roles strictly below its own highest role. Drag the bot's role above the onboarding role and the member role in Server Settings → Roles. |
| **Kick Members** (if using `/kick`) | Discord kick during `/kick`; the bot's role must also be above the target member's highest role. |
| **Server Members Intent** (privileged) | Required for member joins/leaves/updates, auto-invite, default role assignment and blocklist rejoin detection. Enable it in the Discord Developer Portal → Bot → Privileged Gateway Intents. |
| Access to the admin channel | Optional, but recommended so mapping/failure/lifecycle notices are visible. |

You do **not** need `Manage Channels` for role-based access. You only need it while
using the legacy per-member channel-hiding compatibility setting (see below).

## Channel permission examples

Set these up in Discord (channel or category → Permissions). The important permission
is **View Channel**.

### Invite / onboarding channels

Visible only to the onboarding role (and admins):

| Role | View Channel |
| --- | --- |
| `@everyone` | Off (deny) |
| Onboarding role | On (allow) |
| Member role | Off (deny) |

This is where members run self-serve `/invite`. If you set `INVITES_CHANNEL_ID` in
settings (seeded from the original bot's env var), usherr still uses it as the only channel
where no-argument `/invite` is accepted; visibility is controlled by Discord's role
permissions above.

### Member channels

Visible only to the member role:

| Role | View Channel |
| --- | --- |
| `@everyone` | Off (deny) |
| Onboarding role | Off (deny) |
| Member role | On (allow) |

Once a member's invite is mapped, the role swap removes the onboarding role and adds
the member role, so they lose the invite channels and gain the member channels
automatically.

### Admin channels

Keep admin channels restricted to an admin role (neither the onboarding nor member
role). usherr posts notifications to the admin channel configured in settings
(`discord.admin_channel_id`, seeded from `ADMIN_CHANNEL_ID`).

Remember that members with the Discord `Administrator` permission bypass channel
permissions, and that category-level permissions and synced channels can override
per-channel settings — check the effective permissions in Discord if a member sees
more or less than expected.

## Why role swap replaces `HIDE_INVITE_CHANNEL`

Earlier versions hid the invites channel from each member by adding a per-member
channel overwrite (`View Channel = false`) after mapping. That approach:

- requires `Manage Channels` on the invites channel and the bot's role to sit above
  each member's highest role;
- stores per-member permission overwrites in Discord, which have to be maintained
  per user and are easy to drift or forget;
- cannot hide a channel from server admins, who bypass overwrites;
- mixes onboarding state into channel permissions instead of Discord's role model.

Role-based access replaces that with a single reusable onboarding role and member
role. Channel visibility is declared once on the channel/category, the bot only swaps
two roles, and you can see and audit access directly in Discord.

## Legacy compatibility (`HIDE_INVITE_CHANNEL`)

Existing installs do not regress on upgrade:

- On upgrade from the original bot, if `HIDE_INVITE_CHANNEL` is unset or `true` (the
  original default was `true`) and `INVITES_CHANNEL_ID` is set, usherr seeds a
  deprecated compatibility setting, `legacy.hide_channels_after_onboarding`,
  containing the invites channel ID, and continues hiding that channel via per-member
  overwrites exactly as before.
- **Neither `HIDE_INVITE_CHANNEL` nor `HIDE_CHANNELS_AFTER_ONBOARDING` is a supported
  v2 setting.** The legacy `HIDE_INVITE_CHANNEL` name is recognized only for this
  one-time upgrade seed, with a deprecation note in the UI and logs.
- Fresh installs never seed the legacy setting and use role swap only.
- The Roles & Channel Access step (and the Onboarding & Lifecycle settings) shows a
  **Legacy compatibility** card with a one-click **Switch to role-based access
  (recommended)** migration.

### Migrating to role-based access

Before clicking **Switch to role-based access**:

1. Configure the onboarding role and member role in the wizard/settings.
2. Make sure the bot's role is above both roles and has **Manage Roles**.
3. Set up channel permissions as shown above: invite channels visible to the
   onboarding role (and not the member role), member channels visible to the member
   role (and not the onboarding role).
4. Optionally keep `Manage Channels` until you have confirmed members see the right
   channels after the switch.

Clicking **Switch to role-based access** stops the legacy per-member channel hiding;
mapping and `/link-existing` then use the role swap instead. Already-mapped members
who still have the onboarding role are handled by the startup role-swap backfill.
The `HIDE_INVITE_CHANNEL` environment variable is recognized only for the one-time
upgrade seed; it is ignored once the legacy setting is switched off.

## Troubleshooting role assignment

- **"Could not give default role …" / swap fails with a permission warning:** give
  the bot `Manage Roles` and move its role above the onboarding and member roles.
- **Role does not exist:** the configured role ID was deleted or belongs to another
  server; re-copy the role ID from Discord and update the setting.
- **Member sees both or neither channel:** check category permission sync and the
  member's roles in Discord. Verify the onboarding role is removed and the member
  role is present after mapping.

See also [Troubleshooting](/docs/troubleshooting) and
[Setup walkthrough](/docs/setup-walkthrough).
