#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
INSANE Bot v13.0 - Render-ready + Pause/Resume/Stop
- Remove leading numbers from questions (no double numbering)
- Proper Hindi support
- Auto-batch polls
- Poll generation can be PAUSED, RESUMED, or STOPPED mid-way
- Token read from BOT_TOKEN environment variable (never hardcoded)
- Built-in health-check HTTP server so this works as a Render Web Service
  (Render's free tier requires something bound to $PORT; a plain
  "background worker" needs a paid plan, so this is the standard
  workaround for running a polling Telegram bot for free on Render).
"""

import os
import sys
import re
import json
import asyncio
import tempfile
import shutil
import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Dict, Optional

from telegram import Update, Poll
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    filters,
    ContextTypes,
)

# ----------------------------------------------------------------------
# Config
# ----------------------------------------------------------------------

BOT_TOKEN = os.environ.get("BOT_TOKEN")
PORT = int(os.environ.get("PORT", 10000))

POLL_DELAY = 2.0
MAX_POLLS_PER_BATCH = 20
MAX_QUESTION_LENGTH = 300
MAX_OPTION_LENGTH = 100

# How long each pause re-check wait is, so /stop can interrupt a paused
# session too (instead of blocking forever on the pause event).
PAUSE_POLL_INTERVAL = 0.5

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


# ----------------------------------------------------------------------
# Health-check server (for Render Web Service port binding)
# ----------------------------------------------------------------------

class _HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"Bot is running")

    def log_message(self, format, *args):
        pass  # silence default per-request logging


def start_health_server():
    server = HTTPServer(("0.0.0.0", PORT), _HealthHandler)
    logger.info(f"Health-check server listening on port {PORT}")
    server.serve_forever()


# ----------------------------------------------------------------------
# HTML -> quiz data extraction (unchanged from v12)
# ----------------------------------------------------------------------

def extract_data_from_html(html_content):
    patterns = [
        r'const\s+DATA\s*=\s*({.*?});',
        r'var\s+DATA\s*=\s*({.*?});',
        r'let\s+DATA\s*=\s*({.*?});',
        r'DATA\s*=\s*({.*?});',
    ]
    for pattern in patterns:
        match = re.search(pattern, html_content, re.DOTALL)
        if match:
            data_str = match.group(1)
            data_str = re.sub(r',(\s*[}\]])', r'\1', data_str)
            try:
                return json.loads(data_str)
            except json.JSONDecodeError:
                continue
    return None


def clean_question_text(text):
    """Remove leading numbers like '18.', 'Q18.', '19)' from question text"""
    if not text:
        return ""
    cleaned = re.sub(r'^\s*(?:Q?\d+[\.\)\]:\-\s]+)+\s*', '', text)
    return cleaned.strip()


def sanitize_text(text, max_len):
    if not text:
        return ""
    text = text.replace('\ufeff', '')
    text = ''.join(c for c in text if c == '\n' or c == '\t' or ord(c) >= 32)
    if len(text) > max_len:
        text = text[:max_len - 3] + "..."
    return text


def build_questions_html(questions):
    keys = ['A', 'B', 'C', 'D', 'E', 'F']
    html_parts = []
    for i, q in enumerate(questions):
        q_num = i + 1
        q_text = clean_question_text(q.get("text", ""))
        options = q.get("options", [])
        correct_idx = q.get("correct", 0)
        correct_letter = keys[correct_idx] if correct_idx < len(keys) else "?"
        correct_text = options[correct_idx] if correct_idx < len(options) else ""

        opts_html = ""
        for j, opt in enumerate(options):
            marker = keys[j] if j < len(keys) else str(j)
            is_correct = " [CORRECT]" if j == correct_idx else ""
            opts_html += '<div class="opt">(' + marker + ') ' + opt + '<b>' + is_correct + '</b></div>\n'

        q_html = (
            '<div class="question">\n'
            '  <div class="qnum">Question ' + str(q_num) + '</div>\n'
            '  <div class="qtext">' + q_text + '</div>\n'
            '  <div class="options">\n' + opts_html + '  </div>\n'
            '  <div class="answer">Correct Answer: (' + correct_letter + ') ' + correct_text + '</div>\n'
            '</div>\n'
        )
        html_parts.append(q_html)
    return '\n'.join(html_parts)


def create_pdf_html(data):
    title = data.get("title", "Quiz Results")
    questions = data.get("questions", [])
    pos = data.get("pos", 1)
    neg = data.get("neg", 0)

    questions_html = build_questions_html(questions)

    html_doc = (
        '<!DOCTYPE html>\n<html>\n<head>\n<meta charset="UTF-8">\n'
        '<title>' + title + '</title>\n'
        '<style>\n'
        '@page { size: A4; margin: 15mm; }\n'
        'body { font-family: "Segoe UI", "Noto Sans Devanagari", Arial, sans-serif; font-size: 11pt; line-height: 1.6; color: #1a1a3e; background: #fff; padding: 20px; }\n'
        '.header { text-align: center; border-bottom: 3px solid #7c6af7; padding-bottom: 15px; margin-bottom: 25px; }\n'
        '.header h1 { font-size: 16pt; font-weight: bold; color: #1a1a3e; margin: 0; }\n'
        '.header .subtitle { font-size: 10pt; color: #6060a0; margin-top: 5px; }\n'
        '.question { margin-bottom: 20px; border-left: 4px solid #7c6af7; padding-left: 12px; page-break-inside: avoid; }\n'
        '.qnum { font-weight: bold; font-size: 11pt; color: #7c6af7; margin-bottom: 5px; }\n'
        '.qtext { font-weight: bold; font-size: 11pt; margin-bottom: 8px; }\n'
        '.options { margin-left: 15px; margin-bottom: 8px; }\n'
        '.opt { font-size: 10pt; color: #333; margin-bottom: 3px; padding: 2px 0; }\n'
        '.answer { font-weight: bold; color: #16a34a; font-size: 10pt; background: #f0fdf4; padding: 5px 10px; border-radius: 5px; display: inline-block; border: 1px solid #bbf7d0; }\n'
        '.footer { text-align: center; margin-top: 30px; font-size: 9pt; color: #9090b0; border-top: 1px solid #ddd; padding-top: 10px; }\n'
        '</style>\n</head>\n<body>\n'
        '<div class="header">\n'
        '  <h1>' + title + '</h1>\n'
        '  <div class="subtitle">Total Questions: ' + str(len(questions)) + ' | Marking: +' + str(pos) + ', -' + str(neg) + '</div>\n'
        '</div>\n\n' + questions_html + '\n\n'
        '<div class="footer">Generated by INSANE Bot v13.0</div>\n'
        '</body>\n</html>'
    )
    return html_doc


# ----------------------------------------------------------------------
# Poll session state (pause / resume / stop)
# ----------------------------------------------------------------------

class PollSession:
    """Tracks one chat's in-progress poll-sending job so it can be
    paused, resumed, or stopped from separate command handlers."""

    def __init__(self, chat_id: int, questions: list):
        self.chat_id = chat_id
        self.questions = questions
        self.total = len(questions)
        self.current_index = 0  # next question index to send
        self.created = 0
        self.failed = 0
        self.pause_event = asyncio.Event()
        self.pause_event.set()  # start unpaused
        self.stop_flag = False
        self.task: Optional[asyncio.Task] = None
        self.status_msg = None  # telegram Message to keep editing


# chat_id -> PollSession
ACTIVE_SESSIONS: Dict[int, PollSession] = {}


async def _send_one_poll(context: ContextTypes.DEFAULT_TYPE, session: PollSession, idx: int) -> bool:
    """Send a single poll for questions[idx]. Returns True on success."""
    q = session.questions[idx]

    raw_text = q.get("text", "")
    q_text = clean_question_text(raw_text)
    q_text = sanitize_text(q_text, MAX_QUESTION_LENGTH)

    options = q.get("options", [])
    correct_idx = q.get("correct", 0)

    trimmed_options = [sanitize_text(opt, MAX_OPTION_LENGTH) for opt in options]

    if len(trimmed_options) > 10:
        trimmed_options = trimmed_options[:10]
        if correct_idx >= 10:
            correct_idx = 0

    if not trimmed_options:
        return False

    try:
        await context.bot.send_poll(
            chat_id=session.chat_id,
            question="Q" + str(idx + 1) + ": " + q_text,
            options=trimmed_options,
            type=Poll.QUIZ,
            correct_option_id=min(correct_idx, len(trimmed_options) - 1),
            is_anonymous=True,
            explanation="Correct: Option " + str(correct_idx + 1),
        )
        return True
    except Exception as e:
        logger.error("Poll Q%d failed: %s", idx + 1, e)
        return False


async def run_poll_session(context: ContextTypes.DEFAULT_TYPE, session: PollSession):
    """The actual poll-sending loop. Cooperatively checks pause/stop flags
    between every poll so it can be controlled from other command handlers
    while it's running."""
    try:
        while session.current_index < session.total:
            # Cooperative pause: waits here until /resume sets the event,
            # but wakes up periodically so /stop can interrupt it too.
            while not session.pause_event.is_set():
                if session.stop_flag:
                    break
                try:
                    await asyncio.wait_for(session.pause_event.wait(), timeout=PAUSE_POLL_INTERVAL)
                except asyncio.TimeoutError:
                    pass

            if session.stop_flag:
                break

            idx = session.current_index
            ok = await _send_one_poll(context, session, idx)
            if ok:
                session.created += 1
            else:
                session.failed += 1

            session.current_index = idx + 1

            if session.status_msg and (session.current_index % 5 == 0 or session.current_index == session.total):
                try:
                    await session.status_msg.edit_text(
                        "Creating polls... " + str(session.current_index) + "/" + str(session.total) + " done\n"
                        "Commands: /pause /resume /stop"
                    )
                except Exception:
                    pass

            await asyncio.sleep(POLL_DELAY)

        # Loop finished - either completed all, or stop_flag was set.
        if session.stop_flag:
            final_msg = (
                "⏹ Stopped.\n\n"
                "Progress: " + str(session.current_index) + "/" + str(session.total) + "\n"
                "Created: " + str(session.created) + " | Failed: " + str(session.failed) + "\n\n"
                "Type /resume to continue from where you left off, or /poll to start a fresh batch."
            )
        else:
            final_msg = (
                "✅ Poll Creation Complete!\n\n"
                "Total: " + str(session.total) + "\n"
                "Created: " + str(session.created) + "\n"
                "Failed: " + str(session.failed) + "\n\n"
                "Clean numbering - no duplicates!"
            )

        if session.status_msg:
            try:
                await session.status_msg.edit_text(final_msg)
            except Exception:
                pass

    except asyncio.CancelledError:
        raise
    except Exception as e:
        logger.error("Poll session crashed: %s", e)
        if session.status_msg:
            try:
                await session.status_msg.edit_text(f"❌ Poll session error: {e}")
            except Exception:
                pass


# ----------------------------------------------------------------------
# Commands
# ----------------------------------------------------------------------

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "[INSANE] Bot v13.0\n\n"
        "Send me a quiz .html file!\n\n"
        "Features:\n"
        "- Clean question numbers (no double numbering)\n"
        "- Proper Hindi text\n"
        "- Auto-batch polls\n"
        "- Pause / Resume / Stop poll generation anytime\n\n"
        "Commands:\n"
        "/start - Start\n"
        "/help - Help\n"
        "/status - Check health\n"
        "/poll - Create ALL polls\n"
        "/pause - Pause an in-progress poll batch\n"
        "/resume - Resume a paused or stopped batch\n"
        "/stop - Stop the current poll batch"
    )


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "How to use:\n\n"
        "1. Send .html quiz file\n"
        "2. Bot auto-creates PDF\n"
        "3. Type /poll to create ALL polls\n"
        "4. While polls are being sent:\n"
        "   /pause  - pause mid-way\n"
        "   /resume - continue from where you paused/stopped\n"
        "   /stop   - stop the batch (progress is remembered)\n\n"
        "No double question numbers!\n"
        "Clean Q1, Q2, Q3 format."
    )


async def status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = ACTIVE_SESSIONS.get(update.effective_chat.id)
    session_line = "No active poll batch."
    if session:
        state = "running"
        if session.stop_flag:
            state = "stopped"
        elif not session.pause_event.is_set():
            state = "paused"
        elif session.task and session.task.done():
            state = "finished"
        session_line = (
            f"Poll batch: {state} ({session.current_index}/{session.total} done)"
        )

    await update.message.reply_text(
        "Bot Status v13.0\n\n"
        "Bot: Online\n"
        "Poll Delay: " + str(POLL_DELAY) + "s\n"
        "Batch Size: " + str(MAX_POLLS_PER_BATCH) + "\n"
        "Auto-batch: Enabled\n"
        "Clean Numbers: Fixed\n\n"
        + session_line + "\n\n"
        "Ready!"
    )


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    document = update.message.document
    file_name = document.file_name or ""
    mime_type = document.mime_type or ""

    is_html = file_name.lower().endswith((".html", ".htm")) or "html" in mime_type

    if not is_html:
        await update.message.reply_text("Please send a valid .html or .htm file!")
        return

    msg = await update.message.reply_text("Processing HTML file... Please wait!")

    temp_dir = tempfile.mkdtemp(prefix="insane_bot_")
    html_path = os.path.join(temp_dir, "input.html")
    pdf_path = os.path.join(temp_dir, "output.pdf")
    extracted_html_path = os.path.join(temp_dir, "extracted.html")

    try:
        file = await context.bot.get_file(document.file_id)
        await file.download_to_drive(html_path)

        with open(html_path, "r", encoding="utf-8") as f:
            html_content = f.read()

        data = extract_data_from_html(html_content)

        if data:
            context.user_data["quiz_data"] = data
            context.user_data["has_quiz"] = True

        if not data:
            await msg.edit_text("Could not extract quiz data from HTML!")
            return

        # New file uploaded -> any previous poll session for this chat is stale.
        old_session = ACTIVE_SESSIONS.get(update.effective_chat.id)
        if old_session and old_session.task and not old_session.task.done():
            old_session.stop_flag = True
            old_session.pause_event.set()
        ACTIVE_SESSIONS.pop(update.effective_chat.id, None)

        extracted_html = create_pdf_html(data)
        with open(extracted_html_path, "w", encoding="utf-8") as f:
            f.write(extracted_html)

        try:
            from weasyprint import HTML
            HTML(extracted_html_path).write_pdf(pdf_path)
        except ImportError:
            try:
                from xhtml2pdf import pisa
                with open(extracted_html_path, "r", encoding="utf-8") as src:
                    with open(pdf_path, "wb") as dst:
                        pisa.CreatePDF(src.read(), dest=dst)
            except ImportError:
                await msg.edit_text("Error: No PDF converter!\npip install weasyprint")
                return

        q_count = len(data.get("questions", []))

        if os.path.exists(pdf_path) and os.path.getsize(pdf_path) > 1000:
            await msg.edit_text("PDF created! Sending...")

            with open(pdf_path, "rb") as f:
                await update.message.reply_document(
                    document=f,
                    filename=file_name.replace(".html", ".pdf").replace(".htm", ".pdf"),
                    caption="[INSANE] PDF with " + str(q_count) + " questions!",
                )

            batches = (q_count + MAX_POLLS_PER_BATCH - 1) // MAX_POLLS_PER_BATCH

            await update.message.reply_text(
                "PDF sent!\n\n"
                "Found " + str(q_count) + " questions.\n"
                "Type /poll to create ALL " + str(q_count) + " polls\n"
                "(" + str(batches) + " batches, auto-sent)\n\n"
                "You can /pause, /resume, or /stop anytime while it's running."
            )

            await msg.delete()
        else:
            await msg.edit_text("PDF creation failed!")

    except Exception as e:
        logger.error("Error: %s", e)
        await msg.edit_text("Error: " + str(e))
    finally:
        try:
            shutil.rmtree(temp_dir)
        except Exception:
            pass


async def poll_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id

    existing = ACTIVE_SESSIONS.get(chat_id)
    if existing and existing.task and not existing.task.done():
        await update.message.reply_text(
            "⚠️ Ek poll batch pehle se chal raha hai "
            f"({existing.current_index}/{existing.total}).\n"
            "Pehle /stop karo, ya /pause use karo."
        )
        return

    if not context.user_data.get("has_quiz"):
        await update.message.reply_text("No quiz data! Send HTML file first.")
        return

    data = context.user_data["quiz_data"]
    all_questions = data.get("questions", [])

    if not all_questions:
        await update.message.reply_text("No questions found!")
        return

    total = len(all_questions)
    batches = (total + MAX_POLLS_PER_BATCH - 1) // MAX_POLLS_PER_BATCH

    chat_type = update.effective_chat.type
    if chat_type in ["group", "supergroup"]:
        await update.message.reply_text(
            "WARNING: Group chat!\n"
            "Sending " + str(total) + " polls will flood the group.\n"
            "Type /pollconfirm to proceed."
        )
        context.user_data["awaiting_poll_confirm"] = True
        return

    status_msg = await update.message.reply_text(
        "Starting poll creation...\n"
        "Total: " + str(total) + " questions\n"
        "Batches: " + str(batches) + "\n"
        "Delay: " + str(int(POLL_DELAY)) + "s\n\n"
        "Commands: /pause /resume /stop"
    )

    session = PollSession(chat_id, all_questions)
    session.status_msg = status_msg
    session.task = asyncio.create_task(run_poll_session(context, session))
    ACTIVE_SESSIONS[chat_id] = session


async def pause_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = ACTIVE_SESSIONS.get(update.effective_chat.id)
    if not session or not session.task or session.task.done():
        await update.message.reply_text("⚠️ Koi active poll batch nahi chal raha.")
        return
    if not session.pause_event.is_set():
        await update.message.reply_text("Already paused.")
        return

    session.pause_event.clear()
    await update.message.reply_text(
        "⏸ Paused at " + str(session.current_index) + "/" + str(session.total) + ".\n"
        "Type /resume to continue."
    )


async def resume_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    session = ACTIVE_SESSIONS.get(chat_id)

    if not session:
        await update.message.reply_text("⚠️ Koi resume karne wala batch nahi mila. /poll se naya shuru karo.")
        return

    # Case 1: task still alive and just paused -> simply unpause it.
    if session.task and not session.task.done():
        if session.pause_event.is_set():
            await update.message.reply_text("Batch already running, paused nahi hai.")
            return
        session.pause_event.set()
        await update.message.reply_text(
            "▶️ Resumed from " + str(session.current_index) + "/" + str(session.total) + "."
        )
        return

    # Case 2: task finished (because it was stopped) but not fully done -> start a new task.
    if session.current_index >= session.total:
        await update.message.reply_text("Ye batch pehle hi complete ho chuka hai.")
        return

    session.stop_flag = False
    session.pause_event.set()
    status_msg = await update.message.reply_text(
        "▶️ Resuming from " + str(session.current_index) + "/" + str(session.total) + "...\n"
        "Commands: /pause /resume /stop"
    )
    session.status_msg = status_msg
    session.task = asyncio.create_task(run_poll_session(context, session))
    ACTIVE_SESSIONS[chat_id] = session


async def stop_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = ACTIVE_SESSIONS.get(update.effective_chat.id)
    if not session or not session.task or session.task.done():
        await update.message.reply_text("⚠️ Koi active poll batch nahi chal raha.")
        return

    session.stop_flag = True
    session.pause_event.set()  # wake it up if paused, so it can see stop_flag and exit
    await update.message.reply_text("⏹ Stopping... (progress will be saved, /resume se continue kar sakte ho)")


async def pollconfirm_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.user_data.get("awaiting_poll_confirm"):
        await update.message.reply_text("Nothing to confirm.")
        return

    context.user_data["awaiting_poll_confirm"] = False
    await poll_cmd(update, context)


# ----------------------------------------------------------------------
# Entry point
# ----------------------------------------------------------------------

async def main():
    print("=" * 55)
    print("  INSANE Bot v13.0")
    print("  Render-ready + Pause/Resume/Stop")
    print("=" * 55)

    if not BOT_TOKEN:
        print("\nERROR: BOT_TOKEN environment variable is not set.")
        print("Set it in Render's dashboard under Environment, or locally:")
        print("  export BOT_TOKEN=your-botfather-token")
        sys.exit(1)

    print("Token: loaded from environment - Ready!")
    print("")

    # Health-check server so Render's Web Service sees an open port.
    threading.Thread(target=start_health_server, daemon=True).start()

    builder = Application.builder().token(BOT_TOKEN)
    builder.connect_timeout(30)
    builder.read_timeout(30)
    builder.write_timeout(30)
    app = builder.build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("status", status))
    app.add_handler(CommandHandler("poll", poll_cmd))
    app.add_handler(CommandHandler("pause", pause_cmd))
    app.add_handler(CommandHandler("resume", resume_cmd))
    app.add_handler(CommandHandler("stop", stop_cmd))
    app.add_handler(CommandHandler("pollconfirm", pollconfirm_cmd))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))

    try:
        await app.initialize()
        await app.start()
        print("Bot is running! Press Ctrl+C to stop.")
        print("")

        await app.updater.start_polling(
            allowed_updates=Update.ALL_TYPES,
            drop_pending_updates=True,
        )

        stop_event = asyncio.Event()
        await stop_event.wait()

    except Exception as e:
        print("\nError: " + str(e))
    finally:
        try:
            await app.updater.stop()
            await app.stop()
            await app.shutdown()
        except Exception:
            pass


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nBot stopped.")
        sys.exit(0)
