#!/bin/bash
#
# Clientst0r Installer - Simple automated setup
# Usage: bash install.sh
#

set -e  # Exit on error

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

echo -e "${BLUE}"
echo "╔═══════════════════════════════════════════════════════════╗"
echo "║                                                           ║"
echo "║            Clientst0r Automated Installer                ║"
echo "║                      v2.2.0                               ║"
echo "║                                                           ║"
echo "╚═══════════════════════════════════════════════════════════╝"
echo -e "${NC}"

# Function to print status messages
print_status() {
    echo -e "${GREEN}[✓]${NC} $1"
}

print_error() {
    echo -e "${RED}[✗]${NC} $1"
}

print_warning() {
    echo -e "${YELLOW}[!]${NC} $1"
}

print_info() {
    echo -e "${BLUE}[i]${NC} $1"
}

# Application dependencies come only from requirements-lock.txt: exact versions
# with sha256 hashes; pip refuses any download that is not the reviewed file
# (roadmap 117.55). A missing or stale lock stops the install before anything
# is downloaded. pip itself is pinned in the lock too.
install_locked_requirements() {
    if ! python scripts/check_requirements_lock.py --lock requirements-lock.txt --requirements requirements.txt; then
        print_error "requirements-lock.txt is missing or does not match requirements.txt; nothing was installed."
        exit 1
    fi
    # Build dependencies of source builds (mysqlclient) are hash-checked as well (roadmap 117.16):
    # PIP_BUILD_CONSTRAINT needs pip >= 25.3, so pip is first brought to the lock's own pinned,
    # hash-checked version (a new venv starts with the older pip its Python bundles).
    if [ -f requirements-build-lock.txt ]; then
        local pip_req
        pip_req="$(mktemp)"
        python scripts/locked_pip_requirement.py requirements-lock.txt > "$pip_req" || true
        if [ -s "$pip_req" ] && ! pip install --require-hashes --no-deps -r "$pip_req"; then
            rm -f "$pip_req"
            print_error "Installing the hash-locked pip failed; nothing else was installed."
            exit 1
        fi
        rm -f "$pip_req"
        export PIP_BUILD_CONSTRAINT="$PWD/requirements-build-lock.txt"
    fi
    if ! pip install --require-hashes -r requirements-lock.txt --progress-bar on; then
        print_error "Installing the hash-locked dependencies failed. A hash mismatch means a downloaded"
        print_error "file was not the one reviewed; do not work around it. See the pip output above."
        exit 1
    fi
}

# Check if running as root
if [ "$EUID" -eq 0 ]; then
    print_error "Please do not run this script as root. It will ask for sudo when needed."
    exit 1
fi

# Get the directory where the script is located
SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"

# Try to find the actual installation directory
INSTALL_DIR="$SCRIPT_DIR"

# Detect Python version early (needed for both install and upgrade paths)
PYTHON_VERSION=""
if command -v python3.12 &> /dev/null; then
    PYTHON_VERSION="3.12"
elif command -v python3.13 &> /dev/null; then
    PYTHON_VERSION="3.13"
elif command -v python3.11 &> /dev/null; then
    PYTHON_VERSION="3.11"
else
    # Will be detected later in Step 1
    PYTHON_VERSION="3.12"  # Default assumption, will be updated
fi

# Check if current directory has venv/.env
if [ ! -f "$SCRIPT_DIR/venv/bin/activate" ] && [ ! -f "$SCRIPT_DIR/.env" ]; then
    # Look for installation in common locations
    POSSIBLE_DIRS=(
        "$HOME/clientst0r"
        "$(dirname "$SCRIPT_DIR")"
        "/home/administrator/clientst0r"
    )

    for dir in "${POSSIBLE_DIRS[@]}"; do
        if [ -f "$dir/venv/bin/activate" ] || [ -f "$dir/.env" ]; then
            INSTALL_DIR="$dir"
            print_warning "Found existing installation at: $INSTALL_DIR"
            break
        fi
    done
fi

cd "$INSTALL_DIR"

print_info "Installing from: $INSTALL_DIR"
echo ""

# Detect existing installation
EXISTING_INSTALL=false
HAS_DATABASE=false
HAS_VENV=false
HAS_SERVICE=false
HAS_ENV=false

# Check for database with data
if sudo mysql -e "USE clientst0r; SELECT COUNT(*) FROM auth_user;" 2>/dev/null | grep -q -E "[0-9]+"; then
    HAS_DATABASE=true
    EXISTING_INSTALL=true
fi

# Check for venv
if [ -f "$INSTALL_DIR/venv/bin/activate" ]; then
    HAS_VENV=true
    EXISTING_INSTALL=true
fi

# Check for service
if sudo systemctl list-unit-files | grep -q clientst0r-gunicorn.service; then
    HAS_SERVICE=true
    EXISTING_INSTALL=true
fi

# Check for .env
if [ -f "$INSTALL_DIR/.env" ]; then
    HAS_ENV=true
    EXISTING_INSTALL=true
fi

if [ "$EXISTING_INSTALL" = true ]; then
    echo ""
    print_warning "Existing Clientst0r installation detected!"
    echo ""

    # Show what exists
    if [ "$HAS_ENV" = true ]; then
        echo "  • Found: .env configuration file"
    fi
    if [ "$HAS_VENV" = true ]; then
        echo "  • Found: Python virtual environment"
    fi
    if [ "$HAS_SERVICE" = true ]; then
        echo "  • Found: systemd service"
        if sudo systemctl is-active --quiet clientst0r-gunicorn.service; then
            echo "    Status: Running ✓"
        else
            echo "    Status: Stopped"
        fi
    fi
    if [ "$HAS_DATABASE" = true ]; then
        USER_COUNT=$(sudo mysql -e "USE clientst0r; SELECT COUNT(*) FROM auth_user;" 2>/dev/null | tail -n1)
        echo "  • Found: Database 'clientst0r' with $USER_COUNT user(s)"
    fi

    echo ""
    echo "What would you like to do?"
    echo ""
    echo "  1) Upgrade/Update (verified release, backup first, then migrate and reload)"
    echo "  2) System Check (verify all components are working)"
    echo "  3) Clean Install (remove everything and reinstall)"
    echo "  4) Exit"
    echo ""
    read -r -p "Enter choice [1-4]: " choice

    case $choice in
        1)
            print_info "Starting upgrade process..."

            # Check for .env file
            if [ ! -f "$INSTALL_DIR/.env" ]; then
                print_error ".env file not found!"
                print_error "The upgrade requires an existing .env configuration file."
                echo ""
                echo "Please restore your .env file or use option 3 (Clean Install)"
                exit 1
            fi

            # Verify .env has required keys
            if ! grep -q "SECRET_KEY" "$INSTALL_DIR/.env"; then
                print_error ".env file is missing SECRET_KEY!"
                print_error "Your .env file is corrupted or incomplete."
                echo ""
                echo "You need to restore a backup .env file or regenerate it."
                echo "Backup file location: $INSTALL_DIR/.env.backup"
                exit 1
            fi

            print_status "Configuration file verified"

            # The service keeps running while the upgrade is prepared: it is only
            # reloaded once the new code is installed and migrated. (Earlier
            # versions stopped it and ran `pkill -9 gunicorn`, which also killed
            # every other gunicorn on the host.)
            cd "$INSTALL_DIR"

            # Check if venv exists, create if missing
            if [ ! -d "venv" ] || [ ! -f "venv/bin/activate" ]; then
                print_warning "Virtual environment not found, creating..."

                # Check write permissions
                if [ ! -w "$INSTALL_DIR" ]; then
                    print_error "No write permission in $INSTALL_DIR"
                    print_error "The directory is owned by: $(stat -c '%U:%G' "$INSTALL_DIR")"
                    print_error "Current user: $USER"
                    echo ""
                    echo "Fix permissions with:"
                    echo "  sudo chown -R $USER:$USER $INSTALL_DIR"
                    exit 1
                fi

                python${PYTHON_VERSION} -m venv venv
                if [ ! -f "venv/bin/activate" ]; then
                    print_error "Failed to create virtual environment"
                    print_error "Install python${PYTHON_VERSION}-venv: sudo apt-get install python${PYTHON_VERSION}-venv"
                    exit 1
                fi
                print_status "Virtual environment created"
                NEW_VENV=1
            fi

            # shellcheck source=/dev/null  # created by this script
            source venv/bin/activate
            if [ "${NEW_VENV:-0}" = "1" ]; then
                install_locked_requirements
            fi

            # Check and install Snyk CLI if missing
            print_info "Checking for Snyk CLI..."
            if ! command -v snyk &> /dev/null; then
                print_warning "Snyk CLI not found, attempting installation..."
                if command -v npm &> /dev/null; then
                    sudo npm install -g snyk --silent || print_warning "Failed to install Snyk CLI (optional)"

                    # Create symlink if snyk is in NVM but not in system PATH
                    if ! command -v snyk &> /dev/null && [ -d "$HOME/.nvm/versions/node" ]; then
                        SNYK_PATH=$(find "$HOME/.nvm/versions/node/" -name snyk -type f 2>/dev/null | head -1)
                        if [ -n "$SNYK_PATH" ] && [ -f "$SNYK_PATH" ]; then
                            print_info "Creating system-wide symlink for Snyk CLI..."
                            sudo ln -sf "$SNYK_PATH" /usr/local/bin/snyk && print_status "Snyk CLI linked to /usr/local/bin/snyk"
                        fi
                    fi

                    if command -v snyk &> /dev/null; then
                        print_status "Snyk CLI installed successfully"
                    else
                        print_warning "Snyk CLI installation failed - security scanning will be unavailable"
                    fi
                else
                    print_warning "npm not available - skipping Snyk CLI installation"
                    print_warning "Install with: sudo apt-get install nodejs npm && sudo npm install -g snyk"
                fi
            else
                print_status "Snyk CLI already installed"
            fi

            # Recreate service file if missing (handles older installs or renamed service)
            if ! sudo systemctl list-unit-files | grep -q clientst0r-gunicorn.service; then
                print_info "Service file not found, creating it..."
                sudo tee /etc/systemd/system/clientst0r-gunicorn.service > /dev/null << 'SVCEOF'
[Unit]
Description=Clientst0r Gunicorn
After=network.target mariadb.service
Wants=mariadb.service

[Service]
Type=simple
User=USER_PLACEHOLDER
Group=USER_PLACEHOLDER
WorkingDirectory=WORKDIR_PLACEHOLDER
Environment="PATH=WORKDIR_PLACEHOLDER/venv/bin"
ExecStart=WORKDIR_PLACEHOLDER/venv/bin/gunicorn \
    --workers 4 \
    --bind 0.0.0.0:8000 \
    --timeout 120 \
    --access-logfile /var/log/itdocs/gunicorn-access.log \
    --error-logfile /var/log/itdocs/gunicorn-error.log \
    --log-level info \
    config.wsgi:application
# Zero-downtime reload (v3.17.512): SIGHUP tells the gunicorn master to start
# fresh workers and retire the old ones one at a time. The master keeps the
# listening sockets bound throughout, so no connection is refused. Workers
# re-import the app on fork (there is deliberately no --preload), so a reload
# picks up new code — which is what lets an update use it instead of a restart.
ExecReload=/bin/kill -s HUP $MAINPID

# Gunicorn's master forwards signals to its workers; KillMode=mixed sends the
# stop signal to the master alone so it can shut them down gracefully, rather
# than systemd SIGTERMing the whole cgroup at once.
KillMode=mixed
TimeoutStopSec=10
Restart=always

# Sandboxing (roadmap 117.57, docs/SYSTEMD_SANDBOXING.md). Deliberately
# limited: this service calls `sudo -n clientst0r-root-helper` (reload,
# apt upgrades, nginx and unit changes, fail2ban, the vault and office
# setup), and every sandbox setting also applies to what sudo starts.
# NoNewPrivileges would make sudo fail outright; ProtectSystem, ProtectHome,
# PrivateDevices and the kernel protections would make the helper's writes to
# /etc, /usr and /boot (apt upgrades, sudoers, systemd units, nginx) fail.
# What is safe for the helper too: a private /tmp (nothing is handed to
# another service through /tmp), no realtime scheduling and no personality
# changes.
PrivateTmp=true
RestrictRealtime=true
LockPersonality=true

[Install]
WantedBy=multi-user.target
SVCEOF
                sudo sed -i "s|USER_PLACEHOLDER|$USER|g" /etc/systemd/system/clientst0r-gunicorn.service
                sudo sed -i "s|WORKDIR_PLACEHOLDER|$INSTALL_DIR|g" /etc/systemd/system/clientst0r-gunicorn.service
                sudo systemctl daemon-reload
                sudo systemctl enable clientst0r-gunicorn.service 2>&1 | grep -v "Created symlink" || true
                print_status "Service file created"
            fi

            # The upgrade itself: the same verified pipeline as Settings -> Updates.
            # It shows what it would install (release tag + commit), checks the
            # tag signature, runs preflight checks, takes and verifies a backup
            # (database, uploads, keys), migrates and reloads the service.
            # Never `makemigrations` here: locally generated migration files
            # conflict with the ones the next release ships (issues #91, #110).
            # See docs/UPGRADE_AND_RECOVERY.md.
            if python3 manage.py help upgrade_apply >/dev/null 2>&1; then
                set +e
                python3 manage.py upgrade_apply
                UPGRADE_RC=$?
                set -e
                case $UPGRADE_RC in
                    0) ;;
                    4) print_warning "Upgrade refused; nothing was changed (see the reason above)." ;;
                    *) print_error "Upgrade failed. The verified pre-upgrade backup and recovery steps are shown above."
                       echo "  Status:   python3 manage.py upgrade_status"
                       echo "  Guide:    $INSTALL_DIR/docs/UPGRADE_AND_RECOVERY.md"
                       exit $UPGRADE_RC ;;
                esac
            else
                print_error "This checkout has no upgrade_apply command (an older release)."
                echo "Update it from Settings -> Updates, or: git pull origin main, then run ./install.sh again."
                exit 1
            fi

            if ! sudo systemctl is-active --quiet clientst0r-gunicorn.service; then
                print_info "Starting service..."
                sudo systemctl start clientst0r-gunicorn.service
            fi

            # Check status
            sleep 2
            if sudo systemctl is-active --quiet clientst0r-gunicorn.service; then
                print_status "Upgrade complete! Service is running."
                if [ ! -f /etc/systemd/system/clientst0r-ai-gateway.service ] \
                        || ! grep -q '^User=clientst0r-ai$' /etc/systemd/system/clientst0r-ai-gateway.service; then
                    print_info "Optional: run the Ticket AI gateway worker as its own user (can't read .env):"
                    echo "  bash $INSTALL_DIR/deploy/setup-ai-gateway-user.sh"
                fi
                SERVER_IP=$(hostname -I | awk '{print $1}')
                echo ""
                echo "Access at: http://${SERVER_IP}:8000"
            else
                print_error "Service failed to start. Check logs:"
                echo "  sudo journalctl -u clientst0r-gunicorn.service -n 50"
            fi
            exit 0
            ;;
        2)
            print_info "Running system check..."
            echo ""

            # Check Python
            if [ -f "$INSTALL_DIR/venv/bin/python3" ]; then
                PYTHON_VERSION=$("$INSTALL_DIR/venv/bin/python3" --version 2>&1)
                print_status "Python: $PYTHON_VERSION"
            else
                print_error "Python virtual environment not found"
            fi

            # Check database
            if sudo mysql -e "SHOW DATABASES LIKE 'clientst0r';" 2>/dev/null | grep -q clientst0r; then
                print_status "Database: clientst0r exists"
                TABLE_COUNT=$(sudo mysql -e "USE clientst0r; SHOW TABLES;" 2>/dev/null | wc -l)
                echo "  Tables: $((TABLE_COUNT - 1))"
            else
                print_error "Database: clientst0r not found"
            fi

            # Check service
            if sudo systemctl is-active --quiet clientst0r-gunicorn.service; then
                print_status "Service: Running"
                echo "  $(sudo systemctl show clientst0r-gunicorn.service -p MainPID --value) - $(sudo systemctl show clientst0r-gunicorn.service -p ActiveState --value)"
            elif sudo systemctl list-unit-files | grep -q clientst0r-gunicorn.service; then
                print_warning "Service: Installed but not running"
                echo "  Start with: sudo systemctl start clientst0r-gunicorn.service"
            else
                print_error "Service: Not installed"
            fi

            # Check port
            if ss -tlnp 2>/dev/null | grep -q :8000; then
                print_status "Port 8000: Listening"
            else
                print_warning "Port 8000: Not listening"
            fi

            # Check logs directory
            if [ -d "/var/log/itdocs" ]; then
                print_status "Log directory: /var/log/itdocs"
            else
                print_error "Log directory not found"
            fi

            # Test HTTP response
            HTTP_CODE=$(curl -s -o /dev/null -w "%{http_code}" http://localhost:8000/ 2>/dev/null || echo "000")
            if [ "$HTTP_CODE" = "302" ] || [ "$HTTP_CODE" = "200" ]; then
                print_status "HTTP Response: $HTTP_CODE (OK)"
                SERVER_IP=$(hostname -I | awk '{print $1}')
                echo ""
                echo "Access at: http://${SERVER_IP}:8000"
            else
                print_error "HTTP Response: $HTTP_CODE (Failed)"
            fi

            echo ""
            print_info "System check complete"
            exit 0
            ;;
        3)
            print_warning "This will DELETE all data and reinstall from scratch!"
            read -r -p "Are you sure? Type 'yes' to confirm: " confirm
            if [ "$confirm" != "yes" ]; then
                echo "Aborted."
                exit 0
            fi

            print_info "Removing existing installation..."

            # Stop and remove service
            sudo systemctl stop clientst0r-gunicorn.service 2>/dev/null || true
            sudo systemctl disable clientst0r-gunicorn.service 2>/dev/null || true
            sudo rm -f /etc/systemd/system/clientst0r-gunicorn.service

            # v3.17.534: take the timers with it. Left behind, they keep firing
            # against a directory that no longer exists and fill the journal
            # with failures nobody can explain.
            for leftover in /etc/systemd/system/clientst0r-*.timer \
                            /etc/systemd/system/clientst0r-*.service; do
                [ -e "$leftover" ] || continue
                unit_name="$(basename "$leftover")"
                sudo systemctl stop "$unit_name" 2>/dev/null || true
                sudo systemctl disable "$unit_name" 2>/dev/null || true
                sudo rm -f "$leftover"
            done

            sudo systemctl daemon-reload

            # Drop database
            print_info "Dropping database..."
            sudo mysql << 'EOSQL'
DROP DATABASE IF EXISTS clientst0r;
DROP USER IF EXISTS 'clientst0r'@'localhost';
FLUSH PRIVILEGES;
EOSQL

            # Remove directories
            cd ~
            rm -rf "$INSTALL_DIR/venv"
            rm -f "$INSTALL_DIR/.env"
            rm -f "$INSTALL_DIR/.env.backup"
            # Also clean up any stale files in home directory that might confuse auto-detection
            rm -rf ~/venv
            rm -f ~/.env ~/.env.backup
            sudo rm -rf /var/log/itdocs/

            print_status "Cleanup complete. Starting fresh installation..."
            echo ""
            # Reset INSTALL_DIR to where the script actually is (ignore auto-detection)
            INSTALL_DIR="$SCRIPT_DIR"
            # Change to the correct install directory
            cd "$INSTALL_DIR"
            print_info "Installing to: $INSTALL_DIR"
            # Continue to normal installation
            ;;
        4)
            echo "Exiting."
            exit 0
            ;;
        *)
            print_error "Invalid choice. Exiting."
            exit 1
            ;;
    esac
fi

# Step 1: Check and install system prerequisites
print_info "Step 1/11: Checking system prerequisites..."

PACKAGES_TO_INSTALL=()

# Detect Python version (prefer 3.12, fallback to 3.13, 3.11)
PYTHON_VERSION=""
if command -v python3.12 &> /dev/null; then
    PYTHON_VERSION="3.12"
    print_status "Found Python 3.12"
elif command -v python3.13 &> /dev/null; then
    PYTHON_VERSION="3.13"
    print_status "Found Python 3.13"
elif command -v python3.11 &> /dev/null; then
    PYTHON_VERSION="3.11"
    print_status "Found Python 3.11"
else
    # Try to detect which version is available in repos
    print_warning "No suitable Python version found, detecting available versions..."
    if apt-cache show python3.13 &> /dev/null; then
        PYTHON_VERSION="3.13"
        print_info "Python 3.13 available in repositories"
        PACKAGES_TO_INSTALL+=("python3.13")
    elif apt-cache show python3.12 &> /dev/null; then
        PYTHON_VERSION="3.12"
        print_info "Python 3.12 available in repositories"
        PACKAGES_TO_INSTALL+=("python3.12")
    elif apt-cache show python3.11 &> /dev/null; then
        PYTHON_VERSION="3.11"
        print_info "Python 3.11 available in repositories"
        PACKAGES_TO_INSTALL+=("python3.11")
    else
        print_error "No compatible Python version (3.11, 3.12, or 3.13) found!"
        print_error "Please install Python 3.11 or later:"
        echo "  sudo apt-get install python3.12 python3.12-venv python3.12-dev"
        exit 1
    fi
fi

print_info "Using Python ${PYTHON_VERSION}"

# Check for python3-venv
if ! dpkg -l | grep -q python${PYTHON_VERSION}-venv; then
    print_warning "python${PYTHON_VERSION}-venv not found"
    PACKAGES_TO_INSTALL+=("python${PYTHON_VERSION}-venv")
fi

# Check for pip
if ! command -v pip3 &> /dev/null; then
    print_warning "pip not found"
    PACKAGES_TO_INSTALL+=("python3-pip")
fi

# Check for MySQL/MariaDB server
if ! systemctl list-unit-files | grep -q 'mariadb.service\|mysql.service'; then
    print_warning "MariaDB server not found"
    PACKAGES_TO_INSTALL+=("mariadb-server")
fi

# Check for MySQL/MariaDB client
if ! command -v mysql &> /dev/null; then
    print_warning "MySQL client not found"
    PACKAGES_TO_INSTALL+=("mariadb-client")
fi

# Check for build essentials (needed for Python packages like cryptography, mysqlclient)
if ! dpkg -l | grep -q build-essential; then
    print_warning "build-essential not found (needed for Python packages)"
    PACKAGES_TO_INSTALL+=("build-essential")
fi

if ! dpkg -l | grep -q python${PYTHON_VERSION}-dev; then
    PACKAGES_TO_INSTALL+=("python${PYTHON_VERSION}-dev")
fi

if ! dpkg -l | grep -q libssl-dev; then
    PACKAGES_TO_INSTALL+=("libssl-dev")
fi

if ! dpkg -l | grep -q libffi-dev; then
    PACKAGES_TO_INSTALL+=("libffi-dev")
fi

# Check for pkg-config (needed for mysqlclient)
if ! command -v pkg-config &> /dev/null; then
    print_warning "pkg-config not found (needed for mysqlclient)"
    PACKAGES_TO_INSTALL+=("pkg-config")
fi

# Check for MySQL development headers (needed for mysqlclient Python package)
if ! dpkg -l | grep -q libmysqlclient-dev && ! dpkg -l | grep -q default-libmysqlclient-dev; then
    print_warning "MySQL development headers not found (needed for mysqlclient)"
    PACKAGES_TO_INSTALL+=("default-libmysqlclient-dev")
fi

# Check for LDAP development headers (needed for python-ldap package)
if ! dpkg -l | grep -q libldap2-dev && ! dpkg -l | grep -q libldap-dev; then
    print_warning "LDAP development headers not found (needed for python-ldap)"
    PACKAGES_TO_INSTALL+=("libldap2-dev" "libsasl2-dev")
fi

# Check for Node.js (needed for Snyk and other tools)
if ! command -v node &> /dev/null; then
    print_warning "Node.js not found (needed for Snyk security scanning)"
    PACKAGES_TO_INSTALL+=("nodejs" "npm")
fi

# Install missing packages
if [ ${#PACKAGES_TO_INSTALL[@]} -gt 0 ]; then
    print_info "Installing missing packages: ${PACKAGES_TO_INSTALL[*]}"
    echo -e "${YELLOW}This requires sudo privileges. You may be prompted for your password.${NC}"

    # Update package list
    print_info "Updating package list..."
    sudo apt-get update -qq

    # Set DEBIAN_FRONTEND to avoid interactive prompts
    print_info "Installing packages (this may take a few minutes)..."
    sudo DEBIAN_FRONTEND=noninteractive apt-get install -y "${PACKAGES_TO_INSTALL[@]}"

    print_status "System prerequisites installed"
else
    print_status "All system prerequisites met"
fi

# Step 2: Create virtual environment
print_info "Step 2/11: Creating Python virtual environment..."

if [ -d "venv" ]; then
    print_warning "Virtual environment already exists, removing old one..."
    rm -rf venv
fi

python${PYTHON_VERSION} -m venv venv
if [ ! -f "venv/bin/activate" ]; then
    print_error "Failed to create virtual environment"
    print_error "Python venv creation failed. Is python${PYTHON_VERSION}-venv installed?"
    exit 1
fi
print_status "Virtual environment created with Python ${PYTHON_VERSION}"

# Step 3: Activate virtual environment and install dependencies
print_info "Step 3/11: Installing Python dependencies (this may take 2-3 minutes)..."
# shellcheck source=/dev/null  # created by this script
source venv/bin/activate
if [ -z "$VIRTUAL_ENV" ]; then
    print_error "Failed to activate virtual environment"
    exit 1
fi

echo -e "${YELLOW}Installing dependencies from requirements-lock.txt (hash-checked)...${NC}"
echo -e "${YELLOW}Please wait, this will take a few minutes...${NC}"
install_locked_requirements

# Verify critical packages were installed
if [ ! -f "venv/bin/gunicorn" ]; then
    print_error "Failed to install dependencies - gunicorn not found"
    print_error "Check the pip install output above for errors"
    exit 1
fi
print_status "Python dependencies installed"

# Install Snyk CLI for security scanning
print_info "Installing Snyk CLI for security scanning..."
if command -v npm &> /dev/null; then
    if ! command -v snyk &> /dev/null; then
        sudo npm install -g snyk --silent || print_warning "Failed to install Snyk CLI (optional)"

        # Create symlink if snyk is in NVM but not in system PATH
        if ! command -v snyk &> /dev/null && [ -d "$HOME/.nvm/versions/node" ]; then
            SNYK_PATH=$(find "$HOME/.nvm/versions/node/" -name snyk -type f 2>/dev/null | head -1)
            if [ -n "$SNYK_PATH" ] && [ -f "$SNYK_PATH" ]; then
                print_info "Creating system-wide symlink for Snyk CLI..."
                sudo ln -sf "$SNYK_PATH" /usr/local/bin/snyk && print_status "Snyk CLI linked to /usr/local/bin/snyk"
            fi
        fi

        if command -v snyk &> /dev/null; then
            print_status "Snyk CLI installed"
        else
            print_warning "Snyk CLI installation failed - security scanning will be unavailable"
        fi
    else
        print_status "Snyk CLI already installed"
    fi
else
    print_warning "npm not available - skipping Snyk CLI installation"
    print_warning "Install with: sudo apt-get install nodejs npm && sudo npm install -g snyk"
fi

# Step 4: Generate secrets
print_info "Step 4/11: Generating secure secrets..."

APP_MASTER_KEY=$(python3 -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())")
SECRET_KEY=$(python3 -c "import secrets; print(secrets.token_urlsafe(50))")
API_KEY_SECRET=$(python3 -c "import secrets; print(secrets.token_urlsafe(50))")
# Generate random secure database password (32 chars, alphanumeric + special chars)
DB_PASSWORD=$(python3 -c "import secrets; import string; chars = string.ascii_letters + string.digits + '!@#$%^&*'; print(''.join(secrets.choice(chars) for _ in range(32)))")

print_status "Secrets generated"

# Step 5: Create .env file
print_info "Step 5/11: Creating environment configuration..."

if [ -f ".env" ]; then
    print_warning ".env file already exists, backing up to .env.backup"
    cp .env .env.backup
    chmod 600 .env.backup
fi

# .env holds the database password and the keys that decrypt the vault:
# owner-only from the moment it exists.
OLD_UMASK=$(umask)
umask 077
cat > .env << EOF
# Django Settings
DEBUG=True
SECRET_KEY=${SECRET_KEY}
ALLOWED_HOSTS=localhost,127.0.0.1

# Database (MariaDB/MySQL)
DB_NAME=clientst0r
DB_USER=clientst0r
DB_PASSWORD=${DB_PASSWORD}
DB_HOST=localhost
DB_PORT=3306

# Encryption
APP_MASTER_KEY=${APP_MASTER_KEY}
API_KEY_SECRET=${API_KEY_SECRET}

# Email (Optional - configure later)
EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend
EMAIL_HOST=smtp.gmail.com
EMAIL_PORT=587
EMAIL_USE_TLS=True
EMAIL_HOST_USER=
EMAIL_HOST_PASSWORD=

# Application
SITE_NAME=Clientst0r
SITE_URL=http://localhost:8000

# Security policy (2FA, session limits, password rules) is managed in
# Settings → Security, where 2FA is required by default. Setting a value here
# overrides that and locks the field, e.g.:
# REQUIRE_2FA=True
EOF
umask "$OLD_UMASK"
chmod 600 .env

print_status "Environment file created (.env, mode 600)"
print_info "Secure random database password generated"

# Step 5.5: Root helper
# v3.17.597: the app runs root actions only through one root-owned program that
# checks its arguments. This replaced generated sudoers files whose passwordless
# `sudo cp` rule copied a file the app user can write into /etc/sudoers.d.
echo ""
print_info "Step 5.5/11: Installing the root helper..."
if sudo bash "$INSTALL_DIR/deploy/root-helper/install-root-helper.sh"; then
    print_status "Root helper installed"
else
    print_warning "Root helper install failed. Run it later with:"
    print_warning "  sudo bash $INSTALL_DIR/deploy/root-helper/install-root-helper.sh"
fi

# Step 6: Database setup
echo ""
print_info "Step 6/11: Database setup..."
print_info "We'll now create the database and user."

# Check if MariaDB/MySQL is running
if ! sudo systemctl is-active --quiet mariadb && ! sudo systemctl is-active --quiet mysql; then
    print_warning "MariaDB/MySQL is not running. Attempting to start..."

    if sudo systemctl start mariadb 2>/dev/null || sudo systemctl start mysql 2>/dev/null; then
        print_status "Database server started"
    else
        print_error "Could not start database server. Please install MariaDB:"
        echo "  sudo apt-get install mariadb-server"
        echo "  sudo systemctl start mariadb"
        echo "  sudo mysql_secure_installation"
        exit 1
    fi
fi

print_info "Creating database and user with secure random password..."
print_warning "You may be prompted for the MySQL root password."
echo ""

# Create database and user with the generated password. Tested directly: under
# set -e a failure used to end the script before the manual fallback below.
if sudo mysql << EOSQL
CREATE DATABASE IF NOT EXISTS clientst0r CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS 'clientst0r'@'localhost' IDENTIFIED BY '${DB_PASSWORD}';
GRANT ALL PRIVILEGES ON clientst0r.* TO 'clientst0r'@'localhost';
GRANT ALL PRIVILEGES ON clientst0r_verify.* TO 'clientst0r'@'localhost';
FLUSH PRIVILEGES;
EOSQL
then
    print_status "Database created successfully"
    print_info "  Database: clientst0r"
    print_info "  User: clientst0r"
    print_info "  Password: (stored in .env file)"
    # Time zone tables: without them MariaDB returns NULL for every date
    # converted to the install's time zone (reports by day or month).
    if [ "$(sudo mysql -N -e 'SELECT COUNT(*) FROM mysql.time_zone_name' 2>/dev/null)" = "0" ] && [ -d /usr/share/zoneinfo ]; then
        TZ_TOOL=$(command -v mariadb-tzinfo-to-sql || command -v mysql_tzinfo_to_sql || true)
        if [ -n "$TZ_TOOL" ] && "$TZ_TOOL" /usr/share/zoneinfo 2>/dev/null | sudo mysql mysql; then
            print_status "Time zone tables loaded"
        else
            print_warning "Could not load the MariaDB time zone tables; run: mariadb-tzinfo-to-sql /usr/share/zoneinfo | sudo mysql mysql"
        fi
    fi
else
    print_error "Database creation failed. You may need to create it manually."
    echo ""
    echo "Run these commands in MySQL as root (use the password from .env file):"
    echo "  CREATE DATABASE clientst0r CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
    echo "  CREATE USER 'clientst0r'@'localhost' IDENTIFIED BY '<password from .env>';"
    echo "  GRANT ALL PRIVILEGES ON clientst0r.* TO 'clientst0r'@'localhost';"
    echo "  GRANT ALL PRIVILEGES ON clientst0r_verify.* TO 'clientst0r'@'localhost';  -- backup restore test"
    echo "  FLUSH PRIVILEGES;"
    echo ""
    read -r -p "Press Enter once you've created the database manually..."
fi

# Step 7: Create log directory
print_info "Step 7/10: Creating log directory..."
sudo mkdir -p /var/log/itdocs
sudo chown "$USER:$USER" /var/log/itdocs
sudo chmod 755 /var/log/itdocs
print_status "Log directory created"

# Step 8: Run migrations
print_info "Step 8/10: Running database migrations..."
python3 manage.py migrate
print_status "Database migrations completed"

# Step 8.5: Initial organization setup
echo ""
print_info "Step 8.5/10: Initial organization setup..."
print_info "Running setup.py to create your organization..."
python3 setup.py
print_status "Organization setup completed"

# Step 9: Create superuser
echo ""
print_info "Step 9/10: Creating superuser account..."

# Create superuser non-interactively with a random password, generated on this machine and shown
# once below. Nothing is written to disk. (Before v3.17.895 every install got the same published
# password; signing in with it is now refused, see accounts/default_password.py.)
ADMIN_PASSWORD="$(python3 -c 'import secrets, string; a = string.ascii_letters + string.digits; print("".join(secrets.choice(a) for _ in range(24)))')"
if [ -z "$ADMIN_PASSWORD" ] || [ "${#ADMIN_PASSWORD}" -lt 24 ]; then
    print_error "Could not generate an administrator password. Create one with: python3 manage.py createsuperuser"
    ADMIN_PASSWORD=""
fi
ADMIN_CREATED=0
if [ -n "$ADMIN_PASSWORD" ]; then
    if DJANGO_SUPERUSER_PASSWORD="$ADMIN_PASSWORD" python3 manage.py createsuperuser \
        --username admin \
        --email admin@clientst0r.local \
        --noinput 2>/dev/null; then
        ADMIN_CREATED=1
    fi
fi

if [ "$ADMIN_CREATED" = "1" ]; then
    print_status "Superuser created successfully"
    echo ""
    echo "  ┌──────────────────────────────────────────────────────────────┐"
    echo "  │  Administrator sign-in (shown once, not saved anywhere)      │"
    echo "  │    Username: admin                                           │"
    printf "  │    Password: %-48s│\n" "$ADMIN_PASSWORD"
    echo "  │  Store it in your password manager now. If it is lost, run:  │"
    echo "  │    python3 manage.py changepassword admin                    │"
    echo "  └──────────────────────────────────────────────────────────────┘"
    echo ""
elif python3 manage.py shell -c "from django.contrib.auth import get_user_model; User = get_user_model(); exit(0 if User.objects.filter(username='admin').exists() else 1)" 2>/dev/null; then
    print_warning "Superuser 'admin' already exists; its password was not changed."
    print_info "  To set a new one: python3 manage.py changepassword admin"
else
    print_warning "Superuser creation failed"
    print_info "  Create one manually: python3 manage.py createsuperuser"
fi
unset ADMIN_PASSWORD

# Step 10: Seed default templates (on fresh install only)
print_info "Step 10/12: Seeding default templates..."
if python3 manage.py shell -c "from docs.models import Document, Diagram; exit(0 if Document.objects.filter(is_template=True).count() == 0 and Diagram.objects.filter(is_template=True).count() == 0 else 1)" 2>/dev/null; then
    # Fresh install - seed templates
    print_info "  Populating document categories..."
    python3 manage.py populate_doc_categories > /dev/null 2>&1 || true

    print_info "  Seeding document templates..."
    python3 manage.py seed_templates > /dev/null 2>&1 || true

    print_info "  Seeding diagram templates..."
    python3 manage.py seed_diagram_templates > /dev/null 2>&1 || true

    print_info "  Populating MSP knowledge base..."
    python3 manage.py populate_msp_kb > /dev/null 2>&1 || true

    print_status "Default templates seeded successfully"
else
    print_info "  Templates already exist, skipping seed"
fi

# Step 11: Collect static files
print_info "Step 11/12: Collecting static files..."
python3 manage.py collectstatic --noinput > /dev/null 2>&1
print_status "Static files collected"

# Step 12: Start the server automatically
echo ""
print_info "Step 12/12: Starting production server..."

# Stop any existing service, and any gunicorn still serving THIS directory.
# (A bare `pkill -9 gunicorn` also killed every other gunicorn on the host.)
sudo systemctl stop clientst0r-gunicorn.service 2>/dev/null || true
for pid in $(pgrep -f 'gunicorn.*wsgi:application' 2>/dev/null || true); do
    if [ "$(sudo readlink -f "/proc/$pid/cwd" 2>/dev/null)" = "$(readlink -f "$INSTALL_DIR")" ]; then
        sudo kill "$pid" 2>/dev/null || true
    fi
done
sleep 2

# Create systemd service file
sudo tee /etc/systemd/system/clientst0r-gunicorn.service > /dev/null << 'SVCEOF'
[Unit]
Description=Clientst0r Gunicorn
After=network.target mariadb.service
Wants=mariadb.service

[Service]
Type=simple
User=USER_PLACEHOLDER
Group=USER_PLACEHOLDER
WorkingDirectory=WORKDIR_PLACEHOLDER
Environment="PATH=WORKDIR_PLACEHOLDER/venv/bin"
ExecStart=WORKDIR_PLACEHOLDER/venv/bin/gunicorn \
    --workers 4 \
    --bind 0.0.0.0:8000 \
    --timeout 120 \
    --access-logfile /var/log/itdocs/gunicorn-access.log \
    --error-logfile /var/log/itdocs/gunicorn-error.log \
    --log-level info \
    config.wsgi:application
# Zero-downtime reload (v3.17.512): SIGHUP tells the gunicorn master to start
# fresh workers and retire the old ones one at a time. The master keeps the
# listening sockets bound throughout, so no connection is refused. Workers
# re-import the app on fork (there is deliberately no --preload), so a reload
# picks up new code — which is what lets an update use it instead of a restart.
ExecReload=/bin/kill -s HUP $MAINPID

# Gunicorn's master forwards signals to its workers; KillMode=mixed sends the
# stop signal to the master alone so it can shut them down gracefully, rather
# than systemd SIGTERMing the whole cgroup at once.
KillMode=mixed
TimeoutStopSec=10
Restart=always

# Sandboxing (roadmap 117.57, docs/SYSTEMD_SANDBOXING.md). Deliberately
# limited: this service calls `sudo -n clientst0r-root-helper` (reload,
# apt upgrades, nginx and unit changes, fail2ban, the vault and office
# setup), and every sandbox setting also applies to what sudo starts.
# NoNewPrivileges would make sudo fail outright; ProtectSystem, ProtectHome,
# PrivateDevices and the kernel protections would make the helper's writes to
# /etc, /usr and /boot (apt upgrades, sudoers, systemd units, nginx) fail.
# What is safe for the helper too: a private /tmp (nothing is handed to
# another service through /tmp), no realtime scheduling and no personality
# changes.
PrivateTmp=true
RestrictRealtime=true
LockPersonality=true

[Install]
WantedBy=multi-user.target
SVCEOF

# Replace placeholders with actual values
sudo sed -i "s|USER_PLACEHOLDER|$USER|g" /etc/systemd/system/clientst0r-gunicorn.service
sudo sed -i "s|WORKDIR_PLACEHOLDER|$INSTALL_DIR|g" /etc/systemd/system/clientst0r-gunicorn.service

# Reload systemd and start service
sudo systemctl daemon-reload
sudo systemctl enable clientst0r-gunicorn.service 2>&1 | grep -v "Created symlink" || true
sudo systemctl start clientst0r-gunicorn.service

# Wait for service to start (gunicorn takes a moment to initialize workers)
sleep 4

# Check if service started successfully
if sudo systemctl is-active --quiet clientst0r-gunicorn.service; then
    print_status "Production server started successfully!"
else
    print_error "Failed to start production server. Checking logs..."
    sudo journalctl -u clientst0r-gunicorn.service -n 30 --no-pager
    echo ""
    print_info "Trying to diagnose the issue..."
    sudo ss -tlnp | grep :8000 || echo "Port 8000 is not in use"
    exit 1
fi

# ---------------------------------------------------------------------------
# Background timers (v3.17.534)
#
# Until now install.sh only ever installed the gunicorn unit, so a fresh
# install had no scheduler, no monitoring, no breach scan — the app looked
# fine and simply never did anything on a schedule. Nothing referenced
# deploy/*.timer at all.
#
# The unit files in deploy/ are written for the reference install
# (user `administrator`, /home/administrator) so they can be copied by hand
# there. Anywhere else, user and paths are rewritten on the way in.
# ---------------------------------------------------------------------------
install_timer_units() {
    local src="$INSTALL_DIR/deploy"
    local run_group
    run_group="$(id -gn "$USER")"

    if [ ! -d "$src" ]; then
        print_warning "No deploy/ directory — skipping background timers."
        return 0
    fi

    # Enabled on install: the jobs the app needs to function. Everything else
    # is installed but left off, because turning it on is a decision:
    #   auto-update      applies releases to a live system unattended
    #   accounting-sync  writes to a live accounting system, and can be run
    #                    from Settings > Scheduler instead
    #   monitor,         the website checks and the breach scan are scheduler
    #   breach-scan      tasks (Settings > Scheduler, on by default); the timers
    #                    ran them a second time (153.85, RUN-10)
    # scheduler-long runs the long scans so they do not hold up the
    # every-minute scheduler (153.85, RUN-13).
    local enable_by_default="scheduler scheduler-long psa-sync rmm-sync"
    local installed=""
    local enabled=""
    local skipped=""

    print_info "Installing background timers..."

    local unit base name
    for unit in "$src"/clientst0r-*.service "$src"/clientst0r-*.timer; do
        [ -e "$unit" ] || continue
        base="$(basename "$unit")"
        # gunicorn is written separately above, with its own placeholders.
        [ "$base" = "clientst0r-gunicorn.service" ] && continue
        # The AI gateway worker runs as its own user and is installed by
        # deploy/setup-ai-gateway-user.sh (install_ai_gateway_worker below).
        [ "$base" = "clientst0r-ai-gateway.service" ] && continue

        sudo cp "$unit" "/etc/systemd/system/$base"
        # Order matters: rewrite the paths first, then the bare User=/Group=
        # directives, or the second pass would corrupt the first.
        sudo sed -i "s|/home/administrator|$INSTALL_DIR|g" "/etc/systemd/system/$base"
        sudo sed -i "s|^User=administrator$|User=$USER|" "/etc/systemd/system/$base"
        sudo sed -i "s|^Group=administrator$|Group=$run_group|" "/etc/systemd/system/$base"
        installed="$installed $base"
    done

    if [ -z "$installed" ]; then
        print_warning "No timer units found in deploy/."
        return 0
    fi

    sudo systemctl daemon-reload

    local timer
    for timer in "$src"/clientst0r-*.timer; do
        [ -e "$timer" ] || continue
        base="$(basename "$timer")"
        name="${base#clientst0r-}"
        name="${name%.timer}"
        if echo "$enable_by_default" | grep -qw "$name"; then
            if sudo systemctl enable --now "$base" >/dev/null 2>&1; then
                enabled="$enabled $name"
            else
                print_warning "Could not enable $base — enable it by hand later."
            fi
        else
            skipped="$skipped $name"
        fi
    done

    print_status "Timers enabled:$enabled"
    if [ -n "$skipped" ]; then
        print_info "Installed but left off (enable when you want them):$skipped"
        for name in $skipped; do
            echo "    sudo systemctl enable --now clientst0r-$name.timer"
        done
    fi
}

install_timer_units

# ---------------------------------------------------------------------------
# AI gateway worker as its own OS user (Phase 57.3, OPTIONAL AI)
#
# Ticket AI provider keys are sealed to the gateway key pair. With
# AI_GATEWAY_MODE=worker only the restricted worker opens them; running that
# worker as `clientst0r-ai`, a user that cannot read .env, means the process
# that talks to the model can never hold APP_MASTER_KEY. The script creates
# the user, the root-only worker environment (DB_* only), the key pair in
# /etc/clientst0r/ai-gateway, sets AI_GATEWAY_MODE=worker in .env, and starts
# clientst0r-ai-gateway.service. If anything is not as it needs to be (for
# example the worker could read .env) it stops before changing .env, and the
# install continues in the default in-process mode.
# Existing installs: bash deploy/setup-ai-gateway-user.sh
# Skip on a fresh install with CLIENTST0R_AI_GATEWAY_USER=n.
# ---------------------------------------------------------------------------
install_ai_gateway_worker() {
    if [ "${CLIENTST0R_AI_GATEWAY_USER:-y}" = "n" ]; then
        print_info "AI gateway worker user skipped (CLIENTST0R_AI_GATEWAY_USER=n)."
        return 0
    fi
    print_info "Setting up the AI gateway worker as its own user (clientst0r-ai)..."
    if bash "$INSTALL_DIR/deploy/setup-ai-gateway-user.sh" "$INSTALL_DIR"; then
        sudo systemctl restart clientst0r-gunicorn.service
        for _ in $(seq 1 30); do
            curl -fsS http://127.0.0.1:8000/health/ >/dev/null 2>&1 && break
            sleep 2
        done
        print_status "AI gateway worker running as clientst0r-ai (AI_GATEWAY_MODE=worker)"
    else
        print_warning "AI gateway worker not set up as its own user; Ticket AI stays in the default"
        print_warning "in-process mode. Fix the reason above and run: bash deploy/setup-ai-gateway-user.sh"
    fi
}

install_ai_gateway_worker

# Get server IP address
SERVER_IP=$(hostname -I | awk '{print $1}')

# Print summary
echo ""
echo ""
echo -e "${GREEN}╔═══════════════════════════════════════════════════════════╗${NC}"
echo -e "${GREEN}║                                                           ║${NC}"
echo -e "${GREEN}║       Clientst0r Installation Complete! 🎉               ║${NC}"
echo -e "${GREEN}║              Server is RUNNING!                           ║${NC}"
echo -e "${GREEN}║                                                           ║${NC}"
echo -e "${GREEN}╚═══════════════════════════════════════════════════════════╝${NC}"
echo ""

print_info "🌐 Access your Clientst0r installation at:"
echo ""
echo -e "  ${GREEN}➜  http://${SERVER_IP}:8000${NC}"
echo -e "  ${GREEN}➜  http://localhost:8000${NC} (if accessing from this server)"
echo ""

print_info "🔐 Login Credentials:"
echo "  • Username: (the username you created)"
echo "  • Password: (the password you entered)"
echo ""

print_info "📊 What's Running:"
echo "  ✅ MariaDB Database: clientst0r"
echo "  ✅ Gunicorn Server: 4 workers on port 8000"
echo "  ✅ Auto-start on boot: Enabled"
echo "  ✅ Auto-restart on failure: Enabled"
echo ""

print_info "🔧 Server Management:"
echo "  • Check status:  sudo systemctl status clientst0r-gunicorn.service"
echo "  • Restart:       sudo systemctl restart clientst0r-gunicorn.service"
echo "  • Stop:          sudo systemctl stop clientst0r-gunicorn.service"
echo "  • View logs:     sudo journalctl -u clientst0r-gunicorn.service -f"
echo ""

print_warning "⚠️  IMPORTANT SECURITY STEPS:"
echo "  1. Backup your .env file (contains secure database password)"
echo "  2. Set DEBUG=False in .env for production"
echo "  3. Update ALLOWED_HOSTS in .env with your domain/IP"
echo "  4. Sign in, change the admin password and enrol 2FA (required by default)"
echo "  5. Follow the Setup Assistant that opens next (company, security, first customer,"
echo "     mail, readiness). Run it again any time: Administration → General → Setup assistant"
echo ""

print_info "🔐 Security Notes:"
echo "  ✅ Random secure database password generated (32 characters)"
echo "  ✅ Random Django SECRET_KEY generated (50+ characters)"
echo "  ✅ Random encryption keys generated"
echo "  📄 All credentials stored in: $INSTALL_DIR/.env"
echo ""

# Optional vault root key file (roadmap 151.3, docs/vault_security/ROOT_KEY.md).
# Documented only: the installer never creates it, so existing installs and
# re-runs keep the legacy APP_MASTER_KEY mode until an administrator opts in.
print_info "🗝️  Optional: vault root key file (kept outside $INSTALL_DIR and out of backups):"
echo "  sudo install -d -m 700 -o \$(stat -c %U $INSTALL_DIR) /etc/clientst0r/vault"
echo "  cd $INSTALL_DIR && venv/bin/python manage.py vault_keys init"
echo "  venv/bin/python manage.py vault_keys export-recovery-kit --out /media/usb/clientst0r-root-kit.json"
echo "  venv/bin/python manage.py vault_keys verify-recovery-kit /media/usb/clientst0r-root-kit.json"
echo "  See docs/vault_security/ROOT_KEY.md before enabling it."
echo ""

print_info "📚 Documentation: https://github.com/agit8or1/clientst0r"
echo ""

print_status "Installation files:"
echo "  • Install directory: $INSTALL_DIR"
echo "  • Config file: $INSTALL_DIR/.env"
echo "  • Virtual env: $INSTALL_DIR/venv"
echo "  • Logs: /var/log/itdocs/"
echo ""

# Setup mobile app building
print_info "📱 Setting up mobile app building..."
if bash "$INSTALL_DIR/deploy/setup_mobile_build.sh"; then
    print_status "Mobile app building configured (automatic Node.js/npm installation)"
else
    print_warning "Mobile app setup skipped (optional feature)"
fi
echo ""

