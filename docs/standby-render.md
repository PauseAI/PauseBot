# PauseBot cold standby on Render

PauseBot runs on Railway. If Railway is down for long enough that PauseBot's absence matters, it can be brought up on Render, in Frankfurt, from `render.yaml` in this repo and the newest nightly database backup. Nothing on Render exists between rehearsals: it's a cold standby, created when needed and deleted afterwards. This is infrastructure plan 2.1.

- What `render.yaml` creates: the bot as a Render web service (`pausebot`, paid `starter` plan, health check `/`) and a managed Postgres 18 (`pausebot-db`, paid `basic-256mb`), both in Frankfurt. Why those plans, and the disk, are in the comments at the top of the file.
- Where the data comes from: the nightly B2 dump made by PauseBot's Railway `pausebot-backup` service at 03:00 UTC. How to download one is in the [backup-image README, Restoring](https://github.com/PauseAI/infra/blob/main/backup-image/README.md#restoring); step 2 below decrypts and restores it.
- What's lost in a real failover: everything written since the last nightly backup, up to about a day. That's member records changed or added (joins, leaves, role changes), the message log and its edits, and server snapshots. Members who joined in that time are still in Discord; `/sync_recent` brings their records back.
- Where the secrets are: Psono. Never commit a value, or paste one into a ticket or chat.

**Never run two bots on the same token.** Both would answer every Discord event (double onboarding pings, double role changes) and both would run the daily jobs. A rehearsal uses no token or a dev bot's token, never production's. A real failover starts the Render bot only once the Railway one is down for good, or its token has been reset.

## Before you start

You need:

- A Render account in PauseAI's workspace, allowed to create Blueprints.
- Access to the B2 backups and the age identity that decrypts them (see the backup-image README).
- `psql`, `pg_restore` 18 and `age` on a trusted machine. Dumps hold the 30-day message log, so members' messages: restore from a trusted machine, not a checkout an AI agent can read, and delete the dump and the age identity file afterwards. On Ubuntu with an older PostgreSQL also installed, run `export PATH="/usr/lib/postgresql/18/bin:$PATH"` in the shell you restore from. Don't set `PGCLUSTER=18/main` instead: Ubuntu's `pg_wrapper` then uses the local cluster's port, and the connection to Render times out.
- For a rehearsal with a running bot (step 4): a dedicated Discord application for rehearsals, never production's. In the Discord developer portal, make it private (turn off **Public Bot**; Discord may ask you to set **Installation > Install Link** to None first) and turn on **Server Members Intent** and **Message Content Intent** (Bot > Privileged Gateway Intents): the bot needs both and exits with `PrivilegedIntentsRequired` without them. Keep it in a private test server with test accounts, or in none: with `DEVELOPER_MODE=true` the bot treats every server except PauseAI's as a test server, so in another real server it would DM people and change roles.
- For a real failover: the production values from Psono, and Jakub to change the webhook URL in CiviCRM.

## Rehearsal

The rehearsal proves the standby works: that the Blueprint builds and starts, and that the newest backup restores into it complete. It runs no production bot. Keep the time each step takes in the table at the end, and add the totals to the log at the bottom: they're how long a real failover takes.

1. **Create from the Blueprint.** In the Render Dashboard: New > Blueprint, pick `PauseAI/PauseBot`, branch `main`. First check the workspace has no `pausebot` service or `pausebot-db` database already: when a name is taken, Render gives the new Blueprint resource a suffix, and teardown deletes by name. If the creation page shows any names other than `pausebot` and `pausebot-db`, stop. Render asks for each `sync: false` variable. Fill in:

   | Variable | Rehearsal value |
   |---|---|
   | `DISCORD_TOKEN` | empty for now (step 4 says what to set) |
   | `WEBHOOK_SECRET`, `STATS_SECRET` | a random value each, not production's: `openssl rand -hex 32` |
   | `DEVELOPER_MODE` | `true` |
   | everything else | empty |

   With no token, `main.py` prints `Error: DISCORD_TOKEN or DATABASE_URL is not set in the environment.`, exits without opening a port, and Render restarts it until the deploy fails its port or health check. That's expected, and it means the bot creates no tables before the restore. The Blueprint's page keeps showing this first sync as failed even after step 4 starts the bot.

   Once the Blueprint is created, turn off its **Auto Sync** (the Blueprint's page > Settings). With it on, a push to `main` that changes `render.yaml` syncs the Blueprint, which resets the database's allow list (step 2 adds your IP to it) and recreates anything deleted at teardown.

2. **Restore the newest dump.**
   1. In the Dashboard, open the `pausebot-db` database's page > **Networking > PostgreSQL Inbound IP Rules**, **Add source** with your own IP as `<ip>/32`, and **Save**. Copy the **External Database URL** from Connect and keep it in a variable for the next steps, out of shell history since it holds the password: run `read -rs RENDER_EXTERNAL_URL && export RENDER_EXTERNAL_URL`, paste the URL and press Enter.
   2. Check the URL points at the new `pausebot-db` and nothing else. `psql "$RENDER_EXTERNAL_URL" -c '\conninfo'` prints the host and database, never the password. They should match `pausebot-db`'s page. Then `psql "$RENDER_EXTERNAL_URL" -c '\dt'` should find no tables.
   3. Download the newest PauseBot dump from B2 with `fetch.py`, as in [Restoring](https://github.com/PauseAI/infra/blob/main/backup-image/README.md#restoring), or from the Backblaze web UI (the bucket's `backups/` folder). Note the dump's time from its name (UTC); step 3 checks against it. If it's older than the last 03:00 UTC run, a nightly backup was missed: note it in the rehearsal log and carry on.
   4. Put the age identity in a file only you can read (`chmod 600`). The file must hold just the `AGE-SECRET-KEY-1…` line: Psono shows the entry wrapped in triple backticks, which `age` won't read, so remove them. Then decrypt and restore in one pipe, so the plaintext dump never lands on disk. The dump is `pg_dump --format=custom`, and Render's database user isn't Railway's, so the restore leaves out owners and privileges. Set the two file paths to your real ones first:

      ```bash
      set -o pipefail
      IDENTITY_FILE="$HOME/restore/key.txt"
      DUMP_FILE="$HOME/restore/pausebot-YYYY-MM-DD_HHMMSS.dump.age"
      age --decrypt --identity "$IDENTITY_FILE" "$DUMP_FILE" \
        | pg_restore --clean --if-exists --no-owner --no-privileges --single-transaction --dbname "$RENDER_EXTERNAL_URL"
      echo "restore exit status: $?"
      ```

      The status should be `0`; the restore is all or nothing. If it isn't, stop, read the error, and remove your IP as at the end of step 3.

3. **Check the row counts and freshness.** Do this before step 4: once the bot starts, its daily prune deletes from the copy. Count each table in the restored database:

   ```bash
   psql "$RENDER_EXTERNAL_URL" -c "
     SELECT 'discord_members' AS t, count(*) FROM discord_members
     UNION ALL SELECT 'message_log', count(*) FROM message_log
     UNION ALL SELECT 'message_edits', count(*) FROM message_edits
     UNION ALL SELECT 'server_snapshots', count(*) FROM server_snapshots
     UNION ALL SELECT 'log_posts', count(*) FROM log_posts;"
   ```

   If Railway's Postgres is reachable, run the same query there (`railway connect Postgres` with the Railway CLI; it's production, so run only this `SELECT`) and expect only the difference since the dump: with last night's dump, `discord_members` a few rows at most and `message_log` up to a day of messages; with an older dump, more. If it isn't, the restore finishing without errors and the freshness check below are the proof. An empty `discord_members` or `message_log` means a wrong dump or a failed restore; the other tables can legitimately be empty.

   Then check the dump is fresh: the newest logged message and the newest server snapshot, in UTC.

   ```bash
   psql "$RENDER_EXTERNAL_URL" -c "
     SELECT (SELECT max(created_at) FROM message_log) AT TIME ZONE 'UTC' AS newest_message,
            (SELECT max(taken_at) FROM server_snapshots) AT TIME ZONE 'UTC' AS newest_snapshot;"
   ```

   Both should be within about a day before the dump's time (step 2). If older, note it.

   Finally, remove your IP from `pausebot-db`'s **PostgreSQL Inbound IP Rules** (Networking) again and **Save**. Do this even if the counts failed.

4. **Start the bot, without production's token.** Choose one:
   - **With a dev bot (recommended).** Use the token of the dedicated rehearsal application from Before you start, never production's. Blueprint creation doesn't store a variable left empty, so on the service's **Environment**, **Edit**, **Add variable** `DISCORD_TOKEN` with it, and pick **Save, rebuild, and deploy**. With `DEVELOPER_MODE=true` the CiviCRM webhook is switched off. This proves the build, the start and the database connection.
   - **Without a token.** Skip this step and step 5, and go to step 6. You've proved the build and the restore, not that the bot starts on Render.

5. **Check the logs, then the health page.** The logs should show `discord.client: logging in using static token`, then `discord.gateway: Shard ID None has connected to Gateway`, and no database errors or restarts. (The bot's own `Web server started` and `Ready!` lines may not appear while it runs: Python holds them in its output buffer.) Check the logs first: the web server starts a moment before the database connection, so `/` can answer once even when the database then fails and the bot exits. Then open the service's `https://pausebot-….onrender.com/`. It should answer `{"status": "ok", "bot_user": "<the dev bot's name>"}`, and still answer a few minutes later.

6. **Tear down.** The workspace holds other live services, so delete exactly these and nothing else. In the Dashboard:
   1. Disconnect or delete the Blueprint first (its Settings), so nothing recreates its resources.
   2. Delete the `pausebot` web service and the `pausebot-db` database, if still there, and check both are gone.

   On your machine, `unset RENDER_EXTERNAL_URL` and close the shells you used (they held the database password and the B2 read key). Delete the downloaded dump and the age identity file. If you used a dev token, reset it in the developer portal, since it was pasted into Render.

**Timings** (copy into the log below):

| Step | Minutes |
|---|---|
| 1. Create from Blueprint (to first failed deploy) | |
| 2. Restore the newest dump | |
| 3. Check the row counts and freshness | |
| 4–5. Start with a dev token, health page OK | |
| 6. Tear down | |
| Total | |

## Real failover

Only when Railway is down, or PauseBot on Railway can't run, and it isn't coming back soon. Steps 1 and 2 are the rehearsal's, with these differences.

1. **Create from the Blueprint** as in the rehearsal's step 1. Leave Auto Sync on. If the restore or the counts lose their connection, a `render.yaml` change on `main` has re-applied the Blueprint and closed the allow list: add your IP again and rerun. Leave `DISCORD_TOKEN` empty for now. Fill in the rest from Psono, with the values Railway's `PauseBot` service had: `WEBHOOK_SECRET` and `STATS_SECRET` (the same values, so CiviCRM and the onboarding dashboard need only the new URL), `CIVICRM_URL`, `CIVICRM_API_KEY`, `CF_ACCESS_CLIENT_ID`, `CF_ACCESS_CLIENT_SECRET`, `MESSAGE_LOG_CHANNEL_ID`, `MESSAGE_LOG_IGNORE_IDS`. Leave `DEVELOPER_MODE` empty. Set every one Railway has: without `CF_ACCESS_*` the CRM calls are refused and members never link, and with `MESSAGE_LOG_CHANNEL_ID` but no `MESSAGE_LOG_IGNORE_IDS`, edits in staff channels get posted to #logs.

2. **Restore the newest dump** as in the rehearsal's step 2, and **check it** as in step 3. If Railway can't be reached for the counts, also compare the members still in the server, `SELECT count(*) FROM discord_members WHERE joined_at IS NOT NULL AND left_at IS NULL`, with the PauseAI server's member count (Server Settings > Members): `discord_members` keeps a row for everyone who left. Then remove your IP from the allow list. Note the dump's time: everything after it is lost.

3. **Make sure the Railway bot can't run.** Either:
   - Confirm it's down: the bot shows as offline in the PauseAI server's member list, Railway's `PauseBot` service is stopped, crashed or unreachable, and its health page doesn't answer. If Railway might come back on its own, don't rely on this: use the next option.
   - Or, safer, **reset the token**: Discord developer portal > PauseBot's application > Bot > Reset Token. The old token stops working, so the Railway bot can't log in again even if Railway recovers. Save the new token in Psono straight away, replacing the old one. Don't put it in Railway's `DISCORD_TOKEN`: Railway redeploys a service when its variables change, so the Railway bot would log in next to the Render one. Railway gets the new token only when moving back (below).

4. **Set the token and start.** On the `pausebot` service's **Environment**, **Edit**, **Add variable** `DISCORD_TOKEN` (left empty at step 1, so not stored), and pick **Save, rebuild, and deploy**.

5. **Check the logs, then the health page**, as in the rehearsal's step 5. `https://pausebot-….onrender.com/` should answer `{"status": "ok", "bot_user": "PauseBot#…"}`. In Discord, the bot should be online, and a slash command such as `/country` should answer.

6. **Point CiviCRM at the new host.** Jakub changes the PauseBot webhook URL in CiviCRM from the Railway domain to `https://pausebot-….onrender.com/webhook/add_role`; the secret stays the same. Until then, verified volunteers don't get the volunteer role (CiviCRM's calls go to the dead Railway host). Whoever runs the onboarding dashboard changes its `/stats/discord` URL the same way.

7. **Catch up.** Run `/sync_recent minutes:<minutes since the dump>` so members who joined or rejoined since the backup get their records and saved roles. The hourly CiviCRM sweep relinks members on its own. Nothing recovers the rest: members who left since the dump still look present, and role changes since the dump are lost from the records, so a member who dropped a role in that time and later rejoins gets it back. Tell the moderators the time of the dump so they can check anyone who complains.

8. **Back up the new database.** The nightly backup runs on Railway and won't reach Render. If Render runs for more than a day, set up the backup-image against `pausebot-db` (see the backup-image README), or take manual dumps.

**Moving back to Railway** is the same in reverse:

1. Suspend the Render service, and check the bot shows offline in Discord.
2. Add your IP to `pausebot-db`'s allow list and set `RENDER_EXTERNAL_URL`, as in the rehearsal's step 2.1, and dump Render's database. If the connection drops, a sync has closed the allow list, as in the failover's step 1: add your IP again and rerun. Restore it into an empty database on Railway: Railway's Postgres still holds the data from before the outage, so either drop and recreate the `public` schema first, or restore with `pg_restore --clean --if-exists`. Check the row counts against Render's, as in the rehearsal's step 3. When the counts match, or if any of this fails, remove your IP from the allow list, `unset RENDER_EXTERNAL_URL` and close the shell. Keep the dump file until the restore on Railway is verified, then delete it.
3. Set the current token from Psono in Railway's `DISCORD_TOKEN` (if it was reset) and start the Railway bot. Check its logs and health page.
4. Point CiviCRM and the onboarding dashboard back at Railway.
5. Once Railway has run for a day, delete the Render resources as in the rehearsal's step 6: disconnecting the Blueprint first, then exactly `pausebot` and `pausebot-db`, nothing else in the workspace, and check both are gone.

## Rehearsal log

| Date | Who | Dump restored | Total minutes | Notes |
|---|---|---|---|---|
