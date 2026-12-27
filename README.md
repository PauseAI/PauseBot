# PauseBot

PauseBot is a Discord bot designed to streamline the onboarding pipeline for PauseAI. It listens for new members joining the server and, once they pick a country role, pings that country's Chapter Greeters (or failing that its National Leaders) in #onboarding-pipeline and sends the member their welcome DMs. It also records each member in its Postgres database and links them to their member record in CiviCRM.

## Features

- **Onboarding Pings and Welcome DMs**: When a member gets a country role, the bot posts in #onboarding-pipeline, pinging the country's Chapter Greeters, or failing that its National Leaders (both found by role). When there's nobody to ping, the post says so for a new member and is skipped for an existing member adding a country or a country given back from saved roles on rejoining, so the many countries without onboarders don't fill the channel. A few minutes after joining, new members get a welcome DM, plus a country's own DM where it has one. A country role is any role whose name is a country in `jobs/country_regions_table.py`, so a new chapter's role works as soon as it exists; other roles (such as California) are ignored. Renaming a country role away from its table name turns its onboarding off, and a new role named after a country (a US state called Georgia, say) would be treated as that country. `countries.py` holds the few exceptions: the UK and US are called that in posts, France (run by Pause IA on its own server) sends its own DM and pings nobody, and the US sends its own DM, under a heading of its own, pointing to People for a Pause, PauseAI Global's US partner organization.
- **Country Finder**: Members pick their country roles at any time, including the countries Discord onboarding has no room for. See [Country finder](#country-finder).
- **Member Records**: Keeps each member's details (Discord ID, username, nick, global name, join and leave dates, and roles) in Postgres. When someone rejoins, the roles they had are given back (except any that `is_role_safe_to_grant` refuses). Saved roles are only given back on joining (on join, the startup sync of the last 10 minutes' joins, and `/sync_recent`), and a dropped role is saved straight away, so a role someone dropped stays dropped. Someone who rejoins while the bot is down for longer than 10 minutes gets their roles back with `/sync_recent minutes:<since then>`.
- **CiviCRM Linking**: Asks CiviCRM to link each member to their member record by Discord username, on join, and in an hourly sweep (also run at startup) that sends everyone in the server not linked yet in batches of 500.
- **Webhook to Discord Syncing**: Exposes a secure REST endpoint (`/webhook/add_role`) that accepts POST requests authenticated with a `WEBHOOK_SECRET`. CiviCRM calls it to give the volunteer role to linked members once they're verified and have signed the Volunteer Agreement.
- **Dashboard Stats**: `GET /stats/discord`, authenticated with `Authorization: Bearer <STATS_SECRET>`, answers aggregate counts of the member records for the onboarding dashboard: joins and leaves per month, current members, onboarding pings and reactions, and current members per role ID. It never answers anything about one person.
- **Member Export**: Administrators and authorized users can use the `!export_members` command to download a CSV file containing all members and their roles.
- **Server Snapshots** (replacing Xenon): Once a day, saves the server's roles, channels and permission overwrites, member roles and nicknames, and bans to Postgres. Kept for 30 days.
- **Message Log** (replacing Quark): Stores every server message, its edits and when it was deleted in Postgres. Kept for 30 days from when the message was sent.
- **Log Channel** (replacing Quark's posts in #logs): With `MESSAGE_LOG_CHANNEL_ID` set, posts each message edit (author, channel or thread, old and new text, link) and deletion (author, channel or thread, the text as last logged, attachment names, when it was sent) to that channel, from what the message log holds. A message deleted before its log write landed (e.g. an instant auto-delete) is taken from the bot's message cache instead, and logged as deleted. Bulk deletions post every message it has and a count of the rest. It leaves out internal channels (see `MESSAGE_LOG_IGNORE_IDS`), bots' messages, events in the log channel itself, edits of messages the log doesn't have, and single deletions of messages neither the log nor the cache has (sent over 30 days ago, or while the bot was down). Quoted text sits in a code block, so it can't pass for the post's own lines; it's cut to fit Discord's embed limits, and posts never ping anyone. The bot records each post in the `log_posts` table (no message text), and each daily run deletes the posts whose oldest quoted message was sent over 30 days ago, so the channel keeps message text no longer than the database does. A post only bundles messages sent on the same day, so none goes more than a day early. In the log channel the bot needs View Channel, Send Messages, Embed Links and Read Message History.
- **Auto-threading Replies**: In a channel where a bot gives every message a thread of its own (Needle, <https://needle.gg>, is one), a message that replies to another is moved into the thread of the message it replies to, where the conversation belongs. Nothing is configured and no bot is named: a thread that a bot starts on a reply, plus the thread the message it replies to already has, is what tells the bot to act, so a thread anywhere else (and any thread a member starts) is nothing to do with it. The bot locks the reply's thread, so nobody starts writing there, and posts a button giving the author 10 seconds to keep the reply in the channel; answering yes reaches only them (an ephemeral message) and the prompt goes with it, so nothing is left in the thread for anyone else. Otherwise the reply is posted in the thread it belongs in and then deleted. Deleting a message leaves the thread it started behind, so that thread is closed afterwards: still locked from before the move, and archived, so it drops out of the channel's thread list instead of sitting there empty; the prompt in it, its button gone with the question, is swapped for a line linking the thread the reply went to. Just above it, the bot pings the reply's author to say it moved (and the thread's own author, if the reply had pinged them, so their thread doesn't go quiet), removes that ping again if the copy doesn't go through, and never lets the copy ping anyone. Since Discord can't move a message, the copy goes up through a webhook named "PauseBot auto-threading" (made once per channel, and needing Manage Webhooks), under the member's own name and picture and keeping the reply's attachments, so it reads like the message they wrote. A reply that can't be copied whole (an attachment that won't download, a sticker, a poll) or deleted stays where it is, with its thread saying why, and so does one whose message has no thread (posted before auto-threading was on, or by a bot) or whose thread is locked: a moderator's lock stands and a locked thread is never reopened, and a reply to a reply that is itself moving finds that reply's thread locked, so it stays rather than going into a thread about to close. The reply is looked up again just before the move, so the copy carries any edit made during the 10 seconds, and a reply its author or a moderator deleted meanwhile isn't copied at all (if it goes in the moment between the copy and the delete, the copy and its ping are taken down again). Moving a reply deletes it, so the log channel posts its deletion like any other. In those channels the bot also needs Manage Threads (to lock the thread), Read Message History (to look the reply up again just before it moves) and Manage Messages (to delete the reply).

## Country finder

Discord onboarding allows 4 questions and 12 answers per multiple-choice question, so it lists only countries that already have members; everyone else picks "Somewhere else in <region>". The finder lists every country in `jobs/country_regions_table.py` (171, in five regions).

- **The posts**: in each of the five other-<region> channels (other-europe, other-americas, other-africa, other-middle-east, other-asia-pacific), which is where onboarding's "Somewhere else in <region>" answer sends people, an admin runs `/country_finder_post`. It needs Manage Server. The bot posts that region's countries in one or two dropdowns (Discord allows 25 per dropdown, so Europe, the Americas, Africa and Asia-Pacific are split alphabetically) and pins the post. It works out the region from the channel's name; elsewhere, pass `region:`, or leave it out to post a button per region instead. The dropdowns keep working after restarts and redeploys, since the bot answers them by ID rather than remembering the message. Each pick redraws the post from the server's current roles, so a country role made later shows up after the next pick. To replace a post, post again and delete the old one.
- **Picking**: everyone sees the same post, so picking there only adds countries, and the post is redrawn so it doesn't stay ticked for them. The bot answers with a message only that member sees: their own copy of the region's dropdowns, with their countries ticked. In that copy, ticking a country gives its role and points to its channel, and unticking takes the role away. Members can hold more than one country, as with onboarding.
- **`/country`**: privately, a button per region, each opening the member's own copy of that region's dropdowns. `/country name:<country>` (with autocomplete, which also knows each country's own name, e.g. "Deutschland") gives that one country straight away.
- **Safety**: it only gives or takes roles named in the table, and only those that pass `is_role_safe_to_grant` and sit below the bot's own role. A member can add or remove 10 countries in 10 minutes, since each new country can ping its greeters; past that it asks them to wait. Each role is changed on its own, so if one fails the reply says which, and the rest stand.
- **Onboarding pings**: a country given by the finder is handled like one picked in onboarding: the onboarding ping and country DMs come from `on_member_update` as before.

The bot can already send in the other- channels. To pin, it needs **Pin Messages** there (or Manage Messages, which is more than it needs). Give the PauseBot role Pin Messages on the five regional categories, which keeps the channels synced to them, or pin the posts by hand.

## Prerequisites

- Python 3.13+
- A Discord Bot Token
- A PostgreSQL database
- A CiviCRM API key for the bot's account (optional; without it, members aren't linked to CiviCRM)

## Setup

1. **Clone the repository:**

   ```bash
   git clone <your-repository-url>
   cd PauseBot
   ```

2. **Create a virtual environment (optional but recommended):**

   ```bash
   python -m venv venv
   source venv/bin/activate  # On Windows use `venv\Scripts\activate`
   ```

3. **Install dependencies:**

   ```bash
   pip install -r requirements.txt
   ```

4. **Environment Variables:**
   Copy the example environment file and fill in your details:

   ```bash
   cp .env.example .env
   ```

   Edit `.env` and configure the following variables:
   - `DISCORD_TOKEN`: Your Discord bot token.
   - `CIVICRM_URL`, `CIVICRM_API_KEY`: CiviCRM's address and the bot's API key, for linking members.
   - `CF_ACCESS_CLIENT_ID`, `CF_ACCESS_CLIENT_SECRET`: the bot's Cloudflare Access service token, which the CRM API needs once it sits behind Cloudflare Access. With both set, every CiviCRM call sends them as `CF-Access-Client-Id` and `CF-Access-Client-Secret`, only when `CIVICRM_URL` is `https://crm.pauseai.info`; with either unset it sends neither. CiviCRM calls never follow a redirect: a 3xx fails the call.
   - `WEBHOOK_SECRET`: A secret string of your choosing. Required if using the webhooks for assigning roles.
   - `STATS_SECRET`: Another secret, different from `WEBHOOK_SECRET`, for the onboarding dashboard to read `/stats/discord`. Without it, that endpoint refuses every request.
   - `PORT`: (Optional) Custom port for the web server to run over (defaults to 8080).
   - `DATABASE_URL`: Postgres connection string. The bot creates its tables on startup, and won't start without the database.
   - `MESSAGE_LOG_CHANNEL_ID`: (Optional) The ID of the moderators' log channel (#logs) to post message edits and deletions to. Unset (or not a single ID), nothing is posted; the message log itself is kept either way. In developer mode, set it to a channel on the test server.
   - `MESSAGE_LOG_IGNORE_IDS`: (Optional) Category and channel IDs, in any mix, separated by commas or spaces, whose edits and deletions are never posted to the log channel: internal groups such as staff and national chapter leads, where nothing needs moderating. A channel or thread is left out if its own ID, its parent channel's ID or its category's ID is listed. List a category to cover all its channels, including ones added later; for a mixed category (such as TEAMS), list only the channels to leave out. If any entry isn't an ID (say a pasted `<#123>` or a stray character), the bot posts nothing to the log channel at all and prints a warning, so a typo never shows internal channels. With this set, a channel the bot can't look up posts nothing, so a lookup failure never shows internal messages. The message log in Postgres still stores these channels' messages. To copy an ID, turn on Developer Mode in Discord (User Settings, Advanced, Developer Mode), then right-click the category name and choose **Copy Category ID**, or right-click a channel or thread and choose **Copy Channel ID** (on a phone, long-press it instead).

5. **Configure Roles and Channels (in `main.py`):**
   - Update `ONBOARDING_PIPELINE_CHANNEL_ID` with the channel ID where the bot should log its actions.
   - Country roles are found by name from `jobs/country_regions_table.py`; the few exceptions are in `countries.py`.

## Running the Bot

Run the bot directly via Python:

```bash
python main.py
```

Or in a container, as production does, with Docker or Podman:

```bash
docker build -t pausebot .
docker run --rm --env-file .env -p 8080:8080 pausebot
```

`--env-file` passes values exactly as written, so don't put quotes around them. Use a development bot's token, never production's: two bots on one token both answer every event.

## Running the Tests

The tests need a Postgres database whose name ends in `_test`; they drop and recreate its tables.

```bash
pip install -r requirements-dev.txt
TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5433/pausebot_test pytest
```

## Deployment

This bot is designed to be easily deployed to containerized environments or platforms like Railway or Heroku. Make sure to define your environment variables (`DISCORD_TOKEN`, `DATABASE_URL`, etc.) in your deployment platform's dashboard.

The message log needs the **Message Content** privileged intent, enabled under Bot in the Discord Developer Portal.

### Railway services

PauseBot runs as two Railway services, next to the project's Postgres. Their deploy settings live only in the Railway dashboard: the repo has no `railway.toml`, `railway.json` or `.railway/`. This list is what a standby host needs to match, as read from the dashboard on 18 November 2026. Variables are listed by name only; never put their values here.

The bot, Postgres and the backup are all in EU West (Amsterdam). The bot and Postgres moved there from US West on 28 November 2026.

**Bot** (service `PauseBot`, the `main.py` process):

- **Source**: this repo, GitHub `PauseAI/PauseBot`, deployed from `main`. No watch paths.
- **Build**: the `Dockerfile` at the repo root, which Railway uses automatically when there is one (its build log says "Using detected Dockerfile!"). It pins Python to an exact patch release; it needs 3.13 or later because `audioop-lts` only installs there. `.dockerignore` lists the few files that go into the image, so a new kind of file the bot reads at runtime has to be added there. No secrets or build arguments: the settings are all variables at runtime.
- **Start command**: `python main.py`, the Dockerfile's `CMD` (no Custom Start Command). It runs as the container's main process, as a non-root user, and logs out of Discord on the SIGTERM a redeploy sends. Railway allows 0 seconds for that by default before it kills the process.
- **Networking**: `aiohttp` on `0.0.0.0:$PORT`, serving `GET /` (status), `POST /webhook/add_role` and `GET /stats/discord`. A public Railway domain, routed to port 8080; private `pausebot.railway.internal`. No static outbound IPs.
- **Healthcheck**: none set. `GET /` answers 200 once the web server is up, which is after the bot's token is accepted but before it has connected to Discord's gateway or the database, and it doesn't check the database, so it isn't a good readiness check.
- **Restart policy**: On Failure, up to 10 retries.
- **Region and replicas**: EU West (Amsterdam), 1 replica, not serverless. Run one replica only: two would both answer Discord events and both run the scheduled jobs. Teardown (deploy overlap and draining) is off.
- **Volumes**: none. The bot keeps nothing on disk; its data is in Postgres.
- **Scheduled work**: none on Railway (no cron). The daily server snapshot and prune is a `discord.ext.tasks` loop inside the bot (`daily_snapshot_and_prune`). It runs at startup and then every 24 hours, so its time of day is set by the last restart (around 18:48 UTC as of November 2026). The same loop deletes the bot's log channel posts whose oldest quoted message was sent over 30 days ago. The startup run skips a server already snapshotted in the last 20 hours, so a restart within 20 hours of the last snapshot can leave a gap of up to about 44 hours. The CiviCRM link sweep is another in-process loop, hourly.
- **Variables**: `DATABASE_URL` is a reference, `${{Postgres.DATABASE_URL}}`. Set as values: `DISCORD_TOKEN`, `PORT` (8080), `WEBHOOK_SECRET`, `STATS_SECRET`, `CIVICRM_URL` and `CIVICRM_API_KEY` (without either of the last two, the bot starts but quietly never links members to CiviCRM). Also set, since this list was first read: `CF_ACCESS_CLIENT_ID`, `CF_ACCESS_CLIENT_SECRET`, `MESSAGE_LOG_CHANNEL_ID` and `MESSAGE_LOG_IGNORE_IDS` (checked 24 November 2026). `DEVELOPER_MODE` is not set, which means off; leave it unset in production.
- `MAILERSEND_API_KEY` is also set, but the bot no longer reads it, so it can be deleted.

**Postgres**: EU West (Amsterdam), with the volume `postgres-volume`.

**Backup** (service `pausebot-backup`, the daily database dump):

- **Source**: the image `ghcr.io/pauseai/backup-image:1.0.0`, pinned (no auto-updates), not this repo. See [Database backups](#database-backups).
- **Start command**: none, so the image's default runs.
- **Cron schedule**: `0 3 * * *`, daily at 03:00 UTC.
- **Restart policy**: Never, so a failed run shows as failed instead of retrying. Teardown is off.
- **Healthcheck**: none.
- **Region**: EU West (Amsterdam).
- **Variables**: `BACKUP_NAME`, `DATABASE_URL`, `BACKUP_AGE_RECIPIENTS`, `BACKUP_B2_REGION`, `BACKUP_B2_BUCKET`, `BACKUP_B2_KEY_ID`, `BACKUP_B2_SECRET`, `BACKUP_HEALTHCHECK_URL`. They're documented with the image.

A cold standby on Render (Frankfurt) is described in `render.yaml`, with its rehearsal and failover runbook in [docs/standby-render.md](docs/standby-render.md). Nothing on Render exists between rehearsals.

To capture the dashboard settings as a file later, run `railway config pull` with the Railway CLI. It writes the project's current settings to `.railway/railway.ts`, Railway's [Infrastructure as Code](https://docs.railway.com/infrastructure-as-code) format.

### Moving the member records off Airtable

`jobs/copy_airtable_members.py` copies Airtable's Discord table into the `discord_members` table, once. Stop the bot, run it with `DATABASE_URL` and `AIRTABLE_PERSONAL_ACCESS_TOKEN` set, then start the bot. Running it again overwrites each copied row with Airtable's.

### Country channels into regions (one-off, November 2026)

`jobs/country_regions.py` replaces the 🌍 COUNTRIES and 🌎 COUNTRIES+ categories with five regional ones (🌍 EUROPE, 🌎 AMERICAS, 🌍 AFRICA, 🌍 MIDDLE EAST, 🌏 ASIA-PACIFIC), once. Which region each country is in is the table in `jobs/country_regions_table.py`. What it does, in order:

1. Renames the role `Dominian Republic` to `Dominican Republic`.
2. Creates the regional categories with the old 🌍 COUNTRIES category's permission overwrites, except the `Paused (Wick)` deny. They go where the old categories are.
3. Moves every country channel and #european-union into its region, keeping their history and IDs, and syncs their permissions to the category. #france and #germany keep their own permissions. Creates a channel for every country role that has at least one member (or is held by a National Leader) and has no channel yet, plus `other-<region>` in each region. Sorts each region alphabetically, with `other-<region>` last.
4. Moves #request-a-country-🌍 to the end of 📚 SERVER GUIDE RESOURCES, posts a notice there that requests are no longer needed, then stops @everyone sending messages in it. It's not deleted.
5. Posts a welcome in each new country channel, pinging only that country's role.
6. Deletes the two old categories, only once they're empty. It deletes nothing else.

Onboarding is a separate step. Discord allows at most 4 questions; a dropdown question can have 50 answers and a multiple-choice one only 12. So it replaces the country questions with three optional multi-select dropdowns: "Where are you? Europe", "Where are you? Middle East & Asia-Pacific" and "Where are you? Americas & Africa" (`ONBOARDING_GROUPS` in the table). Each country option gives its role and its channel, with the country's own name as the description where the old option had none. Each region ends with "Somewhere else in <region>", which gives only `other-<region>`. A group with more countries than fit lists those with members first, then the most populous; the rest use "Somewhere else". To stay within 4 questions, merge one of the other questions into another with `--merge-question "<title>" --into "<title>"` (options that give nothing are dropped; rename one with `--rename-option "Yes=I want to volunteer"`). On the live server use `--members-only`: Discord caps multiple-choice questions at 12 answers, so the interests and volunteering questions can't be merged, and only two country questions fit ("Europe & Middle East", "Americas, Africa & Asia-Pacific"), listing only countries someone holds the role of. The rest use "Somewhere else". Before sending anything it stops if onboarding would have more than 4 questions, a dropdown more than 50 answers, or a multiple-choice question more than 12 (for example after `--merge-question` into one). `--merge-question` also stops if the question to merge isn't there: check the title, or leave it out if an earlier run already merged it. Every other question and the onboarding settings are carried over unchanged, since Discord replaces the whole onboarding config at once; so are the default channels, except any @everyone can't see, which are left out and listed.

Everything is read from the live server on each run, so after a partial failure, run it again: steps already done are skipped. The script needs only Python 3 (no packages) and reads the token from `DISCORD_TOKEN`, which it never prints.

**Before the run**

1. Read the last request in #request-a-country-🌍 (20 November). Once the run has made the person's country channel, point them to it.
2. In Server Settings > Roles, give the bot's role (PauseBot) **Manage Channels**, **Manage Server** and **Mention @everyone, @here and All Roles**. It already has **Manage Roles**. Mention @everyone is only so the welcome pings roles that aren't mentionable (on 22 November, only @Iran); without it, everything else still works.
3. From the repo root, set the token without it going into your shell history:

   ```bash
   read -rs DISCORD_TOKEN && export DISCORD_TOKEN
   ```

**Run**

1. Dry run. It reads the server, changes nothing and prints every change it would make, then a summary with any warnings. Check the new channels against the expected list (it says what differs):

   ```bash
   python3 jobs/country_regions.py
   ```

2. Make the changes. Before changing anything it saves the current roles, channels, permissions and onboarding config to `country_regions_backup.json`. Keep that file: it's the rollback, and a rerun reads it to tell which channels are new. A rerun never overwrites it; it saves its own copy beside it, with the time in the name.

   ```bash
   python3 jobs/country_regions.py --apply
   ```

   To give every country in the table its own channel now, not only those with members, rerun with `--all-countries` (dry run first, then add `--apply`). Countries nobody has picked yet get a channel but no welcome. Europe then has exactly 50 channels, Discord's limit for a category; the script stops rather than go over.

   ```bash
   python3 jobs/country_regions.py --all-countries
   python3 jobs/country_regions.py --all-countries --apply
   ```

3. Build the new onboarding config. This writes it to `onboarding_new.json` and lists what changes, without sending anything:

   ```bash
   python3 jobs/country_regions.py --onboarding --members-only
   ```

   If a country question also has an option giving a role that isn't a country in the table, it stops and names the option, so nothing is lost: move that option to another question by hand, or add the country to the table. Options that give no role (such as a "not listed? ask here" one) are dropped, and listed.

4. Read `onboarding_new.json`, then send exactly that file to Discord. With `--from-file` it sends the file as it is, after the same limit checks, instead of building it again from the live server (which may have changed since you read it), and leaves the file alone. It saves the current config to `country_regions_backup-onboarding-<time>.json` first:

   ```bash
   python3 jobs/country_regions.py --onboarding --apply-onboarding --from-file onboarding_new.json
   ```

   Without `--from-file` it builds the config again and sends that; then give it the same options as step 3:

   ```bash
   python3 jobs/country_regions.py --onboarding --apply-onboarding --members-only
   ```

   The limits above aren't in Discord's API docs; they're what Discord refused on 24 November 2026. If Discord rejects the change anyway, it rejects all of it and onboarding stays as it was.

**After the run**

1. Check the categories in Discord and the onboarding in Server Settings > Onboarding.
2. Take **Manage Channels**, **Manage Server** and **Mention @everyone** back off the bot's role. It keeps **Manage Roles**, which it had before.
3. Unset the token: `unset DISCORD_TOKEN`.
4. About two weeks after the run, delete #request-a-country-🌍 by hand.

**Rollback** (each is a dry run without `--apply`, and needs the same permissions as the run)

- Put the onboarding back as it was. Default channels @everyone can no longer see are left out (and listed), and it stops before sending if the saved config breaks the limits above:

  ```bash
  python3 jobs/country_regions.py --restore-onboarding country_regions_backup.json --apply
  ```

- Put the old categories back and move each channel back into them with its old permissions (including unlocking #request-a-country-🌍):

  ```bash
  python3 jobs/country_regions.py --restore-layout country_regions_backup.json --apply
  ```

  This leaves the new channels and the regional categories in place, since the script never deletes channels. Delete them by hand if you want them gone. The role keeps its corrected name, and the categories' order may need dragging back.

If you get `CERTIFICATE_VERIFY_FAILED` on a Mac, your Python from python.org hasn't got its certificates yet: run `Install Certificates.command` from its folder in Applications.

### Database backups

Backups aren't run from this repo. PauseBot's Railway "backup" service runs PauseAI/infra's backup-image: each night it dumps this database, encrypts the dump with age and uploads it to Backblaze B2, where Object Lock keeps it for 30 days. How it's set up, its variables, and how to download, decrypt and restore a dump are in the [backup-image README](https://github.com/PauseAI/infra/blob/main/backup-image/README.md) (see [Restoring](https://github.com/PauseAI/infra/blob/main/backup-image/README.md#restoring)).

Dumps contain the 30-day message log, so a dump holds members' messages. Restore on a trusted machine, not in a checkout an AI agent can read, and delete the downloaded file and the age identity file afterwards. To restore a dump into a standby on Render, follow [docs/standby-render.md](docs/standby-render.md).
