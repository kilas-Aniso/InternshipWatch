#!/usr/bin/env bash
# Install InternshipWatch as a systemd service that starts on boot and
# restarts after a crash.
#
# Usage (from anywhere):   sudo /path/to/internshipwatch/deploy/install.sh
#
# What it does:
#   1. Fills in your username and the project folder in the service template
#      and writes /etc/systemd/system/internshipwatch.service
#   2. Creates /etc/internshipwatch/env (root-only, chmod 600) for your
#      email password, if it doesn't exist yet
#   3. Reloads systemd and enables the service (start on boot)
# It does NOT start the service: add your password first (see the output).

set -euo pipefail

SERVICE_NAME="internshipwatch"
UNIT_DEST="/etc/systemd/system/${SERVICE_NAME}.service"
ENV_DIR="/etc/internshipwatch"
ENV_FILE="${ENV_DIR}/env"

if [[ "${EUID}" -ne 0 ]]; then
  echo "Please run with sudo:  sudo $0" >&2
  exit 1
fi

# The user the service runs as: whoever invoked sudo (not root).
RUN_USER="${SUDO_USER:-}"
if [[ -z "${RUN_USER}" || "${RUN_USER}" == "root" ]]; then
  echo "Could not detect your username. Run this with sudo from your normal account." >&2
  exit 1
fi

# The project folder is the parent of this script's folder.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
TEMPLATE="${SCRIPT_DIR}/${SERVICE_NAME}.service"
PYTHON="${PROJECT_DIR}/.venv/bin/python"

if [[ ! -f "${TEMPLATE}" ]]; then
  echo "Service template not found: ${TEMPLATE}" >&2
  exit 1
fi
if [[ ! -x "${PYTHON}" ]]; then
  echo "Virtual environment not found at ${PROJECT_DIR}/.venv" >&2
  echo "Create it first:  python3 -m venv .venv && .venv/bin/pip install -r requirements.txt" >&2
  exit 1
fi
if [[ "${PROJECT_DIR}" == *"|"* ]]; then
  echo "Project path contains '|', which this installer can't handle: ${PROJECT_DIR}" >&2
  exit 1
fi

echo "Installing ${SERVICE_NAME} for user '${RUN_USER}' from ${PROJECT_DIR}"

# 1. Render and install the unit file.
sed -e "s|__USER__|${RUN_USER}|g" -e "s|__DIR__|${PROJECT_DIR}|g" "${TEMPLATE}" > "${UNIT_DEST}"
chmod 644 "${UNIT_DEST}"
echo "  wrote ${UNIT_DEST}"

# 2. Root-only secrets file (kept if it already exists).
install -d -m 700 "${ENV_DIR}"
if [[ ! -f "${ENV_FILE}" ]]; then
  cat > "${ENV_FILE}" <<'EOF'
# InternshipWatch secrets (root-only). One KEY=value per line, no quotes needed.
# INTERNSHIPWATCH_EMAIL_PASSWORD=abcd efgh ijkl mnop
EOF
  echo "  created ${ENV_FILE}"
else
  echo "  kept existing ${ENV_FILE}"
fi
chmod 600 "${ENV_FILE}"
chown root:root "${ENV_FILE}"

# 3. Register with systemd and start on boot.
systemctl daemon-reload
systemctl enable "${SERVICE_NAME}"

cat <<EOF

Installed and enabled: InternshipWatch will start automatically on boot.

Next steps
----------
1. Add your Gmail App Password (this file is readable by root only):

     sudo nano ${ENV_FILE}

   and set the line:

     INTERNSHIPWATCH_EMAIL_PASSWORD=your-app-password

   (Alternatively: sudo systemctl edit ${SERVICE_NAME}  and add
    [Service]
    Environment="INTERNSHIPWATCH_EMAIL_PASSWORD=your-app-password"
    Note that override files there are readable by every local user.)

2. Start it now:

     sudo systemctl start ${SERVICE_NAME}

Check status:   systemctl status ${SERVICE_NAME}
View logs:      journalctl -u ${SERVICE_NAME} -f
Stop:           sudo systemctl stop ${SERVICE_NAME}
EOF
