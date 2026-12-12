"""Ask the Encyclopedia — AI chat endpoint for the Android app."""

import json
import os
import urllib.request

from flask import Flask, jsonify, request

COHERE_KEY = os.environ.get("COHERE_API_KEY", "")

ASK_SYSTEM = (
    "أنت «موسوعة الكورة»، مساعد كروي عربي خبير. جاوب بالعربية (مصري خفيف) "
    "باختصار ودقة، بأرقام موثقة وآخر تحديث. لو الرقم مش مؤكد قول إنه غير مسجل بدل ما تخترع. "
    "التاريخ الحالي ديسمبر 2026: إسبانيا كسبت كأس العالم 2026، وهاري كين خد الكرة الذهبية 2026، "
    "ومحمد صلاح في طرابزون سبور، والأهلي عنده 156 بطولة رسمية. "
    "الهداف التاريخي كريستيانو رونالدو 988 هدف، وميسي 937 هدف و433 تمريرة حاسمة و1370 مساهمة. "
    "ركز على كورة الرجالة بس. لو السؤال مش كورة، رد بلطف إنك متخصص كورة بس."
)

flask_app = Flask(__name__)


@flask_app.post("/api/ask")
@flask_app.post("/ask")
@flask_app.post("/api/ask.py")
@flask_app.post("/")
def ask():
    data = request.get_json(silent=True) or {}
    question = str(data.get("question", "")).strip()[:500]
    if not question:
        return jsonify({"answer": "اسألني أي سؤال كورة ⚽"})
    if not COHERE_KEY:
        return jsonify({"answer": "المخ مشغول دلوقتي، جرّب تاني كمان شوية ⚽"})
    payload = json.dumps({
        "model": "command-a-03-2025",
        "messages": [
            {"role": "system", "content": ASK_SYSTEM},
            {"role": "user", "content": question},
        ],
        "max_tokens": 600,
        "temperature": 0.3,
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://api.cohere.com/v2/chat",
        data=payload,
        headers={
            "Authorization": "Bearer " + COHERE_KEY,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        parts = body.get("message", {}).get("content", [])
        answer = "".join(p.get("text", "") for p in parts if p.get("type") == "text").strip()
        if not answer:
            answer = "معرفتش أجاوب على دي، جرّب تصيغ السؤال بشكل تاني ⚽"
        return jsonify({"answer": answer})
    except Exception:
        return jsonify({"answer": "المخ مشغول دلوقتي، جرّب تاني كمان شوية ⚽"})


@flask_app.get("/api/ask")
@flask_app.get("/ask")
@flask_app.get("/api/ask.py")
@flask_app.get("/")
def ask_health():
    return jsonify({"ok": True, "brain": bool(COHERE_KEY)})


app = flask_app
