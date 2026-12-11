<p align="center">
  <img src="assets/render.svg" alt="Render" width="110">
</p>

<h1 align="center">Telegram File Stream Bot</h1>

<p align="center">
  <b>High-Speed Telegram File-to-Link &amp; Streaming Server</b><br>
  Forward or send any Telegram file to generate instant direct download &amp; online streaming links with HTTP <code>Range</code> support — powered by <code>telethon</code> &amp; <code>aiohttp</code>.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.10%2B-blue?logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/MTProto-Telethon-0088CC?logo=telegram&logoColor=white" alt="Telethon">
  <img src="https://img.shields.io/badge/HTTP-aiohttp-2C5BB4" alt="aiohttp">
  <img src="https://img.shields.io/badge/Deploy-Render%20Blueprint-46E3B7?logo=render&logoColor=white" alt="Render">
</p>

---

## ⚡ One-Tap Deploy on Render

<p align="center">
  <a href="https://render.com/deploy?repo=https://github.com/sumitvoid/file2link-Bot">
    <img src="https://render.com/images/deploy-to-render-button.svg" alt="Deploy to Render">
  </a>
</p>

Render reads [`render.yaml`](./render.yaml) automatically and prompts you for the required environment variables during setup.

---

## ✨ Features & Commands

| Command / Action | Description |
| :--- | :--- |
| **`/start`** | Displays the operator welcome card and records it for `/clear`. |
| **`/clear`** | Deletes up to 250 recent chat messages while keeping the welcome card intact. |
| **Send / Forward File** | Stores the file in `LOG_CHANNEL` and replies with **Stream Online**, **Start Download**, and **Copy Download Link** buttons. |

### Streaming Endpoints

| Endpoint | Behavior |
| :--- | :--- |
| `GET /` | Health check JSON (`ok`, `uptime`, `version`). |
| `GET /telegram/{id}/stream` | Inline playback with HTTP `Range` (`206 Partial Content`) support for VLC / MX Player / browsers. |
| `GET /telegram/{id}/dl` | Direct file download (`Content-Disposition: attachment`) with resume support for IDM / ADM / `curl`. |

---

## ⚙️ Environment Variables

| Variable | Required | Description |
| :--- | :---: | :--- |
| `API_ID` | Yes | Telegram API ID from [my.telegram.org](https://my.telegram.org) |
| `API_HASH` | Yes | Telegram API Hash from [my.telegram.org](https://my.telegram.org) |
| `BOT_TOKEN` | Yes | Bot token from [@BotFather](https://t.me/BotFather) |
| `LOG_CHANNEL` | Yes | Private channel ID (e.g. `-1001234567890`) where the bot is admin |

---

## 📁 Project Structure

```text
├── assets/
│   └── render.svg      # Render logo
├── bot.py              # Telegram bot + aiohttp streaming server
├── requirements.txt    # Python dependencies
├── render.yaml         # One-tap Render Blueprint config
└── .env                # Local environment variables (gitignored)
```
