import asyncio
import hashlib
import html
import json
import logging
import mimetypes
import os
import re
import socket
import sys
import time
from pathlib import Path
from typing import Optional

import aiohttp
from aiohttp import web
from dotenv import load_dotenv
from telethon import TelegramClient, events
from telethon.extensions import html as tg_html
from telethon.sessions import MemorySession, SQLiteSession
from telethon.tl.functions.messages import SendMessageRequest
from telethon.tl.types import (
    DocumentAttributeFilename,
    InlineButtonTypeCopy,
    InlineButtonTypeUrl,
    KeyboardButton,
    KeyboardButtonRow,
    MessageMediaDocument,
    MessageMediaPhoto,
    ReplyInlineMarkup,
)

VERSION = "py-1.0.0"
START_TIME = time.monotonic()

BASE36_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
CODE_MASK = 0x2B4D6F8A % 2176782336

MEDIA_EXTENSIONS = (
    ".mp4",
    ".mkv",
    ".webm",
    ".avi",
    ".mov",
    ".mp3",
    ".m4a",
    ".flac",
    ".wav",
    ".ogg",
)

WELCOME_FILE = Path("welcome_msgs.json")


def setup_logging(dev: bool) -> logging.Logger:
    level = logging.DEBUG if dev else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        stream=sys.stdout,
    )
    logging.getLogger("telethon").setLevel(logging.INFO if dev else logging.WARNING)
    logging.getLogger("aiohttp.access").setLevel(logging.INFO if dev else logging.WARNING)
    return logging.getLogger("fsb")


def parse_bool(val: Optional[str], default: bool = False) -> bool:
    if val is None or val == "":
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def get_internal_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "localhost"


class Config:
    def __init__(self) -> None:
        if Path(".env").exists():
            load_dotenv(".env")
        elif Path("fsb.env").exists():
            load_dotenv("fsb.env")

        self.api_id = int(os.environ["API_ID"])
        self.api_hash = os.environ["API_HASH"]
        self.bot_token = os.environ["BOT_TOKEN"]
        self.log_channel = int(os.environ["LOG_CHANNEL"])

        self.dev = parse_bool(os.getenv("DEV"), False)
        self.port = int(os.getenv("PORT", "8080"))
        self.use_session_file = parse_bool(os.getenv("USE_SESSION_FILE"), True)

        host = os.getenv("HOST", "").strip().rstrip("/")
        if not host:
            render_url = os.getenv("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
            render_host = os.getenv("RENDER_EXTERNAL_HOSTNAME", "").strip()
            if render_url:
                host = render_url
            elif render_host:
                host = f"https://{render_host}"
            else:
                host = f"http://{get_internal_ip()}:{self.port}"
        self.host = host

        hash_len = int(os.getenv("HASH_LENGTH", "6"))
        if hash_len < 5:
            hash_len = 6
        elif hash_len > 32:
            hash_len = 32
        self.hash_length = hash_len

        allowed_raw = os.getenv("ALLOWED_USERS", "").strip()
        self.allowed_users: set[int] = set()
        if allowed_raw:
            for item in allowed_raw.split(","):
                item = item.strip()
                if item:
                    self.allowed_users.add(int(item))


def encode_message_id(msg_id: int) -> str:
    val = msg_id ^ CODE_MASK
    buf = ["0"] * 6
    for i in range(5, -1, -1):
        buf[i] = BASE36_CHARS[val % 36]
        val //= 36
    return "".join(buf)


def decode_message_id(code: str) -> int:
    code = code.strip().upper()
    if len(code) != 6:
        return 0
    val = 0
    for ch in code:
        idx = BASE36_CHARS.find(ch)
        if idx == -1:
            return 0
        val = val * 36 + idx
    return val ^ CODE_MASK


def format_uptime(seconds: int) -> str:
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    parts.append(f"{secs}s")
    return " ".join(parts)


def humanize_bytes(size: int) -> str:
    if size <= 0:
        return "Unknown"
    units = ["B", "KB", "MB", "GB", "TB"]
    val = float(size)
    for unit in units:
        if val < 1000.0 or unit == units[-1]:
            return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1000.0
    return f"{size} B"


def pack_file_hash(file_name: str, file_size: int, mime_type: str, file_id: int) -> str:
    raw = f"{file_name}{file_size}{mime_type}{file_id}".encode("utf-8")
    return hashlib.md5(raw).hexdigest()


class WelcomeStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.data: dict[str, int] = {}
        if self.path.exists():
            try:
                self.data = json.loads(self.path.read_text(encoding="utf-8"))
            except Exception:
                self.data = {}

    def get(self, chat_id: int) -> int:
        return int(self.data.get(str(chat_id), 0))

    def set(self, chat_id: int, msg_id: int) -> None:
        self.data[str(chat_id)] = msg_id
        try:
            self.path.write_text(json.dumps(self.data), encoding="utf-8")
        except Exception:
            pass


def make_session(name: str, use_file: bool):
    if use_file:
        Path("sessions").mkdir(parents=True, exist_ok=True)
        return SQLiteSession(f"sessions/{name}")
    return MemorySession()


def extract_media_info(message) -> Optional[dict]:
    if not message or not message.media:
        return None

    if isinstance(message.media, MessageMediaDocument) and message.document:
        doc = message.document
        file_name = ""
        for attr in doc.attributes:
            if isinstance(attr, DocumentAttributeFilename):
                file_name = attr.file_name
                break
        return {
            "media": message.media,
            "file_size": doc.size,
            "file_name": file_name,
            "mime_type": doc.mime_type or "application/octet-stream",
            "file_id": doc.id,
            "is_photo": False,
        }

    if isinstance(message.media, MessageMediaPhoto) and message.photo:
        photo = message.photo
        return {
            "media": message.media,
            "file_size": 0,
            "file_name": f"photo_{photo.id}.jpg",
            "mime_type": "image/jpeg",
            "file_id": photo.id,
            "is_photo": True,
        }

    return None


def parse_range_header(range_header: str, file_size: int) -> tuple[int, int]:
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header.strip())
    if not match:
        raise ValueError("Invalid Range header")
    start_s, end_s = match.groups()
    if not start_s and not end_s:
        raise ValueError("Empty Range header")

    if not start_s:
        suffix = int(end_s)
        if suffix <= 0:
            raise ValueError("Invalid suffix range")
        start = max(0, file_size - suffix)
        end = file_size - 1
    else:
        start = int(start_s)
        end = int(end_s) if end_s else file_size - 1

    if start < 0 or end >= file_size or start > end:
        raise ValueError("Range not satisfiable")
    return start, end


class FileStreamBot:
    def __init__(self, cfg: Config, log: logging.Logger) -> None:
        self.cfg = cfg
        self.log = log
        self.welcome_store = WelcomeStore(WELCOME_FILE)
        self.main_client = TelegramClient(
            make_session("main", cfg.use_session_file),
            cfg.api_id,
            cfg.api_hash,
        )
        self._file_cache: dict[int, dict] = {}
        self._register_handlers()

    def _is_allowed(self, chat_id: int) -> bool:
        return not self.cfg.allowed_users or chat_id in self.cfg.allowed_users

    async def _send_welcome(self, event) -> None:
        chat_id = event.chat_id
        sender = await event.get_sender()
        first_name = getattr(sender, "first_name", None) or "OPERATOR"

        welcome_html = (
            '<a href="https://media.tenor.com/wSlgxeeIIB4AAAA1/rei-da-aura-mais-ego.webp">&#8204;</a>'
            f"💀 <b>OPERATOR:</b> <code>{html.escape(first_name)}</code>\n\n"
            "⚡ <b>High-Speed File Streaming & Link Engine</b>\n\n"
            "  🚀 <b>Fast Downloads:</b> Multi-threaded direct streams\n"
            "  🎬 <b>Web Streaming:</b> Online player (VLC / MX Player)\n"
            "  📥 <b>Resume Support:</b> Compatible with IDM, ADM & curl\n"
            "  📦 <b>File Limit:</b> Up to 2 GB per file\n\n"
            "📤 <b>Send or forward any file below to generate a link.</b>"
        )

        msg = None
        try:
            text, entities = tg_html.parse(welcome_html)
            peer = await self.main_client.get_input_entity(chat_id)
            updates = await self.main_client(
                SendMessageRequest(
                    peer=peer,
                    message=text,
                    entities=entities,
                    invert_media=True,
                    reply_to_msg_id=event.message.id if event.message else None,
                )
            )
            for upd in getattr(updates, "updates", []):
                if hasattr(upd, "id"):
                    self.welcome_store.set(chat_id, upd.id)
                    return
                if hasattr(upd, "message") and getattr(upd.message, "id", None):
                    self.welcome_store.set(chat_id, upd.message.id)
                    return
        except Exception as exc:
            self.log.warning("SendMessageRequest invert_media fallback: %s", exc)
            msg = await event.reply(welcome_html, parse_mode="html", link_preview=True)

        if msg and msg.id:
            self.welcome_store.set(chat_id, msg.id)

    def _register_handlers(self) -> None:
        @self.main_client.on(events.NewMessage(pattern=r"^/start(?:@\w+)?$"))
        async def start_handler(event):
            if not event.is_private:
                return
            if not self._is_allowed(event.chat_id):
                await event.reply("⛔ ACCESS DENIED // Unauthorized Operator.")
                raise events.StopPropagation
            await self._send_welcome(event)
            raise events.StopPropagation

        @self.main_client.on(events.NewMessage(pattern=r"^/clear(?:@\w+)?$"))
        async def clear_handler(event):
            if not event.is_private:
                return
            if not self._is_allowed(event.chat_id):
                await event.reply("⛔ ACCESS DENIED // Unauthorized Operator.")
                raise events.StopPropagation

            chat_id = event.chat_id
            current_id = event.message.id
            welcome_id = self.welcome_store.get(chat_id)

            min_id = current_id - 250
            if welcome_id > 0 and welcome_id < min_id:
                min_id = welcome_id
            if min_id < 1:
                min_id = 1

            ids_to_delete = [
                msg_id
                for msg_id in range(current_id, min_id - 1, -1)
                if not (welcome_id > 0 and msg_id == welcome_id)
            ]

            for i in range(0, len(ids_to_delete), 100):
                chunk = ids_to_delete[i : i + 100]
                try:
                    await self.main_client.delete_messages(chat_id, chunk, revoke=True)
                except Exception as exc:
                    self.log.warning("delete_messages chunk error: %s", exc)

            if welcome_id == 0:
                await self._send_welcome(event)
            raise events.StopPropagation

        @self.main_client.on(events.NewMessage)
        async def file_handler(event):
            if not event.is_private:
                return
            if not self._is_allowed(event.chat_id):
                await event.reply("⛔ ACCESS DENIED // Unauthorized Operator.")
                return

            raw_text = (event.raw_text or "").strip()
            if raw_text.startswith("/"):
                return

            if not isinstance(event.message.media, (MessageMediaDocument, MessageMediaPhoto)):
                await event.reply(
                    "⚠️ <b>NO FILE DETECTED</b>\n\n"
                    "Please send or forward a <b>document, video, audio, or file</b> to generate a fast direct link!",
                    parse_mode="html",
                    link_preview=False,
                )
                return

            try:
                forwarded = await self.main_client.forward_messages(
                    self.cfg.log_channel,
                    event.message,
                )
            except Exception as exc:
                self.log.error("Forward to log channel failed: %s", exc)
                await event.reply(f"❌ Storage Error: {exc}")
                return

            info = extract_media_info(forwarded)
            if not info:
                await event.reply("❌ Media extraction error: unsupported media")
                return

            message_id = forwarded.id
            code = encode_message_id(message_id)
            download_link = f"{self.cfg.host}/telegram/{code}/dl"
            stream_link = f"{self.cfg.host}/telegram/{code}/stream"

            file_name = info["file_name"] or f"file_{message_id}"
            size_str = humanize_bytes(info["file_size"])
            mime_type = info["mime_type"]
            lower_name = file_name.lower()

            is_media = (
                "video" in mime_type
                or "audio" in mime_type
                or "pdf" in mime_type
                or lower_name.endswith(MEDIA_EXTENSIONS)
            )

            if is_media:
                response_text = (
                    "⚡ <b>FILE DEPLOYED SUCCESSFULLY</b>\n\n"
                    f"  📁 <b>Name:</b> <code>{html.escape(file_name)}</code>\n"
                    f"  📦 <b>Size:</b> <code>{size_str}</code>\n\n"
                    f'🚀 <b>Download:</b> <a href="{download_link}">Click to Start Download</a>\n'
                    f'🎬 <b>Stream:</b> <a href="{stream_link}">Click to Stream Online</a>\n\n'
                    "💡 <i>Tap buttons below to stream or copy link:</i>"
                )
                first_row = KeyboardButtonRow(
                    buttons=[
                        KeyboardButton(text="🎬 Stream Online", type=InlineButtonTypeUrl(url=stream_link)),
                        KeyboardButton(text="📥 Start Download", type=InlineButtonTypeUrl(url=download_link)),
                    ]
                )
            else:
                response_text = (
                    "⚡ <b>FILE DEPLOYED SUCCESSFULLY</b>\n\n"
                    f"  📁 <b>Name:</b> <code>{html.escape(file_name)}</code>\n"
                    f"  📦 <b>Size:</b> <code>{size_str}</code>\n\n"
                    f'🚀 <b>Download:</b> <a href="{download_link}">Click to Start Download</a>\n\n'
                    "💡 <i>Tap buttons below to start download or copy link:</i>"
                )
                first_row = KeyboardButtonRow(
                    buttons=[
                        KeyboardButton(text="📥 Start Download", type=InlineButtonTypeUrl(url=download_link)),
                    ]
                )

            copy_row = KeyboardButtonRow(
                buttons=[
                    KeyboardButton(
                        text="📋 Copy Download Link",
                        type=InlineButtonTypeCopy(copy_text=download_link),
                    )
                ]
            )
            markup = ReplyInlineMarkup(rows=[first_row, copy_row])

            await event.reply(
                response_text,
                parse_mode="html",
                buttons=markup,
                link_preview=False,
            )

    async def _get_file_info(self, message_id: int) -> dict:
        cached = self._file_cache.get(message_id)
        if cached:
            return cached

        msg = await self.main_client.get_messages(self.cfg.log_channel, ids=message_id)
        if not msg:
            raise FileNotFoundError("this file was deleted")

        info = extract_media_info(msg)
        if not info:
            raise ValueError("message has no downloadable media")

        if len(self._file_cache) > 2048:
            self._file_cache.clear()
        self._file_cache[message_id] = info
        return info

    async def handle_root(self, request: web.Request) -> web.Response:
        uptime = format_uptime(int(time.monotonic() - START_TIME))
        return web.json_response(
            {
                "message": "Server is running.",
                "ok": True,
                "uptime": uptime,
                "version": VERSION,
            }
        )

    async def handle_stream(self, request: web.Request) -> web.StreamResponse:
        param = request.match_info["messageID"]
        message_id = decode_message_id(param) if len(param) == 6 else 0
        if message_id == 0:
            try:
                message_id = int(param)
            except ValueError:
                return web.Response(status=400, text="invalid message id")

        try:
            file_info = await self._get_file_info(message_id)
        except Exception as exc:
            return web.Response(status=400, text=str(exc))

        auth_hash = request.query.get("hash", "")
        if auth_hash:
            expected = pack_file_hash(
                file_info["file_name"],
                file_info["file_size"],
                file_info["mime_type"],
                file_info["file_id"],
            )
            if auth_hash != expected[: self.cfg.hash_length]:
                return web.Response(status=400, text="invalid hash")

        safe_name = (file_info["file_name"] or f"file_{message_id}").replace('"', "_")

        if file_info["is_photo"] or file_info["file_size"] == 0:
            headers = {"Content-Disposition": f'inline; filename="{safe_name}"'}
            if request.method == "HEAD":
                return web.Response(status=200, headers=headers, content_type=file_info["mime_type"])
            data = await self.main_client.download_media(file_info["media"], file=bytes)
            return web.Response(
                status=200,
                body=data,
                headers=headers,
                content_type=file_info["mime_type"],
            )

        file_size = file_info["file_size"]
        range_header = request.headers.get("Range")
        headers = {"Accept-Ranges": "bytes"}

        if not range_header:
            start, end = 0, file_size - 1
            status = 200
        else:
            try:
                start, end = parse_range_header(range_header, file_size)
            except ValueError as exc:
                return web.Response(status=416, text=str(exc))
            status = 206
            headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"

        content_length = end - start + 1
        mime_type = file_info["mime_type"]
        if not mime_type or mime_type == "application/octet-stream":
            guessed, _ = mimetypes.guess_type(safe_name)
            if guessed:
                mime_type = guessed
        if not mime_type:
            mime_type = "application/octet-stream"

        clean_path = request.path.rstrip("/")
        is_download = (
            request.query.get("d") == "true"
            or request.query.get("dl") == "true"
            or clean_path.endswith("/dl")
            or clean_path.endswith("/dl=true")
            or clean_path.endswith("/download")
        )
        disposition = "attachment" if is_download else "inline"

        headers["Content-Type"] = mime_type
        headers["Content-Length"] = str(content_length)
        headers["Content-Disposition"] = f'{disposition}; filename="{safe_name}"'

        if request.method == "HEAD":
            return web.Response(status=status, headers=headers)

        response = web.StreamResponse(status=status, headers=headers)
        await response.prepare(request)

        chunk_size = 64 * 1024 if content_length < 512 * 1024 else 512 * 1024
        remaining = content_length
        try:
            async for chunk in self.main_client.iter_download(
                file_info["media"],
                offset=start,
                limit=content_length,
                request_size=chunk_size,
            ):
                if remaining <= 0:
                    break
                if len(chunk) > remaining:
                    chunk = chunk[:remaining]
                await response.write(chunk)
                remaining -= len(chunk)
            await response.write_eof()
        except (asyncio.CancelledError, ConnectionResetError, BrokenPipeError):
            pass
        except Exception as exc:
            self.log.error("Stream error for msg %s: %s", message_id, exc)

        return response

    async def _keep_alive_loop(self) -> None:
        url = f"{self.cfg.host}/"
        timeout = aiohttp.ClientTimeout(total=10)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            while True:
                await asyncio.sleep(600)
                try:
                    async with session.get(url) as resp:
                        self.log.debug("Keep-alive ping %s -> %s", url, resp.status)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self.log.debug("Keep-alive ping failed: %s", exc)

    async def start(self) -> None:
        await self.main_client.start(bot_token=self.cfg.bot_token)
        me = await self.main_client.get_me()
        self.log.info("Main bot started: @%s", me.username)

        app = web.Application()
        app.router.add_get("/", self.handle_root)
        for path in (
            "/stream/{messageID}",
            "/telegram/{messageID}",
            "/telegram/{messageID}/stream",
            "/telegram/{messageID}/dl",
            "/telegram/{messageID}/dl=true",
            "/telegram/{messageID}/download",
        ):
            app.router.add_get(path, self.handle_stream)

        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "0.0.0.0", self.cfg.port)
        await site.start()
        self.log.info("HTTP server listening on port %d (%s)", self.cfg.port, self.cfg.host)

        keep_alive_task = None
        if os.getenv("RENDER_EXTERNAL_URL") or os.getenv("RENDER_EXTERNAL_HOSTNAME") or os.getenv("HOST"):
            keep_alive_task = asyncio.create_task(self._keep_alive_loop())

        try:
            await self.main_client.run_until_disconnected()
        finally:
            if keep_alive_task:
                keep_alive_task.cancel()
                await asyncio.gather(keep_alive_task, return_exceptions=True)
            await runner.cleanup()
            if self.main_client.is_connected():
                await self.main_client.disconnect()


async def main() -> None:
    cfg = Config()
    log = setup_logging(cfg.dev)
    bot = FileStreamBot(cfg, log)
    await bot.start()


if __name__ == "__main__":
    asyncio.run(main())
