#!/usr/bin/env bash
# clientst0r managed local editor (ONLYOFFICE Docs or Collabora CODE): one-time
# root setup on the clientst0r server itself (docs/office/MANAGED_LOCAL.md).
# Usually started as
#
#   install-editor.sh --mode managed-local ...      (same options)
#
#   install-managed-local.sh [--provider onlyoffice|collabora]
#                            [--engines onlyoffice,collabora]
#                            [--layouts dedicated[,same-host]]
#                            [--hostname office.example.com]
#                            --clientstor-url https://clientstor.example.com
#                            --deployment-id acme-prod
#                            [--edition community|enterprise] [--license-file F]
#                            [--bind-port 8090] [--cpus N] [--memory-mb N]
#                            [--collabora-bind-port 9981] [--collabora-cpus N]
#                            [--collabora-memory-mb N] [--runtime docker|native]
#                            [--reserve-mb N] [--subnet 172.31.250.0/28]
#                            [--tls existing-cert --cert-file F --key-file F]
#                            [--tls certbot --certbot-email E]
#                            [--tls upstream [--callback-upstream-ip IP]]
#                            [--ca-file F] [--install-docker] [--app-user U]
#                            [--allow-untested-releases]
#                            [--dry-run] [--preflight-only]
#   install-managed-local.sh --remove-units [--dry-run]
#
# What it does, and nothing else:
#   1. Checks the host: OS, architecture, Nginx (clientst0r's reverse proxy),
#      the dedicated office host name, Docker + Compose v2, nftables.
#   2. Docker: if it is installed it is used as it is (never replaced,
#      reconfigured or restarted; other containers are not touched). If it is
#      absent and --install-docker is given, installs docker.io and
#      docker-compose-v2 from the Ubuntu archive. Debian: install Docker
#      yourself first. Not needed with --runtime native unless ONLYOFFICE is
#      also in --engines.
#   2b. --runtime native (Collabora only): adds Collabora's CODE apt
#      repository. The signing key is downloaded over HTTPS and trusted only
#      if its fingerprint is the pinned one; it goes into
#      /etc/apt/keyrings/clientst0r-office-managed-collabora.gpg and the
#      deb822 source names it with Signed-By. No package is installed here:
#      Install (Settings) installs the pinned coolwsd + code-brand versions
#      through the helper and holds them.
#   3. Writes /etc/clientst0r/office-service.conf (root-owned; the web app
#      cannot change it) and, if given, the enterprise license and a private
#      CA into /etc/clientst0r/office/ (0600).
#   4. Installs /usr/local/sbin/clientst0r-office-helper and its systemd
#      socket + firewall units, and starts the socket. The container itself is
#      installed later from Settings -> Office Documents -> Managed Local
#      ONLYOFFICE (Install), which runs the helper's fixed `install` verb.
#   5. Stops unattended-upgrades from upgrading the container engine (it
#      would restart the editor without saving open documents first).
#   6. Asks the helper (clientst0r-office-helper cli proxy-install) to write
#      its own Nginx files for the first layout in --layouts: a dedicated
#      server block for the office host name, or the same-host snippet that
#      the administrator includes ONCE in clientst0r's server block. nginx -t
#      before every reload; restored on failure. clientst0r's own site is
#      never edited. --tls upstream: TLS ends on a device in front of this
#      server, the block listens on 80, no certificate is needed here.
#   7. Runs the helper's preflight and prints it.
#
# It never prints or accepts secrets; the helper generates the JWT secret
# when the editor is installed. It never pulls or starts a container.
#
# Testing hook: OFFICE_INSTALL_ROOT=/dir prefixes every path and skips the
# root check (office/test_managed_installer.py). Never set it on a real host.
set -euo pipefail
umask 077

ROOT="${OFFICE_INSTALL_ROOT:-}"
SRC_DIR="$(cd "$(dirname "$(realpath "$0")")/../.." && pwd)"
HELPER_SRC="$SRC_DIR/deploy/office-helper"
MARKER='# Managed by clientst0r scripts/office/install-managed-local.sh'

CONF=/etc/clientst0r/office-service.conf
SECRETS=/etc/clientst0r/office
HELPER=/usr/local/sbin/clientst0r-office-helper
UNIT_DIR=/etc/systemd/system
APT_HOLD=/etc/apt/apt.conf.d/51clientst0r-office-engine
SITE=/etc/nginx/sites-available/clientst0r-office-managed
SITE_LINK=/etc/nginx/sites-enabled/clientst0r-office-managed
ACME_DIR=/var/www/clientst0r-office-acme
ROOT_HELPER_CONF=/etc/clientst0r/root-helper.conf

SNIPPET_DIR=/etc/nginx/clientst0r-office
TLS_DIR=/etc/clientst0r/office/tls

ACTION=install
OFFICE_HOST=""; CLIENTSTOR_URL=""; DEPLOYMENT_ID=""; EDITION=community; LICENSE_FILE=""
BIND_PORT=8090; CPUS=""; MEMORY_MB=4096; RESERVE_MB=2048; SUBNET=172.31.250.0/28
TLS=existing-cert; CERT_FILE=""; KEY_FILE=""; CERTBOT_EMAIL=""; CA_FILE=""
INSTALL_DOCKER=0; APP_USER=""; DRY_RUN=0; PREFLIGHT_ONLY=0
PROVIDER=onlyoffice; ENGINES=""; LAYOUTS=dedicated; CALLBACK_UPSTREAM_IP=""
COOL_PORT=9981; COOL_CPUS=1.5; COOL_MEM=1536; ALLOW_UNTESTED=no; RUNTIME=docker

# Collabora's CODE repository (native runtime). Same facts as
# install-editor.sh; read 2026-11-13 (docs/office/MANAGED_LOCAL.md, "Native
# runtime"): the key below signs the repository's InRelease.
CO_KEY_URL=https://collaboraoffice.com/downloads/gpg/collaboraonline-release-keyring.gpg
CO_KEY_FPR=7EB1530818B7683284483B7BD8915E456E7C440E
CO_CODE_URI=https://www.collaboraoffice.com/repos/CollaboraOnline/CODE-deb
APT_KEYRING=/etc/apt/keyrings/clientst0r-office-managed-collabora.gpg
APT_SOURCE=/etc/apt/sources.list.d/clientst0r-office-managed-collabora.sources

say()  { printf '%s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die()  { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
usage() { sed -n '2,23p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
p() { printf '%s%s' "$ROOT" "$1"; }
dry() { [ "$DRY_RUN" -eq 1 ]; }
run() { printf '+'; printf ' %q' "$@"; printf '\n'; if dry; then return 0; fi; "$@"; }

owned_path() {
    case "$1" in
        "$CONF"|"$SECRETS"|"$SECRETS"/*|"$HELPER"|"$APT_HOLD"|"$SITE"|"$SITE_LINK") return 0 ;;
        "$UNIT_DIR"/clientst0r-office-helper.socket|"$UNIT_DIR"/clientst0r-office-helper@.service) return 0 ;;
        "$UNIT_DIR"/clientst0r-office-firewall.service|"$UNIT_DIR"/clientst0r-office-native.service) return 0 ;;
        "$APT_KEYRING"|"$APT_SOURCE") return 0 ;;
        "$SNIPPET_DIR"/same-host.conf) return 0 ;;
    esac
    return 1
}

# write_file PATH MODE < content
write_file() {
    local rel="$1" mode="$2" dest dir tmp
    owned_path "$rel" || die "internal: $rel is not a path this script owns"
    dest="$(p "$rel")"
    if dry; then cat >/dev/null; say "+ write $rel (mode $mode)"; return 0; fi
    dir="$(dirname "$dest")"; mkdir -p "$dir"
    tmp="$(mktemp "$dir/.clientst0r-office.XXXXXX")"
    cat >"$tmp"; chmod "$mode" "$tmp"
    if [ -z "$ROOT" ]; then chown root:root "$tmp"; fi
    mv -f "$tmp" "$dest"
    say "+ wrote $rel (mode $mode)"
}

remove_path() {
    local rel="$1"
    owned_path "$rel" || die "internal: refusing to remove $rel"
    if [ -e "$(p "$rel")" ] || [ -L "$(p "$rel")" ]; then run rm -f -- "$(p "$rel")"; fi
}

need_val() { [ $# -ge 2 ] && [ -n "$2" ] || die "$1 needs a value"; }

parse_args() {
    [ $# -gt 0 ] || usage
    while [ $# -gt 0 ]; do
        case "$1" in
            --mode) need_val "$@"; [ "$2" = managed-local ] || die "this script only does --mode managed-local"; shift ;;
            --provider) need_val "$@"; case "$2" in onlyoffice|collabora) PROVIDER="$2" ;;
                *) die "Managed Local supports --provider onlyoffice or collabora (Collabora CODE)" ;; esac; shift ;;
            --engines) need_val "$@"; ENGINES="$2"; shift ;;
            --layouts) need_val "$@"; LAYOUTS="$2"; shift ;;
            --callback-upstream-ip) need_val "$@"; CALLBACK_UPSTREAM_IP="$2"; shift ;;
            --collabora-bind-port) need_val "$@"; COOL_PORT="$2"; shift ;;
            --collabora-cpus) need_val "$@"; COOL_CPUS="$2"; shift ;;
            --collabora-memory-mb) need_val "$@"; COOL_MEM="$2"; shift ;;
            --runtime) need_val "$@"; case "$2" in docker|native) RUNTIME="$2" ;;
                *) die "--runtime docker or native (native: Collabora's own packages, no Docker)" ;; esac; shift ;;
            --hostname) need_val "$@"; OFFICE_HOST="$2"; shift ;;
            --clientstor-url) need_val "$@"; CLIENTSTOR_URL="$2"; shift ;;
            --deployment-id) need_val "$@"; DEPLOYMENT_ID="$2"; shift ;;
            --edition) need_val "$@"; EDITION="$2"; shift ;;
            --license-file) need_val "$@"; LICENSE_FILE="$2"; shift ;;
            --bind-port) need_val "$@"; BIND_PORT="$2"; shift ;;
            --cpus) need_val "$@"; CPUS="$2"; shift ;;
            --memory-mb) need_val "$@"; MEMORY_MB="$2"; shift ;;
            --reserve-mb) need_val "$@"; RESERVE_MB="$2"; shift ;;
            --subnet) need_val "$@"; SUBNET="$2"; shift ;;
            --tls) need_val "$@"; TLS="$2"; shift ;;
            --cert-file) need_val "$@"; CERT_FILE="$2"; shift ;;
            --key-file) need_val "$@"; KEY_FILE="$2"; shift ;;
            --certbot-email) need_val "$@"; CERTBOT_EMAIL="$2"; shift ;;
            --ca-file) need_val "$@"; CA_FILE="$2"; shift ;;
            --install-docker) INSTALL_DOCKER=1 ;;
            --allow-untested-releases) ALLOW_UNTESTED=yes ;;
            --app-user) need_val "$@"; APP_USER="$2"; shift ;;
            --dry-run) DRY_RUN=1 ;;
            --preflight-only) PREFLIGHT_ONLY=1 ;;
            --remove-units) ACTION=remove ;;
            --secret|--jwt-secret|--secret=*|--jwt-secret=*)
                die "Secrets are never accepted on the command line; the helper generates the JWT secret." ;;
            -h|--help) usage ;;
            *) die "Unknown option for --mode managed-local: $1" ;;
        esac
        shift
    done
}

HOST_RE='^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$'

url_host() { local r="${1#https://}"; r="${r%%/*}"; printf '%s' "${r%%:*}" | tr '[:upper:]' '[:lower:]'; }

has() { case ",$1," in *",$2,"*) return 0 ;; esac; return 1; }

validate() {
    [ -n "$ENGINES" ] || ENGINES="$PROVIDER"
    [[ "$ENGINES" =~ ^(onlyoffice|collabora)(,(onlyoffice|collabora))?$ ]] || die "--engines: onlyoffice, collabora or both"
    [[ "$LAYOUTS" =~ ^(dedicated|same-host)(,(dedicated|same-host))?$ ]] || die "--layouts: dedicated, same-host or both"
    if [ "$RUNTIME" = native ]; then
        has "$ENGINES" collabora || die "--runtime native is for Collabora only (--provider collabora or --engines ...,collabora); ONLYOFFICE always runs in Docker"
    fi
    if has "$LAYOUTS" same-host; then
        has "$ENGINES" collabora || die "--layouts same-host is supported for Collabora only (--engines collabora)"
        if [ "$LAYOUTS" = same-host ] && has "$ENGINES" onlyoffice; then
            die "ONLYOFFICE needs a dedicated host name: add dedicated to --layouts"
        fi
    fi
    OFFICE_HOST="$(printf '%s' "$OFFICE_HOST" | tr '[:upper:]' '[:lower:]')"
    if has "$LAYOUTS" dedicated || [ -n "$OFFICE_HOST" ]; then
        [[ "$OFFICE_HOST" =~ $HOST_RE ]] || die "--hostname must be a DNS name (a dedicated one, e.g. office.example.com)"
    fi
    [[ "$CLIENTSTOR_URL" =~ ^https://[A-Za-z0-9.-]+/?$ ]] || \
        die "--clientstor-url must be https://<clientst0r host name>/ (port 443, no path)"
    local cs_host; cs_host="$(url_host "$CLIENTSTOR_URL")"
    [[ "$cs_host" =~ $HOST_RE ]] || die "--clientstor-url must use a host name, not an IP address"
    [ "$cs_host" != "$OFFICE_HOST" ] || \
        die "The office host name must differ from clientst0r's: the editor must not share clientst0r's origin (Collabora: use --layouts same-host to opt in to that knowingly)"
    [[ "$DEPLOYMENT_ID" =~ ^[a-z0-9][a-z0-9-]{1,40}$ ]] || die "--deployment-id: 2-41 of a-z 0-9 -"
    case "$EDITION" in community|enterprise) ;; *) die "--edition community or enterprise" ;; esac
    if [ "$EDITION" = enterprise ]; then
        [ -n "$LICENSE_FILE" ] && [ -f "$LICENSE_FILE" ] || die "--edition enterprise needs --license-file (license.lic from ONLYOFFICE)"
    fi
    [[ "$BIND_PORT" =~ ^[0-9]{4,5}$ ]] && [ "$BIND_PORT" -ge 1024 ] && [ "$BIND_PORT" -le 65535 ] || die "--bind-port 1024-65535"
    [[ "$COOL_PORT" =~ ^[0-9]{4,5}$ ]] && [ "$COOL_PORT" -ge 1024 ] && [ "$COOL_PORT" -le 65535 ] \
        && [ "$COOL_PORT" != "$BIND_PORT" ] || die "--collabora-bind-port 1024-65535, not --bind-port"
    [[ "$MEMORY_MB" =~ ^[0-9]+$ ]] && [[ "$RESERVE_MB" =~ ^[0-9]+$ ]] && [[ "$COOL_MEM" =~ ^[0-9]+$ ]] \
        || die "--memory-mb/--reserve-mb/--collabora-memory-mb are whole numbers"
    if [ -z "$CPUS" ]; then
        local n; n="$(nproc)"; CPUS=$(( n > 2 ? n - 1 : 1 )); [ "$CPUS" -le 4 ] || CPUS=4
    fi
    [[ "$CPUS" =~ ^[0-9]+(\.[0-9])?$ ]] && [[ "$COOL_CPUS" =~ ^[0-9]+(\.[0-9]{1,2})?$ ]] \
        || die "--cpus/--collabora-cpus is a number such as 2 or 1.5"
    [[ "$SUBNET" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}/(2[4-9])$ ]] || die "--subnet is a private IPv4 /24-/29"
    case "$TLS" in
        existing-cert) [ -f "$CERT_FILE" ] && [ -f "$KEY_FILE" ] || die "--tls existing-cert needs --cert-file and --key-file" ;;
        certbot) [ -n "$CERTBOT_EMAIL" ] || die "--tls certbot needs --certbot-email" ;;
        upstream)
            # TLS ends on a device in front of this server. The editor
            # container then reaches clientst0r through that device.
            if [ -z "$CALLBACK_UPSTREAM_IP" ]; then
                CALLBACK_UPSTREAM_IP="$(getent ahostsv4 "$cs_host" 2>/dev/null | awk 'NR==1 {print $1}')"
                [ -n "$CALLBACK_UPSTREAM_IP" ] && say "Callback route: $cs_host resolves to $CALLBACK_UPSTREAM_IP (the TLS device in front of this server); pass --callback-upstream-ip to choose another address."
            fi
            [[ "$CALLBACK_UPSTREAM_IP" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || die "--tls upstream needs --callback-upstream-ip (IPv4 of the TLS device in front of this server)" ;;
        *) die "--tls existing-cert, certbot or upstream (the editor is always served over HTTPS: by this server's Nginx, or by the TLS device in front of it)" ;;
    esac
    [ -z "$CA_FILE" ] || [ -f "$CA_FILE" ] || die "--ca-file $CA_FILE does not exist"
    [ "$ALLOW_UNTESTED" = no ] || warn "--allow-untested-releases: releases that clientst0r has not live-verified can be installed (every Collabora CODE release is untested so far)."
    if [ -z "$APP_USER" ] && [ -f "$(p "$ROOT_HELPER_CONF")" ]; then
        APP_USER="$(sed -n 's/^APP_USER=\([a-z_][a-z0-9_-]*\)$/\1/p' "$(p "$ROOT_HELPER_CONF")" | head -1)"
    fi
    [[ "$APP_USER" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] && [ "$APP_USER" != root ] || \
        die "Could not work out the clientst0r app user: pass --app-user (the account gunicorn runs as)"
    for f in clientst0r-office-helper clientst0r-office-helper.socket clientst0r-office-helper@.service \
             clientst0r-office-firewall.service clientst0r-office-native.service; do
        [ -f "$HELPER_SRC/$f" ] || die "missing $HELPER_SRC/$f"
    done
}

# Docker is needed unless Collabora runs natively and ONLYOFFICE is not allowed.
needs_docker() { [ "$RUNTIME" = docker ] || has "$ENGINES" onlyoffice; }

# The first layout is the one the helper starts with.
first_layout() { printf '%s' "${LAYOUTS%%,*}"; }
proxy_host() { if [ "$(first_layout)" = same-host ]; then url_host "$CLIENTSTOR_URL"; else printf '%s' "$OFFICE_HOST"; fi; }

# --- host checks ---------------------------------------------------------------
FAILS=0
ok()   { printf '  ok    %s\n' "$1"; }
bad()  { printf '  FAIL  %s\n' "$1"; FAILS=$((FAILS + 1)); }
note() { printf '  WARN  %s\n' "$1"; }

os_id() { sed -n 's/^ID="\{0,1\}\([a-z]*\)"\{0,1\}$/\1/p' "$(p /etc/os-release)" 2>/dev/null | head -1; }

DOCKER_STATE=""
host_checks() {
    say "Host checks"
    local id; id="$(os_id)"
    case "$id" in ubuntu|debian) ok "OS $id" ;; *) bad "OS ${id:-unknown}: Ubuntu 22.04/24.04 or Debian 12" ;; esac
    case "$(uname -m)" in x86_64) ok "architecture x86_64" ;; aarch64) note "architecture aarch64 (untested)" ;;
        *) bad "architecture $(uname -m): the image is published for amd64 and arm64 only" ;; esac
    if command -v nginx >/dev/null 2>&1 && [ -d "$(p /etc/nginx/sites-available)" ]; then ok "Nginx present"
    else bad "Nginx with sites-available/ not found: clientst0r's reverse proxy is required"; fi
    if ! needs_docker; then
        DOCKER_STATE=unused; ok "Docker not needed: Collabora runs from its own packages (--runtime native)"
        if command -v curl >/dev/null 2>&1 && command -v gpg >/dev/null 2>&1; then ok "curl and gpg present (signing key check)"
        else note "curl/gpg missing: they will be installed to fetch and check Collabora's signing key"; fi
        if [ -e "$(p /etc/clientst0r-office/install.conf)" ] && grep -q '^PROVIDER=collabora' "$(p /etc/clientst0r-office/install.conf)" 2>/dev/null; then
            bad "Collabora was installed on this host by install-editor.sh (same-server/separate-server mode); the managed native runtime would share its packages. Uninstall that first (install-editor.sh --uninstall)."
        fi
    elif command -v docker >/dev/null 2>&1; then
        if docker compose version >/dev/null 2>&1; then
            DOCKER_STATE=present; ok "Docker and Compose v2 present: used as they are, not changed"
        else
            DOCKER_STATE=nocompose
            bad "Docker is installed but 'docker compose' (v2) is not. Install the Compose v2 plugin for your Docker (docker-compose-v2 from Ubuntu, or docker-compose-plugin from Docker's repository) and rerun; this script does not change an existing Docker install."
        fi
    elif [ "$INSTALL_DOCKER" -eq 1 ] && [ "$id" = ubuntu ]; then
        DOCKER_STATE=install; ok "Docker absent: docker.io and docker-compose-v2 will be installed from the Ubuntu archive"
    elif [ "$INSTALL_DOCKER" -eq 1 ]; then
        DOCKER_STATE=absent; bad "Docker absent: --install-docker supports Ubuntu only; install Docker Engine and Compose v2 first"
    else
        DOCKER_STATE=absent; bad "Docker absent: rerun with --install-docker (Ubuntu archive packages), or install Docker Engine + Compose v2 yourself"
    fi
    if command -v nft >/dev/null 2>&1; then ok "nftables present"; else note "nftables missing: the nftables package will be installed"; fi
    local site
    if [ -n "$OFFICE_HOST" ]; then
        for site in "$(p /etc/nginx/sites-enabled)"/*; do
            [ -e "$site" ] || continue
            [ "$(basename "$site")" = clientst0r-office-managed ] && continue
            if grep -qE "server_name[^;]*[[:space:]]$OFFICE_HOST([[:space:];]|$)" "$site" 2>/dev/null; then
                bad "$OFFICE_HOST is already served by $(basename "$site")"
            fi
        done
        if getent hosts "$OFFICE_HOST" >/dev/null 2>&1; then ok "$OFFICE_HOST resolves"
        else note "$OFFICE_HOST does not resolve yet: create its DNS record (browsers need it; certbot needs it now)"; fi
    fi
    if has "$LAYOUTS" same-host; then
        note "--layouts same-host: Collabora's front-end will run on clientst0r's own origin ($(url_host "$CLIENTSTOR_URL")). Prefer a dedicated host name when DNS and TLS allow it."
    fi
}

# --- actions -------------------------------------------------------------------
install_docker() {
    [ "$DOCKER_STATE" = install ] || return 0
    run apt-get -q update
    run env DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends docker.io docker-compose-v2
    run systemctl enable --now docker.service
}

install_nft() {
    command -v nft >/dev/null 2>&1 && return 0
    run env DEBIAN_FRONTEND=noninteractive apt-get install -y -q nftables
}

write_conf() {
    {
        printf '%s\n# See deploy/office-helper/office-service.conf.example for every key.\n' "$MARKER"
        printf 'DEPLOYMENT_ID=%s\nAPP_USER=%s\nOFFICE_HOSTNAME=%s\nCLIENTSTOR_URL=%s\n' \
            "$DEPLOYMENT_ID" "$APP_USER" "$OFFICE_HOST" "https://$(url_host "$CLIENTSTOR_URL")/"
        printf 'BIND_PORT=%s\nEDITION=%s\nCPUS=%s\nMEMORY_MB=%s\nRESERVE_MB=%s\nNETWORK_SUBNET=%s\n' \
            "$BIND_PORT" "$EDITION" "$CPUS" "$MEMORY_MB" "$RESERVE_MB" "$SUBNET"
        printf 'ALLOW_UNTESTED_RELEASES=%s\nPRIVATE_CA=%s\nMAINTENANCE_UPDATES=no\n' "$ALLOW_UNTESTED" \
            "$([ -n "$CA_FILE" ] && echo yes || echo no)"
        printf 'ENGINES=%s\nPROXY_LAYOUTS=%s\n' "$ENGINES" "$LAYOUTS"
        if has "$ENGINES" collabora; then
            printf 'COLLABORA_BIND_PORT=%s\nCOLLABORA_CPUS=%s\nCOLLABORA_MEMORY_MB=%s\n' "$COOL_PORT" "$COOL_CPUS" "$COOL_MEM"
            printf 'COLLABORA_RUNTIME=%s\n' "$RUNTIME"
        fi
        case "$TLS" in
            existing-cert)
                printf 'PROXY_TLS=local-cert\nCALLBACK_ROUTE=gateway\n'
                [ -z "$OFFICE_HOST" ] || printf 'PROXY_CERT_FILE=%s\nPROXY_KEY_FILE=%s\n' \
                    "$TLS_DIR/$OFFICE_HOST.crt" "$TLS_DIR/$OFFICE_HOST.key" ;;
            certbot) printf 'PROXY_TLS=letsencrypt\nCALLBACK_ROUTE=gateway\n' ;;
            upstream) printf 'PROXY_TLS=upstream\nCALLBACK_ROUTE=upstream\nCALLBACK_UPSTREAM_IP=%s\n' "$CALLBACK_UPSTREAM_IP" ;;
        esac
    } | write_file "$CONF" 0644
    run install -d -m 0700 "$(p "$SECRETS")"
    if [ "$TLS" = existing-cert ] && [ -n "$OFFICE_HOST" ]; then
        # The helper accepts certificate paths only from fixed directories,
        # so the files are copied there (root-only key).
        run install -d -m 0700 "$(p "$TLS_DIR")"
        write_file "$TLS_DIR/$OFFICE_HOST.crt" 0644 < "$CERT_FILE"
        write_file "$TLS_DIR/$OFFICE_HOST.key" 0600 < "$KEY_FILE"
    fi
    if [ -n "$LICENSE_FILE" ]; then write_file "$SECRETS/license.lic" 0600 < "$LICENSE_FILE"; fi
    if [ -n "$CA_FILE" ]; then
        if ! dry; then grep -q 'BEGIN CERTIFICATE' "$CA_FILE" || die "--ca-file is not a PEM certificate"; fi
        write_file "$SECRETS/extra-ca-certs.pem" 0600 < "$CA_FILE"
    fi
}

install_helper() {
    python3 -I -c "import sys; compile(open(sys.argv[1]).read(), sys.argv[1], 'exec')" \
        "$HELPER_SRC/clientst0r-office-helper"
    write_file "$HELPER" 0755 < "$HELPER_SRC/clientst0r-office-helper"
    sed "s/@APP_USER@/$APP_USER/g" "$HELPER_SRC/clientst0r-office-helper.socket" \
        | write_file "$UNIT_DIR/clientst0r-office-helper.socket" 0644
    write_file "$UNIT_DIR/clientst0r-office-helper@.service" 0644 < "$HELPER_SRC/clientst0r-office-helper@.service"
    write_file "$UNIT_DIR/clientst0r-office-firewall.service" 0644 < "$HELPER_SRC/clientst0r-office-firewall.service"
    # Static oneshot (no [Install]): only the helper starts it, for one
    # package/configuration step of the native Collabora runtime.
    write_file "$UNIT_DIR/clientst0r-office-native.service" 0644 < "$HELPER_SRC/clientst0r-office-native.service"
    # Directories the helper's sandbox may write (it cannot create them under /etc).
    run install -d -m 0755 "$(p "$SNIPPET_DIR")"
    run install -d -m 0755 "$(p "$ACME_DIR")"
    run systemctl daemon-reload
    run systemctl enable --now clientst0r-office-helper.socket
    run systemctl enable clientst0r-office-firewall.service
    run systemctl restart clientst0r-office-firewall.service
}

hold_engine() {
    # Unattended-upgrades would restart dockerd, and with it the editor,
    # without saving open documents first. Upgrade the engine by hand after
    # stopping the editor from Office settings.
    {
        printf '%s\n' "$MARKER"
        printf 'Unattended-Upgrade::Package-Blacklist {\n'
        printf '    "docker.io"; "docker-ce"; "docker-ce-cli"; "containerd"; "containerd.io"; "runc";\n'
        printf '    "docker-compose-v2"; "docker-compose-plugin";\n'
        # Native Collabora runtime: the editor's packages are pinned and held
        # by the helper too; upgrade them from Office settings (Update).
        printf '    "coolwsd"; "code-brand"; "collaboraoffice.*";\n};\n'
    } | write_file "$APT_HOLD" 0644
}

# --- Collabora's apt repository (native runtime) ------------------------------
TMPDIR_RUN=""
cleanup() { if [ -n "$TMPDIR_RUN" ]; then rm -rf -- "$TMPDIR_RUN"; fi; }
trap cleanup EXIT

fetch_and_verify_key() {
    # The key is trusted only if the downloaded keyring holds exactly one
    # primary key and its fingerprint is the pinned one.
    TMPDIR_RUN="${TMPDIR_RUN:-$(mktemp -d)}"
    local raw="$TMPDIR_RUN/key.raw" bin="$TMPDIR_RUN/key.gpg" home="$TMPDIR_RUN/gnupg" colons pubs fpr
    mkdir -p "$home"
    chmod 700 "$home"
    say "Fetching Collabora's signing key from $CO_KEY_URL"
    curl -fsSL --proto '=https' --tlsv1.2 --max-time 60 -o "$raw" "$CO_KEY_URL" \
        || die "Could not download the signing key from $CO_KEY_URL"
    if grep -q -- '-----BEGIN PGP PUBLIC KEY BLOCK-----' "$raw" 2>/dev/null; then
        gpg --batch --quiet --homedir "$home" --dearmor -o "$bin" "$raw" || die "Could not read the signing key"
    else
        cp "$raw" "$bin"
    fi
    colons="$(gpg --batch --quiet --homedir "$home" --show-keys --with-colons "$bin" 2>/dev/null)" \
        || die "Could not read the signing key"
    pubs="$(printf '%s\n' "$colons" | grep -c '^pub:' || true)"
    [ "$pubs" = 1 ] || die "The downloaded keyring holds $pubs primary keys; expected exactly one. Not trusting it."
    fpr="$(printf '%s\n' "$colons" | awk -F: '/^pub:/ {want=1; next} want && /^fpr:/ {print $10; exit}')"
    [ "$fpr" = "$CO_KEY_FPR" ] || \
        die "Signing key fingerprint mismatch: expected $CO_KEY_FPR, got ${fpr:-none}. Not trusting it; nothing was changed."
    say "Signing key fingerprint verified: $CO_KEY_FPR"
    VERIFIED_KEY="$bin"
}

setup_collabora_repo() {
    [ "$RUNTIME" = native ] || return 0
    if ! command -v curl >/dev/null 2>&1 || ! command -v gpg >/dev/null 2>&1; then
        run env DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends curl gpg
    fi
    if dry && { ! command -v curl >/dev/null 2>&1 || ! command -v gpg >/dev/null 2>&1; }; then
        say "+ fetch $CO_KEY_URL and check its fingerprint ($CO_KEY_FPR)"
    else
        fetch_and_verify_key
    fi
    run install -d -m 0755 "$(p /etc/apt/keyrings)"
    if dry; then say "+ write $APT_KEYRING (mode 0644)"; else write_file "$APT_KEYRING" 0644 < "$VERIFIED_KEY"; fi
    printf '%s\nTypes: deb\nURIs: %s\nSuites: ./\nSigned-By: %s\n' "$MARKER" "$CO_CODE_URI" "$APT_KEYRING" \
        | write_file "$APT_SOURCE" 0644
}

helper_cli() {
    # The helper, installed above, is the only writer of Nginx files.
    if [ -n "$ROOT" ]; then
        env CLIENTST0R_OFFICE_HELPER_TEST_ROOT="$ROOT" CLIENTST0R_OFFICE_HELPER_TEST_PATH="$PATH" \
            python3 -I "$(p "$HELPER")" cli "$@"
    else
        "$HELPER" cli "$@"
    fi
}

setup_site() {
    local host; host="$(proxy_host)"
    if dry; then say "+ $HELPER cli proxy-install $host  (writes only the helper's own Nginx files, nginx -t, reload)"; return 0; fi
    if [ "$TLS" = certbot ]; then
        command -v certbot >/dev/null 2>&1 || run apt-get install -y -q certbot
        helper_cli proxy-install "$host" >/dev/null || die "The helper could not install the ACME-only block for $host (see above); nothing else was changed in Nginx."
        run certbot certonly --webroot -w "$(p "$ACME_DIR")" -d "$host" --non-interactive \
            --agree-tos -m "$CERTBOT_EMAIL" --deploy-hook 'systemctl reload nginx'
        [ -f "$(p "/etc/letsencrypt/live/$host/fullchain.pem")" ] || \
            die "certbot did not produce /etc/letsencrypt/live/$host/fullchain.pem; the office host name serves only the ACME challenge until it does (re-run this script)."
    fi
    helper_cli proxy-install "$host" >/dev/null || \
        die "nginx -t rejected the office configuration (or the helper refused it); it was put back and Nginx was not reloaded."
    say "+ Nginx: the helper installed its configuration for $host ($(first_layout))."
    if [ "$(first_layout)" = same-host ]; then
        say ""
        say "ONE MANUAL STEP (this script never edits clientst0r's own site): add this line inside the"
        say "server block that serves $host, then run: nginx -t && systemctl reload nginx"
        say "    include $SNIPPET_DIR/same-host.conf;"
    fi
}

helper_preflight() {
    say ""; say "Helper preflight (the same checks as Settings -> Setup checks)"
    if dry; then say "+ $HELPER cli preflight"; return 0; fi
    helper_cli preflight || warn "The helper preflight did not run; see the error above."
}

do_install() {
    validate
    if [ -z "$ROOT" ] && ! dry && [ "$PREFLIGHT_ONLY" -eq 0 ] && [ "$(id -u)" -ne 0 ]; then
        die "Run as root (sudo). Use --dry-run or --preflight-only to look first."
    fi
    host_checks
    [ "$FAILS" -eq 0 ] || die "$FAILS check(s) failed; nothing was changed."
    [ "$PREFLIGHT_ONLY" -eq 0 ] || exit 0
    dry && say "" && say "DRY RUN: the actions below are printed only; nothing is changed."
    install_docker
    install_nft
    setup_collabora_repo
    write_conf
    install_helper
    hold_engine
    setup_site
    helper_preflight
    say ""
    say "Done. Next, as a clientst0r superuser: Settings -> Office Documents -> Managed local editor,"
    say "turn it on, pick the engine, run Setup checks, then Install. No container was pulled or started"
    say "and no editor package was installed by this script."
}

do_remove() {
    # Units, helper, firewall table and the Nginx block only. The container
    # must be uninstalled from Office settings first, and a purge
    # (clientst0r-office-helper cli purge) must run before this if wanted,
    # since it needs the helper and its config. Data, secrets and backups under
    # /var/lib/clientst0r-office and /etc/clientst0r/office are kept.
    if [ -z "$ROOT" ] && ! dry && [ "$(id -u)" -ne 0 ]; then die "Run as root (sudo)."; fi
    if ! dry && [ -x "$(p "$HELPER")" ] && [ -z "$ROOT" ]; then
        if grep -q '"running": true' < <("$HELPER" cli status 2>/dev/null); then
            die "The editor is still running: uninstall it from Office settings first (that saves open documents)."
        fi
    fi
    run systemctl disable --now clientst0r-office-helper.socket || true
    run systemctl disable clientst0r-office-firewall.service || true
    remove_path "$UNIT_DIR/clientst0r-office-helper.socket"
    remove_path "$UNIT_DIR/clientst0r-office-helper@.service"
    remove_path "$UNIT_DIR/clientst0r-office-firewall.service"
    remove_path "$UNIT_DIR/clientst0r-office-native.service"
    # Collabora's repository (native runtime). Packages were removed by Uninstall.
    remove_path "$APT_SOURCE"
    remove_path "$APT_KEYRING"
    remove_path "$HELPER"
    # The helper's dedicated site goes; the same-host snippet stays (emptied
    # by the container uninstall), so an include line in clientst0r's own
    # site keeps passing nginx -t.
    remove_path "$SITE_LINK"
    remove_path "$SITE"
    remove_path "$APT_HOLD"
    remove_path "$CONF"
    if ! dry && command -v nft >/dev/null 2>&1 && nft list table inet clientst0r_office >/dev/null 2>&1; then
        run nft delete table inet clientst0r_office
    fi
    run systemctl daemon-reload
    if ! dry; then nginx -t >/dev/null 2>&1 && run systemctl reload nginx; fi
    say "Removed the helper, its units and the Nginx block. Kept: /var/lib/clientst0r-office (editor data, backups), $SECRETS (secrets)."
}

parse_args "$@"
case "$ACTION" in
    install) do_install ;;
    remove) do_remove ;;
esac
