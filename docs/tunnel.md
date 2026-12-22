# Running Pantrio with a tunnel (Windows)

Telegram opens the web app (the **Open Pantrio** button) only from an `https://` address. A Cloudflare quick tunnel gives your PC a temporary `https://….trycloudflare.com` address that leads to the backend on port 8000.

- The address stays the same while the tunnel runs.
- **Every new start of the tunnel gives a new address.** Each time, put it in `.env` and restart the backend (steps 3–4).

## First time only

1. Install cloudflared, then close and reopen PowerShell:
   ```powershell
   winget install --id Cloudflare.cloudflared
   cloudflared --version
   ```
2. Build the web app. Do this again whenever the frontend code changes:
   ```powershell
   cd D:\Programming\home-butler\frontend
   npm ci
   npm run build
   ```
3. Bring the database up to date. Do this again after pulling new code:
   ```powershell
   cd D:\Programming\home-butler\backend
   .\.venv\Scripts\alembic.exe upgrade head
   ```

## Every time

Use two PowerShell windows and keep both open while you use Pantrio.

**1. Window 1: start the backend**
```powershell
cd D:\Programming\home-butler\backend
.\.venv\Scripts\home-butler.exe
```
Wait for the line `Telegram bot @PantrioButlerBot is polling`.

**2. Window 2: start the tunnel**
```powershell
cd D:\Programming\home-butler
.\scripts\tunnel.ps1
```
In the box it prints, find the address that looks like `https://some-random-words.trycloudflare.com`. That is today's link.

**3. Put the link in `.env`**

Open `D:\Programming\home-butler\.env` in an editor. Change the `PUBLIC_URL` line to the new link, with nothing after `.com`:
```
PUBLIC_URL=https://some-random-words.trycloudflare.com
```
Save the file.

**4. Restart the backend**

In Window 1, press `Ctrl+C`, then run `.\.venv\Scripts\home-butler.exe` again. The bot's **Open Pantrio** button now points to the new link.

**5. Check it works**
- In a browser, open `https://some-random-words.trycloudflare.com/health`. It should show `{"status":"ok",…}`.
- In Telegram, close and reopen the chat with Pantrio, then tap **Open Pantrio**.

## Using it

| Where | How |
|---|---|
| Telegram, on the phone or the PC | Tap the **Open Pantrio** button next to the message box. It signs you in by itself. |
| Any browser | Open `https://<today's link>/app/`, tap **Log in with Telegram**, then tap **Log in on the web** in the bot. |
| This PC | `http://localhost:8000/app/` works without the tunnel. |
| Connecting Swiggy | Use this PC (`http://localhost:8000/app/`, or `/swiggy` in the bot and open its button here). For now Swiggy finishes its login only on the computer that runs Pantrio. |

## Stopping

Press `Ctrl+C` in both windows. When the tunnel stops, its link stops working, and the next start gives a new one (go through steps 1–5 again).

## When something is wrong

| What you see | What to do |
|---|---|
| `cloudflared is not recognized` | Reopen PowerShell after installing it, or install it again (first-time step 1). |
| The backend stops at once with an error about port 8000 | Another backend is already running. Close it, or use that one. |
| `Conflict: terminated by other getUpdates request` in the backend window | Two backends are running with the same bot. Close one. |
| **Open Pantrio** opens an old link, or a page that does not load | `PUBLIC_URL` still holds the old link, or the backend was not restarted after changing it (steps 3–4). |
| Cloudflare error page (502, 1033) on the link | The backend is not running. Start it in Window 1. |
| The page loads, but changes you made are missing | Build the web app again (first-time step 2). |
| `/docs` or `/api/…` gives 404 through the link | On purpose: the admin API answers only on this PC (`http://localhost:8000/docs`). |

## Safety

- Anyone who has the link can see the sign-in page. Only people in your household can sign in, but don't post the link publicly.
- The admin API (`/api`, `/docs`) refuses everything that comes through the tunnel.
- The link stops working when you stop the tunnel.

For a link that never changes, use a named Cloudflare tunnel (it needs your own domain on Cloudflare) or the AWS deployment planned for phase 7.
