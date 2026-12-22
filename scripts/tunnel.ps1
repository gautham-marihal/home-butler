# Opens a public HTTPS address for the web app (Telegram Mini Apps need HTTPS).
# Needs cloudflared: winget install --id Cloudflare.cloudflared
# Full steps and fixes: docs/tunnel.md
#
# 1. Start the backend (port 8000), then run this: .\scripts\tunnel.ps1
# 2. Copy the https://<random>.trycloudflare.com address it prints into PUBLIC_URL in .env
# 3. Restart the backend: the bot's "Open Pantrio" button now opens that address
#
# The address changes every time this runs. Anyone who has it can reach the web app's
# sign-in page; the admin API (/api, /docs) refuses everything that comes through it.

$port = if ($args.Count -gt 0) { $args[0] } else { 8000 }
cloudflared tunnel --url "http://localhost:$port"
