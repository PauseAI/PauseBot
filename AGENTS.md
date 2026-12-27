# Agent notes for PauseBot

The README is the main reference (features, Railway services, backups, runbooks). These notes are the storage decisions to keep to when changing the bot.

## Storage

PauseBot is rebuilding the paid Discord bots' features it relied on (Xenon backups, Quark logging, and maybe Pippin). Their data, and all other bot data, lives in the Railway Postgres database next to the bot (`DATABASE_URL`). The schema is `schema.sql`, applied on every startup, so every statement in it must be idempotent.

- **No Airtable.** Member records moved from Airtable to the `discord_members` table; `jobs/copy_airtable_members.py` was the one-off copy. Don't propose Airtable (or any other store) for new data: it has record caps and doesn't suit high-volume logs.
- **Server snapshots** (replacing Xenon): one jsonb row per server per day in `server_snapshots` (roles, channels and permission overwrites, member roles and nicknames, bans), kept 30 days.
- **Message log** (replacing Quark): every message, its edits and its deletion time in `message_log` and `message_edits`, kept 30 days from when it was sent. This is also the message backup; there's no separate one.
- **Retention** is `RETENTION_DAYS` in `db.py`, enforced by the bot's daily `daily_snapshot_and_prune` loop, which also deletes log channel posts quoting messages past 30 days.
- **Bans:** the bot deliberately has no Ban Members permission (a leaked token could otherwise ban members), so snapshots store `bans: null`. Don't suggest granting it unless asked.

## Backups

Off-site backups don't run from this repo. The Railway service `pausebot-backup` runs PauseAI/infra's `backup-image`: a nightly `pg_dump`, encrypted with age, uploaded to a Backblaze B2 bucket where Object Lock keeps it 30 days. Only B2 is set up; other providers (R2, S3) aren't. Setup and restore steps are in the README's Database backups section and the backup-image README.

Dumps include the message log, so they hold members' messages: restore only on a trusted machine, never in a checkout an agent can read.

## Build

The `Dockerfile` at the repo root builds the bot everywhere: Railway detects it, and the Render standby (`render.yaml`) uses it. `.dockerignore` is an allowlist, so a new kind of file the bot reads at runtime must be added to it. Never put a secret in the image or a build argument. The bot must stay the container's main process (`CMD` in exec form, no shell) to get SIGTERM.

## Railway

Service settings live only in the Railway dashboard, set by hand (Railway's Config as Code is deprecated); the README's Railway services section records them. Infrastructure as code is deferred to PauseAI/infra's plans.

## Not built yet

- Restoring a server from a snapshot (a restore command).
- Pippin-style features and automod.
