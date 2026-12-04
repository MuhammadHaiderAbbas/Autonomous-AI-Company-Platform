#!/usr/bin/env bash
# Set up ACOS on a fresh Ubuntu or Debian VPS (docs/VPS.md). As root:
#
#   curl -fsSLo setup.sh https://raw.githubusercontent.com/MuhammadHaiderAbbas/autonomous-ai-company-platform/main/deploy/vps/setup.sh
#   sudo bash setup.sh
#
# It:
#   - installs Docker and security updates;
#   - adds swap on small servers;
#   - opens only SSH, HTTP and HTTPS;
#   - writes /opt/acos with generated secrets;
#   - starts ACOS behind Caddy (HTTPS);
#   - installs a timer that pulls new versions.
#
# Run it again at any time: it keeps /opt/acos/.env and refreshes everything else.
#
# Without questions (e.g. from cloud-init), pass --yes and set ACOS_DOMAIN and either DATABASE_URL or ACOS_LOCAL_DB=1.
# Optionally also set SECRETS_KEY, REGISTRATION_CODE, SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY and ACOS_PAGES_ORIGIN.
set -euo pipefail

REPO=${ACOS_REPO:-MuhammadHaiderAbbas/autonomous-ai-company-platform}
REF=${ACOS_REF:-main}
DIR=${ACOS_DIR:-/opt/acos}
RAW=${ACOS_RAW:-https://raw.githubusercontent.com/$REPO/$REF}
ASSUME_YES=false
[ "${1:-}" = "--yes" ] && ASSUME_YES=true

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
note() { printf '    %s\n' "$*"; }
die() { printf '\nError: %s\n' "$*" >&2; exit 1; }
secret() { openssl rand -hex "${1:-32}"; }

# ask VAR "Question" "default": keeps VAR if it is already set, else asks (or takes the default with --yes).
ask() {
	local var=$1 question=$2 default=${3:-} answer=""
	[ -n "${!var:-}" ] && return 0
	if ! $ASSUME_YES && [ -r /dev/tty ]; then
		read -r -p "    $question${default:+ [$default]}: " answer </dev/tty || true
	fi
	printf -v "$var" '%s' "${answer:-$default}"
}

[ "$(id -u)" = 0 ] || die "run this as root (sudo bash setup.sh)."
# shellcheck source=/dev/null
[ -r /etc/os-release ] && . /etc/os-release
case "${ID:-}" in
	ubuntu | debian) ;;
	*) printf 'Warning: this script is written for Ubuntu and Debian; %s may need changes.\n' "${PRETTY_NAME:-this system}" ;;
esac

# --- System ---------------------------------------------------------------------------------------------------------
say "Installing updates and tools"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq ca-certificates curl openssl unattended-upgrades >/dev/null
# Install security updates automatically.
cat >/etc/apt/apt.conf.d/20auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
EOF

mem_mb=$(awk '/MemTotal/ {print int($2 / 1024)}' /proc/meminfo)
if [ "$mem_mb" -lt 3500 ] && [ -z "$(swapon --show --noheadings)" ]; then
	say "Adding 2 GB of swap (this server has ${mem_mb} MB of memory)"
	fallocate -l 2G /swapfile 2>/dev/null || dd if=/dev/zero of=/swapfile bs=1M count=2048 status=none
	chmod 600 /swapfile
	mkswap /swapfile >/dev/null
	swapon /swapfile
	grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >>/etc/fstab
	echo 'vm.swappiness=10' >/etc/sysctl.d/90-acos-swap.conf
	sysctl -q -p /etc/sysctl.d/90-acos-swap.conf
fi

if ! command -v docker >/dev/null 2>&1; then
	say "Installing Docker"
	curl -fsSL https://get.docker.com | sh >/dev/null
fi
systemctl enable --now docker >/dev/null 2>&1 || true
docker compose version >/dev/null 2>&1 || die "Docker Compose is missing; install the docker-compose-plugin package."

# --- Firewall: SSH, HTTP and HTTPS only -------------------------------------------------------------------------------
if [ "${ACOS_SKIP_FIREWALL:-}" != 1 ]; then
	if [ -f /etc/iptables/rules.v4 ] && iptables -S INPUT 2>/dev/null | grep -q -- '-j REJECT'; then
		# Oracle Cloud's images filter with iptables and reject everything but SSH; let the web in before that rule.
		say "Opening ports 80 and 443 in iptables"
		for rule in "-p tcp --dport 80" "-p tcp --dport 443" "-p udp --dport 443"; do
			# shellcheck disable=SC2086
			iptables -C INPUT $rule -j ACCEPT 2>/dev/null || iptables -I INPUT 1 $rule -j ACCEPT
		done
		command -v netfilter-persistent >/dev/null && netfilter-persistent save >/dev/null 2>&1 || true
		note "Also allow TCP 80 and 443 in your cloud's firewall (on Oracle: the subnet's security list)."
	else
		say "Turning on the firewall (ufw): SSH, HTTP and HTTPS only"
		apt-get install -y -qq ufw >/dev/null
		# Keep every port sshd listens on open, so this never locks you out.
		ssh_ports=$(ss -tlnpH 2>/dev/null | awk '/"sshd"/ {n = split($4, a, ":"); print a[n]}' | sort -u)
		for port in 22 $ssh_ports; do ufw allow "$port/tcp" >/dev/null; done
		ufw allow 80/tcp >/dev/null
		ufw allow 443/tcp >/dev/null
		ufw allow 443/udp >/dev/null
		ufw --force enable >/dev/null
	fi
fi

for port in 80 443; do
	if ss -tlnH "sport = :$port" | grep -q . && ! docker ps --format '{{.Names}}' | grep -q '^acos-caddy'; then
		die "something else is already using port $port (a web server such as Apache or nginx?). Stop it first."
	fi
done

# --- ACOS files -----------------------------------------------------------------------------------------------------
say "Writing $DIR"
mkdir -p "$DIR/backups"
for file in compose.yml Caddyfile backup.sh restore.sh update.sh; do
	curl -fsSL "$RAW/deploy/vps/$file" -o "$DIR/$file.new" && mv "$DIR/$file.new" "$DIR/$file"
done
curl -fsSL "$RAW/deploy/postgres-init.sh" -o "$DIR/postgres-init.sh"
chmod 755 "$DIR/update.sh" "$DIR/backup.sh" "$DIR/restore.sh" "$DIR/postgres-init.sh"

new_code=""
if [ -f "$DIR/.env" ]; then
	note "Keeping the existing $DIR/.env"
else
	say "A few questions (press Enter to accept the suggestion in brackets)"
	ip=$(curl -4 -fsS --max-time 5 https://api.ipify.org 2>/dev/null || curl -4 -fsS --max-time 5 https://ifconfig.me 2>/dev/null || true)
	suggested=""
	[ -n "$ip" ] && suggested="${ip//./-}.sslip.io"
	note "ACOS needs a web address that points at this server. ${suggested:+$suggested is free and works at once;}"
	note "a domain of your own works too once its DNS has an A record for ${ip:-the address of this server}."
	ask ACOS_DOMAIN "Web address (no https://)" "$suggested"
	[ -n "$ACOS_DOMAIN" ] || die "a web address is needed."
	ACOS_DOMAIN=${ACOS_DOMAIN#https://}
	ACOS_DOMAIN=${ACOS_DOMAIN%%/*}

	if [ "${ACOS_LOCAL_DB:-}" = 1 ]; then
		choice=2
	elif [ -n "${DATABASE_URL:-}" ]; then
		choice=1
	else
		note "Database: 1 = your Supabase project (free, nothing to back up on this server's disk)"
		note "          2 = PostgreSQL on this server (uses about 100 MB more memory)"
		ask choice "Choose 1 or 2" "1"
	fi

	profiles="" db_lines=""
	if [ "$choice" = 2 ]; then
		pg_password=$(secret 24) app_password=$(secret 24)
		DATABASE_URL="postgresql://acos:$app_password@db:5432/acos"
		profiles="localdb"
		db_lines="POSTGRES_PASSWORD='$pg_password'
ACOS_DB_PASSWORD='$app_password'"
	else
		note "Use Supabase's Session pooler address with the acos_app user (docs/SERVERLESS.md, step 2):"
		note "postgresql://acos_app.<project-ref>:<password>@aws-<n>-<region>.pooler.supabase.com:5432/postgres"
		ask DATABASE_URL "Database address" ""
		case "$DATABASE_URL" in postgres://* | postgresql://*) ;; *) die "that does not look like a postgresql:// address." ;; esac
		case "$DATABASE_URL" in *"'"*) die "the address must not contain a single quote." ;; esac
		ref=$(printf '%s' "$DATABASE_URL" | sed -n 's#^[a-z]*://[a-z_]*\.\([a-z0-9]\{20\}\):.*#\1#p')
		ask SUPABASE_URL "Supabase project URL (so landing pages send signups straight to Supabase)" "${ref:+https://$ref.supabase.co}"
		if [ -n "$SUPABASE_URL" ]; then
			ask SUPABASE_PUBLISHABLE_KEY "Supabase publishable key (sb_publishable_..., or Enter to skip)" ""
		fi
		# Supabase's free pooler allows few connections; one ACOS needs only a handful.
		db_lines="DATABASE_SCHEMA='acos'
DATABASE_POOL_SIZE='3'
DATABASE_MAX_OVERFLOW='5'
SUPABASE_URL='${SUPABASE_URL:-}'
SUPABASE_PUBLISHABLE_KEY='${SUPABASE_PUBLISHABLE_KEY:-}'"
	fi

	note "SECRETS_KEY encrypts the GitHub token and Stripe key you connect. If you used serverless mode, paste the same"
	note "value as the SECRETS_KEY secret on GitHub; otherwise press Enter for a new one."
	ask SECRETS_KEY "SECRETS_KEY" "$(secret 32)"
	if [ -z "${REGISTRATION_CODE:-}" ]; then
		REGISTRATION_CODE=$(secret 12)
		new_code=$REGISTRATION_CODE
	fi
	owner=${REPO%%/*}
	ask ACOS_PAGES_ORIGIN "Website allowed to use this server (the dashboard on GitHub Pages)" "https://${owner,,}.github.io"

	umask 077
	cat >"$DIR/.env" <<EOF
# ACOS settings (docs/VPS.md). After a change: cd $DIR && docker compose up -d
ACOS_DOMAIN='$ACOS_DOMAIN'
ACOS_IMAGE='ghcr.io/${REPO,,}:latest'
COMPOSE_PROFILES='$profiles'
ENVIRONMENT='production'
DATABASE_URL='$DATABASE_URL'
$db_lines
JWT_SECRET='$(secret 32)'
SECRETS_KEY='$SECRETS_KEY'
# Needed to create the owner account; registration closes after the first owner.
REGISTRATION_CODE='$REGISTRATION_CODE'
ALLOW_REGISTRATION='false'
CORS_ORIGINS='$ACOS_PAGES_ORIGIN'

# AI models: the free simulation until you add a key, e.g.
#   AI_ROUTE_STRATEGIC='anthropic:claude-opus-5-5'
#   AI_ROUTE_ECONOMY='anthropic:claude-haiku-5-5'
#   ANTHROPIC_API_KEY='sk-ant-...'
AI_ROUTE_STRATEGIC='mock:mock-strategic'
AI_ROUTE_ECONOMY='mock:mock-economy'
EOF
	umask 022
fi

# --- Start ----------------------------------------------------------------------------------------------------------
say "Starting ACOS"
cd "$DIR"
if ! docker compose pull --quiet app; then
	die "could not download the ACOS image. If the package on GitHub is private, make it public (GitHub → your profile → Packages → autonomous-ai-company-platform → Package settings → Change visibility), or run: docker login ghcr.io"
fi
# Caddy and PostgreSQL come from Docker Hub, which allows few anonymous downloads per address: try a few times.
pulled=false
for wait in 0 20 60; do
	sleep "$wait"
	if docker compose pull --quiet; then
		pulled=true
		break
	fi
done
if $pulled; then
	touch .last-full-pull  # update.sh checks Docker Hub again in a day
else
	note "Docker Hub refused some downloads (it limits them per address); using any copies already here."
fi
docker compose up -d --remove-orphans ||
	die "ACOS did not start. If Docker Hub refused a download (429 Too Many Requests), wait an hour and run setup again."

# --- Updates --------------------------------------------------------------------------------------------------------
cat >/etc/systemd/system/acos-update.service <<EOF
[Unit]
Description=Update ACOS to the newest image
After=docker.service network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=$DIR/update.sh
EOF
cat >/etc/systemd/system/acos-update.timer <<'EOF'
[Unit]
Description=Check for a new ACOS image every 10 minutes

[Timer]
OnBootSec=5min
OnUnitActiveSec=10min
RandomizedDelaySec=60

[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload
systemctl enable --now acos-update.timer >/dev/null

# --- Check ----------------------------------------------------------------------------------------------------------
domain=$(sed -n "s/^ACOS_DOMAIN='\(.*\)'$/\1/p" "$DIR/.env")
say "Waiting for https://$domain (getting the certificate can take a minute)"
insecure=""
[ "$domain" = localhost ] && insecure="-k"
ok=false
for _ in $(seq 1 36); do
	if curl -fsS $insecure --max-time 5 "https://$domain/api/v1/health" >/dev/null 2>&1; then
		ok=true
		break
	fi
	sleep 5
done

if $ok; then
	say "ACOS is running at https://$domain"
else
	say "ACOS started, but https://$domain does not answer yet"
	note "Check that the address points at this server and that ports 80 and 443 are open in your cloud's firewall."
	note "Logs: cd $DIR && docker compose logs --tail 50 app caddy"
fi
if [ -n "$new_code" ]; then
	note "Registration code (you need it once, to create the owner account): $new_code"
	note "It is also in $DIR/.env."
fi
note "Next: open https://$domain, create your account (or see docs/VPS.md if you used serverless mode),"
note "then connect GitHub under Integrations. Updates install themselves every 10 minutes."
