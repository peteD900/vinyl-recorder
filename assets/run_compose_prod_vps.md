# VPS (Production) - Without Helper Script:
# Start
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d

# View logs
docker compose -f docker-compose.yml -f docker-compose.prod.yml logs -f

# Stop
docker compose -f docker-compose.yml -f docker-compose.prod.yml down

# Rebuild and restart
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build

# GitHub Actions Auto-Deploy (One-Time VPS Setup)
# 1. Back up the live DB once before the first pull:
#    mkdir -p ~/vinyl-recorder-backups
#    cp ~/vinyl-recorder/data/vinyl_collection.db ~/vinyl-recorder-backups/manual-pre-ci.db
# 2. Pull this branch/commit on the VPS:
#    cd ~/vinyl-recorder && git pull origin main && chmod +x scripts/deploy.sh
# 3. Generate a dedicated deploy SSH keypair on the VPS (or locally):
#    ssh-keygen -t ed25519 -f ~/.ssh/vinyl_deploy -N "" -C "github-actions-vinyl"
# 4. Restrict the public key in ~/.ssh/authorized_keys:
#    command="/home/<user>/vinyl-recorder/scripts/deploy.sh",no-port-forwarding,no-X11-forwarding,no-agent-forwarding,no-pty <contents of vinyl_deploy.pub>
# 5. Add GitHub Actions secrets in Settings -> Secrets and variables -> Actions:
#    - VPS_HOST
#    - VPS_DEPLOY_USER
#    - VPS_SSH_KEY (contents of private key vinyl_deploy)
#    - Optional: TELEGRAM_BOT_TOKEN, TELEGRAM_DEPLOY_CHAT_ID
#
# Note: scripts/deploy.sh stops the containers, creates a verified SQLite backup
# in ~/vinyl-recorder-backups/ (keeping the last 30), resets code to origin/main,
# and restores the live DB before rebuilding so your records are never overwritten.
# You can also trigger a deploy manually from the GitHub mobile app via
# Actions -> Test & Deploy -> Run workflow.