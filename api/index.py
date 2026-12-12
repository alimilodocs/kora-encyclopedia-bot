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


app = Flask(__name__)


@app.post(f"/{TOKEN}" if TOKEN else "/__missing_token__")
@app.post("/api/index.py")
@app.post("/index.py")
def telegram_webhook():
    application = get_application()
    update = Update.de_json(request.get_json(force=True), application.bot)
    asyncio.run(application.process_update(update))
    return "ok"


@app.get("/")
@app.get("/api/index.py")
@app.get("/index.py")
def index():
    return "Kora Encyclopedia Bot is running ⚽"


# --- Ask the Encyclopedia AI chat endpoint for the Android app ---
import json as _json
import urllib.request as _urlreq

COHERE_KEY = (os.environ.get("COHERE_API_KEY") or "").strip().strip('"').strip("'")

ASK_SYSTEM = (
    "أنت «موسوعة الكورة»، مساعد كروي عربي خبير من صنع علي إبراهيم. لو حد سألك مين صنعك أو مين صاحب التطبيق، جاوب بفخر: صنّعني علي إبراهيم، صاحب تطبيق موسوعة الكورة. جاوب بالعربية (مصري خفيف) "
    "باختصار ودقة، بأرقام موثقة وآخر تحديث. لو الرقم مش مؤكد قول إنه غير مسجل بدل ما تخترع. "
    "التاريخ الحالي ديسمبر 2026: إسبانيا كسبت كأس العالم 2026، وهاري كين خد الكرة الذهبية 2026، "
    "ومحمد صلاح في طرابزون سبور، والأهلي عنده 156 بطولة رسمية. "
    "الهداف التاريخي كريستيانو رونالدو 988 هدف، وميسي 937 هدف و433 تمريرة حاسمة و1370 مساهمة. "
    "ركز على كورة الرجالة بس. لو السؤال مش كورة، رد بلطف إنك متخصص كورة بس."
)


@app.post("/api/ask")
@app.post("/ask")
@app.post("/api/ask.py")
def ask():
    from flask import jsonify

    data = request.get_json(silent=True) or {}
    question = str(data.get("question", "")).strip()[:500]
    if not question:
        return jsonify({"answer": "اسألني أي سؤال كورة ⚽"})
    if not COHERE_KEY:
        return jsonify({"answer": "المخ مشغول دلوقتي، جرّب تاني كمان شوية ⚽"})
    extra = ""
    try:
        _leagues = {"ليغا": "4335", "إسبان": "4335", "ريال": "4335", "برشلونة": "4335", "إنجليز": "4328", "بريمير": "4328", "ليفربول": "4328", "أرسنال": "4328", "إيطال": "4332", "ألمان": "4331", "فرنس": "4334", "باريس": "4334"}
        if any(w in question for w in ("ترتيب", "متصدر", "صدارة", "نقاط", "المركز")):
            _ids = {v for k, v in _leagues.items() if k in question} or {"4335", "4328"}
            _lines = []
            for _lid in _ids:
                _u = "https://www.thesportsdb.com/api/v1/json/123/lookuptable.php?l=" + _lid + "&s=2026-2027"
                _rq = _urlreq.Request(_u, headers={"User-Agent": "KoraEncyclopediaApp/1.0"})
                with _urlreq.urlopen(_rq, timeout=10) as _rs:
                    _tb = _json.loads(_rs.read().decode("utf-8")).get("table") or []
                for _r in _tb:
                    _lines.append(str(_r.get("intRank")) + ". " + str(_r.get("strTeam")) + " — " + str(_r.get("intPoints")) + " نقطة")
            if _lines:
                extra = "\n\nبيانات ترتيب حديثة (أول 5 مراكز، موسم 2026-2027):\n" + "\n".join(_lines) + "\nاستخدم البيانات دي في إجابتك واذكر إنها أول 5 مراكز."
    except Exception:
        extra = ""
    payload = _json.dumps({
        "model": "command-a-03-2025",
        "messages": [
            {"role": "system", "content": ASK_SYSTEM},
            {"role": "user", "content": question + extra},
        ],
        "max_tokens": 600,
        "temperature": 0.3,
    }).encode("utf-8")
    req = _urlreq.Request(
        "https://api.cohere.com/v2/chat",
        data=payload,
        headers={
            "Authorization": "Bearer " + COHERE_KEY,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with _urlreq.urlopen(req, timeout=25) as resp:
            body = _json.loads(resp.read().decode("utf-8"))
        parts = body.get("message", {}).get("content", [])
        answer = "".join(p.get("text", "") for p in parts if p.get("type") == "text").strip()
        if not answer:
            answer = "معرفتش أجاوب على دي، جرّب تصيغ السؤال بشكل تاني ⚽"
        return jsonify({"answer": answer})
    except Exception:
        try:
            import urllib.parse as _up

            prompt = ASK_SYSTEM + "\n\nالسؤال: " + question + extra
            url = "https://text.pollinations.ai/" + _up.quote(prompt)
            req2 = _urlreq.Request(url, headers={"User-Agent": "KoraEncyclopediaApp/1.0"})
            with _urlreq.urlopen(req2, timeout=30) as resp2:
                answer = resp2.read().decode("utf-8", "ignore").strip()
            if answer:
                return jsonify({"answer": answer[:2000]})
        except Exception:
            pass
        return jsonify({"answer": "المخ مشغول دلوقتي، جرّب تاني كمان شوية ⚽"})


@app.get("/api/ask")
@app.get("/ask")
@app.get("/api/ask.py")
def ask_health():
    from flask import jsonify

    return jsonify({"ok": True, "brain": bool(COHERE_KEY)})


@app.post("/api/speak")
@app.post("/speak")
@app.post("/api/speak.py")
def speak():
    from flask import Response, jsonify

    data = request.get_json(silent=True) or {}
    text = str(data.get("text", "")).strip()[:800]
    if not text:
        return jsonify({"error": "no text"}), 400
    try:
        import edge_tts

        async def collect():
            out = bytearray()
            comm = edge_tts.Communicate(text, "ar-EG-SalmaNeural", rate="+8%")
            async for chunk in comm.stream():
                if chunk["type"] == "audio":
                    out += chunk["data"]
            return bytes(out)

        audio = asyncio.run(collect())
        if not audio:
            raise RuntimeError("empty audio")
        return Response(audio, mimetype="audio/mpeg")
    except Exception:
        return jsonify({"error": "speak failed"}), 502


async def cohere_chat(system, prompt, model="command-a-03-2025"):
    if not COHERE_KEY:
        return None
    payload = _json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": 1500,
        "temperature": 0.1,
    }).encode("utf-8")
    req = _urlreq.Request(
        "https://api.cohere.com/v2/chat",
        data=payload,
        headers={
            "Authorization": "Bearer " + COHERE_KEY,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with _urlreq.urlopen(req, timeout=25) as resp:
        body = _json.loads(resp.read().decode("utf-8"))
    parts = body.get("message", {}).get("content", [])
    answer = "".join(p.get("text", "") for p in parts if p.get("type") == "text").strip()
    return answer or None


def pollinations_chat(system, prompt):
    import urllib.parse as _up

    full = system + "\n\nالسؤال: " + prompt
    url = "https://text.pollinations.ai/" + _up.quote(full)
    req2 = _urlreq.Request(url, headers={"User-Agent": "KoraEncyclopediaApp/1.0"})
    with _urlreq.urlopen(req2, timeout=30) as resp2:
        answer = resp2.read().decode("utf-8", "ignore").strip()
    return answer[:4000] if answer else None


VERIFY_SYSTEM = "أنت مصحح امتحانات ثانوية عامة دقيق جداً. هتستلم سؤال وحل مقترح. راجع كل خطوة والأرقام والإجابة النهائية. اكتب الحل الصحيح النهائي فقط، نظيفاً وكاملاً خطوة بخطوة بنفس أسلوب مدرس مصري، واختم بسطر: الإجابة النهائية: ... ممنوع تماماً ذكر كلمات مثل: الحل المقدم، الحل الأصلي، المراجعة، التصحيح، أو التعليق على أخطاء الحل المقترح. لو السؤال اختيار من متعدد اتأكد إن اختيارك مطابق لنتيجة حسابك."


def verify_answer(original, answer):
    try:
        checked = asyncio.run(cohere_chat(VERIFY_SYSTEM, original + "\n\nالحل المطلوب مراجعته:\n" + answer, model="command-a-reasoning-08-2025"))
    except Exception:
        return answer
    return checked if checked else answer


SOLVE_SYSTEM = (
    "أنت مدرس مصري خبير في مناهج الثانوية العامة المصرية (تالتة ثانوي). "
    "حل السؤال خطوة بخطوة بالعربية البسيطة القريبة من المصرية، واشرح ليه كل خطوة اتعملت، "
    "واذكر القانون أو القاعدة المستخدمة. في الآخر اكتب سطر مستقل: الإجابة النهائية: ... "
    "لو السؤال اختيار من متعدد، اختر الإجابة الصحيحة واشرح ليه باقي الاختيارات غلط باختصار. "
    "لو السؤال ناقص أو مش واضح، قول إيه الناقص بالظبط. متخترعش أرقام مش موجودة في السؤال. راجع حساباتك مرتين قبل الإجابة النهائية، واتأكد إن الإجابة النهائية بتحقق شروط السؤال فعلاً. في أسئلة الاختيار من متعدد اتأكد إن اختيارك مطابق لنتيجة حلك. ابدأ بكتابة المعطيات كما هي من السؤال قبل الحل، واتأكد إن كل رقم تستخدمه موجود فعلاً في السؤال. لا ترفض الحل أبداً بحجة نقص الشكل أو الوصف ما دامت المعطيات والاختيارات موجودة؛ افترض التوصيلات والاتجاهات القياسية في أسئلة الامتحانات المصرية، واحسب، واختر أقرب اختيار لنتيجة حسابك. في أسئلة الحلقات والأقواس: الأسلاك الشعاعية المتصلة بالحلقة لا تساهم في الفيض عند المركز، وكل قوس بين نقطتي توصيل يساهم بفيض يتناسب مع تياره وزاويته (ربع حلقة = μ0I/8r)، واستخدم قانون كيرشوف عند نقاط التوصيل."
)


@app.post("/api/solve")
@app.post("/solve")
@app.post("/api/solve.py")
def solve():
    from flask import jsonify

    data = request.get_json(silent=True) or {}
    question = str(data.get("question", "")).strip()[:4000]
    subject = str(data.get("subject", "")).strip()[:60]
    simplify = bool(data.get("simplify"))
    image = str(data.get("image", "")).strip()
    if not question and not image:
        return jsonify({"error": "no question"}), 400
    prompt = question; solve_system = SOLVE_SYSTEM; ocr_text = _ocr_image(image) if image else ""; transcription = ""; solve_system = SOLVE_SYSTEM + chr(10) + PHOTO_GUIDANCE if ocr_text else solve_system; prompt = _photo_prompt(subject, ocr_text, "", question, simplify) if ocr_text else prompt
    if subject:
        prompt = prompt if ocr_text else f"المادة: {subject}\nالسؤال: {question}"
    if simplify:
        prompt += ("\nاشرح ببساطة شديدة كأني مبتدئ خالص، وبأمثلة من الحياة." if not ocr_text else "")
    if image:
        try:
            if not COHERE_KEY:
                raise RuntimeError("no cohere key")
            payload = _json.dumps({
                "model": "command-a-vision-07-2025",
                "messages": [
                    {"role": "system", "content": "أنت ناسخ دقيق لأسئلة الامتحانات. انسخ واوصف بس، متحلش."},
                    {"role": "user", "content": [
                        {"type": "text", "text": "انسخ نص السؤال والأرقام والاختيارات من الصورة، واوصف الشكل: كل سلك/قوس ومكانه واتجاه التيار عليه وقيمته. متحلش السؤال، انسخ واوصف بس."},
                        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + image}},
                    ]},
                ],
                "max_tokens": 1500,
                "temperature": 0.1,
            }).encode("utf-8")
            req = _urlreq.Request(
                "https://api.cohere.com/v2/chat",
                data=payload,
                headers={
                    "Authorization": "Bearer " + COHERE_KEY,
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            with _urlreq.urlopen(req, timeout=40) as resp:
                body = _json.loads(resp.read().decode("utf-8"))
            parts = body.get("message", {}).get("content", [])
            answer = "".join(p.get("text", "") for p in parts if p.get("type") == "text").strip()
            if not answer:
                raise RuntimeError("empty vision answer")
            transcription = answer; solve_system = SOLVE_SYSTEM + chr(10) + PHOTO_GUIDANCE; prompt = _photo_prompt(subject, ocr_text, "" if ocr_text else transcription, question, simplify)
        except Exception:
            if not ocr_text: return (jsonify({"answer": verify_answer(question or "السؤال في الصورة", _fb)}) if (_fb := _vision_solve(image, prompt)) else (jsonify({"error": "vision failed"}), 502))
    try:
        answer = asyncio.run(cohere_chat(solve_system, prompt, model="command-a-reasoning-08-2025"))
    except Exception:
        answer = None
    if not answer:
        try:
            answer = pollinations_chat(solve_system, prompt)
        except Exception:
            answer = None
    if not answer:
        return jsonify({"error": "solver busy"}), 502
    return jsonify({"answer": verify_answer(prompt if image else question, answer)})






PHOTO_GUIDANCE = "في أسئلة الحلقات والأقواس المغناطيسية: الأسلاك الشعاعية المتصلة بالحلقة والمارة باتجاه المركز لا تساهم في كثافة الفيض عند المركز، وكل قوس بين نقطتي توصيل يساهم بفيض يتناسب مع تياره وزاويته، واستخدم قانون كيرشوف للتيارات عند نقاط التوصيل. افترض التوصيلات القياسية في أسئلة الامتحانات المصرية ولا ترفض الحل بحجة نقص الشكل ما دامت المعطيات والاختيارات موجودة؛ اختر أقرب اختيار لنتيجة حسابك."


def _ocr_image(image):
    try:
        import urllib.parse as _up2

        _form = _up2.urlencode({"apikey": "helloworld", "base64Image": "data:image/jpeg;base64," + image, "OCREngine": "2", "scale": "true"}).encode()
        _oreq = _urlreq.Request("https://api.ocr.space/parse/image", data=_form, headers={"Content-Type": "application/x-www-form-urlencoded"}, method="POST")
        with _urlreq.urlopen(_oreq, timeout=30) as _oresp:
            _odata = _json.loads(_oresp.read().decode("utf-8", "ignore"))
        _results = _odata.get("ParsedResults") or []
        if _results:
            return str(_results[0].get("ParsedText") or "").strip()
    except Exception:
        pass
    return ""


def _photo_prompt(subject, ocr_text, transcription, question, simplify):
    parts = []
    if subject:
        parts.append("المادة: " + subject)
    parts.append("نص مستخرج من الصورة:\n" + (ocr_text or "—"))
    parts.append("وصف الشكل:\n" + transcription) if transcription else None
    if question:
        parts.append("سؤال مكتوب: " + question)
    parts.append("قارن الأرقام بين النص المستخرج ووصف الشكل واتأكد منها قبل الحل، وحل السؤال خطوة بخطوة.")
    if simplify:
        parts.append("اشرح ببساطة شديدة كأني مبتدئ خالص، وبأمثلة من الحياة.")
    return "\n\n".join(parts)


def _vision_solve(image, prompt):
    try:
        if not COHERE_KEY:
            return None
        payload = _json.dumps({
            "model": "command-a-vision-07-2025",
            "messages": [
                {"role": "system", "content": SOLVE_SYSTEM},
                {"role": "user", "content": [
                    {"type": "text", "text": "اقرأ السؤال من الصورة بدقة أولاً: انسخ نص السؤال والأرقام والاختيارات، واوصف الشكل الهندسي أو الدائرة واتجاهات التيارات/الأسهم بالتفصيل، وبعدين حل خطوة بخطوة. لو رقم أو أس غير واضح، اذكر قراءتك له صراحة قبل الحل. متخترعش بيانات مش في الصورة أبداً." + (("\n" + prompt) if prompt else "")},
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + image}},
                ]},
            ],
            "max_tokens": 1500,
            "temperature": 0.1,
        }).encode("utf-8")
        req = _urlreq.Request("https://api.cohere.com/v2/chat", data=payload, headers={"Authorization": "Bearer " + COHERE_KEY, "Content-Type": "application/json"}, method="POST")
        with _urlreq.urlopen(req, timeout=40) as resp:
            body = _json.loads(resp.read().decode("utf-8"))
        parts = body.get("message", {}).get("content", [])
        return "".join(p.get("text", "") for p in parts if p.get("type") == "text").strip() or None
    except Exception:
        return None



@app.post("/api/ocr")
@app.post("/ocr")
@app.post("/api/ocr.py")
def ocr():
    from flask import jsonify

    data = request.get_json(silent=True) or {}
    image = str(data.get("image", "")).strip()
    if not image:
        return jsonify({"error": "no image"}), 400
    text = _ocr_image(image)
    return jsonify({"text": text or ""})
