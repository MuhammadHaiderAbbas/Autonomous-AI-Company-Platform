# Running ACOS on a small VPS

This puts ACOS on one small server, with the agents running all the time. One container holds the dashboard, the API and
the agents. [Caddy](https://caddyserver.com) sits in front of it and gets and renews the HTTPS certificate by itself.

- **Setup:** one command on a fresh Ubuntu server, about 10 minutes.
- **Server size:** 1 GB of memory is enough. x86 and ARM servers both work.
- **Database:** your free Supabase project, or PostgreSQL on the server itself.
- **Updates:** every commit on `main` that passes CI is built into an image by GitHub Actions, and the server installs
  it within 10 minutes. Nothing is built on the server.

The files are in [`deploy/vps/`](../deploy/vps/):
- [`setup.sh`](../deploy/vps/setup.sh) installs everything;
- [`compose.yml`](../deploy/vps/compose.yml) and the [`Caddyfile`](../deploy/vps/Caddyfile) define what runs;
- [`backup.sh`](../deploy/vps/backup.sh) and [`restore.sh`](../deploy/vps/restore.sh) keep nightly backups and load
  one back;
- [`update.sh`](../deploy/vps/update.sh) installs new versions.

[`.github/workflows/image.yml`](../.github/workflows/image.yml) publishes the image.

## What it costs

| Part | Cheapest choice | Cost |
| --- | --- | --- |
| Server | Oracle Cloud Always Free (ARM Ampere A1, or the 1 GB AMD micro) | £0, with caveats below |
| | Hetzner Cloud CX23 (x86, 2 vCPU, 4 GB) or CAX11 (ARM, 2 vCPU, 4 GB) | about €5.49 or €5.99 a month, plus €0.50 for the IPv4 address |
| Database | Your Supabase project's free plan, or PostgreSQL on the server | £0 |
| Web address | `<your-ip>.sslip.io`, which needs no account | £0 (your own domain is optional) |
| HTTPS certificate | Let's Encrypt, through Caddy | £0 |
| Builds and image hosting | GitHub Actions and GitHub Container Registry, for a public repository | £0 |
| AI models | The built-in simulation, until you add a key | £0; real models cost what you allow in each company's budget |

**Oracle Cloud Always Free** costs nothing, but there are catches:

- Oracle may reclaim Always Free instances it considers idle. That means CPU use below 20% at the 95th percentile over
  7 days, and ACOS is mostly idle between tasks ([Oracle's Always Free resources](https://docs.oracle.com/en-us/iaas/Content/FreeTier/resourceref.htm)).
- Free ARM capacity is often unavailable in popular regions.
- Community reports describe the Ampere A1 limits being cut to 2 OCPUs and 12 GB in August 2026
  ([InfoQ](https://infoq.com/news/2026/07/oracle-cloud-free-tier-limits/)). Check the limits on your own account.

If you use Oracle, keep the database on Supabase and a copy of `/opt/acos/.env`. A reclaimed server then costs you only
the time to run setup again.

**Hetzner** is the cheapest paid option that is dependable. The prices above are from after its June 2026 increase,
before VAT, and sources disagree by about 50 cents
([costgoat](https://costgoat.com/pricing/hetzner), [hokai.io](https://hokai.io/hub/services/hetzner),
[DEV Community](https://dev.to/rozoomnews/hetzner-cloud-review-2026-four-years-three-servers-and-every-bill-explained-26kn)).
Check Hetzner's own page when you order.

Any other provider works too if it offers Ubuntu 24.04 or Debian 12, at least 1 GB of memory and a public IPv4
address.

**Measured use:** about 200 to 250 MB of memory in total with the local database, running the simulation.

## 1. Create the server

- **System:** Ubuntu 24.04 or Debian 12, at least 1 GB of memory and 10 GB of disk.
- **Sign-in:** add your SSH key.
- **Keep the public IPv4 address.** GitHub, where the image and updates come from, has no IPv6. An IPv6-only server
  cannot download ACOS.
- **Oracle:**
  - Choose an "Always Free-eligible" shape.
  - In the subnet's **security list**, add ingress rules for TCP ports 80 and 443 from `0.0.0.0/0`.
  - The setup script opens the same ports in the server's own firewall, which Oracle's images close by default.
- **Hetzner:** a cloud firewall is optional; the setup script turns on `ufw` on the server. If you add one, allow TCP
  22, 80 and 443.

## 2. Choose the database

**Supabase (the default).** This is the right choice if you used [serverless mode](SERVERLESS.md), or if the server
might disappear (Oracle). The data stays in your Supabase project, and nothing on the server needs to be kept safe
except `.env`.

1. If you have not set up serverless mode, follow [SERVERLESS.md](SERVERLESS.md) step 1 (*Prepare the database*) and
   step 2 (*Give `acos_app` a password*). You do not need its other steps.
2. Copy the **Session pooler** connection string from Supabase (**Connect → Session pooler**). Change the user to
   `acos_app.<project-ref>` and use `acos_app`'s password:

   ```
   postgresql://acos_app.<project-ref>:<password>@aws-<n>-<region>.pooler.supabase.com:5432/postgres
   ```

   Use the session pooler on port 5432. The direct address (`db.<ref>.supabase.co`) needs IPv6 on Supabase's free
   plan. The transaction pooler (port 6543) does not suit ACOS's connections.

**PostgreSQL on the server.** Nothing to set up: the script creates the database with generated passwords. It uses
about 100 MB more memory. Backups land on the same disk, so copy them elsewhere now and then (see
[Backups](#backups)).

## 3. Run the setup

Connect to the server with SSH, then run:

```bash
curl -fsSLo setup.sh https://raw.githubusercontent.com/MuhammadHaiderAbbas/autonomous-ai-company-platform/main/deploy/vps/setup.sh
```

```bash
sudo bash setup.sh
```

It asks four things. Press Enter to accept a suggestion.

1. **Web address.** The suggestion is `<your-ip-with-dashes>.sslip.io`, which works at once.
   - For your own domain, first add a DNS `A` record pointing at the server, then enter the domain.
2. **Database:** 1 for Supabase (paste the address from step 2), or 2 for PostgreSQL on the server.
   - With Supabase it also offers the project URL and asks for the publishable key. With them, landing pages send
     signups straight to Supabase, so they keep working while the server is down.
3. **`SECRETS_KEY`.** Coming from serverless mode, paste the same value as the `SECRETS_KEY` secret on GitHub, so the
   stored GitHub token can still be decrypted. Otherwise press Enter.
4. **The website allowed to use this server:** the dashboard on GitHub Pages, `https://<your-user>.github.io`.

The script then does the following:
- installs Docker and automatic security updates;
- adds 2 GB of swap on small servers;
- opens only SSH, HTTP and HTTPS;
- writes `/opt/acos` with a `.env` that only root can read;
- starts ACOS and installs the update timer;
- waits for `https://<address>` to answer.

At the end it prints the **registration code**.

To run it without questions, for example from cloud-init, use `sudo ACOS_DOMAIN=... DATABASE_URL=... bash setup.sh
--yes`, or `ACOS_LOCAL_DB=1` in place of `DATABASE_URL`.

Running the script again is safe. It keeps `/opt/acos/.env` and refreshes the other files; use this to pick up changes
to `compose.yml` or the `Caddyfile`.

**The image must be public.** The first time the **Image** workflow publishes the image, GitHub may make the package
private. If setup says it *could not download the ACOS image*:
1. On GitHub, open your profile → **Packages** → **autonomous-ai-company-platform** → **Package settings**.
2. Under **Change visibility**, choose **Public**.
3. Run the setup again.

## 4. Create your account

**New install.** Open `https://<address>`, choose **Register**, and enter the registration code. It is also in
`/opt/acos/.env`. Registration closes after the first owner.

**Coming from serverless mode.** Your data and your ACOS user are already in the database. The user has a random
password, because you signed in with Supabase before. To move over:

1. Give your user a password; it asks for it twice:

   ```bash
   cd /opt/acos && sudo docker compose exec app python -m app.set_password you@example.com
   ```

2. On GitHub, open **Settings → Secrets and variables → Actions → Variables**.
   - Delete `SUPABASE_URL`. This stops the Agents workflow, so the companies are not run twice, and switches the
     dashboard on GitHub Pages back to server mode.
   - Add `ACOS_URL` with `https://<address>`.
3. Run the **Pages** workflow again (**Actions → Pages → Run workflow**).
4. Sign in at `https://<address>` or on the GitHub Pages dashboard, with your email and the new password.

Landing pages and apps that are already published keep sending signups and counts to Supabase, which is the same
database. Nothing is lost.

## 5. Use real AI models

The agents use the free simulation until you add a key:

1. Edit `/opt/acos/.env` (`sudo nano /opt/acos/.env`).
2. Uncomment the example lines and add your key, then remove the two `mock:` lines:

   ```
   AI_ROUTE_STRATEGIC='anthropic:claude-opus-5-5'
   AI_ROUTE_ECONOMY='anthropic:claude-haiku-5-5'
   ANTHROPIC_API_KEY='sk-ant-...'
   ```

3. Apply the change:

   ```bash
   cd /opt/acos && sudo docker compose up -d
   ```

Each company's budget still caps what the agents can spend ([README](../README.md#using-real-ai-models)).

To sell through Stripe, connect a restricted key under **Integrations** in the dashboard
([REVENUE.md](REVENUE.md)); it is not a setting in `.env`. The server needs no webhook or open port for it: the agents
read new payments every 10 minutes (`REVENUE_SYNC_SECONDS` in `.env`).

## Updates

- After CI passes on `main`, the **Image** workflow builds the image for x86 and ARM. It publishes it as
  `ghcr.io/<owner>/<repository>:latest` and as `:<commit>`.
- On the server, the `acos-update` timer checks every 10 minutes. When there is a new image, it restarts ACOS on it;
  database migrations run as it starts. Expect a few seconds of downtime.
- Caddy and PostgreSQL come from Docker Hub, which allows few anonymous downloads per address. They are checked once a
  day, and if Docker Hub refuses, the copies already on the server keep running.

Useful commands:

| What | Command |
| --- | --- |
| Update now | `sudo /opt/acos/update.sh` |
| See when it last ran | `systemctl list-timers acos-update.timer` and `journalctl -u acos-update` |
| Stay on one version | set `ACOS_IMAGE='ghcr.io/<owner>/<repository>:<commit>'` in `.env`, then `sudo docker compose up -d` |
| Turn automatic updates off | `sudo systemctl disable --now acos-update.timer` |
| Logs | `cd /opt/acos && sudo docker compose logs --tail 100 app` |
| Status | `cd /opt/acos && sudo docker compose ps` |

The update timer installs whatever passes CI on `main`. Anyone who can push to `main` can therefore change what runs on
the server, as with any automatic deployment. Protect the branch if others have write access.

## Backups

The `backup` service writes a backup every night, and its first one two minutes after it starts.

- Backups are kept for 14 days in `/opt/acos/backups`.
- Each file, `acos-<date>.tar.gz`, holds the schema and one CSV file per table. They are small: a few dozen KB for a
  new install.
- This works the same with Supabase and with the local database. With Supabase, it gives you a copy that you control.

| What | Command |
| --- | --- |
| Back up now | `cd /opt/acos && sudo docker compose exec backup sh /backup.sh --once` |
| Copy backups to your computer (run it there) | `scp 'root@<server>:/opt/acos/backups/acos-*.tar.gz' .` |

**Also keep a copy of `/opt/acos/.env`**, for example in a password manager. Its `SECRETS_KEY` decrypts the GitHub
token stored in the database. Without it, a restored ACOS works, but you have to reconnect GitHub.

### Restoring

`restore.sh` loads a backup into an ACOS database that has its tables but no data yet. For example, to rebuild on a
new server with the local database:

1. Run the setup there, choosing the local database. When you paste the old `SECRETS_KEY`, the stored GitHub token
   works again.
2. Copy the backup into `/opt/acos/backups/`.
3. Load it:

   ```bash
   cd /opt/acos
   sudo docker compose stop app
   sudo docker compose run --rm --entrypoint sh backup /restore.sh /backups/acos-<date>.tar.gz
   sudo docker compose start app
   ```

4. Sign in with your old email and password.

How the restore behaves:
- It refuses to run if the backup and the database are at different ACOS versions. Restore with the same version, or
  start that version once on an empty database first.
- It refuses to load over existing data, and loads everything in one transaction.
- It skips state that ACOS recreates when it starts.

**Restoring into Supabase** needs an admin connection, because row-level security applies to `acos_app`. Pass the
session pooler address with the `postgres` user and your database password:

```bash
sudo docker compose run --rm -e RESTORE_DATABASE_URL='postgresql://postgres.<ref>:<db-password>@aws-<n>-<region>.pooler.supabase.com:5432/postgres' --entrypoint sh backup /restore.sh /backups/acos-<date>.tar.gz
```

## Your own domain later

1. Point the domain's `A` record at the server.
2. Set `ACOS_DOMAIN` in `/opt/acos/.env`.
3. Apply the change: `cd /opt/acos && sudo docker compose up -d`. Caddy gets a certificate for the new name.
4. Update `ACOS_URL` on GitHub and run the Pages workflow again.

Landing pages that send signups to the server rather than to Supabase still use the old address. To move one, ask for
a revision on its Launch tab and it is republished.

## Troubleshooting

| Problem | What to do |
| --- | --- |
| Setup says it could not download the ACOS image | The **Image** workflow has not run yet (check the Actions tab), or the package is private (see the end of step 3). |
| Docker Hub answers *429 Too Many Requests* | It limits anonymous downloads per address, and some providers share addresses. Setup carries on with any copies already on the server. On a new server, wait an hour and run setup again. |
| `https://<address>` does not answer | Ports 80 and 443 must be open in your cloud's firewall (on Oracle, the security list). Let's Encrypt checks port 80. See `sudo docker compose logs caddy`. |
| The certificate is not issued | The address must resolve to this server: `getent hosts <address>`. If Let's Encrypt is rate limiting, Caddy retries by itself; your own domain avoids sharing limits with other sslip.io users. |
| The app keeps restarting | Run `sudo docker compose logs --tail 50 app`. A refusal to start as a superuser or `BYPASSRLS` role means `DATABASE_URL` must use `acos_app`, not `postgres`. |
| Supabase says the pooler's connection limit is reached | Lower `DATABASE_POOL_SIZE` and `DATABASE_MAX_OVERFLOW` in `.env` (setup sets 3 and 5), then `sudo docker compose up -d`. |
| The dashboard on GitHub Pages cannot reach the server | `ACOS_URL` must be set on GitHub, and `CORS_ORIGINS` in `.env` must be `https://<your-user>.github.io`. |
| The server runs out of memory | Check with `free -m`. Setup adds 2 GB of swap below 3.5 GB of memory; the local database is the largest optional part. |

## Security

- **Open ports:** only SSH, HTTP (which redirects) and HTTPS. The database is not published, and ACOS listens only
  inside Docker's network.
- **HTTPS:** Caddy serves it with HSTS. Caddy also sets the client address that ACOS's rate limits use.
- **Secrets:** they live in `/opt/acos/.env`, which only root can read, and are generated on the server; none pass
  through GitHub.
- **Updates:** security updates install automatically (`unattended-upgrades`), and ACOS updates come only from your
  repository's published image.
- **SSH:** sign in with keys and turn off password sign-in (`PasswordAuthentication no`).

## Removing it

`docker compose down -v` deletes the local database, if you have one. Back up first.

```bash
sudo systemctl disable --now acos-update.timer
```

```bash
cd /opt/acos && sudo docker compose down -v
```

```bash
sudo rm -r /opt/acos /etc/systemd/system/acos-update.service /etc/systemd/system/acos-update.timer
```
