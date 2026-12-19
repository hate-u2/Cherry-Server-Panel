# Cherry Server Panel
## A Big Part Of The Code Contains AI

A self-hosted Minecraft server panel.

Runs on the PC that hosts your server. Open it from any PC on your network.

## First run (server PC)
1. Install **Python 3.9+** (python.org, tick "Add to PATH") and **Java 21+** (Temurin from adoptium.net).
2. Right-click `open-firewall.bat` -> **Run as administrator** (once).
3. Double-click `start.bat`. A window opens and prints a **setup code**.
4. On your main PC open **http://SERVER-PC-IP:8080** (the panel window prints the exact address), enter the setup code and choose a password.
5. Settings -> **Server software** -> install Paper (or upload your own jar in Files).
6. Press **Start** (you'll be asked to accept the Minecraft EULA once).

## Good to know
- Everything lives in this folder: `panel_config.json` (settings), `server/` (your world and jar), `backups/`.
- Already have a server? Settings -> **Use an existing server**: browse to its folder, check it, and press Use this server. Nothing is copied.
- Forgot the password? Close the panel, delete the `pw_salt` and `pw_hash` lines in `panel_config.json`, start again for a new setup code.
- Closing the panel window stops the Minecraft server safely first.
- To keep it running without a window, make a Task Scheduler task that runs `start.bat` at log-on.
- The default server remains compatible with existing folders. Additional servers can be created as isolated profiles under Settings -> Server profiles.

## Queued updates
Plugin updates clicked while the server is running are queued directly; queued jars wait in `server/update-queue/` and are swapped in before the next start (manual restart, scheduled restart, crash restart). The Installed tab also supports selecting plugins and updating all available updates together. Automatic plugin checks run hourly by default; change the interval, enable automatic queueing, or exclude plugins in **Plugins & mods -> Installed**. Update history keeps prior jars for rollback. Plugin config folders are kept.

For your own jars: **Plugins & mods -> Installed -> Replace jar** (or **Upload jar**). The old jar is found by the plugin name inside it, so the file name can change. The replaced jar is kept in `server/update-queue/previous/`.

The Installed tab includes plugin details, dependency and compatibility warnings, health/errors from recent server logs, categories, collections, ignored updates and install/removal history. Configurations under a plugin's folder can be edited with validation, syntax highlighting, automatic pre-save backups and restore history. Plugin jars and their matching config files are backed up before updates by default; this can be disabled in the automatic update settings.

## Server management
The Console can search and filter output, keeps recent output across server restarts, and downloads the server's rotated logs. The Overview shows live process CPU/memory, host network rates and disk space; Java heap data is shown when `jcmd` is available. TPS/MSPT are shown and graphed when the server reports them. Performance history is saved per server once a minute (up to 24 hours); install `psutil` for CPU, RAM and network monitoring.

Settings supports detected Java installations, Java argument presets and saved launch profiles. Schedule includes maintenance banners and a customizable message; changing maintenance mode announces it in server chat but does not prevent connections. Existing scheduled restarts, crash detection and restart notifications remain available. On a crash, the panel archives the latest server log and recent crash reports under `server/crash-reports/`.

The Overview dashboard has configurable cards, a recent activity feed, plugin-update and backup status, and configurable health-warning thresholds. Use the header search to find accessible pages and server files. Date and time formatting can be changed in Settings.

## Automation and task scheduling
The **Task scheduler** supports recurring Minecraft commands, server restarts, full/world/configuration backups, plugin update checks, old-log cleanup and Discord announcements. Tasks have configurable intervals, enable/disable controls, next-run times, retry limits, optional maintenance windows and rules for server status or maintenance mode. Execution results are retained in task history; final failures can be sent to Discord when **Scheduled task failed** notifications are enabled. The default profile's schedule is stored in `panel_tasks.json`; each additional server profile has its own schedule.

## Backup management
The Backups page can create full-server, world-only or configuration-only archives, report archive sizes, verify ZIP integrity and preview restore changes. Full restore creates a safety backup and removes files not present in the selected snapshot; partial restores only replace included files. Preview also supports restoring an individual file. Scheduled backups let you choose the type, compression level, time and retention count; manual and restore-safety backups are not removed by retention. Daily backup completion and failures use the configured Discord backup notification.

Plugin updates already create their own plugin-jar and configuration backup before replacement. Server backups are stored as ZIP files in the panel's `backups/` folder.

## Server profiles and reliability
Settings -> **Server profiles** can create, switch, export, import and remove profiles. A profile stores its own server folder, plugin update queue and history, backup folder, and scheduled tasks; existing server files are not moved. Stop the active server and let panel jobs finish before switching. Removing a profile keeps its files on disk.

Settings -> **Panel diagnostics** checks the active server folder, jar, EULA, update queue, backup storage, scheduled jobs and HTTPS settings. Background task history persists across panel restarts; tasks left running by an interrupted panel process are marked for review instead of being silently re-run. Replacing server configuration/state JSON uses atomic file replacement. A plugin update is recorded as a startup transaction and automatically restored if the server exits before reporting ready.

Unexpected server exits and startup failures are recorded in a per-profile incident timeline. Diagnostics correlate repeated crashes over a ten-minute window and suggest recovery steps, including checking archived crash reports and repeated out-of-memory errors. The authenticated `/api/metrics/prometheus` endpoint exports server health, player count, resources, plugin updates, backups and recent crashes in Prometheus text format. Create a scoped API token with the `overview` permission for monitoring scrapers.

Lifecycle management, plugin management, backups, Discord delivery and scheduling are maintained in [server_lifecycle.py](./server_lifecycle.py), [plugin_management.py](./plugin_management.py), [backup_management.py](./backup_management.py), [discord_integration.py](./discord_integration.py) and [task_scheduler.py](./task_scheduler.py); [panel.py](./panel.py) composes their routes and shared runtime configuration. Structured panel events are written to rotating `panel.log` files. Settings -> **Scoped API tokens** creates revocable bearer tokens with selected permissions. The full token is shown only once; the panel stores its hash. Do not put a token in source control or expose it in browser code.

Settings also supports an optional public, read-only status page at `/status`. It exposes the configured title, server state, online-player count, capacity, Minecraft version, uptime and maintenance flag; it does not expose player names or private panel settings. It is disabled by default.

## Updating the panel from GitHub
1. Put your repository on the one line in `github_repo.txt` (it must be public).
2. **Settings -> Panel updates -> Check GitHub -> Update now**, or close the panel and run `update.bat`.

Only program files are written. `server/`, `backups/`, `panel_config.json` and `panel_installed.json` are never touched. Previous program files go to `panel-backups/`.

## Moving from the old CherryMC panel
Close the old panel, then copy the new files into the same folder and choose "Replace". Your settings, password and server stay. (Once your GitHub repository is set up, you can instead copy just `update.py`, `update.bat` and `github_repo.txt` into the old folder and run `update.bat`.)

## Publishing this panel
- **Never upload `panel_config.json`** (it holds your password hash and API-token hashes), `panel_servers.json`, `panel_jobs.json`, `panel.log`, `servers/`, `server/` or `backups/`.
- The panel uses HTTP by default. Don't port-forward it to the internet. Use a VPN such as Tailscale, or configure HTTPS under Settings with a PEM certificate and private key (TLS 1.2 or newer).
- The owner has full control. Other administrator capabilities depend on their assigned role; grant console-command and server-power permissions only to trusted people. The owner can create, disable and revoke administrator accounts.

## Users, players and Discord
- The owner signs in with an empty username. Add administrator accounts and customize role permissions under **Users**. New passwords require at least 12 characters and are stored as salted PBKDF2 hashes. Sessions use a configurable idle timeout, CSRF protection and revocation controls. Optional authenticator-based two-factor authentication includes one-time recovery codes. Security and account actions appear in the audit log.
- **Players** tracks UUIDs, first/last seen times, observed username history and playtime from server join/leave logs. Profiles include staff notes and search/filter controls; whitelist changes can be applied in bulk. Ban, kick, mute and temporary punishment history is retained. Temporary bans are pardoned when their timer expires; temporary mute expiry uses `/unmute`, so mute management requires a compatible server plugin. Expirations are applied when the server is online.
- **Discord**: paste your own webhook URL, or use **Save & Start** beside the bot token to host a persistent bot connection from the panel. The bot can be started while Minecraft is offline; then configure its channel ID and notification options below. Notifications include server lifecycle, plugin install/update/removal, backup failures, performance warnings and scheduled task failures. Plugin install/update events support separate destinations and message templates with `{plugin}`, `{old_version}`, `{new_version}` and `{timestamp}` placeholders. Bot delivery supports per-event channels and embeds; queued messages retry automatically and exhausted failures can be retried from the Discord settings page. Webhooks keep the destination configured on Discord. The Windows and Linux launch scripts install Discord bot support when it is missing. On Windows, Discord and authenticator secrets are protected with DPAPI for the Windows account running the panel. On other operating systems, the panel reports that OS credential encryption is unavailable; keep `panel_config.json` private.

## Files
The **Files** page includes folder shortcuts, name search, size/modified metadata, folder and multi-file uploads, downloads and ZIP creation/extraction. Selected items can be moved, copied, deleted or downloaded together as a ZIP. Existing-file conflicts during uploads and ZIP extraction require confirmation. Text files open in an editor with JSON, YAML and Properties highlighting; supported configuration formats are validated before saving. Saves use atomic replacement, detect external edits, and preserve previous versions for history and comparison.

## Customization
The owner can change the name, logo, colours, background and CSS under **Customization**. It is saved in `panel_custom.json`, which GitHub updates never write. The browser tab always reads "Cherry Server Panel".
