"""Kora Encyclopedia Bot — Vercel serverless entrypoint.

Runs the same python-telegram-bot Application from bot.py behind a Flask
app, as a Vercel Python serverless function (api/index.py). Telegram calls
this function per update via webhook, so the bot sleeps between messages
and costs nothing on the Vercel Hobby free plan (no card).

Setup:
  1. Repo must contain bot.py, data.py, requirements.txt
     (python-telegram-bot + flask) and this file at api/index.py.
  2. Vercel project from the repo, env var BOT_TOKEN set in the dashboard.
  3. Set the Telegram webhook (once, from BotFather's token) to:
     https://<project>.vercel.app/<BOT_TOKEN>
     (use the Bot API setWebhook call; the app does NOT set it itself.)
  4. vercel.json rewrites every path to /api/index.py, and Vercel delivers
     the rewritten path (/api/index.py) to Flask — so the webhook and
     health-check routes are registered on /api/index.py and /index.py too.

The Application is built lazily on the first request and cached in the
function's global scope, so warm invocations answer immediately; only a
cold start pays the import + initialize cost.
"""

import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from flask import Flask, request
from telegram import Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    filters,
)

import bot as kora

TOKEN = os.environ.get("BOT_TOKEN")

_application = None


def get_application():
    global _application
    if _application is None:
        if not TOKEN:
            raise RuntimeError("BOT_TOKEN env var is missing")
        _application = Application.builder().token(TOKEN).build()
        _application.add_handler(CommandHandler("start", kora.start))
        _application.add_handler(CommandHandler("menu", kora.menu_cmd))
        _application.add_handler(CommandHandler("help", kora.help_cmd))
        _application.add_handler(CommandHandler("worldcup", kora.worldcup_cmd))
        _application.add_handler(CommandHandler("ucl", kora.ucl_cmd))
        _application.add_handler(CommandHandler("ballondor", kora.ballondor_cmd))
        _application.add_handler(CommandHandler("legends", kora.legends_cmd))
        _application.add_handler(CommandHandler("egypt", kora.egypt_cmd))
        _application.add_handler(CommandHandler("leagues", kora.leagues_cmd))
        _application.add_handler(CommandHandler("tournaments", kora.tournaments_cmd))
        _application.add_handler(CommandHandler("coaches", kora.coaches_cmd))
        _application.add_handler(CommandHandler("clubs", kora.clubs_cmd))
        _application.add_handler(CommandHandler("records", kora.records_cmd))
        _application.add_handler(CommandHandler("random", kora.random_cmd))
        _application.add_handler(CommandHandler("search", kora.search_cmd))
        _application.add_handler(CallbackQueryHandler(kora.on_button))
        _application.add_handler(
            MessageHandler(filters.TEXT & ~filters.COMMAND, kora.unknown_text)
        )
        asyncio.run(_application.initialize())
    return _application


flask_app = Flask(__name__)


@flask_app.post(f"/{TOKEN}" if TOKEN else "/__missing_token__")
@flask_app.post("/api/index.py")
@flask_app.post("/index.py")
def telegram_webhook():
    application = get_application()
    update = Update.de_json(request.get_json(force=True), application.bot)
    asyncio.run(application.process_update(update))
    return "ok"


@flask_app.get("/")
@flask_app.get("/api/index.py")
@flask_app.get("/index.py")
def index():
    return "Kora Encyclopedia Bot is running ⚽"


# Vercel's Python runtime serves the `app` variable.
app = flask_app
