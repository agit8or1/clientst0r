#!/bin/bash
#################################################
# Clientst0r Update Script
# Safely updates the application from GitHub
#################################################

set -e  # Exit on any error

# Color codes for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

echo -e "${BLUE}========================================${NC}"
echo -e "${BLUE}Clientst0r Update Script${NC}"
echo -e "${BLUE}========================================${NC}"
echo ""

# Function to print error and exit
error_exit() {
    echo -e "${RED}ERROR: $1${NC}" >&2
    exit 1
}

# Function to print success
success() {
    echo -e "${GREEN}✓ $1${NC}"
}

# Function to print warning
warning() {
    echo -e "${YELLOW}⚠ $1${NC}"
}

# Function to print info
info() {
    echo -e "${BLUE}ℹ $1${NC}"
}

echo -e "${YELLOW}Step 1: Pre-flight Checks${NC}"
echo "-----------------------------------"

# Check if we're in the right directory
info "Checking for manage.py..."
if [ ! -f "manage.py" ]; then
    error_exit "manage.py not found in current directory. Please cd to the application directory first."
fi
success "Found manage.py"

# Check if venv exists (try multiple common locations)
info "Checking for virtual environment..."
VENV_DIR=""
if [ -d "venv" ]; then
    VENV_DIR="venv"
elif [ -d "ENV" ]; then
    VENV_DIR="ENV"
elif [ -d "env" ]; then
    VENV_DIR="env"
elif [ -d ".venv" ]; then
    VENV_DIR=".venv"
else
    # Try to find it in parent or common locations
    if [ -d "../venv" ]; then
        VENV_DIR="../venv"
    elif [ -d "/home/administrator/venv" ]; then
        VENV_DIR="/home/administrator/venv"
    elif [ -d "$HOME/venv" ]; then
        VENV_DIR="$HOME/venv"
    fi
fi

if [ -z "$VENV_DIR" ]; then
    error_exit "Virtual environment not found. Checked: venv, ENV, env, .venv, ../venv, /home/administrator/venv"
fi
success "Found virtual environment at: $VENV_DIR"

# The verified pipeline (same as Settings -> Updates -> Apply): pinned
# revision, signature check for releases, preflight checks, a verified backup
# before migrating, and recovery via `manage.py upgrade_status`. This script's
# old pull-and-migrate path below is kept only for checkouts that predate it,
# or when asked for explicitly with --legacy.
if [ "${1:-}" != "--legacy" ] && "$VENV_DIR/bin/python" manage.py help upgrade_apply >/dev/null 2>&1; then
    info "Using manage.py upgrade_apply (see docs/UPGRADE_AND_RECOVERY.md)"
    exec "$VENV_DIR/bin/python" manage.py upgrade_apply "$@"
fi

# Check if this is a git repository
info "Checking git repository..."
if [ ! -d ".git" ]; then
    error_exit "Not a git repository. Cannot pull updates."
fi
success "Git repository detected"

# Check for uncommitted changes
info "Checking for uncommitted changes..."
if ! git diff-index --quiet HEAD --; then
    warning "You have uncommitted changes in your working directory"
    git status --short
    echo ""
    read -p "Continue anyway? (y/N): " -n 1 -r
    echo
    if [[ ! $REPLY =~ ^[Yy]$ ]]; then
        error_exit "Update cancelled by user"
    fi
else
    success "Working directory is clean"
fi

# Check if venv is activated
info "Checking virtual environment activation..."
if [ -z "$VIRTUAL_ENV" ]; then
    warning "Virtual environment not activated. Activating now..."
    # shellcheck source=/dev/null  # the install's own venv
    source "$VENV_DIR/bin/activate" || error_exit "Failed to activate virtual environment"
    success "Virtual environment activated"
else
    success "Virtual environment already active"
fi

# Check Python version
info "Checking Python version..."
PYTHON_VERSION=$(python --version 2>&1 | awk '{print $2}')
success "Python $PYTHON_VERSION"

# Check if systemctl is available (for restart)
info "Checking systemctl availability..."
if ! command -v systemctl &> /dev/null; then
    warning "systemctl not found - you'll need to restart the service manually"
    RESTART_SERVICE=false
else
    success "systemctl available"
    RESTART_SERVICE=true
fi

echo ""
echo -e "${GREEN}All pre-flight checks passed!${NC}"
echo ""
read -p "Proceed with update? (y/N): " -n 1 -r
echo
if [[ ! $REPLY =~ ^[Yy]$ ]]; then
    error_exit "Update cancelled by user"
fi

echo ""
echo -e "${YELLOW}Step 2: Pulling Updates${NC}"
echo "-----------------------------------"

info "Fetching latest code from GitHub..."
git fetch origin || error_exit "Git fetch failed"

# Check if branches are divergent (happens after force push to remote)
LOCAL=$(git rev-parse HEAD)
REMOTE=$(git rev-parse origin/main)

if [ "$LOCAL" != "$REMOTE" ]; then
    # Updates available - check if it's a force push (for informational message)
    git merge-base --is-ancestor HEAD origin/main
    IS_ANCESTOR=$?

    if [ $IS_ANCESTOR -ne 0 ]; then
        # Branches are divergent (remote was force-pushed)
        warning "Remote repository history has changed (force push detected)"
        echo ""
        echo "This typically happens after repository maintenance."
        echo "Your local changes were already checked in Step 1."
        echo ""
    else
        # Regular update
        info "Update available..."
        echo ""
    fi

    # Always use reset --hard for reliability (avoids git pull configuration issues)
    read -p "Apply update to latest version? (y/N): " -n 1 -r
    echo
    if [[ $REPLY =~ ^[Yy]$ ]]; then
        info "Updating to latest version..."
        git reset --hard origin/main || error_exit "Git reset failed"
        success "Updated to latest version successfully"
    else
        error_exit "Update cancelled by user"
    fi
else
    success "Already up to date"
fi

echo ""
echo -e "${YELLOW}Step 3: Installing Dependencies${NC}"
echo "-----------------------------------"

info "Installing/updating Python packages (hash-locked, requirements-lock.txt)..."
# Build dependencies of source builds (mysqlclient, python-ldap) hash-checked too (roadmap 117.16, pip >= 25.3).
if [ -f requirements-build-lock.txt ]; then
    export PIP_BUILD_CONSTRAINT="$PWD/requirements-build-lock.txt"
fi
python scripts/check_requirements_lock.py --lock requirements-lock.txt --requirements requirements.txt \
    || error_exit "requirements-lock.txt is missing or does not match requirements.txt; nothing was installed"
pip install --require-hashes -r requirements-lock.txt \
    || error_exit "pip install of the hash-locked dependencies failed (a hash mismatch means a download was not the reviewed file)"
python scripts/verify_requirements.py requirements.txt \
    || error_exit "installed packages do not satisfy requirements.txt (see the list above)"
success "Core dependencies installed"

# Production refuses missing, placeholder or reused secrets (config/secret_checks.py);
# stop here, before migrating, with the reason.
DJANGO_SETTINGS_MODULE=config.settings python -c 'import django; django.setup()' \
    || error_exit "the new release cannot start with this configuration (see above); fix .env and run again"

# Optional dependency sets, hash-locked on top of the core lock (roadmap 117.82). Installed together with
# requirements-lock.txt so a shared package stays at the core lock's version and hash; non-critical.
install_optional_lock() {  # install_optional_lock <lock> <requirements file> <label>
    python scripts/check_requirements_lock.py --lock "$1" --requirements "$2" --core-lock requirements-lock.txt \
        || { warning "$3: $1 is missing or does not match $2; not installed (non-critical)"; return 0; }
    if pip install --require-hashes -r requirements-lock.txt -r "$1"; then
        success "$3 dependencies installed (hash-locked)"
    else
        warning "$3 dependencies failed (non-critical; a hash mismatch means a download was not the reviewed file)"
    fi
}

if [ -f "requirements-graphql.txt" ]; then
    info "Installing GraphQL API dependencies (hash-locked, requirements-graphql-lock.txt)..."
    install_optional_lock requirements-graphql-lock.txt requirements-graphql.txt "GraphQL"
fi

if [ -f "requirements-optional.txt" ]; then
    info "Checking for LDAP/optional dependencies..."
    # Only attempt if build-essential is available (python-ldap is built from source)
    if dpkg -l | grep -q build-essential; then
        install_optional_lock requirements-optional-lock.txt requirements-optional.txt "LDAP/optional"
    else
        warning "Skipping LDAP dependencies (build-essential not installed)"
    fi
fi

# Migrate from old system-wide Snyk to nvm-based installation
info "Checking for old system-wide Snyk installation..."
if [ -d "/usr/local/lib/node_modules/snyk" ] && [ -d "$HOME/.nvm" ]; then
    warning "Found old system-wide Snyk installation - migrating to nvm-based installation..."

    # Remove system-wide symlink if exists
    if [ -L "/usr/local/bin/snyk" ]; then
        info "Removing old Snyk symlink..."
        sudo rm -f /usr/local/bin/snyk || warning "Failed to remove symlink (non-critical)"
    fi

    # Uninstall system-wide Snyk
    info "Removing old system-wide Snyk installation..."
    sudo npm uninstall -g snyk 2>/dev/null || warning "Failed to uninstall system Snyk (non-critical)"

    # Remove directory if it still exists
    if [ -d "/usr/local/lib/node_modules/snyk" ]; then
        sudo rm -rf /usr/local/lib/node_modules/snyk 2>/dev/null || warning "Failed to remove Snyk directory (non-critical)"
    fi

    success "Old Snyk installation cleaned up - will use nvm-based installation"
elif [ -d "/usr/local/lib/node_modules/snyk" ] && [ ! -d "$HOME/.nvm" ]; then
    info "Found system-wide Snyk installation (kept - no nvm detected)"
else
    success "No migration needed"
fi

# Check and install Snyk CLI if missing (now managed via web interface)
info "Checking for Snyk CLI..."
if command -v snyk &> /dev/null; then
    SNYK_VERSION=$(snyk --version 2>/dev/null || echo "unknown")
    success "Snyk CLI installed (version: $SNYK_VERSION)"
    info "  • Manage Snyk via Settings → Snyk Security in the web interface"
    info "  • Use 'Install All Dependencies' button for automatic setup"
elif [ -d "$HOME/.nvm" ]; then
    # Check if snyk exists in nvm but isn't in PATH
    SNYK_NVM_PATH=$(find "$HOME/.nvm/versions/node/" -name snyk -type f 2>/dev/null | head -1)
    if [ -n "$SNYK_NVM_PATH" ]; then
        success "Snyk CLI found in nvm (available in web interface)"
        info "  • Snyk CLI will be available when running via web interface"
    else
        warning "Snyk CLI not installed"
        info "  • Install via Settings → Snyk Security → 'Install All Dependencies'"
    fi
else
    warning "Snyk CLI not available"
    info "  • Install Node.js and Snyk via Settings → Snyk Security"
    info "  • Click 'Install All Dependencies' for automatic setup"
fi

echo ""
echo -e "${YELLOW}Step 3.5: Root Helper${NC}"
echo "-----------------------------------"

# v3.17.597: the app runs root actions only through the root helper. This used
# to generate and install sudoers files including a passwordless `sudo cp` of a
# file the app user can write, which let the app grant itself any sudo access.
if [ -x /usr/local/sbin/clientst0r-root-helper ]; then
    success "Root helper installed (it keeps itself current on each update)"
else
    info "Installing the root helper (one-time; you may be asked for your sudo password)..."
    if sudo bash "$(pwd)/deploy/root-helper/install-root-helper.sh"; then
        success "Root helper installed"
    else
        warning "Root helper install failed. Run it later with:"
        echo -e "${YELLOW}    sudo bash $(pwd)/deploy/root-helper/install-root-helper.sh${NC}"
    fi
fi

echo ""
echo -e "${YELLOW}Step 4: Database Migrations${NC}"
echo "-----------------------------------"

info "Running database migrations..."
python manage.py migrate || error_exit "Database migration failed"
success "Database updated"

# Create default report templates if they don't exist
info "Creating default report templates..."
python manage.py create_default_reports 2>&1 | grep -E "(Created|Already exists)" || true
success "Default templates verified"

echo ""
echo -e "${YELLOW}Step 5: Collecting Static Files${NC}"
echo "-----------------------------------"

info "Collecting static files..."
python manage.py collectstatic --noinput || error_exit "collectstatic failed"
success "Static files collected"

echo ""
echo -e "${YELLOW}Step 6: Restarting Service${NC}"
echo "-----------------------------------"

if [ "$RESTART_SERVICE" = true ]; then
    info "Detecting Gunicorn service name..."

    # Auto-detect service name
    SERVICE_NAME=""
    if systemctl list-units --type=service --all | grep -q "clientst0r-gunicorn.service"; then
        SERVICE_NAME=clientst0r-gunicorn.service
        info "Found service: $SERVICE_NAME"
    fi
    if [ -z "$SERVICE_NAME" ]; then
        warning "Could not find gunicorn service. Trying clientst0r-gunicorn.service..."
        SERVICE_NAME="clientst0r-gunicorn.service"
    fi

    info "Restarting $SERVICE_NAME..."
    sudo systemctl restart "$SERVICE_NAME" || warning "Service restart failed - you may need to restart manually"

    # Wait a moment for service to start
    sleep 2

    # Check service status
    if sudo systemctl is-active --quiet "$SERVICE_NAME"; then
        success "Service restarted successfully"
    else
        warning "Service may not have restarted correctly. Check with: sudo systemctl status $SERVICE_NAME"
    fi
else
    warning "Please restart the Gunicorn service manually"
fi

echo ""
echo -e "${BLUE}========================================${NC}"
echo -e "${GREEN}✓ Update Complete!${NC}"
echo -e "${BLUE}========================================${NC}"
echo ""

# Show current version if available
if [ -f "config/version.py" ]; then
    info "Current version:"
    python -c "from config.version import get_version; print(f'  Clientst0r v{get_version()}')" 2>/dev/null || true
fi

echo ""
info "Check the application in your browser to verify the update."
echo ""
