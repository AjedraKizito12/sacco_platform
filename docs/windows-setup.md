# Developing on Windows and Ubuntu on the same laptop

Each system has its own copy of the code, its own Docker containers and its own
database. Git carries the code. A save file carries the database. Only one system
runs at a time, so nothing changes on both sides at once if you follow the routine.

On Windows everything runs inside Ubuntu 24.04 under WSL2, so the commands are the
same on both sides. Don't run the project in plain Windows: the Makefile and the
scripts need Bash.

## Daily switch

**Before you restart** (on the system you are leaving):

```bash
git add -A && git commit -m "..."   # uncommitted work does not move
git push -u origin HEAD
make db-save                        # must end with "It is safe to restart now"
```

Then choose **Restart**, not Shut down or Hibernate.

**After you start the other system:**

```bash
git fetch && git switch <the branch you were on> && git pull
make db-load                        # shows what will happen, then asks you to type a word
make db-update                      # rebuilds, migrates, starts the app, refills search
```

Open a terminal in `~/projects/sacco-platform` with the virtual environment active
(`source venv/bin/activate`). On Ubuntu, open the Windows drive first (see below).
You have to sign in to the portal again after a switch.

If you only want to carry on without loading, `docker compose up -d` starts the app.

### What the messages mean

| Message | What to do |
|---|---|
| `NOT READY TO SWITCH` | The save did not finish. Fix the reason shown and run `make db-save` again. |
| `Changes made HERE since the last ... are in no save` | You worked on this system and never saved. Loading discards that work. The tables are listed. |
| `This is the same save as this system's last ...` | The other system was probably left without `make db-save`. Go back and save, or carry on here with `docker compose up -d`. |
| `work was done on both sides` | Each side has work the other lacks. They can't be merged: pick one. |
| `This copy is newer than the code here` | Pull, or switch to the branch it names. |
| `JWT_KEK ... differs` | Copy `JWT_KEK` from the other system's `.env`. |

`make db-load` asks for `replace` normally, and for `lose changes` when something
would be lost. It backs up this system's database to `~/sacco-backups/before-load-*`
before it replaces anything. To go back to such a backup, or to any older copy:

```bash
make db-load FILE=~/sacco-backups/<name>.dump
make db-update
```

Daily jobs (interest, scheduled fees) count as changes too. If the only tables listed
are theirs, the jobs on the other system do the same work again.

## The exchange folder

WSL cannot read the Ubuntu partition, because it is on the disk Windows itself runs
from. Ubuntu can read and write the Windows partition. So the one folder both can
reach is on drive C. Make it in Windows, inside your own user folder so that other
Windows accounts can't open it:

```
C:\Users\<windows-name>\sacco-exchange
```

Not in Documents, Desktop or OneDrive: those may be copied to the cloud. The files
hold member data and password hashes. Never put them in the repository, which is
public. `make db-save` refuses a folder inside a Git folder, and Git ignores
`*.dump` and `*.roles.sql`.

Set it in `.env` on each system:

```ini
# Windows (WSL)
SACCO_EXCHANGE_DIR=/mnt/c/Users/<windows-name>/sacco-exchange
SACCO_SYSTEM_NAME=Windows

# Ubuntu (the path that opening the drive shows)
SACCO_EXCHANGE_DIR=/media/<ubuntu-name>/<drive-id>/Users/<windows-name>/sacco-exchange
SACCO_SYSTEM_NAME=Ubuntu
```

**Turn off Fast Startup in Windows, once.** With it on, "Shut down" leaves the
Windows drive half-open, and writing to it from Ubuntu is refused or can damage it.
In PowerShell as administrator:

```powershell
powercfg /h off
```

This also turns off hibernation. Never hibernate one system and start the other.

**Opening the drive on Ubuntu:** click it in the Files app, or find the large `ntfs`
partition with `lsblk -f` and run `udisksctl mount -b /dev/<partition>`. It is needed
after every start. If it opens read-only, Windows was not fully shut down: start
Windows, check Fast Startup, restart. Don't force it.

A USB stick works as well; point `SACCO_EXCHANGE_DIR` at it on both sides.

Old saves are not deleted. Clear them out of both folders now and then.

## First setup on Windows

You need about 30 GB free on drive C.

1. **WSL2.** In PowerShell as administrator, then restart:

   ```powershell
   wsl --install -d Ubuntu-24.04
   ```

2. **Docker.** In the Ubuntu window, install Docker Engine with the Compose plugin:
   <https://docs.docker.com/engine/install/ubuntu/>. Then
   `sudo usermod -aG docker $USER`, and close and reopen the window.

3. **Tools.**

   ```bash
   sudo apt update
   sudo apt install -y git make python3-venv \
       libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-liberation
   ```

   Node is only needed for the portal's own checks (the portal runs in Docker):
   install Node 22 with [nvm](https://github.com/nvm-sh/nvm), then run
   `corepack enable`. That gives pnpm 9.12, the version the project names.

4. **The code.** Clone into the Linux home folder, never under `/mnt/c`, which is
   slow and loses file permissions:

   ```bash
   mkdir -p ~/projects && cd ~/projects
   git clone https://github.com/AjedraKizito12/sacco_platform.git sacco-platform
   cd sacco-platform
   git config user.name "<same as on Ubuntu>"
   git config user.email "<same as on Ubuntu>"
   python3 -m venv venv && source venv/bin/activate
   pip install -e ".[dev]"
   ```

   Pushing needs a GitHub sign-in on this system too: an SSH key of its own, or
   `gh auth login`.

5. **Settings.** Copy `.env` from Ubuntu through the exchange folder, then delete it
   from there. Don't email it or put it in Git.

   ```bash
   cp /mnt/c/Users/<windows-name>/sacco-exchange/env.copy .env && chmod 600 .env
   rm /mnt/c/Users/<windows-name>/sacco-exchange/env.copy
   ```

   Keep `JWT_KEK` and `APP_SECRET_KEY` as they are: the data depends on them. Change:

   - `NOTIFY_EMAIL_PROVIDER=null`, so that two copies of the same records can't both
     email the same people. Password emails are then not sent from Windows.
   - `SACCO_EXCHANGE_DIR` and `SACCO_SYSTEM_NAME`, as above.

   `docker-compose.override.yml` is no longer needed.

6. **First start.** Run `make db-save` on Ubuntu beforehand, then:

   ```bash
   make db-load
   make db-update
   ```

   The portal is at <http://localhost:3000>, the API at <http://localhost:8000>. Open
   them in the Windows browser. The first portal start installs its packages and
   takes several minutes.

   Without a save, `make db-update` alone creates an empty platform.

### If memory is short

WSL takes up to half of the laptop's memory. To change that, put this in
`C:\Users\<windows-name>\.wslconfig` and run `wsl --shutdown`:

```ini
[wsl2]
memory=10GB
```

### If the clock is wrong after a switch

Ubuntu and Windows store the time differently. In Windows: Settings, Time & language,
Date & time, **Sync now**.

## What does not come across

- **Sign-ins, lockouts, unused password links, waiting background jobs.** They live in
  Redis and RabbitMQ. Don't switch while a new SACCO is being created.
- **The search index.** `make db-update` refills it. `make search-rebuild` does it alone.
- **Claude's files.** `.claude/` (project skills and settings) and Claude's memory in
  `~/.claude/projects/` exist only on the system they were made on. Copy
  `.claude/skills` across by hand if you want it. `CLAUDE.md` is in Git.
- **Backups made by the `backup` container.** Each system has its own.

Tests never touch this data: `make test` uses the separate `postgres-test` database.
