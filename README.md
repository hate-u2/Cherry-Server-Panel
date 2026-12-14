# Cherry Server Panel

## THIS PANEL WAS ASSISTED WITH CLAUDE

A self-hosted Minecraft server panel.

Runs on the PC that hosts your server. Open it from any PC on your network.

## First run (server PC)
1. Install **Python 3.9+** (python.org, tick "Add to PATH") and **Java 21+** (Temurin from adoptium.net).
2. Right-click `open-firewall.bat` -> **Run as administrator** (once).
3. Double-click `start.bat`. A window opens and prints a **setup code**.
4. On your main PC open **http://SERVER-PC-IP:8080** (the panel window prints the exact address), enter the setup code and choose a password.
5. Settings -> **Server software** -> install Paper / PurPur / Folia / Fabric / Vanilla (or upload your own jar in Files).
6. Press **Start** (you'll be asked to accept the Minecraft EULA once).

## Good to know
- Everything lives in this folder: `panel_config.json` (settings), `server/` (your world and jar), `backups/`.
- Already have a server? Settings -> **Use an existing server**: browse to its folder, check it, and press Use this server. Nothing is copied.
- Forgot the password? Close the panel, delete the `pw_salt` and `pw_hash` lines in `panel_config.json`, start again for a new setup code.
- Closing the panel window stops the Minecraft server safely first.
- To keep it running without a window, make a Task Scheduler task that runs `start.bat` at log-on.

## Queued updates
Updating a plugin or mod while the server runs asks you to turn on **queue mode**. Queued jars wait in `server/update-queue/` and are swapped in before the next start (manual restart, scheduled restart, crash restart). Plugin config folders are kept.

For your own jars: **Plugins & mods -> Installed -> Replace jar** (or **Upload jar**). The old jar is found by the plugin name inside it, so the file name can change. The replaced jar is kept in `server/update-queue/previous/`.

## Updating the panel from GitHub
1. Put your repository on the one line in `github_repo.txt` (it must be public).
2. **Settings -> Panel updates -> Check GitHub -> Update now**, or close the panel and run `update.bat`.

Only program files are written. `server/`, `backups/`, `panel_config.json` and `panel_installed.json` are never touched. Previous program files go to `panel-backups/`.

## Moving from the old CherryMC panel
Close the old panel, then copy the new files into the same folder and choose "Replace". Your settings, password and server stay. (Once your GitHub repository is set up, you can instead copy just `update.py`, `update.bat` and `github_repo.txt` into the old folder and run `update.bat`.)

## Publishing this panel
- **Never upload `panel_config.json`** (it holds your password hash), `server/` or `backups/`.
- The panel uses plain HTTP. Don't port-forward it to the internet. Use a VPN such as Tailscale, or put it behind an HTTPS reverse proxy.
- Anyone who logs in has full control of the server, including the ability to run programs on the host PC. There is one shared admin password and no limited user accounts.

## Users, players and Discord
- The owner signs in with an empty username. Add moderators and viewers under **Users**.
- **Players** kicks, bans and whitelists while the server is running.
- **Discord**: paste your own webhook URL, or a bot token and channel ID. They are stored in plain text in `panel_config.json`, so keep that file private.

## Customization
The owner can change the name, logo, colours, background and CSS under **Customization**. It is saved in `panel_custom.json`, which GitHub updates never write. The browser tab always reads "Cherry Server Panel".
