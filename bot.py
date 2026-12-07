# -*- coding: utf-8 -*-
"""
بوت موسوعة الكورة ⚽ — موسوعة كروية كاملة بالعربية (مصري).
python-telegram-bot v21+ — التوكن من متغير البيئة BOT_TOKEN فقط.

التصميم بعد إعادة التنظيم:
- كل النصوص والبطاقات والصفحات مبنية مرة واحدة عند التشغيل (cache)،
  فالرد على أي ضغطة يكون فوريًا بدون إعادة بناء.
- كل شاشة رسالة واحدة قصيرة + أزرار تنقّل،
  والتنقّل يكون بتعديل نفس الرسالة (edit) مش برسائل جديدة.
- القائمة الرئيسية شبكة 2×3 من التصنيفات، وكل تصنيف له قائمة فرعية خاصة به.
- البطاقات كاملة 100%: السيرة والأندية والبطولات كلها من data.py بدون أي قص —
  ولو أي نص طويل، بيتقسم أجزاء مرقمة (1/2) بدل ما يتقص.
- بوت عادي زي بقية البوتات: زرار START بتاع تليجرام،
  و/start بتبعت الترحيب + القائمة الرئيسية بأزرارها،
  ومفيش أي لوحة أزرار ثابتة تحت في الشات.
"""
import difflib
import json
import logging
import os
import random
import ast
import asyncio
import re
import urllib.parse
import urllib.request
from datetime import date, datetime
from zoneinfo import ZoneInfo


def _cairo_today():
    """تاريخ اليوم بتوقيت القاهرة (السيرفر شغال UTC)."""
    try:
        return datetime.now(ZoneInfo("Africa/Cairo")).date()
    except Exception:
        return date.today()

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ReplyKeyboardRemove,
    Update,
)
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

import data

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)

PER_PAGE = 5  # عناصر في كل صفحة


# ------------------------------------------------------------------ إحصائيات المستخدمين (لصاحب البوت بس)
# ملاحظة: users.json بيتخزن على قرص Railway المؤقت، فبيتصفّر مع كل إعادة نشر
# (redeploy). تحسين مستقبلي: قاعدة بيانات دائمة بدل ملف JSON.
USERS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "users.json")
ADMIN_ID = os.environ.get("ADMIN_ID", "")


def _load_users():
    """اقرأ users.json عند التشغيل؛ لو مش موجود أو بايظ ارجع قاموس فاضي."""
    try:
        with open(USERS_FILE, "r", encoding="utf-8") as f:
            users = json.load(f)
        if isinstance(users, dict):
            return users
    except FileNotFoundError:
        pass
    except Exception as e:
        logger.warning("users.json مش قادر يتقري: %s", e)
    return {}


def _save_users(users):
    """احفظ users.json؛ لو القرص مش قابل للكتابة حذّر وكمل عادي."""
    try:
        with open(USERS_FILE, "w", encoding="utf-8") as f:
            json.dump(users, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.warning("users.json مش قادر يتحفظ: %s", e)


USERS = _load_users()


def _touch_user(user, count_start=False):
    """سجّل تفاعل: إنشاء أو تحديث سجل المستخدم + عدّاد التفاعلات.
    count_start=True لما يكون التفاعل ضغطة /start (أو /menu)."""
    today = _cairo_today().isoformat()
    key = str(user.id)
    rec = USERS.get(key)
    if rec is None:
        USERS[key] = {
            "first_name": user.first_name or "",
            "username": user.username or "",
            "first_seen": today,
            "last_seen": today,
            "starts": 1 if count_start else 0,
            "interactions": 1,
        }
    else:
        rec["first_name"] = user.first_name or rec.get("first_name", "")
        rec["username"] = user.username or rec.get("username", "")
        rec["last_seen"] = today
        # سجلات قديمة مفيهاش "interactions": ابدأ من عدد الـ starts بتاعها.
        rec.setdefault("interactions", rec.get("starts", 0))
        rec["interactions"] += 1
        if count_start:
            rec["starts"] = rec.get("starts", 0) + 1
    _save_users(USERS)


def _record_user(user):
    """سجّل ضغطة /start: إنشاء أو تحديث سجل المستخدم."""
    _touch_user(user, count_start=True)


# ------------------------------------------------------------------ أدوات
def normalize(text: str) -> str:
    """تطبيع النص العربي للبحث: توحيد الألف والتاء المربوطة والياء وحذف التشكيل."""
    text = text.strip().lower()
    text = re.sub(r"[أإآٱ]", "ا", text)
    text = text.replace("ة", "ه").replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي")
    text = re.sub(r"[ًٌٍَُِّْـ]", "", text)
    text = re.sub(r"\s+", " ", text)
    return text


# أقصى طول آمن لرسالة تليجرام (الحد الرسمي 4096 — نسيب هامش).
MAX_MSG = 3800


def _chunks(text: str):
    """قسّم نص طويل لأجزاء آمنة بدون قص أي حرف.
    كل جزء ≤ MAX_MSG، ولو أكتر من جزء، كل جزء بياخد تسمية (1/2) (2/2).
    التقسيم على حدود الأسطر أولًا، ولو سطر واحد أطول من الحد يتقسم بالنص."""
    text = text or ""
    if len(text) <= MAX_MSG:
        return [text]
    parts = []
    cur = ""
    for line in text.split("\n"):
        if len(line) > MAX_MSG:
            if cur:
                parts.append(cur)
                cur = ""
            for i in range(0, len(line), MAX_MSG):
                parts.append(line[i:i + MAX_MSG])
            continue
        if cur and len(cur) + 1 + len(line) > MAX_MSG:
            parts.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur:
        parts.append(cur)
    total = len(parts)
    return [f"{p}\n— (جزء {i + 1}/{total})" for i, p in enumerate(parts)]


def _split_list(s: str) -> list:
    """قسّم قيمة مفصولة بفواصل عربية «،» إلى عناصر، من غير ما تقطع
    الفواصل اللي جوّه الأقواس (مثال: (2018، 2022، 2025))."""
    items, cur, depth = [], "", 0
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if ch == "،" and depth == 0:
            if cur.strip():
                items.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        items.append(cur.strip())
    return items


def _plural_ar(n: int, one: str, two: str, few: str, many: str) -> str:
    """صيغة العدد بالعربي: 1 واحدة / 2 اثنتان / 3-10 جمع قلة / 11+ مفرد."""
    if n == 1:
        return one
    if n == 2:
        return two
    if 3 <= n <= 10:
        return f"{n} {few}"
    return f"{n} {many}"


def _trophies_text(p: dict) -> str:
    n = p.get("trophies")
    if n is None:
        return "غير محدد"
    return _plural_ar(n, "بطولة واحدة", "بطولتان", "بطولات", "بطولة")


def _motm_text(p: dict) -> str:
    n = p.get("motm")
    if n is None:
        return "غير مسجلة"
    note = p.get("motm_note")
    txt = _plural_ar(n, "مرة واحدة", "مرتان", "مرات", "مرة")
    return f"{txt} ({note})" if note else txt


def _awards_highlight(p: dict) -> str:
    """سطر مختصر للجوائز في المقارنة: العدد + أبرز جائزة (بدون السنوات)."""
    awards = p.get("awards") or []
    if not awards:
        return "لا توجد جوائز فردية كبرى مسجلة"
    top = re.sub(r"\s*\([^)]*\)\s*$", "", awards[0]).strip()
    n = len(awards)
    count = _plural_ar(n, "جائزة واحدة", "جائزتان", "جوائز", "جائزة")
    return f"{count} — أبرزها {top}"


# ------------------------------------------------- بناء كل النصوص مرة واحدة
def _player_card(p: dict) -> str:
    status = f"اعتزل {p['retired']}" if p["retired"] else "ما زال يلعب"
    goals_block = (
        "🧤 حارس مرمى"
        if "حارس" in p["goals"]
        else f"⚽ الأهداف\n{p['goals']}"
    )
    clubs = "\n".join(f"• {c}" for c in _split_list(p["clubs"]))
    titles = "\n".join(f"• {t}" for t in _split_list(p["titles"]))
    awards = p.get("awards") or []
    awards_block = (
        "🎖️ الجوائز الفردية\n"
        + "\n".join(f"• {a}" for a in awards)
        if awards
        else "🎖️ الجوائز الفردية\nلا توجد جوائز فردية كبرى مسجلة"
    )
    born = p.get("dob")
    age = p.get("age")
    died = p.get("died")
    if born and age is not None:
        if died:
            born_block = f"🎂 تاريخ الميلاد\n{born} — توفي {died} (عاش {age} سنة)\n\n"
        else:
            born_block = f"🎂 تاريخ الميلاد\n{born} ({age} سنة)\n\n"
    else:
        born_block = ""
    height = p.get("height")
    height_block = f"📏 الطول\n{height}\n\n" if height else ""
    return (
        f"⭐ {p['name']} — {p['nat']}\n\n"
        f"📍 المركز\n{p['pos']}\n\n"
        f"📌 الحالة\n{status}\n\n"
        f"{born_block}"
        f"{height_block}"
        f"{goals_block}\n\n"
        f"👟 المباريات\n{p.get('apps') or 'غير مسجلة'}\n\n"
        f"🎯 التمريرات الحاسمة\n{p.get('assists') or 'غير مسجلة'}\n\n"
        f"🏅 رجل المباراة\n{_motm_text(p)}\n\n"
        f"🏆 إجمالي البطولات\n{_trophies_text(p)}\n\n"
        f"🏟️ الأندية\n{clubs}\n\n"
        f"🏆 البطولات\n{titles}\n\n"
        f"{awards_block}\n\n"
        f"—\n"
        f"{p['bio']}"
    )


def _coach_card(c: dict) -> str:
    return (
        f"👔 {c['name']} — {c['nat']}\n"
        f"الفرق: {c['teams']}\n"
        f"🏆 البطولات: {c['titles']}\n"
        f"—\n"
        f"{c['bio']}"
    )


def _ucl_line(c: dict) -> str:
    if c["name"] == "الأهلي":
        return "12 لقبًا في إفريقيا (رقم قياسي)"
    n = c["ucl"]
    if n == 0:
        return "لم يفز بها"
    if n == 1:
        return "لقب واحد"
    if n == 2:
        return "لقبان"
    return f"{n} ألقاب"


def _club_card(c: dict) -> str:
    return (
        f"🏟️ {c['name']} — {c['country']}\n"
        f"⭐ دوري الأبطال: {_ucl_line(c)}\n"
        f"🏆 الدوري: {c['league']}\n"
        f"🎖️ البطولات: {c['titles']}\n"
        f"—\n"
        f"{c['bio']}"
    )


def _pages(lines, header: str, per_page: int = PER_PAGE):
    """قسّم قائمة سطور إلى صفحات قصيرة، كل صفحة بعنوان ومؤشر صفحة."""
    total = (len(lines) + per_page - 1) // per_page or 1
    out = []
    for i in range(total):
        chunk = lines[i * per_page:(i + 1) * per_page]
        out.append(f"{header}\n" + "\n".join(chunk) + f"\n— صفحة {i + 1} من {total}")
    return out


def _wrap(text: str, width: int = 64, indent: str = "") -> str:
    """قسّم نص طويل على سطور قصيرة عند حدود الكلمات —
    عشان مفيش سطر طويل يوجع العين. المسافة البادئة في أول
    سطر بتتحفظ، و`indent` هي مسافة سطور التكملة."""
    stripped = text.lstrip()
    lead = text[: len(text) - len(stripped)]
    words = stripped.split()
    if not words:
        return text
    lines, cur = [], lead + words[0]
    for w in words[1:]:
        nxt = f"{cur} {w}"
        if len(nxt) > width:
            lines.append(cur)
            cur = indent + w
        else:
            cur = nxt
    lines.append(cur)
    return "\n".join(lines)


def _h2h_card(r: dict) -> str:
    """بطاقة مواجهة مباشرة — كل إحصائية في بلوك لوحدها، وكل فريق
    في سطر لوحده، والأهداف «غير مسجلة في المصادر» حيث لا يوجد
    إجمالي موثوق منشور."""
    def _goals(n):
        return str(n) if n is not None else "غير مسجلة في المصادر"
    def _assister(a):
        return a if a is not None else "غير مسجلة في المصادر"
    note_block = f"📌 ملاحظة\n{_wrap(r['note'])}\n\n" if r.get("note") else ""
    return (
        f"━━━ ⚔️ {r['name']} ━━━\n\n"
        f"{r['team1']} 🆚 {r['team2']}\n\n"
        "📅 إجمالي المباريات\n"
        f"{r['matches']} مباراة\n\n"
        f"🏆 فوز {r['team1']}\n"
        f"{r['wins1']}\n\n"
        f"🏆 فوز {r['team2']}\n"
        f"{r['wins2']}\n\n"
        "🤝 التعادل\n"
        f"{r['draws']}\n\n"
        f"⚽ أهداف {r['team1']}\n"
        f"{_goals(r['goals1'])}\n\n"
        f"⚽ أهداف {r['team2']}\n"
        f"{_goals(r['goals2'])}\n\n"
        "💥 أكبر فوز\n"
        f"{r['biggest']}\n"
        f"{r['biggest_date']}\n\n"
        "🕐 آخر لقاء\n"
        f"{r['last']}\n"
        f"{r['last_date']}\n\n"
        "🌟 أشهر مباراة\n"
        f"{r['famous']}\n"
        f"{_wrap(r['famous_note'])}\n\n"
        "🎯 الهداف التاريخي للمواجهة\n"
        f"{r['top_scorer']}\n\n"
        "🎨 أكثر صانع أهداف في المواجهة\n"
        f"{_assister(r['top_assister'])}\n\n"
        f"{note_block}"
        "📅 الأرقام حتى 6 ديسمبر 2026"
    )


H2H_LIST_TEXT = (
    "━━━ ⚔️ مواجهات مباشرة ━━━\n"
    "أشهر الديربيات والكلاسيكوهات في العالم 👇\n"
    "اختار مواجهة من تحت:"
)


def h2h_markup() -> InlineKeyboardMarkup:
    """قائمة المواجهات كلها في شاشة واحدة (زرين في الصف) + رجوع."""
    names = [r["name"] for r in data.H2H_RIVALRIES]
    kb = []
    for i in range(0, len(names), 2):
        row = [InlineKeyboardButton(names[i], callback_data=f"h2h:{i}")]
        if i + 1 < len(names):
            row.append(InlineKeyboardButton(names[i + 1], callback_data=f"h2h:{i + 1}"))
        kb.append(row)
    kb.append([InlineKeyboardButton("🔥 الأهلي × الزمالك في كل بطولة",
                                    callback_data="cairobycomp")])
    kb.append(_back_row("menu"))
    return InlineKeyboardMarkup(kb)


# --- بطاقات مختصرة جاهزة ---
PLAYER_CARDS = [_player_card(p) for p in data.PLAYERS]
COACH_CARDS = [_coach_card(c) for c in data.COACHES]
CLUB_CARDS = [_club_card(c) for c in data.CLUBS]
H2H_CARDS = [_h2h_card(r) for r in data.H2H_RIVALRIES]


def _leaders_line(s: dict) -> str:
    """سطر موسم واحد. لو السطر في سطر واحد قصير ونضيف يفضل كده
    (مثال: «2017-18 — صلاح 32 ⚽ / دي بروين 16 🎨»)،
    ولو طويل يتقسم: الهداف في سطر والصانع في سطر بمسافة بادئة،
    ولو قيمة واحدة لسه طويلة تتقسّم هي كمان عند حدود الكلمات.
    لو goals فاضي (موسم ملغى) يتعرض نص الهداف زي ما هو،
    ولو assister فاضي يتعرض «غير مسجلة» بدل اختراع رقم."""
    scorer = f"{s['scorer']} {s['goals']}" if s.get("goals") is not None else s["scorer"]
    ass = (
        f"{s['assister']} {s['assists']}"
        if s.get("assister")
        else "غير مسجلة"
    )
    one = f"• {s['season']} — {scorer} ⚽ / {ass} 🎨"
    if len(one) <= 64:
        return one
    scorer_line = f"  ⚽ {scorer}"
    ass_line = f"  🎨 {ass}"
    if len(scorer_line) > 64:
        scorer_line = _wrap(scorer_line, indent="    ")
    if len(ass_line) > 64:
        ass_line = _wrap(ass_line, indent="    ")
    return f"• {s['season']}:\n{scorer_line}\n{ass_line}"


def _leaders_card(league: str) -> str:
    """بطاقة دوري: 20 موسم — فاصل قصير كل 5 مواسم عشان الحيط
    الطويل يتكسر، وكل موسم في سطر (أو سطرين لو طويل)."""
    lines = [
        f"━━━ 🎯 {league} ━━━",
        "",
        "هداف وصانع أهداف كل موسم 👇",
        "",
    ]
    seasons = data.LEAGUE_SEASON_LEADERS[league]
    for i, s in enumerate(seasons):
        lines.append(_leaders_line(s))
        if (i + 1) % 5 == 0 and i + 1 < len(seasons):
            lines += ["", "┄┄┄┄┄", ""]
    lines += ["", "📅 الأرقام حتى 6 ديسمبر 2026"]
    return "\n".join(lines)


LEADERS_CARDS = {
    league: _leaders_card(league)
    for league in data.LEAGUE_SEASON_LEADERS
}

LEADERS_LIST_TEXT = (
    "━━━ 🎯 هدافو الدوريات ━━━\n"
    "هداف وصانع أهداف كل موسم — اختار الدوري 👇"
)


def leaders_markup() -> InlineKeyboardMarkup:
    kb = [[InlineKeyboardButton(f"⚽ {name}", callback_data=f"leaders:{name}")]
          for name in data.LEAGUE_SEASON_LEADERS]
    kb.append([InlineKeyboardButton("🏆 الهداف التاريخي لكل دوري", callback_data="alltime")])
    kb.append([InlineKeyboardButton("⭐ أفضل لاعب في كل موسم", callback_data="poty")])
    kb.append([InlineKeyboardButton("⚽ أكثر جول في موسم واحد", callback_data="seasonrecord")])
    kb.append(_back_row("menu"))
    return InlineKeyboardMarkup(kb)

# --- صفحات القوائم الجاهزة ---
WC_EDITION_PAGES = _pages(
    [f"• {e['year']}: {e['winner']} × {e['runner_up']} ({e['score']})"
     for e in data.WC_EDITIONS],
    "🏆 كأس العالم — كل النسخ",
)
WC_EDITION_CARDS = {
    e["year"]: (
        f"🏆 كأس العالم {e['year']} — {e['host']}\n"
        f"🥇 {e['winner']} × {e['runner_up']} ({e['score']})\n"
        f"⚽ الهداف: {e['top_scorer']}\n"
        f"🌟 أفضل لاعب: {e['best_player']}"
    )
    for e in data.WC_EDITIONS
}
WC_TITLES_TEXT = "🏆 كأس العالم — الأكثر تتويجًا\n" + "\n".join(
    f"• {name}: {n} ألقاب ({years})" for name, n, years in data.WC_TITLES
)
WC_SCORERS_TEXT = "⚽ الهدافون التاريخيون للمونديال\n" + "\n".join(
    f"• {name} — {g} هدفًا" for name, g in data.WC_TOP_SCORERS_ALL_TIME[:10]
)
WC_2026_TEXT = data.WC_2026_NOTE

UCL_PAGES = _pages(
    [f"• {y}: {w} × {r} ({s})" for y, w, r, s in data.UCL_WINNERS],
    "⭐ دوري أبطال أوروبا — الأبطال",
)
UCL_YEAR_CARDS = {
    y: f"⭐ دوري أبطال أوروبا {y}\n🥇 {w} × {r} ({s})"
    for y, w, r, s in data.UCL_WINNERS
}
UCL_TITLES_TEXT = "📊 الأكثر تتويجًا بدوري الأبطال\n" + "\n".join(
    f"• {name}: {n} ألقاب" for name, n in data.UCL_TITLES
)
UCL_SCORERS_TEXT = "⚽ الهدافون التاريخيون للبطولة\n" + "\n".join(
    f"• {name} — {g} هدفًا" for name, g in data.UCL_TOP_SCORERS_ALLTIME
)

BD_PAGES = _pages(
    [f"• {y}: {w} — {c}" for y, w, c in data.BALLON_DOR],
    "🥇 الكرة الذهبية — الفائزون",
)
BD_YEAR_CARDS = {
    y: f"🥇 الكرة الذهبية {y}\nالفائز: {w} — {c}"
    for y, w, c in data.BALLON_DOR
}
BD_MOST_TEXT = "📊 الأكثر فوزًا بالكرة الذهبية\n" + "\n".join(
    f"• {name}: {n} مرات ({years})" for name, n, years in data.BALLON_DOR_MOST
)

AFCON_PAGES = _pages(
    [f"• {y}: {w}" for y, w in data.AFCON_WINNERS],
    "🏆 كأس أمم إفريقيا — كل الأبطال",
)
AFCON_TITLES_TEXT = "📊 الأكثر تتويجًا بأمم إفريقيا\n" + "\n".join(
    f"• {name}: {n} ألقاب ({years})" for name, n, years in data.AFCON_TITLES
)
COPA_PAGES = _pages(
    [f"• {y}: {w}" for y, w in data.COPA_WINNERS],
    "🏆 كوبا أمريكا — كل الأبطال",
)
COPA_TITLES_TEXT = "📊 الأكثر تتويجًا بكوبا أمريكا\n" + "\n".join(
    f"• {name}: {n} ألقاب" for name, n in data.COPA_TITLES
)
EURO_PAGES = _pages(
    [f"• {y}: {w}" for y, w in data.EURO_WINNERS],
    "🏆 اليورو — كل الأبطال",
)
EURO_TITLES_TEXT = "📊 الأكثر تتويجًا باليورو\n" + "\n".join(
    f"• {name}: {n} ألقاب ({years})" for name, n, years in data.EURO_TITLES
)
TR_PAGES = {"afcon": AFCON_PAGES, "copa": COPA_PAGES, "euro": EURO_PAGES}
TR_TITLES = {"afcon": AFCON_TITLES_TEXT, "copa": COPA_TITLES_TEXT, "euro": EURO_TITLES_TEXT}
TR_NAMES = {"afcon": "كأس أمم إفريقيا", "copa": "كوبا أمريكا", "euro": "اليورو"}

LEAGUE_PAGES = {
    name: _pages(
        [f"• {s}: {t}" for s, t in lg["champions"]],
        f"🌍 {name} — الأبطال",
    )
    for name, lg in data.LEAGUES.items()
}

RECORD_PAGES = _pages(list(data.RECORDS), "📊 أرقام قياسية في الكورة")

EG = data.EGYPT_LEAGUE
EG_OVERVIEW_TEXT = (
    "🇪🇬 الدوري المصري الممتاز\n"
    f"{EG['started']}\n"
    f"{EG['most_titles_note']}\n\n"
    "🏆 الأندية الفائزة بالدوري (غير الأهلي):\n"
    + "\n".join(f"• {n}: {c} ألقاب" for n, c, _y in EG["other_winners"])
)
EG_CHAMP_PAGES = _pages(
    [f"• {s}: {t}" for s, t in EG["recent_champions"]],
    "🇪🇬 الدوري المصري — الأبطال (2000–2025)",
)
EG_SCORERS_TEXT = "⚽ الهدافون التاريخيون للدوري المصري\n" + "\n".join(
    f"• {n} — {g}" for n, g in EG["all_time_top_scorers"]
)
EG_DERBY_TEXT = (
    "⚽ ديربي القاهرة: الأهلي × الزمالك\n"
    "أقدم وأشهر ديربي في إفريقيا والوطن العربي.\n"
    "• الأهلي متفوق تاريخيًا في عدد مرات الفوز.\n"
    "• أشهر هدافي الديربي: حسام حسن وأبو تريكة، وعبد الحليم علي."
)
EG_LEGENDS_TEXT = "🌟 أساطير الكرة المصرية\n" + "\n".join(
    f"• {n}: {note}" for n, note in EG["egypt_legends"]
)


# ------------------------------------------------------------------ لوحات
def _back_row(parent_cb: str) -> list:
    """صف رجوع واحد: رجوع للقسم + الرئيسية."""
    return [InlineKeyboardButton("⬅️ رجوع", callback_data=parent_cb),
            InlineKeyboardButton("🏠 الرئيسية", callback_data="menu")]


def _pager_row(prefix: str, page: int, total: int) -> list:
    row = []
    if page > 0:
        row.append(InlineKeyboardButton("◀️ السابق", callback_data=f"{prefix}:{page - 1}"))
    if page < total - 1:
        row.append(InlineKeyboardButton("التالي ▶️", callback_data=f"{prefix}:{page + 1}"))
    return row


def _list_markup(prefix: str, page: int, total: int, parent_cb: str) -> InlineKeyboardMarkup:
    kb = []
    nav = _pager_row(prefix, page, total)
    if nav:
        kb.append(nav)
    kb.append(_back_row(parent_cb))
    return InlineKeyboardMarkup(kb)


def main_menu_markup() -> InlineKeyboardMarkup:
    kb = [
        [InlineKeyboardButton("🏆 بطولات", callback_data="cat:tour"),
         InlineKeyboardButton("⭐ لاعبين", callback_data="cat:players")],
        [InlineKeyboardButton("🏟️ أندية ومدربين", callback_data="cat:clubs"),
         InlineKeyboardButton("🇪🇬 الكورة المصرية", callback_data="cat:egypt")],
        [InlineKeyboardButton("📊 أرقام ومعلومة", callback_data="cat:records"),
         InlineKeyboardButton("🔍 بحث", callback_data="howsearch")],
        [InlineKeyboardButton("⚽ معلومة اليوم", callback_data="today"),
         InlineKeyboardButton("🌟 لاعب اليوم", callback_data="playeroftheday")],
        [InlineKeyboardButton("⚖️ مقارنة لاعبين", callback_data="compare"),
         InlineKeyboardButton("⚖️ مقارنة أندية", callback_data="compareclubs")],
        [InlineKeyboardButton("🐐 ميسي 🆚 رونالدو", callback_data="messironaldo")],
        [InlineKeyboardButton("⚖️ مقارنة منتخبات", callback_data="comparenations"),
         InlineKeyboardButton("⚖️ مقارنة دوريات", callback_data="compareleagues")],
        [InlineKeyboardButton("⚖️ مقارنة مدربين", callback_data="comparecoaches")],
        [InlineKeyboardButton("⚔️ مواجهات مباشرة", callback_data="h2h")],
        [InlineKeyboardButton("🎯 هدافو الدوريات", callback_data="leaders")],
        [InlineKeyboardButton("⭐ مفضلتي", callback_data="myfavs")],
        [InlineKeyboardButton("🌍 خدمات", callback_data="cat:services")],
        [InlineKeyboardButton("❓ مساعدة", callback_data="help")],
    ]
    return InlineKeyboardMarkup(kb)


def back_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([_back_row("menu")])


# ------------------------------------------------------------------ شاشات
START_TEXT = (
    "━━━ ⚽ موسوعة الكورة ━━━\n\n"
    "موسوعة كروية كاملة بالعربي —\n"
    "بطولات، لاعبين، أندية، وأرقام قياسية.\n\n"
    "👑 من إعداد علي إبراهيم\n\n"
    "━━━━━━━━━━━━━━━━━\n"
    "👇 اختار من القائمة:"
)

HELP_TEXT = (
    "━━━ ❓ مساعدة سريعة ━━━\n"
    "\n"
    "اكتب /start عشان تفتح القائمة الرئيسية وتختار منها.\n"
    "أو ابحث على طول: /search الاسم (مثال: /search صلاح)\n"
    "أو قارن بين لاعبين: /compare ميسي ضد رونالدو\n"
    "أو قارن بين ناديين: /compareclubs الأهلي ضد الزمالك\n"
    "أو قارن بين منتخبين: /comparenations البرازيل ضد الأرجنتين\n"
    "أو شوف المواجهات المباشرة بين الفرق: /h2h\n"
    "أو شوف الأهلي ضد الزمالك في كل بطولة: /cairobycomp\n"
    "أو شوف هداف وصانع أهداف كل موسم في الدوريات: /leaders\n"
    "أو شوف الفرق اللي فازت بالثلاثية: /trebles\n"
    "أو شوف أكثر جول في موسم واحد بكل دوري: /seasonrecord\n"
    "أو شوف تشكيلة الأحلام في التاريخ: /dreamxi\n"
    "أو شوف الهداف التاريخي لكل دوري: /alltime\n"
    "أو شوف هداف كل منتخب عبر التاريخ: /ntopscorers\n"
    "أو شوف أغلى الصفقات في التاريخ: /transfers\n"
    "أو شوف لاعب اليوم: /playeroftheday\n"
    "أو لاعب عشوائي: /randomplayer\n"
    "أو شوف اللاعبين حسب المركز: /position مهاجم\n"
    "أو حسب الجنسية: /nationality البرازيل\n"
    "أو ضيف لاعب أو نادي للمفضلة: /fav صلاح\n"
    "أو شوف مفضلتك: /myfavs\n"
    "أو شوف أكثر اللاعبين تتويجًا في التاريخ: /decorated\n"
    "أو شوف ميسي ضد رونالدو بالتفصيل: /messironaldo\n"
    "أو شوف أعياد ميلاد لاعبي الموسوعة النهاردة: /birthdays\n"
    "أو شوف إيه اللي حصل في مثل هذا اليوم: /onthisday\n"
    "أو قارن بين دوريين: /compareleagues الإنجليزي ضد الإسباني\n"
    "أو شوف تشكيلة أفضل 11 لاعب لمنتخب: /ntxi البرازيل\n"
    "أو شوف أطول سلسلة بلا هزيمة في التاريخ: /unbeaten\n"
    "أو شوف أكبر نتائج في التاريخ: /bigwins\n"
    "أو شوف عائلات الكورة (إخوات وأب وابنه): /families\n"
    "أو شوف محطات في تاريخ الكورة: /history\n"
    "أو شوف الأهلي في كاس العالم للأندية: /ahlywc\n"
    "أو شوف كاس العالم 2026 بالتفصيل: /wc2026\n"
    "أو قارن بين مدربين: /comparecoaches غوارديولا ضد أنشيلوتي\n"
    "أو شوف هداف دوري الأبطال كل موسم: /uclscorers\n"
    "أو شوف أفضل لاعب في كل موسم: /poty\n"
    "أو شوف هداف كاس العالم في كل نسخة: /wcscorers\n"
    "أو شوف أفضل لاعب في كل مونديال: /wcbest\n"
    "أو شوف اللي فازوا بكاس العالم مرتين: /twotimewc\n"
    "أو شوف الكرة الذهبية بالتفصيل (أول 3 كل سنة): /ballondor\n"
    "أو شوف تشكيلة كل عقد: /decadexi\n"
    "أو شوف أكتر لاعب لعب ماتشات في التاريخ: /mostapps\n"
    "أو شوف تشكيلة الدوري المصري عبر التاريخ: /egyptxi\n"
    "أو شوف أفضل 10 هدافين في تاريخ الدوري المصري: /egyscorers\n"
    "أو شوف سجل مصر في كاس العالم: /egyptwc\n"
    "أو شوف أرقام لا تُكسر: /unbreakable\n"
    "أو شوف أرقام كاس العالم القياسية: /wcrecords\n"
    "أو شوف أسرع هدف في كل بطولة: /fastestgoals\n"
    "أو شوف أكتر لاعب فاز بدوري الأبطال: /mostucl\n"
    "أو شوف اللاعبين اللي لعبوا في 5 مونديالات: /fivewc\n"
    "أو شوف أفضل 10 لاعبين أفارقة في التاريخ: /africanxi\n"
    "أو شوف أفضل 10 لاعبين عرب في التاريخ: /arabxi\n"
    "أو شوف أفضل 10 حراس في التاريخ: /topgk\n"
    "أو شوف تشكيلة العالم الحالية 2026: /worldxi2026\n"
    "أو شوف تشكيلة إفريقيا والعرب عبر التاريخ: /africaarabxi\n"
    "أو شوف نهائيات دوري الأبطال: /uclfinals\n"
    "أو شوف نهائيات كاس العالم: /wcfinals\n"
    "أو شوف أبطال إفريقيا للأندية: /caftitles\n"
    "أو شوف نهائيات أمم إفريقيا: /afconfinals\n"
    "أو شوف أفضل لاعب إفريقي كل سنة: /africanpoty\n"
    "أو شوف مصر في كأس أمم إفريقيا: /egyptafcon\n"
    "أو شوف أفضل 10 لاعبين في الدوري المصري: /egytop10\n"
    "أو شوف أرقام الدوري المصري القياسية: /egyleaguerecords\n"
    "أو شوف أطول سلسلة تهديف متتالية: /scoringstreak\n"
    "أو شوف أكتر أهداف في ماتش واحد: /onematch\n"
    "أو شوف أكتر مدرب فاز بدوري الأبطال: /mostuclcoach\n"
    "أو شوف أفضل لاعب في دوري الأبطال كل موسم: /uclbest\n"
    "أو شوف أشهر 10 مباريات في تاريخ كاس العالم: /bestwcmatches\n"
    "أو شوف أغلى صفقة في التاريخ لكل مركز: /priciest\n"
    "أو شوف أوقات الصلاة: /pray\n"
    "أو شوف الطقس: /weather\n"
    "أو حوّل بين العملات: /convert\n"
    "أو شوف التاريخ الهجري: /hijri\n"
    "أو استخدم الحاسبة: /calc\n"
    "أو اسمع نكتة مصرية: /joke\n"
    "أو شوف توقيت العالم: /worldclock\n"
    "أو اقرأ الأذكار: /azkar"
)

TOUR_MENU_TEXT = "━━━ 🏆 بطولات ━━━\nاختار البطولة من تحت 👇"
CLUBS_MENU_TEXT = "━━━ 🏟️ أندية ومدربين ━━━\nاختار من تحت 👇"
EGYPT_MENU_TEXT = "━━━ 🇪🇬 الكورة المصرية ━━━\nاختار من تحت 👇"
RECORDS_MENU_TEXT = "━━━ 📊 أرقام ومعلومة ━━━\nاختار من تحت 👇"
WC_MENU_TEXT = "━━━ 🏆 كأس العالم ━━━\nاختار من تحت 👇"
UCL_MENU_TEXT = "━━━ ⭐ دوري أبطال أوروبا ━━━\nاختار من تحت 👇"
BD_MENU_TEXT = "━━━ 🥇 الكرة الذهبية ━━━\nاختار من تحت 👇"
LEAGUES_MENU_TEXT = "━━━ 🌍 الدوريات الكبرى ━━━\nاختار الدوري من تحت 👇"
TR_MENU_TEXT = "━━━ 🏅 بطولات المنتخبات ━━━\nاختار البطولة من تحت 👇"


def tour_menu_markup():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🏆 كأس العالم", callback_data="wc"),
         InlineKeyboardButton("⭐ دوري الأبطال", callback_data="ucl")],
        [InlineKeyboardButton("🥇 الكرة الذهبية", callback_data="bd"),
         InlineKeyboardButton("🏅 بطولات المنتخبات", callback_data="tr")],
        [InlineKeyboardButton("⭐ نهائيات دوري الأبطال", callback_data="uclfinals"),
         InlineKeyboardButton("🏆 نهائيات كاس العالم", callback_data="wcfinals")],
        [InlineKeyboardButton("🏆 أبطال إفريقيا للأندية", callback_data="caftitles"),
         InlineKeyboardButton("🏆 نهائيات أمم إفريقيا", callback_data="afconfinals")],
        [InlineKeyboardButton("🌍 الدوريات الكبرى", callback_data="lg")],
        [InlineKeyboardButton("📜 محطات في تاريخ الكورة", callback_data="history")],
        _back_row("menu"),
    ])


def wc_menu_markup():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📋 كل النسخ", callback_data="wc:list:0"),
         InlineKeyboardButton("🏆 الأكثر تتويجًا", callback_data="wc:titles")],
        [InlineKeyboardButton("⚽ الهدافون التاريخيون", callback_data="wc:scorers"),
         InlineKeyboardButton("📅 مونديال 2026", callback_data="wc:2026")],
        [InlineKeyboardButton("⚽ هداف كل نسخة", callback_data="wcscorers"),
         InlineKeyboardButton("📊 أرقام كاس العالم القياسية", callback_data="wcrecords")],
        [InlineKeyboardButton("⭐ أفضل لاعب كل نسخة", callback_data="wcbest"),
         InlineKeyboardButton("🏆 فازوا بالمونديال مرتين", callback_data="twotimewc")],
        [InlineKeyboardButton("🏆 مونديال 2026 بالتفصيل", callback_data="wc:2026detail")],
        [InlineKeyboardButton("🏆 أشهر 10 مباريات في المونديال", callback_data="bestwcmatches")],
        _back_row("cat:tour"),
    ])


def ucl_menu_markup():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📋 كل الأبطال", callback_data="ucl:list:0"),
         InlineKeyboardButton("🏆 الأكثر تتويجًا", callback_data="ucl:titles")],
        [InlineKeyboardButton("⚽ الهدافون التاريخيون", callback_data="ucl:scorers")],
        [InlineKeyboardButton("⚽ هداف كل موسم", callback_data="uclscorers")],
        [InlineKeyboardButton("⭐ أفضل لاعب كل موسم", callback_data="uclbest")],
        [InlineKeyboardButton("👔 أكتر مدرب فاز باللقب", callback_data="mostuclcoach")],
        _back_row("cat:tour"),
    ])


def bd_menu_markup():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📋 كل الفائزين", callback_data="bd:list:0"),
         InlineKeyboardButton("🏆 الأكثر فوزًا", callback_data="bd:most")],
        [InlineKeyboardButton("🥇 أول 3 في كل سنة", callback_data="ballondor")],
        _back_row("cat:tour"),
    ])


def tr_menu_markup():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🏆 كأس أمم إفريقيا", callback_data="tr:afcon"),
         InlineKeyboardButton("🏆 كوبا أمريكا", callback_data="tr:copa")],
        [InlineKeyboardButton("🏆 نهائيات أمم إفريقيا", callback_data="afconfinals")],
        [InlineKeyboardButton("🏆 كأس أمم أوروبا", callback_data="tr:euro")],
        [InlineKeyboardButton("⚽ هدافو المنتخبات", callback_data="ntopscorers")],
        [InlineKeyboardButton("⭐ تشكيلة منتخب (أفضل 11)", callback_data="ntxi")],
        _back_row("cat:tour"),
    ])


def leagues_menu_markup():
    kb = [[InlineKeyboardButton(f"⚽ {name}", callback_data=f"lg:{name}")]
          for name in data.LEAGUES]
    kb.append(_back_row("cat:tour"))
    return InlineKeyboardMarkup(kb)


def clubs_menu_markup():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🏟️ أكبر الأندية", callback_data="cl:list:0"),
         InlineKeyboardButton("👔 أشهر المدربين", callback_data="co:list:0")],
        _back_row("menu"),
    ])


def egypt_menu_markup():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📋 نظرة عامة", callback_data="eg:main"),
         InlineKeyboardButton("🏆 أبطال 2000–2025", callback_data="eg:champ:0")],
        [InlineKeyboardButton("⚽ الهدافون التاريخيون", callback_data="eg:scorers"),
         InlineKeyboardButton("🔥 ديربي القاهرة", callback_data="eg:derby")],
        [InlineKeyboardButton("⚽ أفضل 10 هدافين في التاريخ", callback_data="egyscorers")],
        [InlineKeyboardButton("🌟 أساطير مصر", callback_data="eg:legends")],
        [InlineKeyboardButton("🇪🇬 مصر في كاس العالم", callback_data="egyptwc")],
        [InlineKeyboardButton("⭐ تشكيلة الدوري المصري عبر التاريخ", callback_data="egyptxi")],
        [InlineKeyboardButton("🏆 مصر في أمم إفريقيا", callback_data="egyptafcon")],
        [InlineKeyboardButton("⭐ أفضل 10 في الدوري المصري", callback_data="egytop10"),
         InlineKeyboardButton("📊 أرقام الدوري القياسية", callback_data="egyleaguerecords")],
        [InlineKeyboardButton("🔴 الأهلي في مونديال الأندية", callback_data="eg:ahlywc")],
        _back_row("menu"),
    ])


def records_menu_markup():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📊 الأرقام القياسية", callback_data="rec:0"),
         InlineKeyboardButton("🎲 معلومة عشوائية", callback_data="random")],
        [InlineKeyboardButton("🏅 لوحة الشرف", callback_data="top")],
        [InlineKeyboardButton("🌟 تشكيلة الأحلام", callback_data="dreamxi"),
         InlineKeyboardButton("💰 أغلى الصفقات", callback_data="transfers")],
        [InlineKeyboardButton("💰 أغلى صفقة لكل مركز", callback_data="priciest")],
        [InlineKeyboardButton("👑 أكثر اللاعبين تتويجًا", callback_data="decorated")],
        [InlineKeyboardButton("🏟️ أكتر لاعب لعب ماتشات", callback_data="mostapps"),
         InlineKeyboardButton("💎 أرقام لا تُكسر", callback_data="unbreakable")],
        [InlineKeyboardButton("🔥 أطول سلسلة تهديف", callback_data="scoringstreak"),
         InlineKeyboardButton("🎯 أكتر أهداف في ماتش واحد", callback_data="onematch")],
        [InlineKeyboardButton("⚡ أسرع هدف في كل بطولة", callback_data="fastestgoals"),
         InlineKeyboardButton("👑 أكتر لاعب فاز بالأبطال", callback_data="mostucl")],
        [InlineKeyboardButton("🌍 لاعبو الـ5 مونديالات", callback_data="fivewc")],
        [InlineKeyboardButton("⭐ تشكيلة كل عقد", callback_data="decadexi")],
        [InlineKeyboardButton("🎂 أعياد ميلاد اليوم", callback_data="birthdays"),
         InlineKeyboardButton("📅 في مثل هذا اليوم", callback_data="onthisday")],
        [InlineKeyboardButton("🛡️ أطول سلسلة بلا هزيمة", callback_data="unbeaten"),
         InlineKeyboardButton("💥 أكبر نتائج في التاريخ", callback_data="bigwins")],
        [InlineKeyboardButton("👪 عائلات الكورة", callback_data="families")],
        [InlineKeyboardButton("🏆 الفرق اللي فازت بالثلاثية", callback_data="trebles"),
         InlineKeyboardButton("⚽ أكثر جول في موسم واحد", callback_data="seasonrecord")],
        _back_row("menu"),
    ])


def _name_grid(items, prefix: str, page: int, per_page: int, parent_cb: str):
    """شبكة أزرار أسماء (زرين في الصف) لصفحة من قائمة، مع تنقّل."""
    start = page * per_page
    chunk = items[start:start + per_page]
    kb = []
    for i in range(0, len(chunk), 2):
        row = [InlineKeyboardButton(chunk[i], callback_data=f"{prefix}:{start + i}")]
        if i + 1 < len(chunk):
            row.append(InlineKeyboardButton(chunk[i + 1], callback_data=f"{prefix}:{start + i + 1}"))
        kb.append(row)
    total = (len(items) + per_page - 1) // per_page
    nav = _pager_row(f"{prefix}list", page, total)
    if nav:
        kb.append(nav)
    kb.append(_back_row(parent_cb))
    return InlineKeyboardMarkup(kb), total


def players_markup(page: int, ctx=None):
    if ctx is not None:
        ctx.user_data["leg_page"] = page
    names = [p["name"] for p in data.PLAYERS]
    kb, _ = _name_grid(names, "pl", page, PER_PAGE, "menu")
    rows = [[InlineKeyboardButton("🌍 أفضل 10 لاعبين أفارقة",
                                  callback_data="africanxi"),
             InlineKeyboardButton("🌍 أفضل 10 لاعبين عرب",
                                  callback_data="arabxi")],
            [InlineKeyboardButton("🌍⚽ تشكيلة إفريقيا والعرب عبر التاريخ",
                                  callback_data="africaarabxi")]]
    rows.append([InlineKeyboardButton("🧤 أفضل حراس في التاريخ",
                                      callback_data="topgk"),
                 InlineKeyboardButton("🌍 تشكيلة العالم الحالية 2026",
                                      callback_data="worldxi2026")])
    rows.append([InlineKeyboardButton("🥇 أفضل لاعب إفريقي كل سنة",
                                      callback_data="africanpoty")])
    rows.append([InlineKeyboardButton("🎲 لاعب عشوائي",
                                      callback_data="randomplayer")])
    rows += kb.inline_keyboard
    return InlineKeyboardMarkup(rows)

def coaches_markup(page: int, ctx=None):
    if ctx is not None:
        ctx.user_data["co_page"] = page
    names = [c["name"] for c in data.COACHES]
    kb, _ = _name_grid(names, "co", page, PER_PAGE, "cat:clubs")
    return kb


def clubs_markup(page: int, ctx=None):
    if ctx is not None:
        ctx.user_data["cl_page"] = page
    names = [f"{c['name']}" for c in data.CLUBS]
    kb, _ = _name_grid(names, "cl", page, PER_PAGE, "cat:clubs")
    return kb


def players_text(page: int) -> str:
    total = (len(data.PLAYERS) + PER_PAGE - 1) // PER_PAGE
    return (f"━━━ ⭐ أساطير الكورة ━━━\n"
            f"اختار لاعب من تحت 👇\n"
            f"— صفحة {page + 1} من {total}")


def coaches_text(page: int) -> str:
    total = (len(data.COACHES) + PER_PAGE - 1) // PER_PAGE
    return (f"━━━ 👔 أشهر المدربين ━━━\n"
            f"اختار مدرب من تحت 👇\n"
            f"— صفحة {page + 1} من {total}")


def clubs_text(page: int) -> str:
    total = (len(data.CLUBS) + PER_PAGE - 1) // PER_PAGE
    return (f"━━━ 🏟️ أكبر الأندية ━━━\n"
            f"اختار نادٍ من تحت 👇\n"
            f"— صفحة {page + 1} من {total}")


def league_screen(name: str, page: int = 0):
    """شاشة دوري: الهداف التاريخي + صفحة من الأبطال."""
    lg = data.LEAGUES[name]
    pages = LEAGUE_PAGES[name]
    text = (
        f"━━━ 🌍 {name} ━━━\n"
        f"⚽ الهداف التاريخي: {lg['top_scorer']}\n\n"
        f"{pages[page]}"
    )
    kb = []
    nav = _pager_row(f"lgp:{name}", page, len(pages))
    if nav:
        kb.append(nav)
    kb.append(_back_row("lg"))
    return text, InlineKeyboardMarkup(kb)


async def _edit(query, text: str, reply_markup=None):
    """تعديل آمن: تجاهل خطأ «الرسالة لم تتغير» بدل ما يوقع البوت.
    لو النص طويل، بيتقسم أجزاء مرقمة (1/2) بدل ما يتقص — الجزء الأول
    بيعدّل نفس الرسالة، والباقي رسائل جديدة بعده."""
    parts = _chunks(text)
    try:
        await query.edit_message_text(
            parts[0], reply_markup=reply_markup if len(parts) == 1 else None)
    except BadRequest:
        pass
    for i, part in enumerate(parts[1:], 2):
        await query.message.reply_text(
            part,
            reply_markup=reply_markup if i == len(parts) else None,
        )


async def _reply(message, text: str, reply_markup=None):
    """إرسال نص (جديد) مع تقسيمه أجزاء مرقمة لو طويل، بدون قص."""
    parts = _chunks(text)
    for i, part in enumerate(parts, 1):
        await message.reply_text(
            part,
            reply_markup=reply_markup if i == len(parts) else None,
        )


# ------------------------------------------------------------------ أوامر
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # بوت عادي زي بقية البوتات: زرار START بتاع تليجرام،
    # والرسالة الأولى بتشيل أي لوحة أزرار قديمة كانت ظاهرة تحت
    # (للي شافوا اللوحة القديمة)، وبعدها القائمة الرئيسية بأزرارها.
    if update.effective_user is not None:
        _record_user(update.effective_user)
    await update.message.reply_text(
        "⚽ أهلاً بيك في موسوعة الكورة!",
        reply_markup=ReplyKeyboardRemove(),
    )
    await update.message.reply_text(START_TEXT, reply_markup=main_menu_markup())


async def stats_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /stats — مخفي، لصاحب البوت بس (ADMIN_ID من متغيرات البيئة)."""
    user = update.effective_user
    if user is None or not ADMIN_ID or str(user.id) != ADMIN_ID:
        await update.message.reply_text("الأمر ده لصاحب البوت بس 👑")
        return
    total_users = len(USERS)
    total_starts = sum(r.get("starts", 0) for r in USERS.values())
    recent = sorted(
        USERS.values(), key=lambda r: r.get("last_seen", ""), reverse=True
    )[:10]
    lines = [
        "━━━ 📊 إحصائيات البوت ━━━",
        "",
        f"👥 عدد المستخدمين: {total_users}",
        f"▶️ إجمالي ضغطات /start: {total_starts}",
        "",
        "🕐 آخر 10 مستخدمين:",
    ]
    for r in recent:
        name = r.get("first_name", "") or "بدون اسم"
        uname = f" (@{r['username']})" if r.get("username") else ""
        lines.append(f"• {name}{uname} — {r.get('last_seen', '')}")
    await update.message.reply_text("\n".join(lines)[:4000])


# ------------------------------------------------------------------ لوحة الشرف ومعلومة اليوم
_MEDALS = ["🥇", "🥈", "🥉"]


def _top_board_text() -> str:
    """لوحة الشرف: أكتر 10 مستخدمين نشاطًا — الاسم الأول بس،
    من غير يوزرنيم ولا أرقام تعريف ولا أعداد تفاعلات."""
    ranked = sorted(
        (r for r in USERS.values() if r.get("interactions", 0) > 0),
        key=lambda r: r.get("interactions", 0),
        reverse=True,
    )[:10]
    lines = [
        "━━━ 🏅 لوحة الشرف ━━━",
        "",
        "أكتر 10 ناس نشاطًا في البوت 👏",
        "",
    ]
    if not ranked:
        lines.append("لسه مفيش حد في اللوحة — كن أول واحد! ⚽")
        return "\n".join(lines)
    for i, r in enumerate(ranked, 1):
        name = (r.get("first_name") or "بدون اسم").strip()
        medal = f" {_MEDALS[i - 1]}" if i <= 3 else ""
        lines.append(f"{i}. {name}{medal}")
    return "\n".join(lines)[:4000]


def _today_fact(d=None) -> str:
    """معلومة اليوم: حتمية من يوم السنة، فكل المستخدمين يشوفوا
    نفس المعلومة في نفس اليوم."""
    d = d or _cairo_today()
    return data.RANDOM_FACTS[d.timetuple().tm_yday % len(data.RANDOM_FACTS)]


def _today_text(d=None) -> str:
    return "━━━ ⚽ معلومة اليوم ━━━\n\n" + _today_fact(d)


async def top_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /top — مخفي، بيعرض لوحة الشرف."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(_top_board_text(), reply_markup=back_markup())


async def today_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /today — مخفي، بيعرض معلومة اليوم."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(_today_text(), reply_markup=back_markup())


async def menu_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /menu — نفس القائمة الرئيسية زي /start بالظبط."""
    await start(update, context)


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(HELP_TEXT, reply_markup=back_markup())


async def worldcup_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(WC_MENU_TEXT, reply_markup=wc_menu_markup())


async def ucl_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(UCL_MENU_TEXT, reply_markup=ucl_menu_markup())


async def ballondor_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /ballondor — الكرة الذهبية بالتفصيل (أول 3 في كل سنة
    1956–2026)، في رسالتين: 1956–1990 و1991–2026.
    ملاحظة: /ballondor كان قبل كده بيفتح قايمة الكرة الذهبية؛
    القايمة لسه موجودة من زرار 🥇 الكرة الذهبية في قسم البطولات."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await _reply(update.message, BALLON_DOR_PART1_TEXT, _ballondor_markup(0))
    await _reply(update.message, BALLON_DOR_PART2_TEXT, _ballondor_markup(1))


async def legends_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        players_text(0), reply_markup=players_markup(0, context))


async def egypt_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(EGYPT_MENU_TEXT, reply_markup=egypt_menu_markup())


async def leagues_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(LEAGUES_MENU_TEXT, reply_markup=leagues_menu_markup())


async def tournaments_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(TR_MENU_TEXT, reply_markup=tr_menu_markup())


async def coaches_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        coaches_text(0), reply_markup=coaches_markup(0, context))


async def clubs_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        clubs_text(0), reply_markup=clubs_markup(0, context))


async def records_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        RECORD_PAGES[0],
        reply_markup=_list_markup("rec", 0, len(RECORD_PAGES), "menu"))


async def random_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    fact = random.choice(data.RANDOM_FACTS)
    kb = [[InlineKeyboardButton("🎲 معلومة تانية", callback_data="random")],
          _back_row("menu")]
    await update.message.reply_text(fact, reply_markup=InlineKeyboardMarkup(kb))


# ------------------------------------------------------------------ البحث
def search_all(query: str):
    """بحث في كل البيانات — يرجع قائمة (تسمية قصيرة، callback) بحد أقصى 5 نتائج
    معروضة، وكل نتيجة زر يفتح بطاقتها مباشرة."""
    q = normalize(query)
    results = []
    if not q:
        return results

    for i, p in enumerate(data.PLAYERS):
        names = [p["name"]] + p.get("aliases", [])
        if any(q in normalize(n) or normalize(n) in q for n in names):
            results.append((f"⭐ {p['name']} — لاعب", f"pl:{i}"))
    for i, c in enumerate(data.COACHES):
        names = [c["name"]] + c.get("aliases", [])
        if any(q in normalize(n) or normalize(n) in q for n in names):
            results.append((f"👔 {c['name']} — مدرب", f"co:{i}"))
    for i, c in enumerate(data.CLUBS):
        names = [c["name"]] + c.get("aliases", [])
        if any(q in normalize(n) or normalize(n) in q for n in names):
            results.append((f"🏟️ {c['name']} — نادٍ", f"cl:{i}"))

    m = re.search(r"(19\d\d|20\d\d)", q)
    year_q = m.group(1) if m else None
    for e in data.WC_EDITIONS:
        if (year_q and str(e["year"]) == year_q) or str(e["year"]) == q \
                or q in normalize(e["winner"]) or q in normalize(e["host"]):
            results.append((f"🏆 كأس العالم {e['year']} — {e['winner']}", f"wc:ed:{e['year']}"))
    for year, winner, club in data.BALLON_DOR:
        if (year_q and str(year) == year_q) or str(year) == q or q in normalize(winner):
            results.append((f"🥇 الكرة الذهبية {year} — {winner}", f"bd:y:{year}"))
    for year, winner, runner, score in data.UCL_WINNERS:
        if (year_q and str(year) == year_q) or str(year) == q or q in normalize(winner):
            results.append((f"⭐ دوري الأبطال {year} — {winner}", f"ucl:y:{year}"))
    if "افريقيا" in q:
        results.append(("🏆 كأس أمم إفريقيا — كل الأبطال", "tr:afcon"))
    if "كوبا" in q or "امريكا" in q:
        results.append(("🏆 كوبا أمريكا — كل الأبطال", "tr:copa"))
    if "يورو" in q or ("اوروبا" in q and "ابطال" not in q):
        results.append(("🏆 اليورو — كل الأبطال", "tr:euro"))
    for name in data.LEAGUES:
        if q in normalize(name):
            results.append((f"🌍 {name}", f"lg:{name}"))
    if "مصر" in q:
        results.append(("🇪🇬 الدوري المصري", "eg:main"))
    return results


async def search_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = " ".join(context.args) if context.args else ""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    if not query:
        await update.message.reply_text(
            "🔍 اكتب اسم اللي بتدور عليه بعد الأمر، زي كده:\n"
            "/search صلاح\n/search ريال مدريد\n/search كأس العالم 2022\n/search غوارديولا",
            reply_markup=back_markup(),
        )
        return
    results = search_all(query)
    if not results:
        await update.message.reply_text(
            f"😕 ملقيتش «{query}» في الموسوعة.\n"
            "جرّب اسم تاني، أو اكتب الاسم كامل، أو شوف الأقسام من /start.",
            reply_markup=back_markup(),
        )
        return
    shown = results[:5]
    lines = [f"🔍 نتائج البحث عن «{query}»:"]
    kb = []
    for n, (label, cb) in enumerate(shown, 1):
        lines.append(f"{n}. {label}")
        kb.append([InlineKeyboardButton(label, callback_data=cb)])
    if len(results) > len(shown):
        lines.append(f"\n📌 وفي {len(results) - len(shown)} نتائج كمان — ضيّق كلمة البحث.")
    kb.append(_back_row("menu"))
    await update.message.reply_text("\n".join(lines), reply_markup=InlineKeyboardMarkup(kb))


async def howsearch(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🔍 للبحث اكتب في الشات:\n/search + الاسم اللي بتدور عليه\n\nمثال:\n/search صلاح\n/search ميسي\n/search ريال مدريد\n/search كأس العالم 2022",
        reply_markup=back_markup(),
    )


# ------------------------------------------------------------------ مقارنة لاعبين
COMPARE_PROMPT = (
    "━━━ ⚖️ مقارنة لاعبين ━━━\n\n"
    "اكتب اسمين بالشكل ده:\n"
    "ميسي ضد رونالدو\n\n"
    "مثال تاني:\n"
    "صلاح ضد أبو تريكة"
)


def _split_compare_input(text: str):
    """قسّم نص المقارنة لاسمين — الفاصل: ضد / مقابل / vs / × / ، / ,."""
    parts = re.split(
        r"\s*(?:ضد|مقابل|×|،|,)\s*|\s+(?:vs|x)\s+",
        text.strip(), flags=re.IGNORECASE,
    )
    parts = [p.strip() for p in parts if p.strip()]
    if len(parts) != 2:
        return None
    return parts[0], parts[1]


def _find_player(q: str):
    """لاقي لاعب بالاسم أو الكنية — نفس منطق البحث:
    تطابق تام أولًا، بعدين تطابق جزئي بترتيب الموسوعة."""
    qn = normalize(q)
    if not qn:
        return None
    for p in data.PLAYERS:
        names = [p["name"]] + p.get("aliases", [])
        if any(normalize(n) == qn for n in names):
            return p
    for p in data.PLAYERS:
        names = [p["name"]] + p.get("aliases", [])
        if any(qn in normalize(n) or normalize(n) in qn for n in names):
            return p
    return None


def _suggest_players(q: str, limit: int = 5):
    """أقرب أسماء لاعبين لنص مش موجود — للاقتراح بدل الفشل الصامت."""
    qn = normalize(q)
    if not qn:
        return []
    pool = []
    for p in data.PLAYERS:
        for n in [p["name"]] + p.get("aliases", []):
            pool.append((normalize(n), p["name"]))
    labels = [lbl for lbl, _ in pool]
    out = []
    for lbl in difflib.get_close_matches(qn, labels, n=limit * 2, cutoff=0.4):
        name = next(nm for l2, nm in pool if l2 == lbl)
        if name not in out:
            out.append(name)
        if len(out) >= limit:
            return out
    words = [w for w in qn.split() if len(w) > 2]
    for p in data.PLAYERS:
        pn = normalize(p["name"])
        if any(w in pn for w in words) and p["name"] not in out:
            out.append(p["name"])
        if len(out) >= limit:
            break
    return out[:limit]


_BD_MOST = {normalize(name): n for name, n, _y in data.BALLON_DOR_MOST}


def _ballon_dor_count(p: dict) -> int:
    """عدد مرات الفوز بالكرة الذهبية — من قائمة الأكثر فوزًا أولًا،
    بعدين عدّ من قائمة الفائزين بمطابقة الاسم الكامل
    (بعد حذف اسم البلد اللي بين قوسين زي «رونالدو (البرازيل)»)."""
    pn = normalize(p["name"])
    if pn in _BD_MOST:
        return _BD_MOST[pn]
    for alias in p.get("aliases", []):
        if normalize(alias) in _BD_MOST:
            return _BD_MOST[normalize(alias)]
    count = 0
    for _y, winner, _c in data.BALLON_DOR:
        w = re.sub(r"\s*\([^)]*\)\s*$", "", normalize(winner)).strip()
        if w == pn:
            count += 1
            continue
        # «رونالدو (البرازيل)» = رونالدو نازاريو: الاسم المختصر
        # هو أول كلمة من الاسم الكامل أو من الكنية.
        first_words = [pn.split()[0]] + [
            normalize(a).split()[0] for a in p.get("aliases", []) if normalize(a)
        ]
        if w and w in first_words:
            count += 1
    return count


def _world_cup_years(p: dict):
    """سنوات الفوز بكأس العالم من حقل البطولات."""
    titles = p["titles"]
    years = re.findall(r"كأس العالم\s*(\d{4})", titles)
    if not years:
        m = re.search(r"كأس العالم[^،\n]*\(([^)]*)\)", titles)
        if m:
            years = re.findall(r"(\d{4})", m.group(1))
    return years


def _short_name(p: dict) -> str:
    aliases = p.get("aliases") or []
    return aliases[0] if aliases else p["name"].split()[0]


def _bd_text(n: int) -> str:
    if n == 0:
        return "لم يفز بها"
    if n == 1:
        return "مرة واحدة"
    if n == 2:
        return "مرتان"
    return f"{n} مرات"


def _compare_card(p1: dict, p2: dict) -> str:
    """بطاقة مقارنة واحدة — كل إحصائية في بلوك لوحدها، وكل لاعب في سطر
    لوحده، والقوائم الطويلة (أندية/بطولات) عنصر في سطر لوحده."""
    s1, s2 = _short_name(p1), _short_name(p2)
    bd1, bd2 = _ballon_dor_count(p1), _ballon_dor_count(p2)
    wc1, wc2 = _world_cup_years(p1), _world_cup_years(p2)
    bd_max = max(n for _n, n, _y in data.BALLON_DOR_MOST)
    bd1_t = _bd_text(bd1) + (" (الأكثر في التاريخ)" if bd1 == bd_max and bd1 > 0 else "")
    bd2_t = _bd_text(bd2) + (" (الأكثر في التاريخ)" if bd2 == bd_max and bd2 > 0 else "")
    wc1_t = "بطل " + "، ".join(wc1) if wc1 else "لم يفز بها"
    wc2_t = "بطل " + "، ".join(wc2) if wc2 else "لم يفز بها"
    st1 = f"اعتزل {p1['retired']}" if p1["retired"] else "ما زال يلعب"
    st2 = f"اعتزل {p2['retired']}" if p2["retired"] else "ما زال يلعب"

    def _list_block(p: dict, s: str, field: str) -> str:
        items = _split_list(p[field])
        return f"▸ {s}:\n" + "\n".join(f"  • {it}" for it in items)

    # صف رجل المباراة يظهر بس لو الرقم مسجل عند اللاعبين الاتنين.
    if p1.get("motm") is not None and p2.get("motm") is not None:
        motm_block = (
            "🏅 رجل المباراة\n"
            f"▸ {s1}: {_motm_text(p1)}\n"
            f"▸ {s2}: {_motm_text(p2)}\n\n"
        )
    else:
        motm_block = ""

    return (
        "━━━ ⚖️ مقارنة لاعبين ━━━\n\n"
        f"⭐ {p1['name']} 🆚 {p2['name']}\n\n"
        "📍 المركز\n"
        f"▸ {s1}: {p1['pos']}\n"
        f"▸ {s2}: {p2['pos']}\n\n"
        "🌍 الجنسية\n"
        f"▸ {s1}: {p1['nat']}\n"
        f"▸ {s2}: {p2['nat']}\n\n"
        "⚽ الأهداف في المسيرة\n"
        f"▸ {s1}: {p1['goals']}\n"
        f"▸ {s2}: {p2['goals']}\n\n"
        "👟 المباريات\n"
        f"▸ {s1}: {p1.get('apps') or 'غير مسجلة'}\n"
        f"▸ {s2}: {p2.get('apps') or 'غير مسجلة'}\n\n"
        "🎯 التمريرات الحاسمة\n"
        f"▸ {s1}: {p1.get('assists') or 'غير مسجلة'}\n"
        f"▸ {s2}: {p2.get('assists') or 'غير مسجلة'}\n\n"
        "🎖️ الجوائز الفردية\n"
        f"▸ {s1}: {_awards_highlight(p1)}\n"
        f"▸ {s2}: {_awards_highlight(p2)}\n\n"
        f"{motm_block}"
        "🥇 الكرة الذهبية\n"
        f"▸ {s1}: {bd1_t}\n"
        f"▸ {s2}: {bd2_t}\n\n"
        "🏆 كأس العالم\n"
        f"▸ {s1}: {wc1_t}\n"
        f"▸ {s2}: {wc2_t}\n\n"
        "🏟️ الأندية\n"
        f"{_list_block(p1, s1, 'clubs')}\n\n"
        f"{_list_block(p2, s2, 'clubs')}\n\n"
        "🏆 أبرز البطولات\n"
        f"{_list_block(p1, s1, 'titles')}\n\n"
        f"{_list_block(p2, s2, 'titles')}\n\n"
        "📌 الحالة\n"
        f"▸ {s1}: {st1}\n"
        f"▸ {s2}: {st2}\n\n"
        "📅 الأرقام حتى ديسمبر 2026"
    )


def _do_compare(text: str) -> str:
    """نفّذ المقارنة من نص المستخدم — بيرجع بطاقة أو رسالة اقتراحات."""
    parts = _split_compare_input(text)
    if not parts:
        return (
            COMPARE_PROMPT
            + "\n\nاكتب الاسمين بالشكل ده:\nميسي ضد رونالدو"
        )
    q1, q2 = parts
    p1, p2 = _find_player(q1), _find_player(q2)
    if p1 is not None and p2 is not None:
        return _compare_card(p1, p2)
    lines = []
    for q, p in ((q1, p1), (q2, p2)):
        if p is None:
            lines.append(f"😕 ملقيتش «{q}» في الموسوعة.")
            sugg = _suggest_players(q)
            if sugg:
                lines.append("أقرب الأسماء:")
                lines.extend(f"• {s}" for s in sugg)
            lines.append("جرّب تاني بالاسم الصح، أو شوف اللاعبين من /start.")
    found = p1 or p2
    if found is not None:
        lines.append(f"\n✅ لقيت «{found['name']}» — اكتب الاسم التاني صح وجرّب تاني.")
    return "\n".join(lines)


async def compare_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    query = " ".join(context.args) if context.args else ""
    if not query:
        context.user_data["awaiting_compare"] = True
        await update.message.reply_text(COMPARE_PROMPT, reply_markup=back_markup())
        return
    await _reply(update.message, _do_compare(query), reply_markup=back_markup())


# ------------------------------------------------------- مقارنة الأندية
COMPARE_CLUBS_PROMPT = (
    "━━━ ⚖️ مقارنة أندية ━━━\n\n"
    "اكتب اسمين بالشكل ده:\n"
    "الأهلي ضد الزمالك\n\n"
    "مثال تاني:\n"
    "ريال مدريد ضد برشلونة"
)


def _find_club(q: str):
    """لاقي نادٍ بالاسم أو الكنية — نفس منطق البحث:
    تطابق تام أولًا، بعدين تطابق جزئي بترتيب الموسوعة."""
    qn = normalize(q)
    if not qn:
        return None
    for c in data.CLUBS:
        names = [c["name"]] + c.get("aliases", [])
        if any(normalize(n) == qn for n in names):
            return c
    for c in data.CLUBS:
        names = [c["name"]] + c.get("aliases", [])
        if any(qn in normalize(n) or normalize(n) in qn for n in names):
            return c
    return None


def _suggest_clubs(q: str, limit: int = 5):
    """أقرب أسماء أندية لنص مش موجود — للاقتراح بدل الفشل الصامت."""
    qn = normalize(q)
    if not qn:
        return []
    pool = []
    for c in data.CLUBS:
        for n in [c["name"]] + c.get("aliases", []):
            pool.append((normalize(n), c["name"]))
    labels = [lbl for lbl, _ in pool]
    out = []
    for lbl in difflib.get_close_matches(qn, labels, n=limit * 2, cutoff=0.4):
        name = next(nm for l2, nm in pool if l2 == lbl)
        if name not in out:
            out.append(name)
        if len(out) >= limit:
            return out
    words = [w for w in qn.split() if len(w) > 2]
    for c in data.CLUBS:
        cn = normalize(c["name"])
        if any(w in cn for w in words) and c["name"] not in out:
            out.append(c["name"])
        if len(out) >= limit:
            break
    return out[:limit]


def _trophies_word(n: int) -> str:
    """صيغة عدد البطولات/الألقاب بالعربي."""
    if n == 0:
        return "لا ألقاب"
    if n == 1:
        return "لقب واحد"
    if n == 2:
        return "لقبان"
    return f"{n} لقبًا"


def _compare_clubs_card(c1: dict, c2: dict) -> str:
    """بطاقة مقارنة أندية — نفس ستايل مقارنة اللاعبين:
    كل إحصائية في بلوك لوحدها، وكل نادٍ في سطر لوحده،
    وسطر فاضي بين كل بلوك والتاني."""
    def _stadium(c: dict) -> str:
        cap = c.get("capacity")
        if cap is None:
            return f"{c.get('stadium') or 'غير مسجلة'}"
        note = c.get("capacity_note")
        suffix = f" — {note}" if note else ""
        return f"{c['stadium']} ({cap:,} متفرج{suffix})"

    def _league(c: dict) -> str:
        return f"{c.get('league_name') or 'غير مسجلة'} — {_trophies_word(c.get('league_n') or 0)}"

    def _cups(c: dict) -> str:
        n = c.get("cups_n")
        if n is None:
            return "غير مسجلة"
        main = c.get("cups_main")
        return f"{_trophies_word(n)}" + (f" (أبرزها {main})" if main else "")

    def _continental(c: dict) -> str:
        n = c.get("continental_n")
        if n is None:
            return "غير مسجلة"
        main = c.get("continental_main")
        return f"{_trophies_word(n)}" + (f" (أبرزها {main})" if main else "")

    def _total(c: dict) -> str:
        n = c.get("total_trophies")
        if n is None:
            return "غير مسجلة"
        return _trophies_word(n)

    def _others(c1: dict, c2: dict) -> str:
        """سطر لكل نادٍ عنده ألقاب خارج الفئات الكبرى الثلاث
        (إقليمية/عربية/قديمة) — بيظهر بس لو العدد أكبر من صفر."""
        out = []
        for c in (c1, c2):
            n = c.get("other_titles") or 0
            if n > 0:
                out.append(f"▸ {c['name']}: منها بطولات إقليمية/عربية/قديمة: {_trophies_word(n)}")
        return ("\n".join(out) + "\n") if out else ""

    n1, n2 = c1["name"], c2["name"]
    return (
        "━━━ ⚖️ مقارنة أندية ━━━\n\n"
        f"⭐ {n1} 🆚 {n2}\n\n"
        "📅 سنة التأسيس\n"
        f"▸ {n1}: {c1.get('founded') or 'غير مسجلة'}\n"
        f"▸ {n2}: {c2.get('founded') or 'غير مسجلة'}\n\n"
        "🏟️ الملعب\n"
        f"▸ {n1}: {_stadium(c1)}\n"
        f"▸ {n2}: {_stadium(c2)}\n\n"
        "🏆 الدوري\n"
        f"▸ {n1}: {_league(c1)}\n"
        f"▸ {n2}: {_league(c2)}\n\n"
        "🏆 الكؤوس المحلية\n"
        f"▸ {n1}: {_cups(c1)}\n"
        f"▸ {n2}: {_cups(c2)}\n\n"
        "🌍 البطولات القارية\n"
        f"▸ {n1}: {_continental(c1)}\n"
        f"▸ {n2}: {_continental(c2)}\n\n"
        "🏆 إجمالي كل البطولات الرسمية\n"
        f"▸ {n1}: {_total(c1)}\n"
        f"▸ {n2}: {_total(c2)}\n"
        f"{_others(c1, c2)}"
        "\n"
        "⚽ الهداف التاريخي\n"
        f"▸ {n1}: {c1.get('top_scorer') or 'غير مسجلة'}\n"
        f"▸ {n2}: {c2.get('top_scorer') or 'غير مسجلة'}\n\n"
        "👟 الأكثر مشاركة\n"
        f"▸ {n1}: {c1.get('most_apps') or 'غير مسجلة'}\n"
        f"▸ {n2}: {c2.get('most_apps') or 'غير مسجلة'}\n\n"
        "📅 الأرقام حتى ديسمبر 2026"
    )


def _do_compare_clubs(text: str) -> str:
    """نفّذ المقارنة بين ناديين من نص المستخدم — بيرجع بطاقة أو رسالة اقتراحات."""
    parts = _split_compare_input(text)
    if not parts:
        return (
            COMPARE_CLUBS_PROMPT
            + "\n\nاكتب الاسمين بالشكل ده:\nالأهلي ضد الزمالك"
        )
    q1, q2 = parts
    c1, c2 = _find_club(q1), _find_club(q2)
    if c1 is not None and c2 is not None:
        return _compare_clubs_card(c1, c2)
    lines = []
    for q, c in ((q1, c1), (q2, c2)):
        if c is None:
            lines.append(f"😕 ملقيتش «{q}» في الموسوعة.")
            sugg = _suggest_clubs(q)
            if sugg:
                lines.append("أقرب الأسماء:")
                lines.extend(f"• {s}" for s in sugg)
            lines.append("جرّب تاني بالاسم الصح، أو شوف الأندية من /start.")
    found = c1 or c2
    if found is not None:
        lines.append(f"\n✅ لقيت «{found['name']}» — اكتب الاسم التاني صح وجرّب تاني.")
    return "\n".join(lines)


async def compare_clubs_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    query = " ".join(context.args) if context.args else ""
    if not query:
        context.user_data["awaiting_compare_clubs"] = True
        await update.message.reply_text(COMPARE_CLUBS_PROMPT, reply_markup=back_markup())
        return
    await _reply(update.message, _do_compare_clubs(query), reply_markup=back_markup())


# ------------------------------------------------------- مقارنة المنتخبات
COMPARE_NATIONS_PROMPT = (
    "━━━ ⚖️ مقارنة منتخبات ━━━\n\n"
    "اكتب اسمين بالشكل ده:\n"
    "البرازيل ضد الأرجنتين\n\n"
    "مثال تاني:\n"
    "مصر ضد المغرب"
)


def _find_nation(q: str):
    """لاقي منتخب بالاسم أو الكنية — نفس منطق البحث:
    تطابق تام أولًا، بعدين تطابق جزئي بترتيب الموسوعة."""
    qn = normalize(q)
    if not qn:
        return None
    for t in data.NATIONAL_TEAMS:
        names = [t["name"]] + t.get("aliases", [])
        if any(normalize(n) == qn for n in names):
            return t
    for t in data.NATIONAL_TEAMS:
        names = [t["name"]] + t.get("aliases", [])
        if any(qn in normalize(n) or normalize(n) in qn for n in names):
            return t
    return None


def _suggest_nations(q: str, limit: int = 5):
    """أقرب أسماء منتخبات لنص مش موجود — للاقتراح بدل الفشل الصامت."""
    qn = normalize(q)
    if not qn:
        return []
    pool = []
    for t in data.NATIONAL_TEAMS:
        for n in [t["name"]] + t.get("aliases", []):
            pool.append((normalize(n), t["name"]))
    labels = [lbl for lbl, _ in pool]
    out = []
    for lbl in difflib.get_close_matches(qn, labels, n=limit * 2, cutoff=0.4):
        name = next(nm for l2, nm in pool if l2 == lbl)
        if name not in out:
            out.append(name)
        if len(out) >= limit:
            return out
    words = [w for w in qn.split() if len(w) > 2]
    for t in data.NATIONAL_TEAMS:
        tn = normalize(t["name"])
        if any(w in tn for w in words) and t["name"] not in out:
            out.append(t["name"])
        if len(out) >= limit:
            break
    return out[:limit]


def _compare_nations_card(t1: dict, t2: dict) -> str:
    """بطاقة مقارنة منتخبات — نفس ستايل مقارنة الأندية:
    كل إحصائية في بلوك لوحدها، وكل منتخب في سطر لوحده،
    وسطر فاضي بين كل بلوك والتاني، وقوائم السنوات الطويلة
    بتتلف على سطور قصيرة (بحد أقصى ~48 حرف في السطر)."""
    def _fifa(t: dict) -> str:
        r = t.get("fifa_rank")
        if r is None:
            return "غير مسجلة"
        return f"المركز {r} عالميًا"

    def _notes(t1: dict, t2: dict) -> str:
        out = []
        for t in (t1, t2):
            note = t.get("note")
            if note:
                out.append(_wrap(f"💡 {t['name']}: {note}", 60, "   "))
        return ("\n" + "\n".join(out)) if out else ""

    n1, n2 = t1["name"], t2["name"]
    return (
        "━━━ ⚖️ مقارنة منتخبات ━━━\n\n"
        f"⭐ {n1} 🆚 {n2}\n\n"
        "🌍 الاتحاد القاري\n"
        f"▸ {n1}: {t1.get('confed') or 'غير مسجلة'}\n"
        f"▸ {n2}: {t2.get('confed') or 'غير مسجلة'}\n\n"
        "🏆 كأس العالم\n"
        f"▸ {n1}: {_wrap(t1.get('wc_text') or 'غير مسجلة', 48, '    ')}\n"
        f"▸ {n2}: {_wrap(t2.get('wc_text') or 'غير مسجلة', 48, '    ')}\n\n"
        "🏆 البطولة القارية\n"
        f"▸ {n1}: {_wrap(t1.get('cont_text') or 'غير مسجلة', 48, '    ')}\n"
        f"▸ {n2}: {_wrap(t2.get('cont_text') or 'غير مسجلة', 48, '    ')}\n\n"
        "🥇 أفضل نتيجة في كأس العالم\n"
        f"▸ {n1}: {t1.get('best_wc') or 'غير مسجلة'}\n"
        f"▸ {n2}: {t2.get('best_wc') or 'غير مسجلة'}\n\n"
        "⚽ الهداف التاريخي\n"
        f"▸ {n1}: {t1.get('top_scorer') or 'غير مسجلة'}\n"
        f"▸ {n2}: {t2.get('top_scorer') or 'غير مسجلة'}\n\n"
        "👟 الأكثر مشاركة\n"
        f"▸ {n1}: {t1.get('most_apps') or 'غير مسجلة'}\n"
        f"▸ {n2}: {t2.get('most_apps') or 'غير مسجلة'}\n\n"
        "📊 تصنيف فيفا\n"
        f"▸ {n1}: {_fifa(t1)}\n"
        f"▸ {n2}: {_fifa(t2)}"
        f"{_notes(t1, t2)}\n\n"
        "📅 الأرقام حتى ديسمبر 2026 — تصنيف فيفا بتاريخ 25 نوفمبر 2026"
    )


def _do_compare_nations(text: str) -> str:
    """نفّذ المقارنة بين منتخبين من نص المستخدم — بيرجع بطاقة أو رسالة اقتراحات."""
    parts = _split_compare_input(text)
    if not parts:
        return (
            COMPARE_NATIONS_PROMPT
            + "\n\nاكتب الاسمين بالشكل ده:\nالبرازيل ضد الأرجنتين"
        )
    q1, q2 = parts
    t1, t2 = _find_nation(q1), _find_nation(q2)
    if t1 is not None and t2 is not None:
        return _compare_nations_card(t1, t2)
    lines = []
    for q, t in ((q1, t1), (q2, t2)):
        if t is None:
            lines.append(f"😕 ملقيتش «{q}» في الموسوعة.")
            sugg = _suggest_nations(q)
            if sugg:
                lines.append("أقرب الأسماء:")
                lines.extend(f"• {s}" for s in sugg)
            lines.append("جرّب تاني بالاسم الصح، أو شوف المنتخبات من /start.")
    found = t1 or t2
    if found is not None:
        lines.append(f"\n✅ لقيت «{found['name']}» — اكتب الاسم التاني صح وجرّب تاني.")
    return "\n".join(lines)


async def compare_nations_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    query = " ".join(context.args) if context.args else ""
    if not query:
        context.user_data["awaiting_compare_nations"] = True
        await update.message.reply_text(COMPARE_NATIONS_PROMPT, reply_markup=back_markup())
        return
    await _reply(update.message, _do_compare_nations(query), reply_markup=back_markup())


async def h2h_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /h2h — قائمة المواجهات المباشرة كلها في شاشة واحدة."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(H2H_LIST_TEXT, reply_markup=h2h_markup())


async def leaders_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /leaders — قائمة الدوريات لعرض هداف وصانع أهداف كل موسم."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(LEADERS_LIST_TEXT, reply_markup=leaders_markup())


# ------------------------------------------------------------------ الأزرار
_LINE_ICONS = {
    "حارس المرمى": "🧤",
    "الدفاع": "🛡️",
    "الوسط": "🎩",
    "الهجوم": "⚽",
}


def _dream_xi_card() -> str:
    """بطاقة تشكيلة الأحلام — مبنية من data.DREAM_XI:
    كل خط عنوانه + لاعبيه، سطر واحد لكل لاعب، وسطر فاضي بين الخطوط."""
    lines = [
        "━━━ 🌟 تشكيلة الأحلام ━━━",
        "",
        "أفضل 11 لاعب في التاريخ — خطة 4-3-3 👇",
        "",
    ]
    current_line = None
    for entry in data.DREAM_XI:
        if entry["line"] != current_line:
            if current_line is not None:
                lines.append("")
            current_line = entry["line"]
            lines.append(f"{_LINE_ICONS.get(current_line, '⭐')} {current_line}")
        lines.append(f"▸ {entry['name']} — {entry['reason']}")
    lines += ["", "📅 التشكيلة من لاعبي الموسوعة — حتى 6 ديسمبر 2026"]
    return "\n".join(lines)


DREAM_XI_TEXT = _dream_xi_card()


async def dreamxi_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /dreamxi — بطاقة تشكيلة الأحلام (أفضل 11 لاعب في التاريخ، 4-3-3)."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(DREAM_XI_TEXT, reply_markup=back_markup())


def _alltime_card() -> str:
    """بطاقة الهداف التاريخي لكل دوري — سطر واحد لكل دوري:
    الدوريات الخمسة من LEAGUES + الدوري المصري من EGYPT_LEAGUE."""
    lines = [
        "━━━ 🏆 الهداف التاريخي لكل دوري ━━━",
        "",
    ]
    for name, lg in data.LEAGUES.items():
        lines.append(f"⚽ {name} — {lg['top_scorer']}")
    eg_name, eg_goals = data.EGYPT_LEAGUE["all_time_top_scorers"][0]
    eg_name = eg_name.split("(")[0].strip()
    lines.append(f"⚽ الدوري المصري — {eg_name} — {eg_goals} هدفًا")
    lines += ["", "📅 الأرقام حتى 6 ديسمبر 2026"]
    return "\n".join(lines)


ALLTIME_TEXT = _alltime_card()


def _ntopscorers_card() -> str:
    """بطاقة هداف كل منتخب عبر التاريخ — سطر واحد لكل منتخب."""
    lines = [
        "━━━ ⚽ هدافو المنتخبات ━━━",
        "",
        "الهداف التاريخي لكل منتخب 👇",
        "",
    ]
    for row in data.NT_TOP_SCORERS:
        lines.append(
            f"{row['flag']} {row['team']} — {row['scorer']} — {row['goals']} هدفًا"
        )
    lines += ["", "📅 الأرقام حتى 6 ديسمبر 2026"]
    return "\n".join(lines)


NTOPSCORERS_TEXT = _ntopscorers_card()


async def alltime_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /alltime — الهداف التاريخي لكل دوري في بطاقة واحدة."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(
        ALLTIME_TEXT,
        reply_markup=InlineKeyboardMarkup([_back_row("leaders")]))


async def ntopscorers_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /ntopscorers — هداف كل منتخب عبر التاريخ في بطاقة واحدة."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(
        NTOPSCORERS_TEXT,
        reply_markup=InlineKeyboardMarkup([_back_row("tr")]))


_RANK_EMOJI = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]


def _transfers_card() -> str:
    """بطاقة أغلى 10 صفقات في التاريخ — بلوك لكل صفقة،
    وسطر فاضي بين كل بلوك والتاني."""
    lines = ["━━━ 💰 أغلى الصفقات في التاريخ ━━━", ""]
    for i, t in enumerate(data.TOP_TRANSFERS):
        fee = f"{t['fee_eur_m']:g} مليون يورو"
        lines += [
            f"{_RANK_EMOJI[i]} {t['player']}",
            f"▸ من {t['from_club']} إلى {t['to_club']}",
            f"▸ {t['year']} — {fee}",
            "",
        ]
    lines.append("📅 الأرقام حتى ديسمبر 2026 — المصدر: Transfermarkt")
    return "\n".join(lines)


TRANSFERS_CARD = _transfers_card()


async def transfers_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /transfers — بطاقة أغلى الصفقات في التاريخ."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(TRANSFERS_CARD, reply_markup=back_markup())


def _trebles_card() -> str:
    """بطاقة الفرق اللي فازت بالثلاثية — 11 مرة من 9 أندية:
    سطر للنادي والموسم، وسطر للدوري والكأس المحلية."""
    lines = [
        "━━━ 🏆 الفرق اللي فازت بالثلاثية ━━━",
        "",
        "الدوري + الكأس المحلية + كأس أوروبا",
        "/ دوري الأبطال في نفس الموسم 👇",
        "",
    ]
    for i, t in enumerate(data.TREBLES):
        rank = _RANK_EMOJI[i] if i < len(_RANK_EMOJI) else "1️⃣1️⃣"
        lines += [
            f"{rank} {t['club']} — {t['season']}",
            f"▸ {t['league']} + {t['cup']}",
            "",
        ]
    lines += [
        "11 ثلاثية بس في التاريخ — من 9 أندية",
        "برشلونة وبايرن ميونخ عملوها مرتين",
        "سيلتيك 1966-67 عمل رباعية كمان",
        "📅 الأرقام حتى 6 ديسمبر 2026",
    ]
    return "\n".join(lines)


TREBLES_TEXT = _trebles_card()


def _season_record_card() -> str:
    """بطاقة أكثر جول في موسم واحد بكل دوري — بلوك لكل دوري:
    اسم الدوري، اللاعب والنادي، عدد الجول والموسم.
    لو الرقم متعادل بيتعرض اللاعب التاني في نفس البلوك،
    وملاحظات العصور بتتعرض في آخر البطاقة."""
    lines = [
        "━━━ ⚽ أكثر جول في موسم واحد ━━━",
        "",
        "أعلى عدد أهداف للاعب في موسم واحد",
        "في كل دوري من دوريات الموسوعة 👇",
        "",
    ]
    notes = []
    for r in data.SEASON_GOAL_RECORDS:
        lines += [
            f"⚽ {r['league']}",
            f"▸ {r['player']} — {r['club']}",
            f"▸ {r['goals']} جول — {r['season']}",
        ]
        if r.get("tie"):
            lines.append(f"▸ 🤝 عادل الرقم: {r['tie']}")
        lines.append("")
        notes += r.get("notes", [])
    if notes:
        lines += ["📝 ملاحظات", ""]
        for n in notes:
            lines.append(_wrap(f"• {n}"))
        lines.append("")
    lines.append("📅 الأرقام حتى 6 ديسمبر 2026")
    return "\n".join(lines)


SEASON_RECORD_TEXT = _season_record_card()


async def trebles_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /trebles — الفرق اللي فازت بالثلاثية."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(
        TREBLES_TEXT,
        reply_markup=InlineKeyboardMarkup([_back_row("cat:records")]))


async def seasonrecord_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /seasonrecord — أكثر جول في موسم واحد بكل دوري."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(
        SEASON_RECORD_TEXT,
        reply_markup=InlineKeyboardMarkup([_back_row("leaders")]))


def _player_of_the_day(d=None) -> dict:
    """لاعب اليوم: حتمي من يوم السنة، فكل المستخدمين يشوفوا
    نفس اللاعب في نفس اليوم."""
    d = d or _cairo_today()
    return data.PLAYERS[d.timetuple().tm_yday % len(data.PLAYERS)]


def _player_of_the_day_text(d=None) -> str:
    d = d or _cairo_today()
    return (
        "━━━ 🌟 لاعب اليوم ━━━\n"
        f"📅 {d.strftime('%d/%m/%Y')}\n\n"
        + _player_card(_player_of_the_day(d))
    )


async def playeroftheday_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /playeroftheday — بيعرض لاعب اليوم (بطاقته الكاملة)."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(_player_of_the_day_text(),
                                    reply_markup=back_markup())


async def randomplayer_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /randomplayer — بيعرض بطاقة لاعب عشوائي كاملة."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(_player_card(random.choice(data.PLAYERS)),
                                    reply_markup=back_markup())


POS_CATEGORIES = ["حارس مرمى", "مدافع", "وسط", "مهاجم"]


_POS_EMOJI = {"حارس مرمى": "🧤", "مدافع": "🛡️", "وسط": "🎯", "مهاجم": "⚽"}


_POS_ALIASES = {
    "حارس": "حارس مرمى",
    "حراس": "حارس مرمى",
    "دفاع": "مدافع",
    "مدافعين": "مدافع",
    "وسط": "وسط",
    "نص": "وسط",
    "هجوم": "مهاجم",
    "مهاجمين": "مهاجم",
    "جناح": "مهاجم",
}


def _primary_pos(pos: str) -> str:
    """المركز الأساسي للاعب من حقل pos — أول جزء قبل «/»،
    وبعدين تصنيفه في واحدة من 4 فئات.
    التطبيق على كل قيم pos في البيانات (25 قيمة) في CHANGES.md."""
    first = pos.split("/")[0].strip()
    if first.startswith("حارس"):
        return "حارس مرمى"
    if first.startswith("مدافع") or first.startswith("ظهير") or first.startswith("قلب دفاع"):
        return "مدافع"
    if first.startswith("لاعب وسط") or first.startswith("صانع ألعاب") or first.startswith("وسط"):
        return "وسط"
    if first.startswith("مهاجم") or first.startswith("جناح"):
        return "مهاجم"
    raise ValueError(f"مركز غير معروف في البيانات: {pos!r}")


POS_PLAYERS = {c: [] for c in POS_CATEGORIES}

for _i, _p in enumerate(data.PLAYERS):
    POS_PLAYERS[_primary_pos(_p["pos"])].append(_i)


NAT_PLAYERS = {}

# الجنسيات ذرّات: «الأرجنتين / إسبانيا» بتتعدّ في البلدين.
for _i, _p in enumerate(data.PLAYERS):
    for _n in _p["nat"].split("/"):
        _n = _n.strip()
        if _n:
            NAT_PLAYERS.setdefault(_n, []).append(_i)


_NAT_SORTED = sorted(NAT_PLAYERS, key=lambda n: (-len(NAT_PLAYERS[n]), n))


def _plural_players(n: int) -> str:
    return _plural_ar(n, "لاعب واحد", "لاعبان", "لاعبين", "لاعبًا")


POS_LIST_TEXT = (
    "━━━ 🔍 بحث بالمركز ━━━\n"
    "اختار المركز من تحت 👇\n\n"
    + "\n".join(
        f"{_POS_EMOJI[c]} {c} — {_plural_players(len(POS_PLAYERS[c]))}"
        for c in POS_CATEGORIES
    )
)


NAT_LIST_TEXT = (
    "━━━ 🌍 بحث بالجنسية ━━━\n"
    "اختار الجنسية من تحت 👇\n\n"
    + "\n".join(
        f"• {n} — {_plural_players(len(NAT_PLAYERS[n]))}" for n in _NAT_SORTED
    )
)


HOWSEARCH_TEXT = (
    "🔍 للبحث اكتب في الشات:\n"
    "/search + الاسم اللي بتدور عليه\n\n"
    "مثال:\n"
    "/search صلاح\n"
    "/search ميسي\n"
    "/search ريال مدريد\n"
    "/search كأس العالم 2022\n\n"
    "أو شوف اللاعبين حسب المركز أو الجنسية من تحت 👇"
)


def howsearch_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔍 بحث بالمركز", callback_data="filterpos"),
         InlineKeyboardButton("🌍 بحث بالجنسية", callback_data="filternat")],
        _back_row("menu"),
    ])


def filter_pos_markup() -> InlineKeyboardMarkup:
    kb = [[InlineKeyboardButton(
        f"{_POS_EMOJI[c]} {c} ({len(POS_PLAYERS[c])})",
        callback_data=f"filterpos:{c}")]
        for c in POS_CATEGORIES]
    kb.append(_back_row("howsearch"))
    return InlineKeyboardMarkup(kb)


def filter_nat_markup() -> InlineKeyboardMarkup:
    kb = []
    for i in range(0, len(_NAT_SORTED), 2):
        row = [InlineKeyboardButton(
            f"🌍 {_NAT_SORTED[i]} ({len(NAT_PLAYERS[_NAT_SORTED[i]])})",
            callback_data=f"filternat:{_NAT_SORTED[i]}")]
        if i + 1 < len(_NAT_SORTED):
            row.append(InlineKeyboardButton(
                f"🌍 {_NAT_SORTED[i + 1]} ({len(NAT_PLAYERS[_NAT_SORTED[i + 1]])})",
                callback_data=f"filternat:{_NAT_SORTED[i + 1]}"))
        kb.append(row)
    kb.append(_back_row("howsearch"))
    return InlineKeyboardMarkup(kb)


FILTER_PAGE_SIZE = 10  # لاعبين في صفحة نتائج الفلتر (لما النتائج أكتر من 20)


def _filter_screen(kind: str, value: str, page: int):
    """شاشة نتائج فلتر: قائمة مرقمة + أزرار أسماء تفتح بطاقة اللاعب.
    لو النتائج أكتر من 20 بتتقسم صفحات (10 في الصفحة)."""
    if kind == "pos":
        idxs = POS_PLAYERS[value]
        emoji = _POS_EMOJI[value]
    else:
        idxs = NAT_PLAYERS[value]
        emoji = "🌍"
    total = len(idxs)
    pages = (total + FILTER_PAGE_SIZE - 1) // FILTER_PAGE_SIZE if total > 20 else 1
    page = max(0, min(page, pages - 1))
    if pages == 1:
        shown, start = idxs, 0
    else:
        start = page * FILTER_PAGE_SIZE
        shown = idxs[start:start + FILTER_PAGE_SIZE]
    lines = [
        f"━━━ {emoji} {value} ━━━",
        f"{_plural_players(total)} — اختار لاعب من تحت 👇",
        "",
    ]
    for i, idx in enumerate(shown, start + 1):
        p = data.PLAYERS[idx]
        lines.append(f"{i}. {p['name']} — {p['pos']} / {p['nat']}")
    if pages > 1:
        lines.append(f"— صفحة {page + 1} من {pages}")
    kb = []
    for i in range(0, len(shown), 2):
        row = [InlineKeyboardButton(
            data.PLAYERS[shown[i]]["name"], callback_data=f"pl:{shown[i]}")]
        if i + 1 < len(shown):
            row.append(InlineKeyboardButton(
                data.PLAYERS[shown[i + 1]]["name"],
                callback_data=f"pl:{shown[i + 1]}"))
        kb.append(row)
    prefix = f"filterpos:{value}" if kind == "pos" else f"filternat:{value}"
    nav = _pager_row(prefix, page, pages)
    if nav:
        kb.append(nav)
    kb.append(_back_row("howsearch"))
    return "\n".join(lines), InlineKeyboardMarkup(kb)


def _suggest_values(q: str, values, limit: int = 5):
    """أقرب القيم لنص مش موجود — نفس نمط _suggest_players:
    تطابق تقريبي (difflib) وبعدين تطابق بالكلمات."""
    qn = normalize(q)
    if not qn:
        return []
    pool = [(normalize(v), v) for v in values]
    labels = [lbl for lbl, _ in pool]
    out = []
    for lbl in difflib.get_close_matches(qn, labels, n=limit * 2, cutoff=0.4):
        name = next(nm for l2, nm in pool if l2 == lbl)
        if name not in out:
            out.append(name)
        if len(out) >= limit:
            return out
    words = [w for w in qn.split() if len(w) > 2]
    for v in values:
        vn = normalize(v)
        if any(w in vn for w in words) and v not in out:
            out.append(v)
        if len(out) >= limit:
            break
    return out[:limit]


def _match_position(q: str):
    """طابق نص المستخدم مع فئة مركز: اسم كامل، أو كنية، أو جزء من الاسم."""
    qn = normalize(q)
    if not qn:
        return None
    for c in POS_CATEGORIES:
        if normalize(c) == qn:
            return c
    for alias, c in _POS_ALIASES.items():
        if normalize(alias) == qn:
            return c
    for c in POS_CATEGORIES:
        cn = normalize(c)
        if qn in cn or cn in qn:
            return c
    return None


def _match_nationality(q: str):
    """طابق نص المستخدم مع جنسية: اسم كامل أو جزء منه."""
    qn = normalize(q)
    if not qn:
        return None
    for n in NAT_PLAYERS:
        if normalize(n) == qn:
            return n
    for n in NAT_PLAYERS:
        nn = normalize(n)
        if qn in nn or nn in qn:
            return n
    return None


async def position_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /position — لاعبين حسب المركز."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    query = " ".join(context.args) if context.args else ""
    if not query:
        await update.message.reply_text(
            POS_LIST_TEXT, reply_markup=filter_pos_markup())
        return
    cat = _match_position(query)
    if cat is None:
        sugg = _suggest_values(query, POS_CATEGORIES)
        lines = [f"😕 ملقيتش مركز «{query}» في الموسوعة."]
        if sugg:
            lines.append("أقرب المراكز:")
            lines.extend(f"• {s}" for s in sugg)
        lines.append("المراكز المتاحة: حارس مرمى، مدافع، وسط، مهاجم.")
        await update.message.reply_text("\n".join(lines), reply_markup=back_markup())
        return
    text, markup = _filter_screen("pos", cat, 0)
    await update.message.reply_text(text, reply_markup=markup)


async def nationality_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /nationality — لاعبين حسب الجنسية."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    query = " ".join(context.args) if context.args else ""
    if not query:
        await update.message.reply_text(
            NAT_LIST_TEXT, reply_markup=filter_nat_markup())
        return
    nat = _match_nationality(query)
    if nat is None:
        sugg = _suggest_values(query, list(NAT_PLAYERS))
        lines = [f"😕 ملقيتش جنسية «{query}» في الموسوعة."]
        if sugg:
            lines.append("أقرب الجنسيات:")
            lines.extend(f"• {s}" for s in sugg)
        lines.append("اكتب /nationality من غير حاجة عشان تشوف كل الجنسيات.")
        await update.message.reply_text("\n".join(lines), reply_markup=back_markup())
        return
    text, markup = _filter_screen("nat", nat, 0)
    await update.message.reply_text(text, reply_markup=markup)


FAV_USAGE_TEXT = (
    "━━━ ⭐ مفضلتي ━━━\n\n"
    "عشان تضيف لاعب أو نادٍ للمفضلة اكتب:\n"
    "/fav الاسم\n\n"
    "مثال:\n"
    "/fav صلاح\n"
    "/fav ريال مدريد\n\n"
    "وعشان تشوف مفضلتك اكتب /myfavs"
)


FAV_ADD_PROMPT = (
    "━━━ ⭐ أضف مفضلة ━━━\n\n"
    "اكتب اسم لاعب أو نادٍ، وأنا هضيفه للمفضلة.\n\n"
    "مثال:\n"
    "صلاح\n"
    "ريال مدريد"
)


FAV_EMPTY_TEXT = (
    "━━━ ⭐ مفضلتي ━━━\n\n"
    "لسه مضفتش حد للمفضلة — جرّب /fav صلاح\n\n"
    "أو دوس «➕ أضف مفضلة» واكتب الاسم."
)


FAV_CLEARED_TEXT = (
    "🗑️ مسحت كل المفضلة.\n\n"
    "لسه مضفتش حد للمفضلة — جرّب /fav صلاح\n\n"
    "أو دوس «➕ أضف مفضلة» واكتب الاسم."
)


def _get_favs(user) -> list:
    """قائمة مفضلة المستخدم — سجل قديم من غير «favs» يشتغل عادي
    (القائمة بتتضاف له عند أول استخدام)."""
    if user is None:
        return []
    rec = USERS.get(str(user.id))
    if rec is None:
        return []
    return rec.setdefault("favs", [])


def _add_fav_entry(user, fav_type: str, name: str) -> str:
    """ضيف عنصر للمفضلة واحفظه — بيرجع رسالة التأكيد أو رسالة
    إنه موجود أصلًا. لو السجل مش موجود أصلًا بيتعمل الأول."""
    key = str(user.id)
    if key not in USERS:
        _touch_user(user)
    favs = USERS[key].setdefault("favs", [])
    for f in favs:
        if f.get("type") == fav_type and f.get("name") == name:
            return f"⭐ {name} موجود أصلًا في مفضلتك 🙂"
    favs.append({"type": fav_type, "name": name})
    _save_users(USERS)
    return f"✅ ضفت {name} للمفضلة"


def _do_add_fav(user, text: str) -> str:
    """نفّذ إضافة مفضلة من نص المستخدم — لاعب أولًا، بعدين نادٍ،
    ولو مش موجود بيرجع أقرب الأسماء المقترحة."""
    q = (text or "").strip()
    if not q:
        return FAV_USAGE_TEXT
    p = _find_player(q)
    if p is not None:
        return _add_fav_entry(user, "player", p["name"])
    c = _find_club(q)
    if c is not None:
        return _add_fav_entry(user, "club", c["name"])
    sugg = []
    for s in _suggest_players(q) + _suggest_clubs(q):
        if s not in sugg:
            sugg.append(s)
        if len(sugg) >= 5:
            break
    lines = [f"😕 ملقيتش «{q}» في الموسوعة."]
    if sugg:
        lines.append("أقرب الأسماء:")
        lines.extend(f"• {s}" for s in sugg)
    lines.append("جرّب تاني بالاسم الصح، أو شوف الأقسام من /start.")
    return "\n".join(lines)


def _favs_text(user) -> str:
    """نص شاشة المفضلة — سطر لكل عنصر: الاسم + نوعه."""
    favs = _get_favs(user)
    if not favs:
        return FAV_EMPTY_TEXT
    lines = ["━━━ ⭐ مفضلتي ━━━", ""]
    for i, f in enumerate(favs, 1):
        if f.get("type") == "player":
            lines.append(f"{i}. ⭐ {f.get('name')} — لاعب")
        else:
            lines.append(f"{i}. 🏟️ {f.get('name')} — نادٍ")
    lines += ["", "دوس على أي اسم عشان تفتح بطاقته 👇"]
    return "\n".join(lines)


def _favs_markup(user) -> InlineKeyboardMarkup:
    """أزرار شاشة المفضلة — زر لكل عنصر بيفتح بطاقته،
    و«أضف مفضلة» و«مسح الكل» (المسح بس لو فيه عناصر)."""
    kb = []
    for f in _get_favs(user):
        if f.get("type") == "player":
            idx = next((i for i, p in enumerate(data.PLAYERS)
                        if p["name"] == f.get("name")), None)
            cb = f"pl:{idx}" if idx is not None else None
        else:
            idx = next((i for i, c in enumerate(data.CLUBS)
                        if c["name"] == f.get("name")), None)
            cb = f"cl:{idx}" if idx is not None else None
        if cb is None:
            continue
        kb.append([InlineKeyboardButton(f.get("name"), callback_data=cb)])
    kb.append([InlineKeyboardButton("➕ أضف مفضلة", callback_data="favadd")])
    if _get_favs(user):
        kb.append([InlineKeyboardButton("🗑️ مسح الكل", callback_data="favclear")])
    kb.append(_back_row("menu"))
    return InlineKeyboardMarkup(kb)


async def fav_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /fav — ضيف لاعب أو نادٍ للمفضلة."""
    if update.effective_user is None:
        return
    _touch_user(update.effective_user)
    query = " ".join(context.args) if context.args else ""
    if not query:
        await update.message.reply_text(FAV_USAGE_TEXT, reply_markup=back_markup())
        return
    await update.message.reply_text(
        _do_add_fav(update.effective_user, query), reply_markup=back_markup())


async def myfavs_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /myfavs — اعرض مفضلة المستخدم بأزرارها."""
    if update.effective_user is None:
        return
    _touch_user(update.effective_user)
    await update.message.reply_text(
        _favs_text(update.effective_user),
        reply_markup=_favs_markup(update.effective_user))


_DECORATED_RANK_EMOJI = {
    1: "1️⃣", 2: "2️⃣", 3: "3️⃣", 4: "4️⃣", 5: "5️⃣",
    6: "6️⃣", 7: "7️⃣", 8: "8️⃣", 9: "9️⃣", 10: "🔟",
}


def _decorated_card() -> str:
    """بطاقة أكثر اللاعبين تتويجًا — بلوك لكل لاعب (الترتيب، الاسم،
    عدد الألقاب، والأندية/المنتخب في سطر)، وسطر فاضي بين كل بلوك والتاني.
    الترتيب بيتحسب من عدد الألقاب، فالمتعادلين بياخدوا نفس الرقم
    (مثال: المركز السابع مرتين، والتاسع مرتين)."""
    lines = ["━━━ 👑 أكثر اللاعبين تتويجًا في التاريخ ━━━", ""]
    for p in data.MOST_DECORATED:
        rank = 1 + sum(1 for q in data.MOST_DECORATED if q["trophies"] > p["trophies"])
        lines.append(f"{_DECORATED_RANK_EMOJI[rank]} {p['name']} — {p['trophies']} لقبًا")
        lines.append(_wrap(f"▸ {p['clubs']}", indent="  "))
        lines.append("")
    lines.append("📅 الأرقام حتى ديسمبر 2026")
    lines.append(_wrap("🏆 ألقاب رسمية للفريق الأول مع الأندية والمنتخب، بدون جوائز فردية وبطولات الناشئين"))
    return "\n".join(lines)


DECORATED_CARD = _decorated_card()


async def decorated_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /decorated — أكثر اللاعبين تتويجًا في التاريخ."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(DECORATED_CARD, reply_markup=back_markup())


def _messi_ronaldo_card() -> str:
    """بطاقة ميسي ضد رونالدو — قسمين: (1) المواجهات المباشرة من
    data.MESSI_RONALDO_H2H، (2) مقارنة مسيرة مختصرة من data.PLAYERS
    (الأهداف والتمريرات نصوص موثقة جاهزة، والبطولات والكرة الذهبية
    ورجل المباراة أرقام من نفس القاموسين — مفيش رقم يُكتب باليد)."""
    h = data.MESSI_RONALDO_H2H
    messi = next(p for p in data.PLAYERS if p["name"] == "ليونيل ميسي")
    ronaldo = next(p for p in data.PLAYERS if p["name"] == "كريستيانو رونالدو")
    bd_m = _ballon_dor_count(messi)
    bd_r = _ballon_dor_count(ronaldo)
    bd_max = max(n for _n, n, _y in data.BALLON_DOR_MOST)
    bd_m_t = _bd_text(bd_m) + (" (الأكثر في التاريخ)" if bd_m == bd_max and bd_m > 0 else "")
    bd_r_t = _bd_text(bd_r) + (" (الأكثر في التاريخ)" if bd_r == bd_max and bd_r > 0 else "")
    note_block = f"📌 ملاحظة\n{_wrap(h['note'])}\n\n" if h.get("note") else ""
    return (
        "━━━ 🐐 ميسي 🆚 رونالدو ━━━\n\n"
        "⚔️ المواجهات المباشرة\n\n"
        "📅 إجمالي المباريات\n"
        f"{h['matches']} مباراة\n\n"
        "🏆 فوز ميسي\n"
        f"{h['messi_wins']}\n\n"
        "🏆 فوز رونالدو\n"
        f"{h['ronaldo_wins']}\n\n"
        "🤝 التعادل\n"
        f"{h['draws']}\n\n"
        "⚽ أهداف ميسي في المواجهات\n"
        f"{h['messi_goals']}\n\n"
        "⚽ أهداف رونالدو في المواجهات\n"
        f"{h['ronaldo_goals']}\n\n"
        "🎯 تمريرات ميسي الحاسمة في المواجهات\n"
        f"{h['messi_assists']}\n\n"
        "🎯 تمريرات رونالدو الحاسمة في المواجهات\n"
        f"{h['ronaldo_assists']}\n\n"
        "💥 أكبر فوز\n"
        f"{h['biggest_win']}\n"
        f"{h['biggest_win_date']}\n\n"
        "🕐 آخر لقاء\n"
        f"{h['last_meeting']}\n"
        f"{h['last_meeting_date']}\n\n"
        f"{note_block}"
        "━━━ ⚖️ مقارنة المسيرة ━━━\n\n"
        "⚽ الأهداف في المسيرة\n"
        f"▸ ميسي: {_wrap(messi['goals'], width=52, indent='  ')}\n"
        f"▸ رونالدو: {_wrap(ronaldo['goals'], width=52, indent='  ')}\n\n"
        "🎯 التمريرات الحاسمة\n"
        f"▸ ميسي: {messi.get('assists') or 'غير مسجلة'}\n"
        f"▸ رونالدو: {ronaldo.get('assists') or 'غير مسجلة'}\n\n"
        "🏆 إجمالي البطولات\n"
        f"▸ ميسي: {_trophies_text(messi)}\n"
        f"▸ رونالدو: {_trophies_text(ronaldo)}\n\n"
        "🥇 الكرة الذهبية\n"
        f"▸ ميسي: {bd_m_t}\n"
        f"▸ رونالدو: {bd_r_t}\n\n"
        "🏅 رجل المباراة\n"
        f"▸ ميسي: {messi.get('motm')} مرة\n"
        f"▸ رونالدو: {ronaldo.get('motm')} مرة\n\n"
        "📅 الأرقام حتى ديسمبر 2026"
    )


MESSI_RONALDO_CARD = _messi_ronaldo_card()


async def messi_ronaldo_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /messironaldo — بطاقة ميسي ضد رونالدو.
    ملاحظة: أسماء أوامر تليجرام لا تقبل الشرطة (-)؛
    الأمر الصحيح /messironaldo مش /messi-ronaldo."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await _reply(update.message, MESSI_RONALDO_CARD, reply_markup=back_markup())


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    # الرد الفوري على الضغطة أول شيء — عشان الزرار يحس إنه لحظي.
    await query.answer()
    if query.from_user is not None:
        _touch_user(query.from_user)
    cb = query.data

    try:
        if cb == "menu":
            await _edit(query, START_TEXT, main_menu_markup())
        elif cb == "help":
            await _edit(query, HELP_TEXT, back_markup())
        elif cb == "today":
            await _edit(query, _today_text(),
                        InlineKeyboardMarkup([_back_row("menu")]))
        elif cb == "howsearch":
            await _edit(query, HOWSEARCH_TEXT, howsearch_markup())
        elif cb == "compare":
            context.user_data["awaiting_compare"] = True
            await _edit(query, COMPARE_PROMPT, back_markup())
        elif cb == "compareclubs":
            context.user_data["awaiting_compare_clubs"] = True
            await _edit(query, COMPARE_CLUBS_PROMPT, back_markup())
        elif cb == "comparenations":
            context.user_data["awaiting_compare_nations"] = True
            await _edit(query, COMPARE_NATIONS_PROMPT, back_markup())

        elif cb == "comparecoaches":
            context.user_data["awaiting_compare_coaches"] = True
            await _edit(query, COMPARE_COACHES_PROMPT, back_markup())
        elif cb == "compareleagues":
            context.user_data["awaiting_compare_leagues"] = True
            await _edit(query, COMPARE_LEAGUES_PROMPT, back_markup())
        elif cb == "h2h":
            await _edit(query, H2H_LIST_TEXT, h2h_markup())
        elif cb.startswith("h2h:"):
            idx = int(cb.split(":")[1])
            await _edit(query, H2H_CARDS[idx],
                        InlineKeyboardMarkup([_back_row("h2h")]))
        elif cb == "cairobycomp":
            await _edit(query, CAIRO_BY_COMP_TEXT,
                        InlineKeyboardMarkup([_back_row("h2h")]))
        elif cb == "leaders":
            await _edit(query, LEADERS_LIST_TEXT, leaders_markup())
        elif cb.startswith("leaders:"):
            name = cb.split(":", 1)[1]
            await _edit(query, LEADERS_CARDS[name],
                        InlineKeyboardMarkup([_back_row("leaders")]))

        elif cb == "poty":
            await _edit(query, POTY_LIST_TEXT, poty_markup())
        elif cb.startswith("poty:"):
            name = cb.split(":", 1)[1]
            await _edit(query, POTY_CARDS[name],
                        InlineKeyboardMarkup([_back_row("poty")]))

        elif cb == "dreamxi":
            await _edit(query, DREAM_XI_TEXT,
                        InlineKeyboardMarkup([_back_row("cat:records")]))

        elif cb == "decadexi":
            await _edit(query, DECADEXI_LIST_TEXT, decadexi_markup())
        elif cb.startswith("decadexi:"):
            key = cb.split(":")[1]
            await _edit(query, DECADEXI_CARDS[key],
                        InlineKeyboardMarkup([_back_row("decadexi")]))
        elif cb == "alltime":
            await _edit(query, ALLTIME_TEXT,
                        InlineKeyboardMarkup([_back_row("leaders")]))
        elif cb == "trebles":
            await _edit(query, TREBLES_TEXT,
                        InlineKeyboardMarkup([_back_row("cat:records")]))
        elif cb == "seasonrecord":
            await _edit(query, SEASON_RECORD_TEXT,
                        InlineKeyboardMarkup([_back_row("leaders")]))
        elif cb == "ntopscorers":
            await _edit(query, NTOPSCORERS_TEXT,
                        InlineKeyboardMarkup([_back_row("tr")]))
        elif cb == "ntxi":
            await _edit(query, NTXI_LIST_TEXT, ntxi_markup())
        elif cb.startswith("ntxi:"):
            name = cb.split(":", 1)[1]
            await _edit(query, _ntxi_card(name),
                        InlineKeyboardMarkup([_back_row("ntxi")]))
        elif cb == "transfers":
            await _edit(query, TRANSFERS_CARD,
                        InlineKeyboardMarkup([_back_row("cat:records")]))
        elif cb == "priciest":
            await _edit(query, PRICIEST_TEXT,
                        InlineKeyboardMarkup([_back_row("cat:records")]))
        elif cb == "playeroftheday":
            await _edit(query, _player_of_the_day_text(),
                        InlineKeyboardMarkup([_back_row("menu")]))
        elif cb == "randomplayer":
            p = random.choice(data.PLAYERS)
            back = f"leg:{context.user_data.get('leg_page', 0)}"
            kb = [[InlineKeyboardButton("🎲 لاعب عشوائي تاني",
                                        callback_data="randomplayer")],
                  _back_row(back)]
            await _edit(query, _player_card(p), InlineKeyboardMarkup(kb))
        elif cb == "filterpos":
            await _edit(query, POS_LIST_TEXT, filter_pos_markup())
        elif cb.startswith("filterpos:"):
            parts = cb.split(":")
            cat = parts[1]
            page = int(parts[2]) if len(parts) > 2 else 0
            text, markup = _filter_screen("pos", cat, page)
            await _edit(query, text, markup)
        elif cb == "filternat":
            await _edit(query, NAT_LIST_TEXT, filter_nat_markup())
        elif cb.startswith("filternat:"):
            parts = cb.split(":")
            nat = parts[1]
            page = int(parts[2]) if len(parts) > 2 else 0
            text, markup = _filter_screen("nat", nat, page)
            await _edit(query, text, markup)
        elif cb == "myfavs":
            await _edit(query, _favs_text(query.from_user),
                        _favs_markup(query.from_user))
        elif cb == "favadd":
            context.user_data["awaiting_fav"] = True
            await _edit(query, FAV_ADD_PROMPT, back_markup())
        elif cb == "favclear":
            if query.from_user is not None:
                _touch_user(query.from_user)
                rec = USERS.get(str(query.from_user.id))
                if rec is not None:
                    rec["favs"] = []
                    _save_users(USERS)
            await _edit(query, FAV_CLEARED_TEXT,
                        _favs_markup(query.from_user))
        elif cb == "decorated":
            await _edit(query, DECORATED_CARD,
                        InlineKeyboardMarkup([_back_row("cat:records")]))

        elif cb == "mostapps":
            await _edit(query, MOST_APPS_TEXT,
                        InlineKeyboardMarkup([_back_row("cat:records")]))
        elif cb == "unbreakable":
            await _edit(query, UNBREAKABLE_TEXT,
                        InlineKeyboardMarkup([_back_row("cat:records")]))
        elif cb == "scoringstreak":
            await _edit(query, SCORINGSTREAK_TEXT,
                        InlineKeyboardMarkup([_back_row("cat:records")]))
        elif cb == "onematch":
            await _edit(query, ONEMATCH_TEXT,
                        InlineKeyboardMarkup([_back_row("cat:records")]))
        elif cb == "fastestgoals":
            await _edit(query, FASTEST_GOALS_TEXT,
                        InlineKeyboardMarkup([_back_row("cat:records")]))
        elif cb == "mostucl":
            await _edit(query, MOST_UCL_TEXT,
                        InlineKeyboardMarkup([_back_row("cat:records")]))
        elif cb == "fivewc":
            await _edit(query, FIVE_WC_TEXT,
                        InlineKeyboardMarkup([_back_row("cat:records")]))
        elif cb == "unbeaten":
            await _edit(query, UNBEATEN_CARD,
                        InlineKeyboardMarkup([_back_row("cat:records")]))
        elif cb == "bigwins":
            await _edit(query, BIGWINS_CARD,
                        InlineKeyboardMarkup([_back_row("cat:records")]))
        elif cb == "messironaldo":
            await _edit(query, MESSI_RONALDO_CARD, back_markup())

        elif cb == "africanxi":
            await _edit(query, AFRICANXI_TEXT,
                        InlineKeyboardMarkup([_back_row("cat:players")]))
        elif cb == "arabxi":
            await _edit(query, ARABXI_TEXT,
                        InlineKeyboardMarkup([_back_row("cat:players")]))
        elif cb == "topgk":
            await _edit(query, TOPGK_TEXT,
                        InlineKeyboardMarkup([_back_row("cat:players")]))
        elif cb == "worldxi2026":
            await _edit(query, WORLDXI2026_TEXT,
                        InlineKeyboardMarkup([_back_row("cat:players")]))
        elif cb == "africaarabxi":
            await _edit(query, AFRICA_ARAB_XI_TEXT,
                        InlineKeyboardMarkup([_back_row("cat:players")]))
        elif cb == "uclfinals":
            await _edit(query, UCL_FINALS_MENU_TEXT, ucl_finals_markup())
        elif cb.startswith("uclfinals:"):
            idx = int(cb.split(":")[1])
            await _edit(query, UCL_FINALS_TEXTS[idx],
                        InlineKeyboardMarkup([_back_row("uclfinals")]))
        elif cb == "wcfinals":
            await _edit(query, WC_FINALS_TEXT,
                        InlineKeyboardMarkup([_back_row("cat:tour")]))
        elif cb == "caftitles":
            await _edit(query, CAF_TITLES_MENU_TEXT, caf_titles_markup())
        elif cb.startswith("caftitles:"):
            idx = int(cb.split(":")[1])
            await _edit(query, CAF_TITLES_TEXTS[idx],
                        InlineKeyboardMarkup([_back_row("caftitles")]))
        elif cb == "afconfinals":
            await _edit(query, AFCON_FINALS_MENU_TEXT, afcon_finals_markup())
        elif cb.startswith("afconfinals:"):
            idx = int(cb.split(":")[1])
            await _edit(query, AFCON_FINALS_TEXTS[idx],
                        InlineKeyboardMarkup([_back_row("afconfinals")]))
        elif cb == "bestwcmatches":
            await _edit(query, BEST_WC_MATCHES_TEXT,
                        InlineKeyboardMarkup([_back_row("wc")]))

        # --- التصنيفات الرئيسية ---
        elif cb == "families":
            await _edit(query, FAMILIES_TEXT,
                        InlineKeyboardMarkup([_back_row("cat:records")]))
        elif cb == "history":
            await _edit(query, HISTORY_TEXT,
                        InlineKeyboardMarkup([_back_row("cat:tour")]))

        # --- التصنيفات الرئيسية ---
        elif cb == "cat:services":
            await _edit(query, SERVICES_MENU_TEXT, services_markup())
        elif cb == "svc:pray":
            await _edit(query, PRAY_USAGE,
                        InlineKeyboardMarkup([_back_row("cat:services")]))
        elif cb == "svc:weather":
            await _edit(query, WEATHER_USAGE,
                        InlineKeyboardMarkup([_back_row("cat:services")]))
        elif cb == "svc:convert":
            await _edit(query, CONVERT_USAGE,
                        InlineKeyboardMarkup([_back_row("cat:services")]))
        elif cb == "svc:hijri":
            await _edit(query, HIJRI_USAGE,
                        InlineKeyboardMarkup([_back_row("cat:services")]))
        elif cb == "svc:calc":
            await _edit(query, CALC_USAGE,
                        InlineKeyboardMarkup([_back_row("cat:services")]))
        elif cb == "svc:joke":
            await _edit(query, JOKE_USAGE,
                        InlineKeyboardMarkup([_back_row("cat:services")]))
        elif cb == "svc:worldclock":
            await _edit(query, WORLDCLOCK_USAGE,
                        InlineKeyboardMarkup([_back_row("cat:services")]))
        elif cb == "svc:azkar":
            await _edit(query, AZKAR_USAGE,
                        InlineKeyboardMarkup([_back_row("cat:services")]))
        elif cb == "joke":
            await _edit(query, _joke_text(), _joke_markup())
        elif cb == "azkar":
            await _edit(query, AZKAR_MENU_TEXT, azkar_markup())
        elif cb == "azkar:morning":
            await _edit(query, _azkar_text("morning"),
                        _azkar_screen_markup("morning"))
        elif cb == "azkar:evening":
            await _edit(query, _azkar_text("evening"),
                        _azkar_screen_markup("evening"))
        elif cb == "cat:tour":
            await _edit(query, TOUR_MENU_TEXT, tour_menu_markup())
        elif cb == "cat:players":
            await _edit(query, players_text(0), players_markup(0, context))
        elif cb == "cat:clubs":
            await _edit(query, CLUBS_MENU_TEXT, clubs_menu_markup())
        elif cb == "cat:egypt":
            await _edit(query, EGYPT_MENU_TEXT, egypt_menu_markup())
        elif cb == "cat:records":
            await _edit(query, RECORDS_MENU_TEXT, records_menu_markup())

        # --- كأس العالم ---
        elif cb == "wc":
            await _edit(query, WC_MENU_TEXT, wc_menu_markup())
        elif cb.startswith("wc:list:"):
            page = int(cb.split(":")[2])
            await _edit(query, WC_EDITION_PAGES[page],
                        _list_markup("wc:list", page, len(WC_EDITION_PAGES), "wc"))
        elif cb.startswith("wc:ed:"):
            year = int(cb.split(":")[2])
            await _edit(query, WC_EDITION_CARDS[year],
                        InlineKeyboardMarkup([_back_row("wc:list:0")]))
        elif cb == "wc:titles":
            await _edit(query, WC_TITLES_TEXT,
                        InlineKeyboardMarkup([_back_row("wc")]))
        elif cb == "wc:scorers":
            await _edit(query, WC_SCORERS_TEXT,
                        InlineKeyboardMarkup([_back_row("wc")]))

        elif cb == "wcscorers":
            await _edit(query, WC_TOP_SCORERS_TEXT,
                        InlineKeyboardMarkup([_back_row("wc")]))
        elif cb == "wcbest":
            await _edit(query, WC_BEST_PLAYER_TEXT,
                        InlineKeyboardMarkup([_back_row("wc")]))
        elif cb == "twotimewc":
            await _edit(query, TWOTIME_WC_TEXT,
                        InlineKeyboardMarkup([_back_row("wc")]))

        elif cb == "wcrecords":
            await _edit(query, WC_RECORDS_TEXT,
                        InlineKeyboardMarkup([_back_row("wc")]))
        elif cb == "wc:2026":
            await _edit(query, WC_2026_TEXT,
                        InlineKeyboardMarkup([_back_row("wc")]))
        elif cb == "wc:2026detail":
            await _edit(query, WC2026_DETAIL_TEXT,
                        InlineKeyboardMarkup([_back_row("wc")]))

        # --- دوري الأبطال ---
        elif cb == "ucl":
            await _edit(query, UCL_MENU_TEXT, ucl_menu_markup())
        elif cb.startswith("ucl:list:"):
            page = int(cb.split(":")[2])
            await _edit(query, UCL_PAGES[page],
                        _list_markup("ucl:list", page, len(UCL_PAGES), "ucl"))
        elif cb.startswith("ucl:y:"):
            year = int(cb.split(":")[2])
            await _edit(query, UCL_YEAR_CARDS[year],
                        InlineKeyboardMarkup([_back_row("ucl:list:0")]))
        elif cb == "ucl:titles":
            await _edit(query, UCL_TITLES_TEXT,
                        InlineKeyboardMarkup([_back_row("ucl")]))
        elif cb == "ucl:scorers":
            await _edit(query, UCL_SCORERS_TEXT,
                        InlineKeyboardMarkup([_back_row("ucl")]))

        elif cb == "uclscorers":
            await _edit(query, UCL_SCORERS_CARD,
                        InlineKeyboardMarkup([_back_row("ucl")]))
        elif cb == "uclbest":
            await _edit(query, UCLBEST_TEXT,
                        InlineKeyboardMarkup([_back_row("ucl")]))
        elif cb == "mostuclcoach":
            await _edit(query, MOSTUCLCOACH_TEXT,
                        InlineKeyboardMarkup([_back_row("ucl")]))

        # --- الكرة الذهبية ---

        # --- الكرة الذهبية ---
        elif cb == "bd":
            await _edit(query, BD_MENU_TEXT, bd_menu_markup())
        elif cb.startswith("bd:list:"):
            page = int(cb.split(":")[2])
            await _edit(query, BD_PAGES[page],
                        _list_markup("bd:list", page, len(BD_PAGES), "bd"))
        elif cb.startswith("bd:y:"):
            year = int(cb.split(":")[2])
            await _edit(query, BD_YEAR_CARDS[year],
                        InlineKeyboardMarkup([_back_row("bd:list:0")]))
        elif cb == "bd:most":
            await _edit(query, BD_MOST_TEXT,
                        InlineKeyboardMarkup([_back_row("bd")]))

        elif cb == "ballondor":
            await _edit(query, BALLON_DOR_PART1_TEXT, _ballondor_markup(0))
        elif cb.startswith("ballondor:"):
            page = int(cb.split(":")[1])
            await _edit(query, BALLON_DOR_PARTS[page],
                        _ballondor_markup(page))
        elif cb == "africanpoty":
            await _edit(query, AFRICAN_POTY_PART1_TEXT, _africanpoty_markup(0))
        elif cb.startswith("africanpoty:"):
            page = int(cb.split(":")[1])
            await _edit(query, AFRICAN_POTY_PARTS[page],
                        _africanpoty_markup(page))

        # --- لاعبون / مدربون / أندية ---

        # --- لاعبون / مدربون / أندية ---
        elif cb == "legends" or cb.startswith("leg:"):
            page = int(cb.split(":")[1]) if cb.startswith("leg:") else 0
            await _edit(query, players_text(page), players_markup(page, context))
        elif cb.startswith("pllist:"):
            page = int(cb.split(":")[1])
            await _edit(query, players_text(page), players_markup(page, context))
        elif cb.startswith("pl:"):
            idx = int(cb.split(":")[1])
            back = f"leg:{context.user_data.get('leg_page', 0)}"
            await _edit(query, PLAYER_CARDS[idx],
                        InlineKeyboardMarkup([_back_row(back)]))
        elif cb.startswith("colist:"):
            page = int(cb.split(":")[1])
            await _edit(query, coaches_text(page), coaches_markup(page, context))
        elif cb.startswith("co:list:"):
            # زرار الدخول «أشهر المدربين» وزرار الرجوع من بطاقة مدرب
            page = int(cb.split(":")[2])
            await _edit(query, coaches_text(page), coaches_markup(page, context))
        elif cb.startswith("co:"):
            idx = int(cb.split(":")[1])
            back = f"co:list:{context.user_data.get('co_page', 0)}"
            await _edit(query, COACH_CARDS[idx],
                        InlineKeyboardMarkup([_back_row(back)]))
        elif cb.startswith("cllist:"):
            page = int(cb.split(":")[1])
            await _edit(query, clubs_text(page), clubs_markup(page, context))
        elif cb.startswith("cl:list:"):
            # زرار الدخول «أكبر الأندية» وزرار الرجوع من بطاقة نادٍ
            page = int(cb.split(":")[2])
            await _edit(query, clubs_text(page), clubs_markup(page, context))
        elif cb.startswith("cl:"):
            idx = int(cb.split(":")[1])
            back = f"cl:list:{context.user_data.get('cl_page', 0)}"
            await _edit(query, CLUB_CARDS[idx],
                        InlineKeyboardMarkup([_back_row(back)]))

        # --- الدوريات الكبرى ---
        elif cb == "lg":
            await _edit(query, LEAGUES_MENU_TEXT, leagues_menu_markup())
        elif cb.startswith("lgp:"):
            name, page = cb[4:].rsplit(":", 1)
            text, markup = league_screen(name, int(page))
            await _edit(query, text, markup)
        elif cb.startswith("lg:"):
            name = cb.split(":", 1)[1]
            text, markup = league_screen(name, 0)
            await _edit(query, text, markup)

        # --- بطولات المنتخبات ---
        elif cb == "tr":
            await _edit(query, TR_MENU_TEXT, tr_menu_markup())
        elif cb.startswith("trp:"):
            _, kind, page = cb.split(":")
            page = int(page)
            pages = TR_PAGES[kind]
            kb = [[InlineKeyboardButton("📊 الأكثر تتويجًا", callback_data=f"trt:{kind}")]]
            nav = _pager_row(f"trp:{kind}", page, len(pages))
            if nav:
                kb.append(nav)
            kb.append(_back_row("tr"))
            await _edit(query, pages[page], InlineKeyboardMarkup(kb))
        elif cb.startswith("trt:"):
            kind = cb.split(":")[1]
            await _edit(query, TR_TITLES[kind],
                        InlineKeyboardMarkup([_back_row(f"tr:{kind}")]))
        elif cb.startswith("tr:"):
            kind = cb.split(":")[1]
            pages = TR_PAGES[kind]
            kb = [[InlineKeyboardButton("📊 الأكثر تتويجًا", callback_data=f"trt:{kind}")]]
            nav = _pager_row(f"trp:{kind}", 0, len(pages))
            if nav:
                kb.append(nav)
            kb.append(_back_row("tr"))
            await _edit(query, pages[0], InlineKeyboardMarkup(kb))

        # --- الكورة المصرية ---
        elif cb == "eg":
            await _edit(query, EGYPT_MENU_TEXT, egypt_menu_markup())
        elif cb == "eg:main":
            await _edit(query, EG_OVERVIEW_TEXT,
                        InlineKeyboardMarkup([_back_row("eg")]))
        elif cb.startswith("eg:champ:"):
            page = int(cb.split(":")[2])
            await _edit(query, EG_CHAMP_PAGES[page],
                        _list_markup("eg:champ", page, len(EG_CHAMP_PAGES), "eg"))
        elif cb == "eg:scorers":
            await _edit(query, EG_SCORERS_TEXT,
                        InlineKeyboardMarkup([_back_row("eg")]))
        elif cb == "egyscorers":
            await _edit(query, EGY_SCORERS_TEXT,
                        InlineKeyboardMarkup([_back_row("eg")]))
        elif cb == "eg:derby":
            await _edit(query, EG_DERBY_TEXT,
                        InlineKeyboardMarkup([_back_row("eg")]))
        elif cb == "egyptwc":
            await _edit(query, EGYPT_WC_TEXT,
                        InlineKeyboardMarkup([_back_row("eg")]))
        elif cb == "eg:legends":
            await _edit(query, EG_LEGENDS_TEXT,
                        InlineKeyboardMarkup([_back_row("eg")]))

        elif cb == "egyptxi":
            await _edit(query, EGYPT_XI_TEXT,
                        InlineKeyboardMarkup([_back_row("cat:egypt")]))
        elif cb == "egyptafcon":
            await _edit(query, EGYPT_AFCON_TEXT,
                        InlineKeyboardMarkup([_back_row("cat:egypt")]))
        elif cb == "egytop10":
            await _edit(query, EGY_TOP10_TEXT,
                        InlineKeyboardMarkup([_back_row("cat:egypt")]))
        elif cb == "egyleaguerecords":
            await _edit(query, EGY_LEAGUE_RECORDS_TEXT,
                        InlineKeyboardMarkup([_back_row("cat:egypt")]))
        elif cb == "eg:ahlywc":
            await _edit(query, AHLY_CWC_TEXT,
                        InlineKeyboardMarkup([_back_row("eg")]))

        # --- أرقام ومعلومة ---
        elif cb == "top":
            await _edit(query, _top_board_text(),
                        InlineKeyboardMarkup([_back_row("cat:records")]))
        elif cb.startswith("rec:"):
            page = int(cb.split(":")[1])
            await _edit(query, RECORD_PAGES[page],
                        _list_markup("rec", page, len(RECORD_PAGES), "cat:records"))
        elif cb == "random":
            fact = random.choice(data.RANDOM_FACTS)
            kb = [[InlineKeyboardButton("🎲 معلومة تانية", callback_data="random")],
                  _back_row("cat:records")]
            await _edit(query, fact, InlineKeyboardMarkup(kb))
        elif cb == "birthdays":
            await _edit(query, _birthdays_text(),
                        InlineKeyboardMarkup([_back_row("cat:records")]))
        elif cb == "onthisday":
            await _edit(query, _onthisday_text(),
                        InlineKeyboardMarkup([_back_row("cat:records")]))
    except Exception:
        logger.exception("خطأ أثناء معالجة زر %s", cb)
        try:
            await query.answer("حصلت مشكلة، جرّب تاني 🙂", show_alert=True)
        except Exception:
            pass


async def unknown_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أي نص مكتوب مش أمر: لو كان في وضع بحث قديم، نفّذ البحث،
    غير كده رد توجيهي — اكتب /start للقائمة. مفيش لوحة أزرار ثابتة."""
    text = (update.message.text or "").strip()

    if context.user_data.pop("awaiting_compare", False):
        if update.effective_user is not None:
            _touch_user(update.effective_user)
        await _reply(update.message, _do_compare(text), reply_markup=back_markup())
        return

    if context.user_data.pop("awaiting_compare_clubs", False):
        if update.effective_user is not None:
            _touch_user(update.effective_user)
        await _reply(update.message, _do_compare_clubs(text), reply_markup=back_markup())
        return

    if context.user_data.pop("awaiting_fav", False):
        if update.effective_user is not None:
            _touch_user(update.effective_user)
            await _reply(update.message,
                         _do_add_fav(update.effective_user, text),
                         reply_markup=back_markup())
        return

    if context.user_data.pop("awaiting_compare_nations", False):
        if update.effective_user is not None:
            _touch_user(update.effective_user)
        await _reply(update.message, _do_compare_nations(text), reply_markup=back_markup())
        return

    if context.user_data.pop("awaiting_compare_leagues", False):
        if update.effective_user is not None:
            _touch_user(update.effective_user)
        await _reply(update.message, _do_compare_leagues(text), reply_markup=back_markup())
        return

    if context.user_data.pop("awaiting_ntxi", False):
        if update.effective_user is not None:
            _touch_user(update.effective_user)
        await _reply(update.message, _do_ntxi(text),
                     reply_markup=InlineKeyboardMarkup([_back_row("ntxi")]))
        return

    if context.user_data.pop("awaiting_compare_coaches", False):
        if update.effective_user is not None:
            _touch_user(update.effective_user)
        await _reply(update.message, _do_compare_coaches(text), reply_markup=back_markup())
        return

    if context.user_data.pop("awaiting_search", False):
        results = search_all(text)
        if not results:
            await update.message.reply_text(
                f"😕 ملقيتش «{text}» في الموسوعة.\n"
                "جرّب اسم تاني، أو اكتب الاسم كامل، أو شوف الأقسام من /start."
            )
            return
        shown = results[:5]
        lines = [f"🔍 نتائج البحث عن «{text}»:"]
        kb = []
        for n, (label, cb) in enumerate(shown, 1):
            lines.append(f"{n}. {label}")
            kb.append([InlineKeyboardButton(label, callback_data=cb)])
        if len(results) > len(shown):
            lines.append(f"\n📌 وفي {len(results) - len(shown)} نتائج كمان — ضيّق كلمة البحث.")
        kb.append(_back_row("menu"))
        await update.message.reply_text("\n".join(lines),
                                        reply_markup=InlineKeyboardMarkup(kb))
        return

    # أي نص تاني (منهم نصوص أزرار اللوحة القديمة): رد توجيهي بسيط.
    await update.message.reply_text(
        "⚽ أنا بوت موسوعة كورة — اكتب /start للقائمة الرئيسية، "
        "أو ابحث بـ /search الاسم."
    )




# --- surprise wave: dates ---
# ------------------------------------------------------------------ أعياد ميلاد اليوم + في مثل هذا اليوم
# تُدرَج في bot.py مباشرة قبل `def main():`.
# نص عادي فقط، بدون parse_mode، وكل سطر ≤ 64 حرف تقريبًا (عبر _wrap).

_AR_MONTHS = ("يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
              "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر")
_AR_MONTH_NUM = {name: i + 1 for i, name in enumerate(_AR_MONTHS)}


def _parse_dob(dob: str):
    """حوّل تاريخ ميلاد عربي «24 يونيو 1987» إلى (يوم، شهر، سنة).
    لو الصيغة مش زي المتوقع ارجع None بدل ما تخمّن."""
    m = re.match(r"(\d+)\s+(\S+)\s+(\d+)$", (dob or "").strip())
    if not m:
        return None
    month = _AR_MONTH_NUM.get(m.group(2))
    if month is None:
        return None
    return int(m.group(1)), month, int(m.group(3))


def _birthdays_text(d=None) -> str:
    """بطاقة أعياد ميلاد اليوم: من PLAYERS اللي عيد ميلادهم النهاردة.
    الأحياء: الاسم + السن اللي بيكملوه النهاردة (سنة اليوم − سنة الميلاد).
    المتوفون: في قسم «ذكرى ميلاد» منفصل بس لو فيه حد منهم النهاردة.
    حتمية بتاريخ اليوم، فكل المستخدمين يشوفوا نفس البطاقة."""
    d = d or _cairo_today()
    lines = [
        "━━━ 🎂 أعياد ميلاد اليوم ━━━",
        "",
        f"📅 {d.day} {_AR_MONTHS[d.month - 1]}",
        "",
    ]
    alive, dead = [], []
    for p in data.PLAYERS:
        parsed = _parse_dob(p.get("dob"))
        if parsed is None:
            continue
        day, month, year = parsed
        if (day, month) != (d.day, d.month):
            continue
        if p.get("died"):
            dead.append((p, year))
        else:
            alive.append((p, d.year - year))
    if not alive and not dead:
        lines.append("مفيش لاعب من الموسوعة عيد ميلاده النهاردة 🎂")
        return "\n".join(lines)
    if alive:
        lines.append("🎉 عيد ميلاد سعيد!")
        for p, turns in alive:
            lines.append(f"• {p['name']} — بيكمل {turns} سنة")
        lines.append("")
    if dead:
        lines.append("🕯️ ذكرى ميلاد:")
        for p, year in dead:
            lines.append(
                f"• {p['name']} — مواليد {p['dob']} "
                f"(كان هيكمل {d.year - year} سنة)")
    return "\n".join(lines).rstrip()


def _onthisday_text(d=None) -> str:
    """بطاقة «في مثل هذا اليوم»: أحداث ON_THIS_DAY_EVENTS اللي
    شهرها ويومها بيساووا النهاردة، مرتبة بالسنة من الأقدم للأحدث.
    لو مفيش حدث النهاردة، البطاقة بتقول كده بصراحة."""
    d = d or _cairo_today()
    lines = [
        "━━━ 📅 في مثل هذا اليوم ━━━",
        "",
        f"📅 {d.day} {_AR_MONTHS[d.month - 1]}",
        "",
    ]
    events = [e for e in data.ON_THIS_DAY_EVENTS
              if e[0] == d.month and e[1] == d.day]
    if not events:
        lines.append("مفيش حدث مشهور في الموسوعة حصل في اليوم ده ⚽")
        return "\n".join(lines)
    for _m, _day, year, text in sorted(events, key=lambda e: e[2]):
        lines.append(_wrap(f"• {year} — {text}", 64, indent="  "))
        lines.append("")
    return "\n".join(lines).rstrip()


async def birthdays_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /birthdays — أعياد ميلاد لاعبي الموسوعة النهاردة."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(_birthdays_text(), reply_markup=back_markup())


async def onthisday_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /onthisday — إيه اللي حصل في مثل هذا اليوم في الكورة."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(_onthisday_text(), reply_markup=back_markup())


# --- surprise wave: compare ---
# -*- coding: utf-8 -*-
"""
إضافات بوت — مقارنة الدوريات (/compareleagues) + تشكيلة حسب الجنسية (/ntxi).
يُدرج هذا الكود في bot.py مباشرة قبل `def main():` كما هو.
نفس تصميم /compare و/compareclubs: نفس _split_compare_input، ونفس منطق
المطابقة (تام أولًا ثم جزئي) والاقتراحات (difflib + كلمات)، ونفس تدفق
الـprompt لما الأمر يتكتب من غير أسماء.
نص عادي فقط — مفيش parse_mode ولا HTML ولا Markdown.
"""

# ------------------------------------------------------- مقارنة الدوريات
COMPARE_LEAGUES_PROMPT = (
    "━━━ ⚖️ مقارنة دوريات ━━━\n\n"
    "اكتب اسمين بالشكل ده:\n"
    "الإنجليزي ضد الإسباني\n\n"
    "مثال تاني:\n"
    "المصري ضد السعودي"
)


def _find_league(q: str):
    """لاقي دوري بالاسم أو الكنية — نفس منطق البحث:
    تطابق تام أولًا، بعدين تطابق جزئي بترتيب الموسوعة."""
    qn = normalize(q)
    if not qn:
        return None
    for lg in data.LEAGUES_COMPARE:
        names = [lg["name"]] + lg.get("aliases", [])
        if any(normalize(n) == qn for n in names):
            return lg
    for lg in data.LEAGUES_COMPARE:
        names = [lg["name"]] + lg.get("aliases", [])
        if any(qn in normalize(n) or normalize(n) in qn for n in names):
            return lg
    return None


def _suggest_leagues(q: str, limit: int = 5):
    """أقرب أسماء دوريات لنص مش موجود — للاقتراح بدل الفشل الصامت."""
    qn = normalize(q)
    if not qn:
        return []
    pool = []
    for lg in data.LEAGUES_COMPARE:
        for n in [lg["name"]] + lg.get("aliases", []):
            pool.append((normalize(n), lg["name"]))
    labels = [lbl for lbl, _ in pool]
    out = []
    for lbl in difflib.get_close_matches(qn, labels, n=limit * 2, cutoff=0.4):
        name = next(nm for l2, nm in pool if l2 == lbl)
        if name not in out:
            out.append(name)
        if len(out) >= limit:
            return out
    words = [w for w in qn.split() if len(w) > 2]
    for lg in data.LEAGUES_COMPARE:
        ln = normalize(lg["name"])
        if any(w in ln for w in words) and lg["name"] not in out:
            out.append(lg["name"])
        if len(out) >= limit:
            break
    return out[:limit]


def _compare_leagues_card(l1: dict, l2: dict) -> str:
    """بطاقة مقارنة دوريات — نفس ستايل مقارنة الأندية:
    كل إحصائية في بلوك لوحدها، وكل دوري في سطر لوحده،
    وسطر فاضي بين كل بلوك والتاني، والقيم الطويلة بتتلف
    على سطور قصيرة (بحد أقصى ~64 حرف في السطر)."""
    def _teams(lg: dict) -> str:
        n = lg.get("teams")
        if n is None:
            return "غير مسجلة"
        txt = _plural_ar(n, "فريق واحد", "فريقان", "فرق", "فريقًا")
        note = lg.get("teams_note")
        return txt + (f" ({note})" if note else "")

    def _line(name: str, value: str) -> str:
        one = f"▸ {name}: {value}"
        if len(one) <= 64:
            return one
        return _wrap(one, 64, "    ")

    n1, n2 = l1["name"], l2["name"]
    return (
        "━━━ ⚖️ مقارنة دوريات ━━━\n\n"
        f"⭐ {n1} 🆚 {n2}\n\n"
        "📅 سنة التأسيس\n"
        f"▸ {n1}: {l1.get('founded') or 'غير مسجلة'}\n"
        f"▸ {n2}: {l2.get('founded') or 'غير مسجلة'}\n\n"
        "👥 عدد الفرق\n"
        f"▸ {n1}: {_teams(l1)}\n"
        f"▸ {n2}: {_teams(l2)}\n\n"
        "🏆 الأكثر تتويجًا بالدوري\n"
        f"{_line(n1, l1.get('most_titled') or 'غير مسجلة')}\n"
        f"{_line(n2, l2.get('most_titled') or 'غير مسجلة')}\n\n"
        "⚽ الهداف التاريخي للدوري\n"
        f"{_line(n1, l1.get('top_scorer') or 'غير مسجلة')}\n"
        f"{_line(n2, l2.get('top_scorer') or 'غير مسجلة')}\n\n"
        "🥇 بطل موسم 2025-26\n"
        f"▸ {n1}: {l1.get('champion_2526') or 'غير مسجلة'}\n"
        f"▸ {n2}: {l2.get('champion_2526') or 'غير مسجلة'}\n\n"
        "📅 الأرقام حتى ديسمبر 2026"
    )


def _do_compare_leagues(text: str) -> str:
    """نفّذ المقارنة بين دوريين من نص المستخدم — بيرجع بطاقة أو رسالة اقتراحات."""
    parts = _split_compare_input(text)
    if not parts:
        return (
            COMPARE_LEAGUES_PROMPT
            + "\n\nاكتب الاسمين بالشكل ده:\nالإنجليزي ضد الإسباني"
        )
    q1, q2 = parts
    l1, l2 = _find_league(q1), _find_league(q2)
    if l1 is not None and l2 is not None:
        return _compare_leagues_card(l1, l2)
    lines = []
    for q, lg in ((q1, l1), (q2, l2)):
        if lg is None:
            lines.append(f"😕 ملقيتش «{q}» في الموسوعة.")
            sugg = _suggest_leagues(q)
            if sugg:
                lines.append("أقرب الأسماء:")
                lines.extend(f"• {s}" for s in sugg)
            lines.append("جرّب تاني بالاسم الصح، أو شوف الدوريات من /start.")
    found = l1 or l2
    if found is not None:
        lines.append(f"\n✅ لقيت «{found['name']}» — اكتب الاسم التاني صح وجرّب تاني.")
    return "\n".join(lines)


async def compare_leagues_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    query = " ".join(context.args) if context.args else ""
    if not query:
        context.user_data["awaiting_compare_leagues"] = True
        await update.message.reply_text(COMPARE_LEAGUES_PROMPT, reply_markup=back_markup())
        return
    await _reply(update.message, _do_compare_leagues(query), reply_markup=back_markup())


# ------------------------------------------------------- تشكيلة حسب الجنسية
NTXI_LIST_TEXT = (
    "━━━ ⭐ تشكيلة حسب الجنسية ━━━\n"
    "أفضل 11 لاعب في تاريخ المنتخب — خطة 4-3-3\n"
    "حسب اختيارات الموسوعة 👇\n\n"
    "اختار المنتخب من تحت:"
)


def ntxi_markup() -> InlineKeyboardMarkup:
    """أزرار المنتخبات العشرة (زرين في الصف) + رجوع."""
    names = list(data.NT_XI)
    kb = []
    for i in range(0, len(names), 2):
        row = [InlineKeyboardButton(
            f"{data.NT_XI[names[i]]['flag']} {names[i]}",
            callback_data=f"ntxi:{names[i]}")]
        if i + 1 < len(names):
            row.append(InlineKeyboardButton(
                f"{data.NT_XI[names[i + 1]]['flag']} {names[i + 1]}",
                callback_data=f"ntxi:{names[i + 1]}"))
        kb.append(row)
    kb.append(_back_row("tr"))
    return InlineKeyboardMarkup(kb)


def _ntxi_card(country: str) -> str:
    """بطاقة تشكيلة منتخب — نفس ستايل تشكيلة الأحلام:
    كل خط عنوانه + لاعبيه، سطر واحد لكل لاعب، وسطر فاضي بين الخطوط.
    التشكيلة حسب اختيارات الموسوعة — ليست تشكيلة رسمية من الفيفا."""
    entry = data.NT_XI[country]
    lines = [
        f"━━━ {entry['flag']} تشكيلة {country} ━━━",
        "",
        "أفضل 11 لاعب في تاريخ المنتخب — خطة 4-3-3",
        "حسب اختيارات الموسوعة 👇",
        "",
    ]
    current_line = None
    for p in entry["players"]:
        if p["line"] != current_line:
            if current_line is not None:
                lines.append("")
            current_line = p["line"]
            lines.append(f"{_LINE_ICONS.get(current_line, '⭐')} {current_line}")
        lines.append(f"▸ {p['name']} — {p['pos']}")
    lines += ["", "📅 التشكيلة حسب اختيارات الموسوعة — حتى ديسمبر 2026"]
    return "\n".join(lines)


def _find_ntxi_country(q: str):
    """لاقي منتخب بالاسم أو الكنية — نفس منطق البحث:
    تطابق تام أولًا، بعدين تطابق جزئي بترتيب الموسوعة."""
    qn = normalize(q)
    if not qn:
        return None
    for name, entry in data.NT_XI.items():
        names = [name] + entry.get("aliases", [])
        if any(normalize(n) == qn for n in names):
            return name
    for name, entry in data.NT_XI.items():
        names = [name] + entry.get("aliases", [])
        if any(qn in normalize(n) or normalize(n) in qn for n in names):
            return name
    return None


def _suggest_ntxi_countries(q: str, limit: int = 5):
    """أقرب أسماء منتخبات لنص مش موجود — للاقتراح بدل الفشل الصامت."""
    qn = normalize(q)
    if not qn:
        return []
    pool = []
    for name, entry in data.NT_XI.items():
        for n in [name] + entry.get("aliases", []):
            pool.append((normalize(n), name))
    labels = [lbl for lbl, _ in pool]
    out = []
    for lbl in difflib.get_close_matches(qn, labels, n=limit * 2, cutoff=0.4):
        name = next(nm for l2, nm in pool if l2 == lbl)
        if name not in out:
            out.append(name)
        if len(out) >= limit:
            return out
    words = [w for w in qn.split() if len(w) > 2]
    for name in data.NT_XI:
        nn = normalize(name)
        if any(w in nn for w in words) and name not in out:
            out.append(name)
        if len(out) >= limit:
            break
    return out[:limit]


def _do_ntxi(text: str) -> str:
    """نفّذ عرض تشكيلة منتخب من نص المستخدم — بيرجع بطاقة أو رسالة اقتراحات."""
    q = (text or "").strip()
    if not q:
        return NTXI_LIST_TEXT
    country = _find_ntxi_country(q)
    if country is not None:
        return _ntxi_card(country)
    lines = [f"😕 ملقيتش منتخب «{q}» في الموسوعة."]
    sugg = _suggest_ntxi_countries(q)
    if sugg:
        lines.append("أقرب المنتخبات:")
        lines.extend(f"• {s}" for s in sugg)
    lines.append("المنتخبات المتاحة: البرازيل، الأرجنتين، فرنسا، إسبانيا،")
    lines.append("ألمانيا، إيطاليا، إنجلترا، هولندا، البرتغال، مصر.")
    return "\n".join(lines)


async def ntxi_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /ntxi — تشكيلة أفضل 11 لاعب لمنتخب: بالاسم أو بأزرار الاختيار."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    query = " ".join(context.args) if context.args else ""
    if not query:
        context.user_data["awaiting_ntxi"] = True
        await update.message.reply_text(NTXI_LIST_TEXT, reply_markup=ntxi_markup())
        return
    await _reply(update.message, _do_ntxi(query),
                 reply_markup=InlineKeyboardMarkup([_back_row("ntxi")]))


# --- surprise wave: records ---
# -*- coding: utf-8 -*-
# إضافات ميزتي السجلات — تُدرج في bot.py مباشرة قبل `def main():`.
# تعتمد على ما هو موجود أصلًا في bot.py: _RANK_EMOJI و_reply وback_markup
# و_touch_user وdata.LONGEST_UNBEATEN وdata.BIGGEST_WINS.
# نص عادي فقط، بدون parse_mode ولا HTML ولا Markdown.


def _unbeaten_card() -> str:
    """بطاقة أطول 8 سلاسل بلا هزيمة في الدوري — سطر واحد لكل نادٍ:
    الترتيب، النادي، عدد المباريات، السنوات."""
    lines = [
        "━━━ 🛡️ أطول سلسلة بلا هزيمة ━━━",
        "",
        "أطول سلاسل الدوري بلا هزيمة 👇",
        "",
    ]
    for i, r in enumerate(data.LONGEST_UNBEATEN):
        lines.append(
            f"{_RANK_EMOJI[i]} {r['club']} ({r['country']}) — "
            f"{r['matches']} مباراة — {r['years']}"
        )
    lines += [
        "",
        "📅 سلاسل الدوري المكتملة فقط — حتى ديسمبر 2026",
        "📌 جوهور دار التعظيم: 109+ مباراة من 2021 ومستمرة",
    ]
    return "\n".join(lines)


UNBEATEN_CARD = _unbeaten_card()


async def unbeaten_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /unbeaten — أطول سلسلة بلا هزيمة في التاريخ."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(UNBEATEN_CARD, reply_markup=back_markup())


def _bigwins_card() -> str:
    """بطاقة أكبر 8 نتائج في التاريخ — سطر واحد لكل مباراة:
    الترتيب، النتيجة، الفريقان، السنة، البطولة."""
    lines = [
        "━━━ 💥 أكبر نتائج في التاريخ ━━━",
        "",
        "أكبر فوز في مباراة رسمية للرجال 👇",
        "",
    ]
    for i, w in enumerate(data.BIGGEST_WINS):
        lines.append(
            f"{_RANK_EMOJI[i]} {w['winner']} {w['score']} {w['loser']} — "
            f"{w['year']} — {w['competition']}"
        )
    lines += [
        "",
        "📅 الأرقام حتى ديسمبر 2026",
        "📌 بدون نتيجة 149–0 الاحتجاجية في مدغشقر 2002",
    ]
    return "\n".join(lines)


BIGWINS_CARD = _bigwins_card()


async def bigwins_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /bigwins — أكبر نتائج في التاريخ."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(BIGWINS_CARD, reply_markup=back_markup())


# --- surprise wave: stories ---
# -*- coding: utf-8 -*-
"""
إضافات بوت — عائلات الكورة (/families) ومحطات في تاريخ الكورة (/history).
تُدرج في bot.py مباشرة قبل `def main():` كما هي (بدون تعديل أي سطر موجود).
تعتمد على دوال موجودة أصلًا في bot.py: _wrap و _touch_user و back_markup
و _back_row، وعلى بيانات data.FOOTBALL_FAMILIES_BROTHERS
و data.FOOTBALL_FAMILIES_FATHER_SON و data.FOOTBALL_HISTORY.
نص عادي فقط، بدون parse_mode.
"""


def _families_card() -> str:
    """بطاقة عائلات الكورة — قسمين: إخوات، وأب وابنه.
    كل ثنائي في بلوك لوحده (الاسم في سطر، والملاحظة في سطر)،
    وسطر فاضي بين كل بلوك والتاني، والملاحظات الطويلة بتتلف
    على سطور قصيرة (بحد أقصى ~64 حرف في السطر)."""
    lines = [
        "━━━ 👪 عائلات الكورة ━━━",
        "",
        "👬 إخوات في الكورة",
        "",
    ]
    for i, f in enumerate(data.FOOTBALL_FAMILIES_BROTHERS, 1):
        lines.append(f"{i}. {f['pair']}")
        lines.append(_wrap(f"▸ {f['note']}", indent="  "))
        lines.append("")
    lines.append("👨‍👦 أب وابنه في الكورة")
    lines.append("")
    for i, f in enumerate(data.FOOTBALL_FAMILIES_FATHER_SON, 1):
        lines.append(f"{i}. {f['pair']}")
        lines.append(_wrap(f"▸ {f['note']}", indent="  "))
        lines.append("")
    lines.append("📅 المعلومات حتى ديسمبر 2026")
    return "\n".join(lines)


FAMILIES_TEXT = _families_card()


def _history_card() -> str:
    """بطاقة محطات في تاريخ الكورة — محطة في بلوك لوحدها
    (السنة + سطر الوصف)، وسطر فاضي بين كل بلوك والتاني،
    والوصف الطويل بيتلف على سطور قصيرة (بحد أقصى ~64 حرف)."""
    lines = [
        "━━━ 📜 محطات في تاريخ الكورة ━━━",
        "",
        "أهم محطات اللعبة من بدايتها لحد النهاردة 👇",
        "",
    ]
    for m in data.FOOTBALL_HISTORY:
        lines.append(_wrap(f"• {m['year']} — {m['text']}", indent="  "))
        lines.append("")
    lines.append("📅 حتى ديسمبر 2026")
    return "\n".join(lines)


HISTORY_TEXT = _history_card()


async def families_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /families — بطاقة عائلات الكورة (إخوات وأب وابنه)."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(FAMILIES_TEXT, reply_markup=back_markup())


async def history_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /history — بطاقة محطات في تاريخ الكورة."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(HISTORY_TEXT, reply_markup=back_markup())


# --- surprise wave: tournaments ---
# -*- coding: utf-8 -*-
# إضافات البوت: بطاقتا الأهلي في كاس العالم للأندية وكاس العالم 2026 بالتفصيل.
# يُدرَج هذا الكود كما هو في bot.py مباشرة قبل `def main():`.
# نص عادي فقط، بدون parse_mode، وكل بطاقة رسالة واحدة (أقل من 4096 حرفًا).


def _ahly_cwc_text() -> str:
    """بطاقة الأهلي في كاس العالم للأندية — كل قيمة في سطر لوحدها."""
    a = data.AHLY_CWC
    lines = [
        "━━━ 🔴 الأهلي في كاس العالم للأندية ━━━",
        "",
        "📅 عدد المشاركات",
        f"{a['participations']} مشاركات (2005–2025)",
        "",
        "🏆 أفضل نتيجة",
        a["best"],
        "",
        "🥉 الميداليات البرونزية (4)",
        "2006، 2020، 2021، 2023",
        "",
        "⚽ إجمالي المباريات",
        f"{a['matches']} مباراة",
        f"{a['wins']} فوز — {a['draws']} تعادل — {a['losses']} خسارة",
        f"{a['goals_for']} هدفًا له — {a['goals_against']} هدفًا عليه",
        "",
        "📋 كل المشاركات",
    ]
    for year, host, place, n in a["editions"]:
        medal = " 🥉" if year in a["bronzes"] else ""
        cnt = "مباراتان" if n == 2 else f"{n} مباريات"
        lines.append(f"• {year} ({host}) — {place}{medal} — {cnt}")
    lines += [
        "",
        "⭐ الهداف التاريخي للأهلي في البطولة",
        f"{a['top_scorers'][0][0]} — {a['top_scorers'][0][1]} أهداف",
        f"({a['top_scorer_note']})",
        "",
        "🎯 هدافو الأهلي في البطولة",
    ]
    for name, goals in a["top_scorers"]:
        if goals == 2:
            lines.append(f"• {name} — هدفان")
        else:
            lines.append(f"• {name} — {goals} أهداف")
    lines += [
        "",
        "👑 أكثر لاعب مشاركة بقميص الأهلي",
        f"{a['most_apps'][0]} — {a['most_apps'][1]} مباراة",
        _wrap(f"({a['most_apps_note']})"),
        "",
        "💥 أكبر فوز",
        a["biggest_win"],
        "",
        "💔 أكبر خسارة",
        a["biggest_loss"],
        "",
        "🏟️ نصف النهائي",
        f"وصل نصف النهائي {a['semifinals']} مرات",
        "(2006، 2012، 2020، 2021، 2022، 2023)",
        "ولم يصل للنهائي أبدًا",
        "",
        "👔 أكثر مدرب مشاركة مع الأهلي",
        f"{a['most_coach'][0]} — {a['most_coach'][1]} مشاركات",
        "(2005، 2006، 2008)",
        "",
        "📌 ملاحظة",
        "الأهلي صاحب أكبر عدد مباريات في تاريخ",
        "البطولة، وأول فريق إفريقي وعربي يفوز",
        "بميدالية برونزية (2006).",
        "",
        "📅 الأرقام حتى ديسمبر 2026",
    ]
    return "\n".join(lines)


def _wc2026_match_line(m) -> str:
    """سطر مباراة واحدة: «• الفريق 2–1 الفريق» + الملاحظة بين قوسين إن وُجدت."""
    t1, g1, t2, g2, note = m
    line = f"• {t1} {g1}–{g2} {t2}"
    if note:
        line += f" ({note})"
    return line


def _wc2026_text() -> str:
    """بطاقة كاس العالم 2026 بالتفصيل — رسالة واحدة بكل الأدوار الإقصائية."""
    w = data.WC2026_DETAIL
    boot_name, boot_goals = w["golden_boot"]
    boot2_name, boot2_goals = w["silver_boot"]
    lines = [
        "━━━ 🏆 كاس العالم 2026 بالتفصيل ━━━",
        "",
        "🌍 البطولة",
        f"المستضيف: {w['host']}",
        f"{w['teams']} منتخبًا — {w['cities']} مدينة",
        f"{w['matches']} مباراة — {w['goals']} هدفًا",
        w["dates"],
        "",
        "🏆 البطل",
        f"{w['champion']} — اللقب الثاني في تاريخها (بعد 2010)",
        "",
        "🥇 النهائي",
        f"{w['champion']} {w['final_score']} {w['runner_up']}",
        w["final_note"],
        w["final_venue"],
        w["final_date"],
        "",
        "🥉 المركز الثالث",
        w["third_place"],
        "",
        "🌟 جوائز البطولة",
        f"الكرة الذهبية: {w['golden_ball']}",
        f"الكرة الفضية: {w['silver_ball']}",
        f"الكرة البرونزية: {w['bronze_ball']}",
        f"الحذاء الذهبي: {boot_name} — {boot_goals} أهداف",
        f"الحذاء الفضي: {boot2_name} — {boot2_goals} أهداف",
        f"القفاز الذهبي: {w['golden_glove']}",
        f"أفضل لاعب شاب: {w['best_young']}",
        "",
        "📌 أرقام قياسية",
        _wrap(w["all_time_note"]),
        _wrap(w["spain_note"]),
        "",
        "🇪🇬 مصر في البطولة",
        _wrap(w["egypt_note"]),
    ]
    for stage, matches in w["knockout"].items():
        lines += ["", f"━━━ {stage} ━━━", ""]
        for m in matches:
            lines.append(_wc2026_match_line(m))
    lines += ["", "📅 الأرقام حتى ديسمبر 2026"]
    return "\n".join(lines)


AHLY_CWC_TEXT = _ahly_cwc_text()
WC2026_DETAIL_TEXT = _wc2026_text()


async def ahlywc_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /ahlywc — بطاقة الأهلي في كاس العالم للأندية."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await _reply(update.message, AHLY_CWC_TEXT,
                 reply_markup=InlineKeyboardMarkup([_back_row("eg")]))


async def wc2026_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /wc2026 — بطاقة كاس العالم 2026 بالتفصيل."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await _reply(update.message, WC2026_DETAIL_TEXT,
                 reply_markup=InlineKeyboardMarkup([_back_row("wc")]))


# ======================================================================
# REBASED NEW FEATURES (Groups A-D, see rebase.py; live wave kept)
# ======================================================================


# --- Group gA: new features (/compare_coaches, /uclscorers, /poty) ---


COMPARE_COACHES_PROMPT = (
    "━━━ ⚖️ مقارنة مدربين ━━━\n\n"
    "اكتب اسمين بالشكل ده:\n"
    "غوارديولا ضد أنشيلوتي\n\n"
    "مثال تاني:\n"
    "فيرغسون ضد مورينيو"
)


def _find_coach(q: str):
    """لاقي مدرب بالاسم أو الكنية — نفس منطق البحث:
    تطابق تام أولًا، بعدين تطابق جزئي بترتيب الموسوعة."""
    qn = normalize(q)
    if not qn:
        return None
    for c in data.COACHES:
        names = [c["name"]] + c.get("aliases", [])
        if any(normalize(n) == qn for n in names):
            return c
    for c in data.COACHES:
        names = [c["name"]] + c.get("aliases", [])
        if any(qn in normalize(n) or normalize(n) in qn for n in names):
            return c
    return None


def _suggest_coaches(q: str, limit: int = 5):
    """أقرب أسماء مدربين لنص مش موجود — للاقتراح بدل الفشل الصامت."""
    qn = normalize(q)
    if not qn:
        return []
    pool = []
    for c in data.COACHES:
        for n in [c["name"]] + c.get("aliases", []):
            pool.append((normalize(n), c["name"]))
    labels = [lbl for lbl, _ in pool]
    out = []
    for lbl in difflib.get_close_matches(qn, labels, n=limit * 2, cutoff=0.4):
        name = next(nm for l2, nm in pool if l2 == lbl)
        if name not in out:
            out.append(name)
        if len(out) >= limit:
            return out
    words = [w for w in qn.split() if len(w) > 2]
    for c in data.COACHES:
        cn = normalize(c["name"])
        if any(w in cn for w in words) and c["name"] not in out:
            out.append(c["name"])
        if len(out) >= limit:
            break
    return out[:limit]


def _compare_coaches_card(c1: dict, c2: dict) -> str:
    """بطاقة مقارنة مدربين — نفس ستايل مقارنة الأندية والمنتخبات:
    كل إحصائية في بلوك لوحدها، وكل مدرب في سطر لوحده،
    وسطر فاضي بين كل بلوك والتاني، والقوائم الطويلة
    (الفرق) عنصر في سطر لوحده، والقيم الطويلة بتتلف
    على سطور قصيرة (بحد أقصى ~48 حرف في السطر)."""
    def _league(c: dict) -> str:
        n = c.get("league_titles")
        if n is None:
            return "غير مسجلة"
        if n == 0:
            return "لا ألقاب دوري"
        note = c.get("league_note")
        return f"{_trophies_word(n)}" + (f" ({note})" if note else "")

    def _continental(c: dict) -> str:
        n = c.get("continental_titles")
        if n is None:
            return "غير مسجلة"
        if n == 0:
            return "لا بطولات قارية"
        note = c.get("continental_note")
        return f"{_trophies_word(n)}" + (f" ({note})" if note else "")

    def _total(c: dict) -> str:
        n = c.get("total_trophies")
        if n is None:
            return "غير مسجلة"
        return _trophies_word(n)

    def _win_rate(c: dict) -> str:
        r = c.get("win_rate")
        if r is None:
            return "غير مسجلة"
        return f"حوالي {r}%"

    def _list_block(c: dict, s: str) -> str:
        items = _split_list(c["teams"])
        return f"▸ {s}:\n" + "\n".join(f"  • {it}" for it in items)

    def _val_line(c: dict, value: str) -> str:
        """سطر «▸ الاسم: القيمة» — القيمة بتتلف بعرض يخصم طول البادئة
        عشان أول سطر نفسه يفضل تحت 64 حرف (أسماء المدربين أطول من أسماء المنتخبات)."""
        prefix = f"▸ {c['name']}: "
        return prefix + _wrap(value, 64 - len(prefix), "    ")

    n1, n2 = c1["name"], c2["name"]
    return (
        "━━━ ⚖️ مقارنة مدربين ━━━\n\n"
        f"⭐ {n1} 🆚 {n2}\n\n"
        "🌍 الجنسية\n"
        f"▸ {n1}: {c1.get('nat') or 'غير مسجلة'}\n"
        f"▸ {n2}: {c2.get('nat') or 'غير مسجلة'}\n\n"
        "👔 الفرق التي درّبها\n"
        f"{_list_block(c1, n1)}\n\n"
        f"{_list_block(c2, n2)}\n\n"
        "🏆 ألقاب الدوري\n"
        f"{_val_line(c1, _league(c1))}\n"
        f"{_val_line(c2, _league(c2))}\n\n"
        "🌍 البطولات القارية\n"
        f"{_val_line(c1, _continental(c1))}\n"
        f"{_val_line(c2, _continental(c2))}\n\n"
        "🏆 إجمالي البطولات\n"
        f"▸ {n1}: {_total(c1)}\n"
        f"▸ {n2}: {_total(c2)}\n\n"
        "📊 نسبة الفوز في المسيرة التدريبية\n"
        f"▸ {n1}: {_win_rate(c1)}\n"
        f"▸ {n2}: {_win_rate(c2)}\n\n"
        "📅 الأرقام حتى ديسمبر 2026"
    )


def _do_compare_coaches(text: str) -> str:
    """نفّذ المقارنة بين مدربين من نص المستخدم — بيرجع بطاقة أو رسالة اقتراحات."""
    parts = _split_compare_input(text)
    if not parts:
        return (
            COMPARE_COACHES_PROMPT
            + "\n\nاكتب الاسمين بالشكل ده:\nغوارديولا ضد أنشيلوتي"
        )
    q1, q2 = parts
    c1, c2 = _find_coach(q1), _find_coach(q2)
    if c1 is not None and c2 is not None:
        return _compare_coaches_card(c1, c2)
    lines = []
    for q, c in ((q1, c1), (q2, c2)):
        if c is None:
            lines.append(f"😕 ملقيتش «{q}» في الموسوعة.")
            sugg = _suggest_coaches(q)
            if sugg:
                lines.append("أقرب الأسماء:")
                lines.extend(f"• {s}" for s in sugg)
            lines.append("جرّب تاني بالاسم الصح، أو شوف المدربين من /start.")
    found = c1 or c2
    if found is not None:
        lines.append(f"\n✅ لقيت «{found['name']}» — اكتب الاسم التاني صح وجرّب تاني.")
    return "\n".join(lines)


async def compare_coaches_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    query = " ".join(context.args) if context.args else ""
    if not query:
        context.user_data["awaiting_compare_coaches"] = True
        await update.message.reply_text(COMPARE_COACHES_PROMPT, reply_markup=back_markup())
        return
    await _reply(update.message, _do_compare_coaches(query), reply_markup=back_markup())


def _goals_word(n: int) -> str:
    """صيغة عدد الأهداف بالعربي: 3–10 «أهداف»، 11+ «هدفًا»."""
    if 3 <= n <= 10:
        return f"{n} أهداف"
    return f"{n} هدفًا"


def _ucl_scorers_line(s: dict) -> str:
    """سطر موسم واحد: الموسم — الهداف — عدد الأهداف.
    المواسم المشتركة فيها أكتر من هداف بتتلف على سطور قصيرة."""
    one = f"• {s['season']} — {s['scorer']} — {_goals_word(s['goals'])}"
    if len(one) <= 64:
        return one
    return _wrap(one, indent="  ")


def _ucl_scorers_card() -> str:
    """بطاقة هداف دوري الأبطال كل موسم — 71 موسم، سطر لكل موسم."""
    lines = [
        "━━━ ⚽ هداف دوري الأبطال كل موسم ━━━",
        "",
        "هداف كل موسم من أول نسخة (1955–56) لحد 2025–26 👇",
        "",
    ]
    for s in data.UCL_TOP_SCORERS:
        lines.append(_ucl_scorers_line(s))
    lines += ["", "📅 الأرقام حتى ديسمبر 2026 — بدون الأدوار التمهيدية"]
    return "\n".join(lines)


UCL_SCORERS_CARD = _ucl_scorers_card()


async def uclscorers_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /uclscorers — هداف دوري الأبطال في كل موسم."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await _reply(update.message, UCL_SCORERS_CARD, reply_markup=back_markup())


def _poty_line(s: dict) -> str:
    """سطر موسم واحد: الموسم — اللاعب (النادي).
    المواسم اللي ملهاش فائز موثق بتتعرض «غير مسجلة»."""
    player = s.get("player")
    if player is None:
        note = s.get("note")
        val = "غير مسجلة" + (f" ({note})" if note else "")
        return f"• {s['season']} — {val}"
    return f"• {s['season']} — {player} ({s['club']})"


POTY_FOOTNOTES = {
    "الدوري الإسباني": "📌 الجائزة الرسمية توقفت 2016–17 إلى 2022–23، والقائمة تتبع أفضل لاعب في الموسم (FBref)",
    "الدوري الإيطالي": "📌 2016–17 و2017–18: جائزة لاعبي إيطاليا (AIC)، ومن 2018–19: جائزة الدوري الرسمية (MVP)",
    "الدوري الألماني": "📌 2016–17 إلى 2018–19: جائزة لاعبي ألمانيا (VDV)، ومن 2019–20: الجائزة الرسمية للدوري",
    "الدوري الفرنسي": "📌 موسم 2019–20 لم تُمنح الجائزة بسبب كورونا",
    "الدوري المصري": "📌 جائزة دير جيست — والمواسم اللي ملهاش فائز موثق مكتوبة «غير مسجلة»",
}


def _poty_card(league: str) -> str:
    """بطاقة دوري: أفضل لاعب في كل موسم — 10 مواسم، سطر لكل موسم."""
    lines = [
        f"━━━ ⭐ أفضل لاعب — {league} ━━━",
        "",
        "أفضل لاعب في كل موسم — آخر 10 مواسم 👇",
        "",
    ]
    for s in data.POTY[league]:
        lines.append(_poty_line(s))
    note = POTY_FOOTNOTES.get(league)
    if note:
        lines += ["", _wrap(note)]
    lines += ["", "📅 الأرقام حتى ديسمبر 2026"]
    return "\n".join(lines)


POTY_CARDS = {league: _poty_card(league) for league in data.POTY}


POTY_LIST_TEXT = (
    "━━━ ⭐ أفضل لاعب في كل موسم ━━━\n"
    "أفضل لاعب في الموسم في 6 دوريات — اختار الدوري 👇"
)


def poty_markup() -> InlineKeyboardMarkup:
    kb = [[InlineKeyboardButton(f"⭐ {name}", callback_data=f"poty:{name}")]
          for name in data.POTY]
    kb.append(_back_row("leaders"))
    return InlineKeyboardMarkup(kb)


async def poty_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /poty — قائمة الدوريات لعرض أفضل لاعب في كل موسم."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(POTY_LIST_TEXT, reply_markup=poty_markup())


# --- Group gB: new features (/wcscorers, /decadexi) ---


def _wc_top_scorer_line(e: dict) -> str:
    """سطر نسخة واحدة: السنة — الهداف — الأهداف.
    لو السطر طويل (تعادل 1962) يتقسّم عند حدود الكلمات.
    صيغة العدد صح: 4 أهداف… 10 أهداف، 11 هدفًا، 13 هدفًا."""
    goals = _plural_ar(e["goals"], "هدف واحد", "هدفان", "أهداف", "هدفًا")
    one = f"• {e['year']} — {e['scorer']} — {goals}"
    if len(one) <= 64:
        return one
    return _wrap(one, indent="    ")


def _wc_top_scorers_card() -> str:
    """بطاقة هداف كاس العالم في كل نسخة — سطر واحد لكل نسخة."""
    lines = [
        "━━━ ⚽ هداف كاس العالم كل نسخة ━━━",
        "",
        "هداف كل مونديال من 1930 لحد 2026 👇",
        "",
    ]
    for e in data.WC_TOP_SCORERS:
        lines.append(_wc_top_scorer_line(e))
    lines += ["", "📅 الأرقام حتى 6 ديسمبر 2026"]
    return "\n".join(lines)


WC_TOP_SCORERS_TEXT = _wc_top_scorers_card()


async def wcscorers_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /wcscorers — هداف كاس العالم في كل نسخة."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(
        WC_TOP_SCORERS_TEXT,
        reply_markup=InlineKeyboardMarkup([_back_row("wc")]))


def _ballondor_line(e: dict) -> str:
    """سطر سنة واحدة: السنة — 🥇 الفائز | 🥈 التاني | 🥉 التالت.
    لو السطر طويل يتقسّم: كل مركز في سطر لوحده بمسافة بادئة.
    سنة 2020: لم تُمنح (مفيش فائز)."""
    if e["first"] is None:
        return f"• {e['year']} — لم تُمنح (أُلغيت بسبب جائحة كورونا)"
    one = f"• {e['year']} — 🥇 {e['first']} | 🥈 {e['second']} | 🥉 {e['third']}"
    if len(one) <= 64:
        return one
    lines = [f"• {e['year']} — 🥇 {e['first']}"]
    for emoji, name in (("🥈", e["second"]), ("🥉", e["third"])):
        sub = f"  {emoji} {name}"
        lines.append(_wrap(sub, indent="     ") if len(sub) > 64 else sub)
    return "\n".join(lines)


def _ballondor_card(entries, label: str) -> str:
    """جزء من قايمة الكرة الذهبية بالتفصيل — سطر (أو 3) لكل سنة."""
    lines = [
        "━━━ 🥇 الكرة الذهبية بالتفصيل ━━━",
        "",
        f"أول 3 في كل سنة — {label} 👇",
        "",
    ]
    for e in entries:
        lines.append(_ballondor_line(e))
    lines += ["", "📅 الأرقام حتى 6 ديسمبر 2026"]
    return "\n".join(lines)


BALLON_DOR_PART1_TEXT = _ballondor_card(data.BALLON_DOR_TOP3[:35], "1956–1990")


BALLON_DOR_PART2_TEXT = _ballondor_card(data.BALLON_DOR_TOP3[35:], "1991–2026")


BALLON_DOR_PARTS = [BALLON_DOR_PART1_TEXT, BALLON_DOR_PART2_TEXT]


def _ballondor_markup(page: int) -> InlineKeyboardMarkup:
    """تنقّل بين جزأي الكرة الذهبية + رجوع لقايمة الكرة الذهبية."""
    kb = []
    nav = _pager_row("ballondor", page, len(BALLON_DOR_PARTS))
    if nav:
        kb.append(nav)
    kb.append(_back_row("bd"))
    return InlineKeyboardMarkup(kb)


DECADEXI_LIST_TEXT = (
    "━━━ ⭐ تشكيلة كل عقد ━━━\n"
    "أفضل 11 لاعب في كل عقد — اختار العقد 👇"
)


def decadexi_markup() -> InlineKeyboardMarkup:
    """قائمة العقود السبعة (زرين في الصف) + رجوع لقسم الأرقام."""
    kb = []
    decades = data.DECADE_XI
    for i in range(0, len(decades), 2):
        row = [InlineKeyboardButton(f"⚽ {decades[i]['decade']}",
                                    callback_data=f"decadexi:{decades[i]['key']}")]
        if i + 1 < len(decades):
            row.append(InlineKeyboardButton(f"⚽ {decades[i + 1]['decade']}",
                                            callback_data=f"decadexi:{decades[i + 1]['key']}"))
        kb.append(row)
    kb.append(_back_row("cat:records"))
    return InlineKeyboardMarkup(kb)


def _decadexi_card(d: dict) -> str:
    """بطاقة تشكيلة عقد واحد — كل خط عنوانه + لاعبيه،
    سطر واحد لكل لاعب (الاسم — المركز)، وسطر فاضي بين الخطوط."""
    lines = [
        f"━━━ ⭐ تشكيلة {d['decade']} ({d['years']}) ━━━",
        "",
        f"أفضل 11 لاعب — خطة {d['formation']} 👇",
        "",
    ]
    current_line = None
    for entry in d["players"]:
        if entry["line"] != current_line:
            if current_line is not None:
                lines.append("")
            current_line = entry["line"]
            lines.append(f"{_LINE_ICONS.get(current_line, '⭐')} {current_line}")
        lines.append(f"▸ {entry['name']} — {entry['pos']}")
    lines += ["", "📅 التشكيلة حتى 6 ديسمبر 2026"]
    return "\n".join(lines)


DECADEXI_CARDS = {d["key"]: _decadexi_card(d) for d in data.DECADE_XI}


async def decadexi_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /decadexi — قائمة العقود لعرض تشكيلة كل عقد."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(DECADEXI_LIST_TEXT, reply_markup=decadexi_markup())


# --- Group gC: new features (/mostapps, /egyptxi, /unbreakable, /wcrecords) ---


def _most_apps_card() -> str:
    """بطاقة أكتر 10 لاعبين لعبوا ماتشات في التاريخ — سطر واحد لكل لاعب:
    الترتيب + الاسم + عدد المباريات الرسمية + المركز والجنسية، و⭐ للّي
    لسه بيلعب. الأرقام من ويكيبيديا حتى 24 نوفمبر 2026."""
    lines = ["━━━ 🏟️ أكتر لاعب لعب ماتشات في التاريخ ━━━", ""]
    for i, p in enumerate(data.MOST_APPS):
        apps = f"أكتر من {p['apps']:,}" if p.get("plus") else f"{p['apps']:,}"
        star = " ⭐" if p.get("active") else ""
        lines.append(
            f"{_RANK_EMOJI[i]} {p['name']} — {apps} مباراة — "
            f"{p['pos']} ({p['nat']}){star}"
        )
    lines += [
        "",
        "⭐ = ما زال يلعب",
        "📅 الأرقام حتى 24 نوفمبر 2026 — المصدر: ويكيبيديا",
        _wrap("📌 الأرقام تشمل مباريات الرديف والأولمبي لبعض اللاعبين، فتختلف قليلًا عن بطاقاتهم في البوت"),
    ]
    return "\n".join(lines)


MOST_APPS_TEXT = _most_apps_card()


async def mostapps_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /mostapps — أكتر 10 لاعبين لعبوا ماتشات في التاريخ."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(MOST_APPS_TEXT, reply_markup=back_markup())


def _egypt_xi_card() -> str:
    """بطاقة تشكيلة الدوري المصري عبر التاريخ (4-3-3) — سطر واحد لكل لاعب:
    الاسم + المركز + سبب الاختيار، متقسمة حراسة/دفاع/وسط/هجوم."""
    lines = [
        "━━━ 🇪🇬 تشكيلة الدوري المصري عبر التاريخ ━━━",
        "",
        "أفضل 11 لاعب مصري — خطة 4-3-3 👇",
        "",
    ]
    current_line = None
    for entry in data.EGYPT_XI:
        if entry["line"] != current_line:
            if current_line is not None:
                lines.append("")
            current_line = entry["line"]
            lines.append(f"{_LINE_ICONS.get(current_line, '⭐')} {current_line}")
        lines.append(f"▸ {entry['name']} — {entry['pos']} — {entry['reason']}")
    lines += ["", "📅 التشكيلة من أساطير الكرة المصرية — حتى 6 ديسمبر 2026"]
    return "\n".join(lines)


EGYPT_XI_TEXT = _egypt_xi_card()


async def egyptxi_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /egyptxi — تشكيلة الدوري المصري عبر التاريخ (4-3-3)."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(EGYPT_XI_TEXT, reply_markup=back_markup())


# --- Group gA: new features (/egyptwc, /cairobycomp) ---


def _egypt_wc_card() -> str:
    """بطاقة سجل مصر في كاس العالم — ملخص إجمالي في الأول، وبعدين بلوك
    لكل مشاركة: السنة والبلد المضيف، النتيجة النهائية، وكل مباراة
    (النتيجة والتاريخ والملعب والهدافون)، وهداف مصر في المونديال
    في الآخر. كل النتائج والهدافين موثقة — انظر CHANGES.md."""
    s = data.EGYPT_WC_SUMMARY
    lines = [
        "━━━ 🇪🇬 سجل مصر في كاس العالم ━━━",
        "",
        f"{s['apps']} مشاركات — {s['matches']} مباراة",
        f"فوز {s['wins']} — تعادل {s['draws']} — خسارة {s['losses']}",
        f"الأهداف: {s['gf']} له — {s['ga']} عليه",
        f"أفضل نتيجة: {s['best']}",
    ]
    for c in data.EGYPT_WC:
        lines += [
            "",
            f"🏆 {c['year']} — {c['host']}",
            c["stage"],
            c["result"],
        ]
        for m in c["matches"]:
            score_line = f"مصر {m['score']} {m['opp']}"
            if not m["round"].startswith("المجموعة"):
                score_line += f" — {m['round']}"
            lines += [
                "",
                score_line,
                f"{m['date']} — {m['venue']}",
            ]
            if m.get("note"):
                lines.append(m["note"])
            if m["scorers"] != "مفيش أهداف":
                lines.append(_wrap(f"⚽ مصر: {m['scorers']}", indent="  "))
            if m["opp_scorers"] != "مفيش أهداف":
                lines.append(_wrap(f"⚽ {m['opp']}: {m['opp_scorers']}", indent="  "))
            if m["scorers"] == "مفيش أهداف" and m["opp_scorers"] == "مفيش أهداف":
                lines.append("⚽ مفيش أهداف")
    lines += [
        "",
        "🌟 هداف مصر في المونديال",
        s["top_scorer"],
        "عبد الرحمن فوزي وإمام عاشور — هدفان لكل منهما",
        "",
        "📌 2026: أول فوز لمصر في المونديال (3-1 على نيوزيلندا)",
        "وأول تأهل للأدوار الإقصائية في تاريخها",
        "📅 الأرقام حتى 7 يوليو 2026",
    ]
    return "\n".join(lines)


EGYPT_WC_TEXT = _egypt_wc_card()


async def egyptwc_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /egyptwc — سجل مصر في كاس العالم (1934، 1990، 2018، 2026)."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(EGYPT_WC_TEXT, reply_markup=back_markup())


def _cairo_by_comp_card() -> str:
    """بطاقة الأهلي ضد الزمالك في كل بطولة — بلوك لكل بطولة
    (مباريات، فوز كل فريق، تعادل)، والإجمالي في الآخر.
    التقسيم بيجمع 236 مباراة وفوز 104 للأهلي — مطابق لبطاقة
    الديربي العامة في البوت (صف الدوري شامل ديربي 2 مايو 2026
    الزمالك 0-2 الأهلي وديربي 11 أكتوبر 2026 الزمالك 0-2 الأهلي)."""
    lines = [
        "━━━ 🔥 الأهلي × الزمالك في كل بطولة ━━━",
        "",
        "ديربي القاهرة — حسب البطولة 👇",
    ]
    for r in data.CAIRO_BY_COMP:
        lines += [
            "",
            f"🏆 {r['comp']}",
            f"{r['matches']} مباراة",
            f"فوز الأهلي: {r['wins1']}",
            f"فوز الزمالك: {r['wins2']}",
            f"تعادل: {r['draws']}",
        ]
    t = data.CAIRO_BY_COMP_TOTALS
    lines += [
        "",
        "━━━ الإجمالي (حسب التقسيم الموثق) ━━━",
        "",
        f"{t['matches']} مباراة",
        f"فوز الأهلي: {t['wins1']}",
        f"فوز الزمالك: {t['wins2']}",
        f"تعادل: {t['draws']}",
        "",
        f"⚽ أهداف الأهلي: {t['goals1']}",
        f"⚽ أهداف الزمالك: {t['goals2']}",
        "⚽ الأهداف في كل بطولة على حدة: غير مسجلة في المصادر",
        "",
        "📌 ملاحظة",
        _wrap("الإجمالي هنا مطابق لبطاقة الديربي العامة في البوت (236 مباراة، فوز الأهلي 104) — آخر ديربي موثق: الزمالك 0-2 الأهلي في الدوري يوم 11 أكتوبر 2026."),
        _wrap("بعض المصادر بتحسب الفوز بركلات الترجيح في السوبر فوز مش تعادل، فالأرقام ممكن تختلف حسب طريقة الحساب."),
        "📅 الأرقام حتى 11 أكتوبر 2026",
    ]
    return "\n".join(lines)


CAIRO_BY_COMP_TEXT = _cairo_by_comp_card()


async def cairobycomp_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /cairobycomp — الأهلي ضد الزمالك في كل بطولة."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(CAIRO_BY_COMP_TEXT, reply_markup=back_markup())


def _unbreakable_card() -> str:
    """بطاقة أرقام لا تُكسر — بلوك لكل رقم (العنوان، صاحب الرقم، الرقم
    والسنة، وملاحظة قصيرة)، وسطر فاضي بين كل بلوك والتاني."""
    lines = ["━━━ 💎 أرقام لا تُكسر ━━━", ""]
    for i, r in enumerate(data.UNBREAKABLE_RECORDS):
        lines += [
            f"{_RANK_EMOJI[i]} {r['title']}",
            f"▸ {r['holder']}",
            f"▸ {r['number']} — {r['year']}",
        ]
        if r.get("note"):
            lines.append(_wrap(f"▸ {r['note']}", indent="  "))
        lines.append("")
    lines.append("📅 الأرقام حتى ديسمبر 2026")
    return "\n".join(lines)


UNBREAKABLE_TEXT = _unbreakable_card()


async def unbreakable_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /unbreakable — أرقام لا تُكسر."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(UNBREAKABLE_TEXT, reply_markup=back_markup())


def _wcrecords_card() -> str:
    """بطاقة أرقام كاس العالم القياسية — بلوك لكل رقم (العنوان، صاحب الرقم،
    الرقم والسنة، وملاحظة قصيرة)، وسطر فاضي بين كل بلوك والتاني."""
    lines = ["━━━ 🏆 أرقام كاس العالم القياسية ━━━", ""]
    for i, r in enumerate(data.WC_RECORDS):
        lines += [
            f"{_RANK_EMOJI[i]} {r['title']}",
            f"▸ {r['holder']}",
            f"▸ {r['number']} — {r['year']}",
        ]
        if r.get("note"):
            lines.append(_wrap(f"▸ {r['note']}", indent="  "))
        lines.append("")
    lines.append("📅 الأرقام حتى ديسمبر 2026")
    return "\n".join(lines)


WC_RECORDS_TEXT = _wcrecords_card()


async def wcrecords_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /wcrecords — أرقام كاس العالم القياسية."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(WC_RECORDS_TEXT, reply_markup=back_markup())


# --- Group gD: new features (/africanxi, /arabxi, /wcfinals, /uclfinals) ---


_TOP10_NOTE = "📌 دي اختيارات الموسوعة — مش تصنيف رسمي، والترتيب رأي الموسوعة"


def _top10_card(header: str, items: list) -> str:
    """بطاقة أفضل 10 — بلوك لكل لاعب: الترتيب والاسم والجنسية،
    وبعدها السبب في سطر (أو سطرين لو طويل)، وسطر فاضي بين كل بلوك والتاني."""
    lines = [header, "", _TOP10_NOTE, ""]
    for i, p in enumerate(items):
        lines.append(f"{_RANK_EMOJI[i]} {p['name']} — {p['nat']}")
        lines.append(_wrap(f"▸ {p['reason']}", indent="  "))
        lines.append("")
    lines.append("📅 الأرقام حتى ديسمبر 2026")
    return "\n".join(lines)


AFRICANXI_TEXT = _top10_card(
    "━━━ 🌍 أفضل 10 لاعبين أفارقة في التاريخ ━━━", data.AFRICAN_TOP10)


ARABXI_TEXT = _top10_card(
    "━━━ 🌍 أفضل 10 لاعبين عرب في التاريخ ━━━", data.ARAB_TOP10)


async def africanxi_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /africanxi — أفضل 10 لاعبين أفارقة في التاريخ."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(AFRICANXI_TEXT, reply_markup=back_markup())


async def arabxi_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /arabxi — أفضل 10 لاعبين عرب في التاريخ."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(ARABXI_TEXT, reply_markup=back_markup())


def _xi_section(lines: list, header: str, items: list) -> None:
    """قسم تشكيلة واحدة (4-3-3) جوّه البطاقة: عنوان + كل خط عنوانه
    + سطر واحد لكل لاعب (الاسم + المركز + سطر تعريفي قصير)."""
    lines.append(header)
    lines.append("")
    current_line = None
    for entry in items:
        if entry["line"] != current_line:
            if current_line is not None:
                lines.append("")
            current_line = entry["line"]
            lines.append(f"{_LINE_ICONS.get(current_line, '⭐')} {current_line}")
        lines.append(f"▸ {entry['name']} — {entry['pos']} — {entry['reason']}")
    lines.append("")


def _africa_arab_xi_card() -> str:
    """بطاقة تشكيلتي إفريقيا والعرب عبر التاريخ (4-3-3) —
    تشكيلتان في رسالة واحدة، كل واحدة سطر لكل لاعب."""
    lines = [
        "━━━ 🌍 تشكيلة إفريقيا والعرب عبر التاريخ ━━━",
        "",
        "📌 حسب اختيارات الموسوعة — مش تصنيف رسمي،",
        "والاختيار رأي الموسوعة",
        "",
    ]
    _xi_section(lines, "━━━ 🌍 تشكيلة إفريقيا عبر التاريخ — 4-3-3 ━━━",
                data.AFRICAN_XI)
    _xi_section(lines, "━━━ 🌍 تشكيلة العرب عبر التاريخ — 4-3-3 ━━━",
                data.ARAB_XI)
    lines.append("📅 التشكيلتان حسب اختيارات الموسوعة — ديسمبر 2026")
    return "\n".join(lines)


AFRICA_ARAB_XI_TEXT = _africa_arab_xi_card()


async def africaarabxi_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /africaarabxi — تشكيلة إفريقيا والعرب عبر التاريخ (4-3-3)."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(AFRICA_ARAB_XI_TEXT, reply_markup=back_markup())


# --- Group gD: new feature (/egyscorers) ---
def _egy_scorers_card() -> str:
    """بطاقة هدافي الدوري المصري عبر التاريخ — بلوك لكل لاعب:
    الترتيب والاسم وعدد الأهداف في سطر، وتحتها الأندية في سطر،
    وسطر فاضي بين كل بلوك والتاني (نفس ستايل _top10_card)."""
    lines = [
        "━━━ ⚽ هدافو الدوري المصري عبر التاريخ ━━━",
        "",
        "أفضل 10 هدافين في الدوري من 1948 👇",
        "",
    ]
    for i, p in enumerate(data.EGY_SCORERS_ALLTIME):
        lines.append(f"{_RANK_EMOJI[i]} {p['name']} — {p['goals']} هدفًا")
        lines.append(f"▸ {p['clubs']}")
        lines.append("")
    lines += [
        "📌 عبد الله السعيد لسه بيلعب — ورقمه بيزيد",
        "",
        "📅 الأرقام حتى 6 ديسمبر 2026",
    ]
    return "\n".join(lines)


EGY_SCORERS_TEXT = _egy_scorers_card()


async def egyscorers_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /egyscorers — أفضل 10 هدافين في تاريخ الدوري المصري."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(EGY_SCORERS_TEXT, reply_markup=back_markup())

# --- Group gA: new features (/topgk, /worldxi2026) ---
TOPGK_TEXT = _top10_card(
    "━━━ 🧤 أفضل حراس في التاريخ ━━━", data.TOP_GK)


async def topgk_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /topgk — أفضل 10 حراس في التاريخ."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(TOPGK_TEXT, reply_markup=back_markup())


def _world_xi_2026_card() -> str:
    """بطاقة تشكيلة العالم الحالية 2026 (4-3-3) — سطر واحد لكل لاعب:
    الاسم + المركز + النادي الحالي + سبب الاختيار، متقسمة
    حراسة/دفاع/وسط/هجوم. السطر الطويل بيتقسم بـ _wrap على 64 حرف."""
    lines = [
        "━━━ 🌍 تشكيلة العالم الحالية — 2026 ━━━",
        "",
        "أفضل 11 لاعب في العالم — خطة 4-3-3 👇",
        "",
    ]
    current_line = None
    for entry in data.WORLD_XI_2026:
        if entry["line"] != current_line:
            if current_line is not None:
                lines.append("")
            current_line = entry["line"]
            lines.append(f"{_LINE_ICONS.get(current_line, '⭐')} {current_line}")
        lines.append(_wrap(
            f"▸ {entry['name']} — {entry['pos']} — {entry['club']} — "
            f"{entry['reason']}", indent="    "))
    lines += [
        "",
        "📌 دي اختيارات الموسوعة — مش تشكيلة رسمية",
        "📅 حسب موسم 2025-26 والكرة الذهبية 2026",
    ]
    return "\n".join(lines)


WORLDXI2026_TEXT = _world_xi_2026_card()


async def worldxi2026_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /worldxi2026 — تشكيلة العالم الحالية 2026 (4-3-3)."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(WORLDXI2026_TEXT, reply_markup=back_markup())

def _finals_line(f: dict) -> str:
    """سطر نهائي واحد: السنة — البطل × الوصيف النتيجة.
    ملاحظة 1950 الطويلة بتتشال من السطر وبتتشرح في هامش البطاقة."""
    score = f["score"].replace(" (المباراة الحاسمة في الدور النهائي)", "")
    return f"• {f['year']} — {f['winner']} × {f['runner_up']} {score}"


def _wc_finals_card() -> str:
    """بطاقة نهائيات كاس العالم — كل النهائيات من 1930 لحد 2026
    في رسالة واحدة (23 نهائي)، مع هامش يوضح حالة 1950."""
    lines = [
        "━━━ 🏆 نهائيات كاس العالم ━━━",
        "",
        "كل نهائي من 1930 لحد 2026 👇",
        "",
    ]
    lines += [_finals_line(f) for f in data.WC_FINALS]
    lines += [
        "",
        _wrap("📌 1950 مفيش نهائي رسمي — أوروغواي كسبت البرازيل 2–1 في الماتش الحاسم من الدور النهائي"),
        "",
        "📅 الأرقام حتى ديسمبر 2026",
    ]
    return "\n".join(lines)


WC_FINALS_TEXT = _wc_finals_card()


async def wcfinals_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /wcfinals — كل نهائيات كاس العالم 1930–2026."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(WC_FINALS_TEXT, reply_markup=back_markup())


UCL_FINALS_ERAS = [
    ("1956–1989", [f for f in data.UCL_FINALS if f["year"] <= 1989]),
    ("1990–2026", [f for f in data.UCL_FINALS if f["year"] >= 1990]),
]


def _ucl_finals_card(era_idx: int) -> str:
    """بطاقة نهائيات دوري الأبطال لحقبة واحدة — كل نهائي في سطر."""
    label, finals = UCL_FINALS_ERAS[era_idx]
    lines = [
        f"━━━ ⭐ نهائيات دوري الأبطال ({label}) ━━━",
        "",
        f"كل نهائي من {label} 👇",
        "",
    ]
    lines += [_finals_line(f) for f in finals]
    lines += ["", "📅 الأرقام حتى ديسمبر 2026"]
    return "\n".join(lines)


UCL_FINALS_TEXTS = [_ucl_finals_card(i) for i in range(len(UCL_FINALS_ERAS))]


UCL_FINALS_MENU_TEXT = (
    "━━━ ⭐ نهائيات دوري الأبطال ━━━\n"
    "كل نهائي من 1956 لحد 2026 — اختار الحقبة 👇"
)


def ucl_finals_markup() -> InlineKeyboardMarkup:
    """زرار لكل حقبة + رجوع للبطولات."""
    kb = [[InlineKeyboardButton(f"⭐ {label}", callback_data=f"uclfinals:{i}")]
          for i, (label, _f) in enumerate(UCL_FINALS_ERAS)]
    kb.append(_back_row("cat:tour"))
    return InlineKeyboardMarkup(kb)


async def uclfinals_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /uclfinals — نهائيات دوري الأبطال، رسالة لكل حقبة."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(UCL_FINALS_TEXTS[0])
    await update.message.reply_text(
        UCL_FINALS_TEXTS[1], reply_markup=back_markup())


# --- Group gB: new features (/fastestgoals, /mostucl, /fivewc) ---


def _fastest_goals_card() -> str:
    """بطاقة أسرع هدف في كل بطولة — بلوك لكل بطولة: اسم البطولة،
    اللاعب والوقت، الماتش والمناسبة، وسطر فاضي بين كل بلوك والتاني."""
    lines = ["━━━ ⚡ أسرع هدف في كل بطولة ━━━", ""]
    for g in data.FASTEST_GOALS:
        lines += [
            f"🏆 {g['comp']}",
            _wrap(f"▸ {g['player']} — {g['time']}", indent="  "),
            _wrap(f"▸ {g['match']} — {g['note']}", indent="  "),
            "",
        ]
    lines.append("📅 الأرقام حتى ديسمبر 2026")
    return "\n".join(lines)


FASTEST_GOALS_TEXT = _fastest_goals_card()


async def fastestgoals_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /fastestgoals — أسرع هدف في كل بطولة."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(FASTEST_GOALS_TEXT, reply_markup=back_markup())


def _most_ucl_card() -> str:
    """بطاقة أكتر لاعب فاز بدوري الأبطال — أول 10: الترتيب والاسم
    والجنسية وعدد الألقاب، وسطر السنوات والأندية، وسطر فاضي بين كل لاعب والتاني."""
    lines = ["━━━ 👑 أكتر لاعب فاز بدوري الأبطال ━━━", ""]
    for i, p in enumerate(data.MOST_UCL_TITLES):
        lines += [
            f"{_RANK_EMOJI[i]} {p['name']} ({p['nat']}) — {p['titles']} ألقاب",
            _wrap(f"▸ {p['years']} — {p['clubs']}", indent="  "),
            "",
        ]
    lines += [
        _wrap("📌 العدّ حسب ألقاب الفريق اللي كان اللاعب في قايمته، حتى لو ما لعبش النهائي — كروس مثلًا ما لعبش نهائي 2013 وناتشو لعب نهائيين بس من الستة"),
        "",
        "📅 الأرقام حتى ديسمبر 2026",
    ]
    return "\n".join(lines)


MOST_UCL_TEXT = _most_ucl_card()


async def mostucl_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /mostucl — أكتر لاعب فاز بدوري الأبطال."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(MOST_UCL_TEXT, reply_markup=back_markup())


def _five_wc_card() -> str:
    """بطاقة اللاعبين اللي لعبوا في 5 مونديالات أو أكتر — متقسمة
    6 مونديالات و5 مونديالات، وسطر السنوات لكل لاعب."""
    lines = ["━━━ 🌍 اللاعبون اللي لعبوا في 5 مونديالات أو أكتر ━━━", ""]
    current = None
    for i, p in enumerate(data.FIVE_WC_PLAYERS):
        if p["count"] != current:
            if current is not None:
                lines.append("")
            current = p["count"]
            lines.append(f"🏆 {current} مونديالات")
        lines.append(f"{_RANK_EMOJI[i]} {p['name']} ({p['nat']})")
        lines.append(_wrap(f"▸ {p['years']}", indent="  "))
    lines += [
        "",
        _wrap("📌 بوفون وأوتشوا وموسليرا كانوا في قوائم 5 مونديالات (أوتشوا 6) لكن ما لعبوش في كل النسخ: بوفون احتياطي 1998، أوتشوا احتياطي 2006 و2010، موسليرا احتياطي 2022"),
        "",
        "📅 الأرقام حتى ديسمبر 2026",
    ]
    return "\n".join(lines)


FIVE_WC_TEXT = _five_wc_card()


async def fivewc_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /fivewc — اللاعبون اللي لعبوا في 5 مونديالات أو أكتر."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(FIVE_WC_TEXT, reply_markup=back_markup())






# ===== BEGIN BUILDERS =====
# --- Group gB: new features (/caftitles, /afconfinals) ---


def _caf_title_line(t: dict) -> str:
    """سطر بطل واحد: السنة — البطل × الوصيف."""
    return f"• {t['year']} — {t['winner']} × {t['runner_up']}"


CAF_TITLES_ERAS = [
    ("1965–1996", [t for t in data.CAF_TITLES if t["year"] <= 1996]),
    ("1997–2026", [t for t in data.CAF_TITLES if t["year"] >= 1997]),
]


def _caf_titles_card(era_idx: int) -> str:
    """بطاقة أبطال إفريقيا للأندية لحقبة واحدة — كل بطل في سطر."""
    label, titles = CAF_TITLES_ERAS[era_idx]
    lines = [
        f"━━━ 🏆 أبطال إفريقيا للأندية ({label}) ━━━",
        "",
        f"كل بطل من {label} 👇",
        "",
    ]
    lines += [_caf_title_line(t) for t in titles]
    lines += [
        "",
        _wrap("📌 البطولة كان اسمها كأس إفريقيا للأندية البطلة لحد 1996، وبقت دوري أبطال إفريقيا من 1997"),
        "",
        "👑 الأهلي أكتر نادي فاز باللقب — 12 مرة",
        "",
        "📅 الأرقام حتى ديسمبر 2026",
    ]
    return "\n".join(lines)


CAF_TITLES_TEXTS = [_caf_titles_card(i) for i in range(len(CAF_TITLES_ERAS))]


CAF_TITLES_MENU_TEXT = (
    "━━━ 🏆 أبطال إفريقيا للأندية ━━━\n"
    "كل بطل من 1965 لحد 2026 — اختار الحقبة 👇"
)


def caf_titles_markup() -> InlineKeyboardMarkup:
    """زرار لكل حقبة + رجوع للبطولات."""
    kb = [[InlineKeyboardButton(f"🏆 {label}", callback_data=f"caftitles:{i}")]
          for i, (label, _t) in enumerate(CAF_TITLES_ERAS)]
    kb.append(_back_row("cat:tour"))
    return InlineKeyboardMarkup(kb)


AFCON_FINALS_ERAS = [
    ("1957–1994", [f for f in data.AFCON_FINALS if f["year"] <= 1994]),
    ("1996–2025", [f for f in data.AFCON_FINALS if f["year"] >= 1996]),
]


def _afcon_finals_card(era_idx: int) -> str:
    """بطاقة نهائيات أمم إفريقيا لحقبة واحدة — كل نهائي في سطر:
    السنة — البطل × الوصيف النتيجة (وركلات الترجيح والوقت الإضافي
    مكتوبين في النتيجة نفسها)."""
    label, finals = AFCON_FINALS_ERAS[era_idx]
    lines = [
        f"━━━ 🏆 نهائيات أمم إفريقيا ({label}) ━━━",
        "",
        f"كل نهائي من {label} 👇",
        "",
    ]
    lines += [_finals_line(f) for f in finals]
    if era_idx == 0:
        lines += [
            "",
            _wrap("📌 1959 و1976 مفيش نهائي رسمي — البطل اتحسم بدوري نهائي من مجموعة"),
        ]
    if era_idx == 1:
        lines += [
            "",
            _wrap("📌 نهائي 2025 اتلعب 18 يناير 2026 والسنغال كسبت 1–0 بعد وقت إضافي — اللقب اتسحب مؤقتاً بقرار استئناف في مارس 2026، ورجع للسنغال بقرار CAS في 24 نوفمبر 2026"),
        ]
    lines += ["", "📅 الأرقام حتى ديسمبر 2026"]
    return "\n".join(lines)


AFCON_FINALS_TEXTS = [_afcon_finals_card(i) for i in range(len(AFCON_FINALS_ERAS))]


AFCON_FINALS_MENU_TEXT = (
    "━━━ 🏆 نهائيات أمم إفريقيا ━━━\n"
    "كل نهائي من 1957 لحد 2025 — اختار الحقبة 👇"
)


def afcon_finals_markup() -> InlineKeyboardMarkup:
    """زرار لكل حقبة + رجوع لبطولات المنتخبات."""
    kb = [[InlineKeyboardButton(f"🏆 {label}", callback_data=f"afconfinals:{i}")]
          for i, (label, _f) in enumerate(AFCON_FINALS_ERAS)]
    kb.append(_back_row("tr"))
    return InlineKeyboardMarkup(kb)

async def caftitles_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /caftitles — أبطال إفريقيا للأندية، رسالة لكل حقبة."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(CAF_TITLES_TEXTS[0])
    await update.message.reply_text(
        CAF_TITLES_TEXTS[1], reply_markup=back_markup())


async def afconfinals_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /afconfinals — نهائيات أمم إفريقيا، رسالة لكل حقبة."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(AFCON_FINALS_TEXTS[0])
    await update.message.reply_text(
        AFCON_FINALS_TEXTS[1], reply_markup=back_markup())

# --- BEGIN EXECUTABLE ---


def _wc_best_player_line(e: dict) -> str:
    """سطر نسخة واحدة: السنة — اللاعب (المنتخب)."""
    return f"• {e['year']} — {e['player']} ({e['team']})"


def _wc_best_player_card() -> str:
    """بطاقة أفضل لاعب في كل مونديال — قسمين: الأفضل حسب النقاد
    (1930–1978، مفيش جايزة رسمية) والكرة الذهبية الرسمية
    (1982–2026). ميسي الوحيد اللي كسبها مرتين."""
    critics = [e for e in data.WC_BEST_PLAYER if not e["official"]]
    official = [e for e in data.WC_BEST_PLAYER if e["official"]]
    lines = [
        "━━━ 🏆 أفضل لاعب في كل مونديال ━━━",
        "",
        "أفضل لاعب في كل نسخة من 1930 لحد 2026 👇",
        "",
        "⭐ الأفضل حسب النقاد (1930–1978)",
    ]
    lines += [_wc_best_player_line(e) for e in critics]
    lines += [
        "",
        "🏆 الكرة الذهبية الرسمية (1982–2026)",
    ]
    lines += [_wc_best_player_line(e) for e in official]
    lines += [
        "",
        _wrap("📌 الجايزة الرسمية بدأت 1982 — اللي قبلها اختيارات نقاد ومؤرخين مش جايزة رسمية"),
        _wrap("📌 الفيفا نفسها معترفة باختيار ماريو كيمبس أحسن لاعب في 1978"),
        _wrap("📌 ميسي الوحيد اللي كسب الكرة الذهبية مرتين (2014 و2022)"),
        "",
        "📅 الأرقام حتى 7 ديسمبر 2026",
    ]
    return "\n".join(lines)


WC_BEST_PLAYER_TEXT = _wc_best_player_card()


async def wcbest_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /wcbest — أفضل لاعب في كل مونديال 1930–2026."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(
        WC_BEST_PLAYER_TEXT,
        reply_markup=InlineKeyboardMarkup([_back_row("wc")]))


def _twotime_wc_card() -> str:
    """بطاقة اللي فازوا بكاس العالم أكتر من مرة — بيليه (3 ألقاب)
    في بلوك لوحده فوق، وبعدين الـ20 اللي فازوا مرتين متقسمين
    مجموعات حسب البطولتين اللي فازوا بيهم."""
    three = [p for p in data.WC_MULTI_WINNERS if p["titles"] == 3]
    two = [p for p in data.WC_MULTI_WINNERS if p["titles"] == 2]
    lines = [
        "━━━ 🏆 اللي فازوا بكاس العالم مرتين ━━━",
        "",
        "21 لاعب بس في التاريخ فازوا بالمونديال أكتر من مرة 👇",
        "",
    ]
    for p in three:
        lines.append(f"👑 {p['name']} — {p['team']}")
        lines.append(f"▸ 3 ألقاب: {p['years']}")
        lines.append("▸ الوحيد في التاريخ اللي فاز 3 مرات")
        lines.append("")
    groups = {}
    for p in two:
        groups.setdefault((p["team"], p["years"]), []).append(p["name"])
    flags = {"إيطاليا": "🇮🇹", "البرازيل": "🇧🇷", "الأرجنتين": "🇦🇷"}
    for (team, years), names in groups.items():
        y1, y2 = [y.strip() for y in years.split("،")]
        if len(names) == 1:
            count = "لاعب واحد"
        elif len(names) == 2:
            count = "لاعبان"
        else:
            count = f"{len(names)} لاعبين"
        lines.append(f"{flags.get(team, '🏆')} {team} — {y1} و{y2} ({count})")
        lines += [f"• {n}" for n in names]
        lines.append("")
    if lines and lines[-1] == "":
        lines.pop()
    lines += [
        "",
        _wrap("📌 اللقب بيتحسب للي كان في قايمة الفريق الفايز حتى لو ملعبش — كاستيليو كان احتياطي في البطولتين، وباساريلا ملعبش ولا دقيقة في 1986"),
        _wrap("📌 بيليه اتصاب في 1962 ولعب ماتش واحد بس، والفيفا ادته ميدالية الفوز بعدين"),
        "",
        "📅 الأرقام حتى 7 ديسمبر 2026",
    ]
    return "\n".join(lines)


TWOTIME_WC_TEXT = _twotime_wc_card()


async def twotimewc_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /twotimewc — اللاعبون اللي فازوا بكاس العالم مرتين (وبيليه 3)."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(
        TWOTIME_WC_TEXT,
        reply_markup=InlineKeyboardMarkup([_back_row("wc")]))




"""
إضافات بوت — المجموعة gA (تُدرج في bot.py قبل def main() مباشرة،
بعد تعريف _top10_card).
الأوامر الجديدة: /africanpoty و/egyptafcon و/egytop10 و/egyleaguerecords.
نفس ستايل الكود الموجود: نص عادي بدون parse_mode، سطور قصيرة
(كل سطر ≤ 64 حرفًا — والسطور الطويلة بتتقسم بـ _wrap)، والبطاقات
مبنية مرة واحدة عند التشغيل (cache)، والرد بـ _reply/_edit زي باقي البوت.
"""

# --- Group gA: new features (/africanpoty, /egyptafcon, /egytop10, /egyleaguerecords) ---


def _african_poty_line(e: tuple) -> str:
    """سطر سنة واحدة: السنة — الفائز — الجنسية، أو «لم تُمنح»."""
    year, winner, nat = e
    if winner is None:
        return f"• {year} — لم تُمنح"
    return f"• {year}: {winner} — {nat}"


def _african_poty_card(entries, label: str) -> str:
    """جزء من قايمة أفضل لاعب إفريقي — سطر واحد لكل سنة."""
    lines = [
        "━━━ 🥇 أفضل لاعب إفريقي ━━━",
        "",
        f"كل الفائزين — {label} 👇",
        "",
    ]
    lines += [_african_poty_line(e) for e in entries]
    lines += ["", "📌 1970–1991: جائزة فرانس فوتبول"]
    lines.append("📌 من 1992: جائزة الكاف الرسمية")
    years = {e[0] for e in entries}
    if 1993 in years:
        lines.append("📌 1993: فرانس فوتبول اختارت عبيدي بيليه")
    if 1994 in years:
        lines.append("📌 1994: فرانس فوتبول اختارت جورج ويا")
    if any(e[1] is None for e in entries):
        lines.append("📌 2020 و2021: لم تُمنح")
    if 2026 in years:
        most = "، ".join(
            f"{n} ({c} مرات)" for n, c, _y in data.AFRICAN_POTY_MOST)
        lines.append(_wrap(f"📌 الأكثر فوزًا: {most}", indent="  "))
    lines.append("📅 الأرقام حتى 7 ديسمبر 2026")
    return "\n".join(lines)


AFRICAN_POTY_PART1_TEXT = _african_poty_card(
    [e for e in data.AFRICAN_POTY if e[0] <= 1997], "1970–1997")
AFRICAN_POTY_PART2_TEXT = _african_poty_card(
    [e for e in data.AFRICAN_POTY if e[0] >= 1998], "1998–2026")

AFRICAN_POTY_PARTS = [AFRICAN_POTY_PART1_TEXT, AFRICAN_POTY_PART2_TEXT]


def _africanpoty_markup(page: int) -> InlineKeyboardMarkup:
    """تنقّل بين جزأي القايمة + رجوع لقسم اللاعبين."""
    kb = []
    nav = _pager_row("africanpoty", page, len(AFRICAN_POTY_PARTS))
    if nav:
        kb.append(nav)
    kb.append(_back_row("cat:players"))
    return InlineKeyboardMarkup(kb)


async def africanpoty_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /africanpoty — أفضل لاعب إفريقي كل سنة (1970–2026)،
    في رسالتين: 1970–1997 و1998–2026.
    ملاحظة: في سنتي التداخل (1993 و1994) المعروض هو فائز الكاف،
    وفائز فرانس فوتبول مذكور في هامش الجزء الأول."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await _reply(update.message, AFRICAN_POTY_PART1_TEXT,
                 _africanpoty_markup(0))
    await _reply(update.message, AFRICAN_POTY_PART2_TEXT,
                 _africanpoty_markup(1))


def _egypt_afcon_card() -> str:
    """بطاقة مصر في كأس أمم إفريقيا — الألقاب، كل النهائيات العشرة
    (الفائز 🥇 والوصيف 🥈)، وأرقام مصر في البطولة."""
    eg = data.EGYPT_AFCON
    lines = [
        "━━━ 🇪🇬 مصر في كأس أمم إفريقيا ━━━",
        "",
        "🏆 7 ألقاب — الرقم القياسي في البطولة",
        "1957، 1959، 1986، 1998،",
        "2006، 2008، 2010",
        "",
        "📋 كل النهائيات (10) 👇",
        "",
    ]
    for f in eg["finals"]:
        medal = "🥇" if f["won"] else "🥈"
        lines.append(f"{medal} {f['year']} — {f['opponent']} {f['score']}")
    lines += [
        "",
        "📊 أرقام مصر في البطولة:",
        f"▸ شاركت في {eg['appearances']} نسخة — الأكثر في التاريخ",
        "▸ 3 ألقاب متتالية (2006، 2008، 2010)",
        "▸ الوحيدة اللي فازت 3 مرات ورا بعض",
        f"▸ {eg['last_place']}",
        "",
        f"▸ أكتر لاعب شارك: {eg['most_apps_player']}",
        f"▸ {eg['most_apps_n']} نسخ — {eg['most_apps_years']}",
        f"▸ هداف مصر في البطولة: {eg['top_scorer']}",
        f"▸ {eg['top_scorer_goals']} هدفًا في 8 ماتشات بس",
        f"▸ أكبر فوز: {eg['biggest_win']}",
        f"▸ أكبر فوز بفارق: {eg['biggest_win_margin']}",
        "▸ أكبر خسارة: غير مسجلة في المصادر",
        "",
        "📌 1959 حسمت بمباراة فاصلة في المجموعة",
        "📌 2021 لُعبت في 2022 بس باسم نسخة 2021",
        "📅 الأرقام حتى ديسمبر 2026",
    ]
    return "\n".join(lines)


EGYPT_AFCON_TEXT = _egypt_afcon_card()


async def egyptafcon_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /egyptafcon — مصر في كأس أمم إفريقيا: الألقاب والنهائيات والأرقام."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(EGYPT_AFCON_TEXT, reply_markup=back_markup())


EGY_TOP10_TEXT = _top10_card(
    "━━━ 🇪🇬 أفضل 10 لاعبين في الدوري المصري ━━━", data.EGY_TOP10)


async def egytop10_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /egytop10 — أفضل 10 لاعبين في الدوري المصري عبر التاريخ
    (اختيارات الموسوعة — مش تصنيف رسمي)."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(EGY_TOP10_TEXT, reply_markup=back_markup())


def _egy_league_records_card() -> str:
    """بطاقة أرقام الدوري المصري القياسية — بلوك لكل رقم (العنوان،
    صاحب الرقم، الرقم والسنة، وملاحظة قصيرة)، وسطر فاضي بين كل بلوك والتاني.
    الرقم اللي مش موثق بيتكتب «غير مسجلة في المصادر» بدل رقم مخترع."""
    lines = ["━━━ 📊 أرقام الدوري المصري القياسية ━━━", ""]
    for i, r in enumerate(data.EGY_LEAGUE_RECORDS, 1):
        lines.append(f"{i}. {r['title']}")
        lines.append(f"▸ {r['holder']}")
        if r.get("number"):
            num = f"▸ {r['number']}"
            if r.get("year"):
                num += f" — {r['year']}"
            lines.append(_wrap(num, indent="  ") if len(num) > 64 else num)
        if r.get("note"):
            lines.append(_wrap(f"▸ {r['note']}", indent="  "))
        lines.append("")
    lines.append("📅 الأرقام حتى ديسمبر 2026")
    return "\n".join(lines)


EGY_LEAGUE_RECORDS_TEXT = _egy_league_records_card()


async def egyleaguerecords_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /egyleaguerecords — أرقام الدوري المصري القياسية."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(EGY_LEAGUE_RECORDS_TEXT,
                                    reply_markup=back_markup())


# --- Group gB: new features (/scoringstreak, /onematch, /mostuclcoach, /uclbest) ---
# يُدرَج هذا الكود في bot.py مباشرة قبل `def main():` كما هو.


def _scoringstreak_card() -> str:
    """بطاقة أطول سلسلة تهديف متتالية — بلوك لكل لاعب (الترتيب، الاسم،
    عدد الماتشات، والنادي والدوري والموسم)، وسطر فاضي بين كل بلوك والتاني."""
    lines = [
        "━━━ 🔥 أطول سلسلة تهديف متتالية ━━━",
        "",
        "أطول سلسلة ماتشات دوري متتالية سجّل فيها لاعب 👇",
        "",
    ]
    for i, s in enumerate(data.SCORING_STREAKS):
        lines += [
            f"{_RANK_EMOJI[i]} {s['player']} — {s['matches']} مباراة",
            f"▸ {s['club']} — {s['league']} — {s['season']}",
        ]
        if s.get("note"):
            lines.append(_wrap(f"▸ {s['note']}", indent="  "))
        lines.append("")
    lines += [
        "📌 ماتشات الدوري بس — من غير الكؤوس والمنتخب",
        "📅 الأرقام حتى ديسمبر 2026",
    ]
    return "\n".join(lines)


SCORINGSTREAK_TEXT = _scoringstreak_card()


async def scoringstreak_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /scoringstreak — أطول سلسلة تهديف متتالية في الدوري."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(SCORINGSTREAK_TEXT, reply_markup=back_markup())


def _onematch_card() -> str:
    """بطاقة أكتر أهداف في ماتش واحد — بلوك لكل لاعب (الترتيب، الاسم،
    عدد الأهداف، والماتش والبطولة والسنة)، وسطر فاضي بين كل بلوك والتاني."""
    lines = [
        "━━━ 🎯 أكتر أهداف في ماتش واحد ━━━",
        "",
        "أكتر أهداف سجّلها لاعب واحد في ماتش رسمي واحد 👇",
        "",
    ]
    for i, e in enumerate(data.ONEMATCH_GOALS):
        lines += [
            f"{_RANK_EMOJI[i]} {e['player']} — {_goals_word(e['goals'])}",
            f"▸ {e['match']} — {e['comp']} {e['year']}",
        ]
        if e.get("note"):
            lines.append(_wrap(f"▸ {e['note']}", indent="  "))
        lines.append("")
    lines += [
        "📌 دوريات الدرجة الأولى والكؤوس والمنتخبات بس",
        "📌 من غير الوديات وماتشات الدرجات الدنيا والهواة",
        "📅 الأرقام حتى ديسمبر 2026",
    ]
    return "\n".join(lines)


ONEMATCH_TEXT = _onematch_card()


async def onematch_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /onematch — أكتر أهداف للاعب واحد في ماتش رسمي واحد."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(ONEMATCH_TEXT, reply_markup=back_markup())


def _mostuclcoach_card() -> str:
    """بطاقة أكتر مدرب فاز بدوري الأبطال — بلوك لكل مدرب (الترتيب، الاسم،
    عدد الألقاب، والأندية والسنوات)، وسطر فاضي بين كل بلوك والتاني."""
    lines = [
        "━━━ 👔 أكتر مدرب فاز بدوري الأبطال ━━━",
        "",
        "المدربون الأكثر فوزًا بكأس أوروبا / دوري الأبطال 👇",
        "",
    ]
    for i, c in enumerate(data.MOST_UCL_COACH):
        titles = _plural_ar(c["titles"], "لقب واحد", "لقبان", "ألقاب", "لقبًا")
        lines += [
            f"{_RANK_EMOJI[i]} {c['name']} — {titles}",
            _wrap(f"▸ {c['details']}", indent="  "),
        ]
        if c.get("note"):
            lines.append(_wrap(f"▸ {c['note']}", indent="  "))
        lines.append("")
    lines.append("📅 الأرقام حتى ديسمبر 2026")
    return "\n".join(lines)


MOSTUCLCOACH_TEXT = _mostuclcoach_card()


async def mostuclcoach_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /mostuclcoach — أكتر مدرب فاز بدوري الأبطال."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(
        MOSTUCLCOACH_TEXT,
        reply_markup=InlineKeyboardMarkup([_back_row("ucl")]))


def _uclbest_line(s: dict) -> str:
    """سطر موسم واحد: الموسم — اللاعب (النادي).
    الفائزون بالجائزة الرسمية من يويفا (من 2021–22) بيتعلموا بـ 🏆،
    والمواسم الأقدم اختيارات الموسوعة — مش جائزة رسمية."""
    one = f"• {s['season']} — {s['player']} ({s['club']})"
    if s.get("official"):
        one += " 🏆"
    if len(one) <= 64:
        return one
    return _wrap(one, indent="  ")


def _uclbest_card() -> str:
    """بطاقة أفضل لاعب في دوري الأبطال كل موسم — سطر واحد لكل موسم،
    من أول نسخة بنظام دوري الأبطال (1992–93) لحد 2025–26."""
    lines = [
        "━━━ ⭐ أفضل لاعب في دوري الأبطال كل موسم ━━━",
        "",
        "أفضل لاعب كل موسم من 1992–93 لحد 2025–26 👇",
        "",
        "📌 الجائزة الرسمية من يويفا بدأت 2021–22 (🏆)",
        "والمواسم الأقدم اختيارات الموسوعة — مش جائزة رسمية",
        "",
    ]
    for s in data.UCL_BEST:
        lines.append(_uclbest_line(s))
    lines += ["", "📅 الأرقام حتى ديسمبر 2026"]
    return "\n".join(lines)


UCLBEST_TEXT = _uclbest_card()


async def uclbest_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /uclbest — أفضل لاعب في دوري الأبطال في كل موسم."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(
        UCLBEST_TEXT,
        reply_markup=InlineKeyboardMarkup([_back_row("ucl")]))


"""
إضافات بوت — Group gC: /bestwcmatches و /priciest.
تُدرج في bot.py مباشرة قبل `def main():` كما هي (بدون تعديل أي سطر موجود).
تعتمد على ما هو موجود أصلًا في bot.py: _RANK_EMOJI و _wrap و _touch_user
و back_markup و _back_row، وعلى بيانات data.BEST_WC_MATCHES
و data.PRICIEST_BY_POSITION.
نص عادي فقط، بدون parse_mode ولا HTML ولا Markdown.
"""


def _best_wc_matches_card() -> str:
    """بطاقة أشهر 10 مباريات في تاريخ كاس العالم — بلوك لكل مباراة:
    الترتيب والسنة والفريقان والنتيجة والدور، وبعدها السبب في سطر
    (أو سطرين لو طويل)، وسطر فاضي بين كل بلوك والتاني."""
    lines = [
        "━━━ 🏆 أشهر 10 مباريات في تاريخ كاس العالم ━━━",
        "",
        "📌 حسب اختيارات الموسوعة — مش تصنيف رسمي",
        "",
    ]
    for i, m in enumerate(data.BEST_WC_MATCHES):
        lines.append(
            f"{_RANK_EMOJI[i]} {m['year']} — {m['team1']} {m['score']} {m['team2']}"
        )
        lines.append(f"▸ {m['stage']}")
        lines.append(_wrap(f"▸ {m['reason']}", indent="  "))
        lines.append("")
    lines.append("📅 الأرقام حتى ديسمبر 2026 — المصدر: FIFA")
    return "\n".join(lines)


BEST_WC_MATCHES_TEXT = _best_wc_matches_card()


async def bestwcmatches_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /bestwcmatches — أشهر 10 مباريات في تاريخ كاس العالم."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(BEST_WC_MATCHES_TEXT, reply_markup=back_markup())


def _priciest_card() -> str:
    """بطاقة أغلى صفقة في التاريخ لكل مركز — بلوك لكل مركز:
    المركز واللاعب، وبعدها الناديين والسنة والسعر، وسطر فاضي بين كل بلوك والتاني."""
    lines = [
        "━━━ 💰 أغلى صفقة في التاريخ لكل مركز ━━━",
        "",
    ]
    for p in data.PRICIEST_BY_POSITION:
        fee = f"{p['fee_eur_m']:g} مليون يورو"
        lines += [
            f"{p['emoji']} {p['position']}: {p['player']}",
            f"▸ من {p['from_club']} إلى {p['to_club']}",
            f"▸ {p['year']} — {fee}",
            "",
        ]
    lines += [
        "📌 باليورو (Transfermarkt) — بالباوند الرقم يختلف:",
        "▸ ماغواير أغلى مدافع بالباوند (80 مليون باوند 2019)",
        "",
        "📅 الأرقام حتى ديسمبر 2026 — المصدر: Transfermarkt",
    ]
    return "\n".join(lines)


PRICIEST_TEXT = _priciest_card()


async def priciest_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /priciest — أغلى صفقة في التاريخ لكل مركز."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(PRICIEST_TEXT, reply_markup=back_markup())
# ============================ خدمات غير كروية 🌍 ============================
# -*- coding: utf-8 -*-
"""
إضافات ميزتي مواقيت الصلاة والتاريخ الهجري — /pray و /hijri.
تُدرَج في bot.py مباشرة قبل `def main():` كما هي، بدون تعديل أي سطر موجود.

الاعتماديات الجديدة (انظر wiring.txt):
- `asyncio` و `urllib.request` و `urllib.parse` (مكتبة قياسية).
- `hijri-converter` (يُضاف لـ requirements.txt) — للتاريخ الهجري في /hijri.
  لو الاستيراد فشل وقت التشغيل، /hijri بيقع على Aladhan API بدلها.
- مواقيت الصلاة من Aladhan API المجاني (من غير مفتاح):
  https://api.aladhan.com/v1/timingsByCity
"""

try:
    from hijri_converter import Gregorian as _HijriGregorian
    _HIJRI_AVAILABLE = True
except Exception:  # المكتبة مش مثبّتة — /hijri هيستخدم Aladhan كبديل
    _HijriGregorian = None
    _HIJRI_AVAILABLE = False


# ------------------------------------------------------------------ ثوابت
PRAY_USAGE = (
    "🕌 مواقيت الصلاة\n"
    "\n"
    "اكتب /pray عشان تشوف مواقيت القاهرة،\n"
    "أو /pray جدة عشان أي مدينة تانية."
)

HIJRI_USAGE = (
    "🌙 التاريخ الهجري\n"
    "\n"
    "اكتب /hijri عشان تشوف تاريخ النهاردة\n"
    "بالهجري والميلادي."
)

# أسماء الشهور الميلادية بالعربي (للعرض فقط).
_GREG_MONTHS_AR = [
    "يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
    "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر",
]

# أسماء الشهور الهجرية بالعربي (احتياطي، لو المكتبة مش متاحة).
_HIJRI_MONTHS_AR = [
    "محرم", "صفر", "ربيع الأول", "ربيع الآخر",
    "جمادى الأولى", "جمادى الآخرة", "رجب", "شعبان",
    "رمضان", "شوال", "ذو القعدة", "ذو الحجة",
]

# مدينة مشهورة برّه مصر ← بلدها (المفتاح بعد normalize()).
# أي مدينة مش هنا بتتفترض مصر.
_CITY_COUNTRY = {
    # السعودية
    "جده": "Saudi Arabia",
    "مكه": "Saudi Arabia",
    "المدينه": "Saudi Arabia",
    "المدينه المنوره": "Saudi Arabia",
    "الرياض": "Saudi Arabia",
    "الدمام": "Saudi Arabia",
    "الخبر": "Saudi Arabia",
    "jeddah": "Saudi Arabia",
    "makkah": "Saudi Arabia",
    "mecca": "Saudi Arabia",
    "medina": "Saudi Arabia",
    "madinah": "Saudi Arabia",
    "riyadh": "Saudi Arabia",
    "dammam": "Saudi Arabia",
    # الإمارات
    "دبي": "United Arab Emirates",
    "ابوظبي": "United Arab Emirates",
    "dubai": "United Arab Emirates",
    "abu dhabi": "United Arab Emirates",
    # قطر
    "الدوحه": "Qatar",
    "doha": "Qatar",
    # الكويت
    "الكويت": "Kuwait",
    "kuwait": "Kuwait",
    # الأردن (عمّان — بعد التطبيع بتبقى "عمان")
    "عمان": "Jordan",
    "amman": "Jordan",
    # لبنان
    "بيروت": "Lebanon",
    "beirut": "Lebanon",
    # تونس
    "تونس": "Tunisia",
    "tunis": "Tunisia",
    # الجزائر
    "الجزاير": "Algeria",
    "algiers": "Algeria",
    # المغرب
    "الدار البيضاء": "Morocco",
    "كازابلانكا": "Morocco",
    "casablanca": "Morocco",
    # العراق
    "بغداد": "Iraq",
    "baghdad": "Iraq",
    # تركيا
    "اسطنبول": "Turkey",
    "استانبول": "Turkey",
    "istanbul": "Turkey",
    # أوروبا وأمريكا
    "لندن": "United Kingdom",
    "london": "United Kingdom",
    "باريس": "France",
    "paris": "France",
    "نيويورك": "United States",
    "new york": "United States",
}

_PRAYER_LABELS = [
    ("Fajr", "الفجر"),
    ("Sunrise", "الشروق"),
    ("Dhuhr", "الظهر"),
    ("Asr", "العصر"),
    ("Maghrib", "المغرب"),
    ("Isha", "العشاء"),
]

_SERVICE_ERROR = "الخدمة مش متاحة دلوقتي، جرّب بعد شوية 🙏"
_CITY_ERROR = "مش لاقي المدينة دي، اتأكد من الاسم وجرّب تاني 🙏"


# ------------------------------------------------------------------ أدوات
def _city_country(city: str) -> str:
    """بلد المدينة: معروفة برّه مصر ← بلدها، غير كده مصر."""
    return _CITY_COUNTRY.get(normalize(city), "Egypt")


def _clean_time(value: str) -> str:
    """شيل لاحقة المنطقة الزمنية زي (EET) أو (+03) من وقت الصلاة."""
    return re.sub(r"\s*\(.*?\)\s*$", "", str(value)).strip()


def _greg_date_ar(day: int, month: int, year: int) -> str:
    """تاريخ ميلادي بالعربي: 7 ديسمبر 2026."""
    return f"{day} {_GREG_MONTHS_AR[month - 1]} {year}"


def _aladhan_fetch(city: str, country: str) -> dict:
    """جيب مواقيت الصلاة + التاريخ الهجري من Aladhan (دالة متزامنة).

    بتتنادى من جوه asyncio.to_thread عشان متوقفش البوت.
    بترمي ValueError لو الـ API رجّع كود مش 200 (زي مدينة مش معروفة).
    """
    url = (
        "https://api.aladhan.com/v1/timingsByCity"
        f"?city={urllib.parse.quote(city)}"
        f"&country={urllib.parse.quote(country)}"
        "&method=5"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "KoraEncyclopediaBot/1.0"})
    with urllib.request.urlopen(req, timeout=8) as resp:
        payload = json.load(resp)
    code = payload.get("code")
    if code != 200:
        raise ValueError(f"Aladhan code={code}: {payload.get('status')}")
    return payload["data"]


def _strip_diacritics(text: str) -> str:
    """شيل التشكيل بس (من غير ما تغيّر الحروف) — عشان اسم الشهر يطلع نضيف."""
    return re.sub(r"[ًٌٍَُِّْـ]", "", str(text))


def _hijri_from_aladhan(data: dict) -> tuple:
    """طلّع (يوم، شهر بالعربي، سنة) الهجري من رد Aladhan."""
    hijri = data["date"]["hijri"]
    month_ar = hijri["month"].get("ar") or _HIJRI_MONTHS_AR[int(hijri["month"]["number"]) - 1]
    # الـ API بيرجع الشهر بالتشكيل ("جُمادى الآخرة") — شيله عشان يبقى
    # زي ناتج مكتبة hijri-converter بالظبط.
    return int(hijri["day"]), _strip_diacritics(month_ar), int(hijri["year"])


# ------------------------------------------------------------------ /pray
async def pray_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /pray — مواقيت الصلاة لمدينة (الافتراضي: القاهرة)."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    city = " ".join(context.args).strip() if context.args else "القاهرة"
    country = _city_country(city)
    try:
        data = await asyncio.to_thread(_aladhan_fetch, city, country)
    except ValueError:
        await update.message.reply_text(_CITY_ERROR, reply_markup=back_markup())
        return
    except Exception:
        await update.message.reply_text(_SERVICE_ERROR, reply_markup=back_markup())
        return

    timings = data["timings"]
    greg = data["date"]["gregorian"]
    h_day, h_month, h_year = _hijri_from_aladhan(data)
    lines = [
        "━━━ 🕌 مواقيت الصلاة ━━━",
        "",
        f"📍 المدينة: {city}",
        f"📅 ميلادي: {_greg_date_ar(int(greg['day']), int(greg['month']['number']), int(greg['year']))}",
        f"🌙 هجري: {h_day} {h_month} {h_year}هـ",
        "",
    ]
    for key, label in _PRAYER_LABELS:
        lines.append(f"{label}: {_clean_time(timings[key])}")
    await update.message.reply_text("\n".join(lines), reply_markup=back_markup())


# ------------------------------------------------------------------ /hijri
async def hijri_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /hijri — تاريخ النهاردة بالهجري والميلادي."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    today = _cairo_today()

    hijri = None
    if _HIJRI_AVAILABLE:
        try:
            hijri = _HijriGregorian(today.year, today.month, today.day).to_hijri()
        except Exception:
            hijri = None

    if hijri is not None:
        h_day, h_year = hijri.day, hijri.year
        try:
            h_month = hijri.month_name(language="ar")
        except Exception:
            h_month = _HIJRI_MONTHS_AR[hijri.month - 1]
    else:
        # بديل: التاريخ الهجري من Aladhan (القاهرة).
        try:
            data = await asyncio.to_thread(_aladhan_fetch, "Cairo", "Egypt")
            h_day, h_month, h_year = _hijri_from_aladhan(data)
        except Exception:
            await update.message.reply_text(_SERVICE_ERROR, reply_markup=back_markup())
            return

    lines = [
        "━━━ 🌙 التاريخ الهجري ━━━",
        "",
        f"📅 ميلادي: {_greg_date_ar(today.day, today.month, today.year)}",
        f"🌙 هجري: {h_day} {h_month} {h_year}هـ",
        "",
        f"النهاردة يوم {h_day} من شهر {h_month} سنة {h_year}هـ",
    ]
    await update.message.reply_text("\n".join(lines), reply_markup=back_markup())


# -*- coding: utf-8 -*-
"""
إضافتا الطقس والساعة العالمية — بوت موسوعة الكورة ⚽
تُدرَج في bot.py مباشرة قبل `def main():` كما هي.

الاستيرادات الجديدة (تُضاف لأعلى الملف — شوف wiring.txt):
    import asyncio
    import urllib.parse
    import urllib.request
"""

# ------------------------------------------------------------------ الطقس


WEATHER_USAGE = (
    "━━━ 🌤️ الطقس ━━━\n\n"
    "اكتب /weather واسم المدينة عشان تعرف طقسها دلوقتي.\n\n"
    "مثال:\n"
    "/weather القاهرة\n"
    "/weather جدة\n"
    "/weather London\n\n"
    "من غير اسم مدينة هيجيبلك طقس القاهرة."
)


# وصف مختصر لأكواد الطقس بتاعة WMO (اللي بيرجعها Open-Meteo)
_WMO_DESC = {
    0: "صافي ☀️",
    1: "صافي غالبًا",
    2: "غائم جزئيًا ⛅",
    3: "غائم ☁️",
    45: "ضباب 🌫️",
    48: "ضباب متجمد 🌫️",
    51: "رذاذ خفيف 🌧️",
    53: "رذاذ 🌧️",
    55: "رذاذ كثيف 🌧️",
    61: "مطر خفيف 🌧️",
    63: "مطر 🌧️",
    65: "مطر غزير 🌧️",
    71: "ثلج خفيف ❄️",
    73: "ثلج ❄️",
    75: "ثلج كثيف ❄️",
    80: "زخات مطر خفيفة 🌧️",
    81: "زخات مطر 🌧️",
    82: "زخات مطر غزيرة 🌧️",
    95: "عاصفة رعدية ⛈️",
}


def _wmo_desc(code) -> str:
    """حوّل كود WMO لوصف عربي قصير؛ كود مش معروف → «طقس غير محدد»."""
    try:
        return _WMO_DESC.get(int(code), "طقس غير محدد")
    except (TypeError, ValueError):
        return "طقس غير محدد"


def _fetch_json(url: str):
    """جيب JSON من URL — دي دالة متزامنة، بتتنادى من خلال
    asyncio.to_thread عشان متوقفش البوت."""
    req = urllib.request.Request(url, headers={"User-Agent": "MiloDocsBot/1.0"})
    with urllib.request.urlopen(req, timeout=8) as resp:
        return json.loads(resp.read().decode("utf-8"))


async def weather_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /weather — طقس مدينة دلوقتي (افتراضي: القاهرة).
    بيستخدم Open-Meteo المجاني من غير مفتاح:
    geocoding عشان يحوّل اسم المدينة لإحداثيات، وبعدها forecast."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    city = " ".join(context.args).strip() if context.args else "القاهرة"
    try:
        geo_url = (
            "https://geocoding-api.open-meteo.com/v1/search?"
            f"name={urllib.parse.quote(city)}&count=1&language=ar&format=json"
        )
        geo = await asyncio.to_thread(_fetch_json, geo_url)
        results = (geo or {}).get("results") or []
        if not results:
            await update.message.reply_text(
                "مش لاقي المدينة دي، جرّب تكتب اسمها بالإنجليزي 🙂",
                reply_markup=back_markup(),
            )
            return
        place = results[0]
        name = place.get("name") or city
        country = place.get("country") or ""
        lat = place.get("latitude")
        lon = place.get("longitude")
        fc_url = (
            "https://api.open-meteo.com/v1/forecast?"
            f"latitude={lat}&longitude={lon}"
            "&current=temperature_2m,relative_humidity_2m,"
            "apparent_temperature,wind_speed_10m,weather_code"
        )
        fc = await asyncio.to_thread(_fetch_json, fc_url)
        cur = (fc or {}).get("current") or {}
        if "temperature_2m" not in cur:
            raise ValueError("no current weather in response")
        temp = round(cur["temperature_2m"])
        feels = round(cur["apparent_temperature"])
        humidity = round(cur["relative_humidity_2m"])
        wind = round(cur["wind_speed_10m"])
        desc = _wmo_desc(cur.get("weather_code"))
        place_line = f"{name}، {country}" if country else name
        lines = [
            f"━━━ 🌤️ طقس {name} ━━━",
            "",
            f"📍 {place_line}",
            f"🌡️ الحرارة: {temp}° مئوية",
            f"🤔 الإحساس: {feels}° مئوية",
            f"💧 الرطوبة: {humidity}%",
            f"💨 الرياح: {wind} كم/س",
            f"☁️ الحالة: {desc}",
        ]
        await update.message.reply_text(
            "\n".join(lines), reply_markup=back_markup()
        )
    except Exception as e:
        logger.warning("weather_cmd فشل لمدينة %r: %s", city, e)
        await update.message.reply_text(
            "الخدمة مش متاحة دلوقتي، جرّب بعد شوية 🌤️",
            reply_markup=back_markup(),
        )


# ------------------------------------------------------------------ الساعة العالمية


WORLDCLOCK_USAGE = (
    "━━━ 🕐 الساعة العالمية ━━━\n\n"
    "اكتب /worldclock عشان تشوف الساعة دلوقتي في:\n"
    "القاهرة، مكة، دبي، لندن، باريس، نيويورك، طوكيو."
)


# (الاسم بالعربي، المنطقة الزمنية) — ترتيب العرض
_WORLDCLOCK_CITIES = [
    ("القاهرة", "Africa/Cairo"),
    ("مكة", "Asia/Riyadh"),
    ("دبي", "Asia/Dubai"),
    ("لندن", "Europe/London"),
    ("باريس", "Europe/Paris"),
    ("نيويورك", "America/New_York"),
    ("طوكيو", "Asia/Tokyo"),
]

def _fmt_time_12h(dt) -> str:
    """وقت بصيغة 12 ساعة مع ص/م، مثال: 03:07 م."""
    h = dt.hour
    suffix = "ص" if h < 12 else "م"
    h12 = h % 12 or 12
    return f"{h12:02d}:{dt.minute:02d} {suffix}"


def _worldclock_text() -> str:
    """نص الساعة العالمية — بايثون نقي (zoneinfo)، من غير شبكة."""
    today = _cairo_today()
    date_line = f"📅 {today.day} {_AR_MONTHS[today.month - 1]} {today.year}"
    lines = [
        "━━━ 🕐 الساعة في العالم ━━━",
        "",
        date_line,
        "",
    ]
    for label, tz_name in _WORLDCLOCK_CITIES:
        try:
            now = datetime.now(ZoneInfo(tz_name))
            lines.append(f"• {label}: {_fmt_time_12h(now)}")
        except Exception:
            lines.append(f"• {label}: غير متاحة")
    return "\n".join(lines)


async def worldclock_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /worldclock — الساعة دلوقتي في 7 مدن حول العالم."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(
        _worldclock_text(), reply_markup=back_markup()
    )


# -*- coding: utf-8 -*-
"""
إضافات بوت موسوعة الكورة — /convert (تحويل عملات) و /calc (آلة حاسبة).
python-telegram-bot v21+ — نص عادي بس (من غير parse_mode)، عربي مصري.

طريقة التركيب في bot.py (من غير أي تعديل تاني):
  1) القسم 1 (الاستيرادات) يتحط في أول الملف مع باقي الاستيرادات.
  2) القسم 2 (كل اللي تحت) يتحط قبل `def main():` مباشرة.
  3) سطور التسجيل في main() وسطور HELP_TEXT موجودة في wiring.txt.

ملحوظة: الدوال `normalize` و`_touch_user` و`back_markup` و`_cairo_today`
موجودة أصلًا في bot.py، والملف ده بيستخدمها زي ما هي.
"""


# ======================================================================
# القسم 2: الكود — يتحط قبل `def main():`
# ======================================================================

# ------------------------------------------------------------------ تحويل عملات

CONVERT_USAGE = (
    "━━━ 💱 تحويل عملات ━━━\n"
    "\n"
    "اكتب:\n"
    "/convert المبلغ العملة العملة\n"
    "\n"
    "مثال:\n"
    "/convert 100 USD EGP\n"
    "/convert 100 دولار أمريكي جنيه\n"
    "\n"
    "العملات المدعومة:\n"
    "دولار، يورو، جنيه إسترليني\n"
    "ريال سعودي، درهم إماراتي، جنيه مصري"
)

CONVERT_UNSUPPORTED_TEXT = (
    "العملة دي مش مدعومة، العملات المدعومة:\n"
    "دولار، يورو، جنيه إسترليني\n"
    "ريال سعودي، درهم إماراتي، جنيه مصري"
)

CONVERT_ERROR_TEXT = "خدمة العملات مش متاحة دلوقتي، جرّب بعد شوية 💱"

# الكود → الاسم العربي اللي بيظهر في النتائج.
_CURRENCY_AR = {
    "USD": "دولار أمريكي",
    "EUR": "يورو",
    "GBP": "جنيه إسترليني",
    "SAR": "ريال سعودي",
    "AED": "درهم إماراتي",
    "EGP": "جنيه مصري",
}

# الكود → كل الأسماء المقبولة (كود إنجليزي + عربي + اختصارات).
# بتتكتب بالشكل الطبيعي، و`normalize` بتاعة bot.py بتوحّد
# (أ/إ/آ → ا، ة → ه، ى → ي، وبتشيل التشكيل والتطويل).
_CURRENCY_ALIASES = {
    "USD": ["usd", "دولار", "دولار أمريكي", "$"],
    "EUR": ["eur", "يورو", "€"],
    "GBP": ["gbp", "جنيه إسترليني", "باوند", "إسترليني", "£"],
    "SAR": ["sar", "ريال", "ريال سعودي", "ر.س"],
    "AED": ["aed", "درهم", "درهم إماراتي", "د.إ"],
    "EGP": ["egp", "جنيه", "جنيه مصري", "ج.م"],
}


def _norm_curr(text: str) -> str:
    """تطبيع اسم عملة: normalize بتاعة البوت + شيل «ال» من أول كل كلمة
    (عشان «الدولار» و«دولار» يبقوا واحد)."""
    words = []
    for w in normalize(text).split():
        if len(w) > 3 and w.startswith("ال"):
            w = w[2:]
        words.append(w)
    return " ".join(words)


_CURRENCY_LOOKUP = {
    _norm_curr(alias): code
    for code, aliases in _CURRENCY_ALIASES.items()
    for alias in aliases
}

# أسعار الصرف: open.er-api.com/v6 أساسي، وexchangerate-api.com/v4 احتياطي.
# الاتنين مجانيين ومن غير مفتاح، ونفس المزوّد، وبيغطوا الـ166 عملة
# (منهم EGP وSAR وAED). فرانكفورتر اتجرّب وطلع 404 على EGP وSAR
# لأنه مبني على أسعار البنك المركزي الأوروبي ومفيهوش العملات دي أصلًا.
_RATES_URL_V6 = "https://open.er-api.com/v6/latest/{base}"
_RATES_URL_V4 = "https://api.exchangerate-api.com/v4/latest/{base}"

_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

_FILLER_WORDS = {"to", "into", "من", "الى", "إلى", "ل"}


def _ar_date(iso: str) -> str:
    """حوّل تاريخ ISO (2026-12-07) لشكل عربي: 7 ديسمبر 2026."""
    try:
        d = date.fromisoformat(iso)
        return f"{d.day} {_AR_MONTHS[d.month - 1]} {d.year}"
    except Exception:
        return iso or "اليوم"


def _fmt_money(value: float) -> str:
    """رقم فلوس: فواصل آلاف، و2 خانة عشرية للأرقام ≥ 1، و4 خانات للأصغر،
    مع قص الأصفار الزيادة (100 → «100»، و53.92 → «53.92»)."""
    decimals = 2 if abs(value) >= 1 else 4
    text = f"{value:,.{decimals}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def _parse_amount(token: str):
    """حوّل أول توكن لرقم (بيقبل الأرقام العربية ١٢٣ والفاصلة العشرية).
    بيرجع (المبلغ، باقي التوكن) — باقي التوكن لكلمة لازقة زي 100USD."""
    raw = token.strip().translate(_AR_DIGITS).replace("٫", ".").replace("٬", "")
    match = re.match(r"^([0-9]+(?:[.,][0-9]+)?)(.*)$", raw)
    if not match:
        return None, ""
    num, rest = match.group(1), match.group(2).strip()
    if "," in num:
        if re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", num):
            num = num.replace(",", "")  # فاصلة آلاف: 1,000
        else:
            num = num.replace(",", ".")  # فاصلة عشرية: 100,5
    try:
        value = float(num)
    except ValueError:
        return None, ""
    if value <= 0 or value > 1e12:
        return None, ""
    return value, rest


def _resolve_currencies(tokens):
    """من باقي التوكنات بعد المبلغ، طلّع (من، إلى).
    بيجرّب كل نقطة تقسيم ممكنة عشان الأسماء العربية من كلمتين
    (مثال: «دولار أمريكي جنيه» → USD وEGP)."""
    tokens = [t for t in tokens if _norm_curr(t) not in _FILLER_WORDS]
    for i in range(1, len(tokens)):
        left = _norm_curr(" ".join(tokens[:i]))
        right = _norm_curr(" ".join(tokens[i:]))
        if left in _CURRENCY_LOOKUP and right in _CURRENCY_LOOKUP:
            return _CURRENCY_LOOKUP[left], _CURRENCY_LOOKUP[right]
    return None


def _fetch_rates_sync(base: str):
    """جيب أسعار الصرف لعملة الأساس — متزامن (بيتنادى من to_thread).
    بيجرّب v6 الأول وبعدين v4، وبيرجع (قاموس الأسعار، تاريخ ISO)."""
    last_error = None
    for url in (_RATES_URL_V6.format(base=base),
                _RATES_URL_V4.format(base=base)):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "muse-bot/1.0"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            rates = payload.get("rates") or {}
            if not rates:
                continue
            iso_date = payload.get("date")  # v4: "2026-12-07"
            if not iso_date:
                utc = payload.get("time_last_update_utc")  # v6
                if utc:
                    dt = datetime.strptime(utc, "%a, %d %b %Y %H:%M:%S %z")
                    iso_date = dt.date().isoformat()
            return rates, iso_date or _cairo_today().isoformat()
        except Exception as e:  # noqa: BLE001 — أي عطل شبكة = جرّب اللي بعده
            last_error = e
    raise last_error if last_error is not None else RuntimeError("no rates")


async def _get_rates(base: str):
    """غلاف غير متزامن حوالين _fetch_rates_sync — بيرجع (أسعار، تاريخ)
    أو (None, None) لو الخدمة مش متاحة."""
    try:
        return await asyncio.to_thread(_fetch_rates_sync, base)
    except Exception:
        return None, None


def _convert_card(amount, from_code, to_code, result, rate, iso_date):
    """بطاقة نتيجة التحويل — قيمة واحدة في كل سطر."""
    return (
        "━━━ 💱 تحويل عملات ━━━\n"
        "\n"
        f"{_fmt_money(amount)} {_CURRENCY_AR[from_code]}\n"
        "=\n"
        f"{_fmt_money(result)} {_CURRENCY_AR[to_code]}\n"
        "\n"
        "سعر الصرف:\n"
        f"1 {_CURRENCY_AR[from_code]} = "
        f"{_fmt_money(rate)} {_CURRENCY_AR[to_code]}\n"
        "\n"
        f"📅 أسعار يوم {_ar_date(iso_date)}"
    )


async def convert_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /convert — حوّل مبلغ بين عملتين.
    الصيغتين: /convert 100 USD EGP و /convert 100 دولار أمريكي جنيه."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    if update.message is None:
        return
    args = list(context.args) if context.args else []
    if not args:
        await update.message.reply_text(
            CONVERT_USAGE, reply_markup=back_markup())
        return

    amount, rest = _parse_amount(args[0])
    if amount is None:
        await update.message.reply_text(
            CONVERT_USAGE, reply_markup=back_markup())
        return
    tokens = ([rest] if rest else []) + args[1:]

    resolved = _resolve_currencies(tokens)
    if resolved is None:
        if not tokens:
            # مبلغ بس من غير أي عملة → شرح الاستخدام.
            await update.message.reply_text(
                CONVERT_USAGE, reply_markup=back_markup())
        elif _norm_curr(" ".join(tokens)) in _CURRENCY_LOOKUP:
            # اللي اتكتب عملة واحدة معروفة بس → ناقص العملة التانية.
            await update.message.reply_text(
                CONVERT_USAGE, reply_markup=back_markup())
        else:
            await update.message.reply_text(
                CONVERT_UNSUPPORTED_TEXT, reply_markup=back_markup())
        return
    from_code, to_code = resolved

    if from_code == to_code:
        await update.message.reply_text(
            "━━━ 💱 تحويل عملات ━━━\n"
            "\n"
            f"{_fmt_money(amount)} {_CURRENCY_AR[from_code]}\n"
            "=\n"
            f"{_fmt_money(amount)} {_CURRENCY_AR[to_code]}\n"
            "\n"
            "دي نفس العملة 😄",
            reply_markup=back_markup())
        return

    rates, iso_date = await _get_rates(from_code)
    if not rates or to_code not in rates:
        await update.message.reply_text(
            CONVERT_ERROR_TEXT, reply_markup=back_markup())
        return
    rate = float(rates[to_code])
    await update.message.reply_text(
        _convert_card(amount, from_code, to_code,
                      amount * rate, rate, iso_date),
        reply_markup=back_markup())


# ------------------------------------------------------------------ آلة حاسبة

CALC_USAGE = (
    "━━━ 🧮 آلة حاسبة ━━━\n"
    "\n"
    "اكتب:\n"
    "/calc العملية الحسابية\n"
    "\n"
    "مثال:\n"
    "/calc 15*8+120\n"
    "/calc (100-20)/4\n"
    "/calc 2**10\n"
    "\n"
    "العلامات المسموحة:\n"
    "+ - * / % ** والأقواس ( )"
)

CALC_ERROR_TEXT = (
    "مش قادر أحسب دي، اكتب عملية حسابية بس\n"
    "بالأرقام والعلامات + - * / %"
)

CALC_ZERO_TEXT = "مينفعش تقسم على صفر 😅"

# أمان: أقصى أس (عشان 10**1000**1000 متوقعش البوت)، وأقصى طول للتعبير.
_CALC_MAX_EXPONENT = 1000
_CALC_MAX_LEN = 200


def _calc_normalize(expr: str) -> str:
    """وحّد التعبير قبل الحساب: أرقام عربية ← إنجليزية،
    × ← *، ÷ ← /، − ← -، و^ ← **، وشيل المسافات الزيادة."""
    text = expr.translate(_AR_DIGITS)
    text = (text.replace("×", "*").replace("÷", "/")
            .replace("−", "-").replace("٫", ".").replace("^", "**"))
    return " ".join(text.split())


def _eval_node(node):
    """قيّم شجرة ast — مسموح بس: أرقام، + - * / % **، أقواس، إشارة +/-.
    أي عقدة تانية (أسماء، دوال، استدعاءات) بتترفض. مفيش eval() خالص."""
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise ValueError("constant not allowed")
        return node.value
    if isinstance(node, ast.UnaryOp):
        value = _eval_node(node.operand)
        if isinstance(node.op, ast.USub):
            return -value
        if isinstance(node.op, ast.UAdd):
            return +value
        raise ValueError("unary op not allowed")
    if isinstance(node, ast.BinOp):
        left = _eval_node(node.left)
        right = _eval_node(node.right)
        if isinstance(node.op, ast.Add):
            result = left + right
        elif isinstance(node.op, ast.Sub):
            result = left - right
        elif isinstance(node.op, ast.Mult):
            result = left * right
        elif isinstance(node.op, ast.Div):
            result = left / right  # ZeroDivisionError بتطلع لبرّه
        elif isinstance(node.op, ast.Mod):
            result = left % right
        elif isinstance(node.op, ast.Pow):
            if isinstance(right, (int, float)) and abs(right) > _CALC_MAX_EXPONENT:
                raise ValueError("exponent too big")
            result = left ** right
            if isinstance(result, complex):
                raise ValueError("complex not allowed")
        else:
            raise ValueError("binop not allowed")
        if isinstance(result, int) and result.bit_length() > 4096:
            raise ValueError("result too big")
        if isinstance(result, float) and abs(result) > 1e15:
            raise ValueError("result too big")
        return result
    raise ValueError("node not allowed")


def _calc(expr: str):
    """احسب تعبير حسابي آمن — بيرجع الرقم، أو بيرمي استثناء."""
    cleaned = _calc_normalize(expr)
    if not cleaned or len(cleaned) > _CALC_MAX_LEN:
        raise ValueError("bad expression")
    tree = ast.parse(cleaned, mode="eval")
    return _eval_node(tree)


def _fmt_calc(value) -> str:
    """نسّق نتيجة الحساب: فواصل آلاف، و6 خانات عشرية كحد أقصى."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, int):
        return f"{value:,}"
    text = f"{value:,.6f}".rstrip("0").rstrip(".")
    return text


async def calc_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /calc — آلة حاسبة آمنة (ast بس، من غير eval).
    مثال: /calc 15*8+120 أو /calc (100-20)/4 أو /calc 2**10."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    if update.message is None:
        return
    expr = " ".join(context.args) if context.args else ""
    if not expr.strip():
        await update.message.reply_text(
            CALC_USAGE, reply_markup=back_markup())
        return
    try:
        result = _calc(expr)
    except ZeroDivisionError:
        await update.message.reply_text(
            CALC_ZERO_TEXT, reply_markup=back_markup())
        return
    except Exception:
        await update.message.reply_text(
            CALC_ERROR_TEXT, reply_markup=back_markup())
        return
    text = (
        "━━━ 🧮 آلة حاسبة ━━━\n"
        "\n"
        f"{_calc_normalize(expr)}\n"
        "=\n"
        f"{_fmt_calc(result)}"
    )
    await update.message.reply_text(text, reply_markup=back_markup())


# -*- coding: utf-8 -*-
"""
إضافتا النكت المصرية (/joke) والأذكار (/azkar) + قائمة الخدمات —
بوت موسوعة الكورة ⚽
تُدرَج في bot.py مباشرة قبل `def main():` كما هي (بدون تعديل أي سطر موجود).

تعتمد على ما هو موجود أصلًا في bot.py:
    random, data, InlineKeyboardButton, InlineKeyboardMarkup,
    _touch_user, _edit, _reply, _back_row, back_markup
وتعتمد على data.py بعد إضافة JOKES_EG و AZKAR_MORNING و AZKAR_EVENING.

نص عادي بس (من غير parse_mode ولا HTML ولا Markdown)، ومصري،
وسطر لكل قيمة — زي باقي البوت.
"""

# ------------------------------------------------------------------ نكتة مصرية
JOKE_USAGE = (
    "━━━ 😂 نكتة مصرية ━━━\n"
    "\n"
    "اكتب /joke عشان تسمع نكتة مصرية جديدة كل مرة 😄\n"
    "\n"
    "أو دوس «😂 نكتة تانية» من تحت 👇"
)


def _joke_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("😂 نكتة تانية", callback_data="joke")],
        _back_row("menu"),
    ])


def _joke_text() -> str:
    return "━━━ 😂 نكتة مصرية ━━━\n\n" + random.choice(data.JOKES_EG)


async def joke_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /joke — نكتة مصرية عشوائية من JOKES_EG."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(_joke_text(), reply_markup=_joke_markup())


# ------------------------------------------------------------------ أذكار
AZKAR_USAGE = (
    "━━━ 📿 أذكار ━━━\n"
    "\n"
    "اكتب /azkar عشان تختار أذكار الصباح أو أذكار المساء من الأزرار 👇"
)

AZKAR_MENU_TEXT = (
    "━━━ 📿 أذكار ━━━\n"
    "اختار أذكار الصباح أو أذكار المساء من تحت 👇"
)


def azkar_markup(parent_cb: str = "menu") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🌅 أذكار الصباح", callback_data="azkar:morning"),
         InlineKeyboardButton("🌙 أذكار المساء", callback_data="azkar:evening")],
        _back_row(parent_cb),
    ])


def _azkar_text(kind: str) -> str:
    """نص قائمة الأذكار: عنوان + كل ذكر مرقم وتحته عدد مراته،
    سطر فاضي بين كل ذكر واللي بعده. _edit و _reply بيقسموا النص
    أجزاء مرقمة لو طلع طويل، فمفيش قص."""
    if kind == "morning":
        title = "━━━ 🌅 أذكار الصباح ━━━"
        items = data.AZKAR_MORNING
    else:
        title = "━━━ 🌙 أذكار المساء ━━━"
        items = data.AZKAR_EVENING
    lines = [title, ""]
    for i, (text, count) in enumerate(items, 1):
        lines.append(f"{i}. {text}")
        lines.append(f"🔁 ×{count}")
        lines.append("")
    return "\n".join(lines).rstrip()


def _azkar_screen_markup(kind: str) -> InlineKeyboardMarkup:
    """أزرار شاشة قائمة الأذكار: زرار للتبديل للفترة التانية + رجوع
    لقائمة الأذكار (cb == "azkar")."""
    if kind == "morning":
        switch = InlineKeyboardButton("🌙 أذكار المساء", callback_data="azkar:evening")
    else:
        switch = InlineKeyboardButton("🌅 أذكار الصباح", callback_data="azkar:morning")
    return InlineKeyboardMarkup([[switch], _back_row("azkar")])


async def azkar_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """أمر /azkar — قائمة اختيار: أذكار الصباح أو أذكار المساء."""
    if update.effective_user is not None:
        _touch_user(update.effective_user)
    await update.message.reply_text(AZKAR_MENU_TEXT, reply_markup=azkar_markup())


# ------------------------------------------------------------------ قائمة الخدمات
SERVICES_MENU_TEXT = "━━━ 🌍 خدمات ━━━\nاختار الخدمة من تحت 👇"


def services_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🕌 أوقات الصلاة", callback_data="svc:pray"),
         InlineKeyboardButton("🌤️ الطقس", callback_data="svc:weather")],
        [InlineKeyboardButton("💱 تحويل العملات", callback_data="svc:convert"),
         InlineKeyboardButton("📅 التاريخ الهجري", callback_data="svc:hijri")],
        [InlineKeyboardButton("🧮 حاسبة", callback_data="svc:calc"),
         InlineKeyboardButton("😂 نكتة مصرية", callback_data="svc:joke")],
        [InlineKeyboardButton("🕐 توقيت العالم", callback_data="svc:worldclock"),
         InlineKeyboardButton("📿 أذكار", callback_data="svc:azkar")],
        _back_row("menu"),
    ])


def main():
    token = os.environ.get("BOT_TOKEN")
    if not token:
        raise SystemExit("❌ لازم تحط التوكن في متغير البيئة BOT_TOKEN قبل التشغيل.")
    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("stats", stats_cmd))
    app.add_handler(CommandHandler("top", top_cmd))
    app.add_handler(CommandHandler("today", today_cmd))
    app.add_handler(CommandHandler("menu", menu_cmd))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("worldcup", worldcup_cmd))
    app.add_handler(CommandHandler("ucl", ucl_cmd))
    app.add_handler(CommandHandler("ballondor", ballondor_cmd))
    app.add_handler(CommandHandler("legends", legends_cmd))
    app.add_handler(CommandHandler("egypt", egypt_cmd))
    app.add_handler(CommandHandler("leagues", leagues_cmd))
    app.add_handler(CommandHandler("tournaments", tournaments_cmd))
    app.add_handler(CommandHandler("coaches", coaches_cmd))
    app.add_handler(CommandHandler("clubs", clubs_cmd))
    app.add_handler(CommandHandler("records", records_cmd))
    app.add_handler(CommandHandler("random", random_cmd))
    app.add_handler(CommandHandler("search", search_cmd))
    app.add_handler(CommandHandler("compare", compare_cmd))
    app.add_handler(CommandHandler("compareclubs", compare_clubs_cmd))
    app.add_handler(CommandHandler("comparenations", compare_nations_cmd))
    app.add_handler(CommandHandler("h2h", h2h_cmd))
    app.add_handler(CommandHandler("leaders", leaders_cmd))
    app.add_handler(CommandHandler("trebles", trebles_cmd))
    app.add_handler(CommandHandler("seasonrecord", seasonrecord_cmd))
    app.add_handler(CommandHandler("dreamxi", dreamxi_cmd))
    app.add_handler(CommandHandler("alltime", alltime_cmd))
    app.add_handler(CommandHandler("ntopscorers", ntopscorers_cmd))
    app.add_handler(CommandHandler("transfers", transfers_cmd))
    app.add_handler(CommandHandler("playeroftheday", playeroftheday_cmd))
    app.add_handler(CommandHandler("randomplayer", randomplayer_cmd))
    app.add_handler(CommandHandler("position", position_cmd))
    app.add_handler(CommandHandler("nationality", nationality_cmd))
    app.add_handler(CommandHandler("fav", fav_cmd))
    app.add_handler(CommandHandler("myfavs", myfavs_cmd))
    app.add_handler(CommandHandler("decorated", decorated_cmd))
    app.add_handler(CommandHandler("messironaldo", messi_ronaldo_cmd))
    app.add_handler(CommandHandler("comparecoaches", compare_coaches_cmd))
    app.add_handler(CommandHandler("uclscorers", uclscorers_cmd))
    app.add_handler(CommandHandler("poty", poty_cmd))
    app.add_handler(CommandHandler("wcscorers", wcscorers_cmd))
    app.add_handler(CommandHandler("decadexi", decadexi_cmd))
    app.add_handler(CommandHandler("mostapps", mostapps_cmd))
    app.add_handler(CommandHandler("egyptxi", egyptxi_cmd))
    app.add_handler(CommandHandler("egyscorers", egyscorers_cmd))
    app.add_handler(CommandHandler("egyptwc", egyptwc_cmd))
    app.add_handler(CommandHandler("cairobycomp", cairobycomp_cmd))
    app.add_handler(CommandHandler("unbreakable", unbreakable_cmd))
    app.add_handler(CommandHandler("wcrecords", wcrecords_cmd))
    app.add_handler(CommandHandler("scoringstreak", scoringstreak_cmd))
    app.add_handler(CommandHandler("onematch", onematch_cmd))
    app.add_handler(CommandHandler("mostuclcoach", mostuclcoach_cmd))
    app.add_handler(CommandHandler("uclbest", uclbest_cmd))
    app.add_handler(CommandHandler("fastestgoals", fastestgoals_cmd))
    app.add_handler(CommandHandler("mostucl", mostucl_cmd))
    app.add_handler(CommandHandler("fivewc", fivewc_cmd))
    app.add_handler(CommandHandler("africanxi", africanxi_cmd))
    app.add_handler(CommandHandler("arabxi", arabxi_cmd))
    app.add_handler(CommandHandler("africanpoty", africanpoty_cmd))
    app.add_handler(CommandHandler("egyptafcon", egyptafcon_cmd))
    app.add_handler(CommandHandler("egytop10", egytop10_cmd))
    app.add_handler(CommandHandler("egyleaguerecords", egyleaguerecords_cmd))
    app.add_handler(CommandHandler("africaarabxi", africaarabxi_cmd))
    app.add_handler(CommandHandler("uclfinals", uclfinals_cmd))
    app.add_handler(CommandHandler("wcfinals", wcfinals_cmd))
    app.add_handler(CommandHandler("topgk", topgk_cmd))
    app.add_handler(CommandHandler("worldxi2026", worldxi2026_cmd))
    app.add_handler(CommandHandler("caftitles", caftitles_cmd))
    app.add_handler(CommandHandler("afconfinals", afconfinals_cmd))
    app.add_handler(CommandHandler("wcbest", wcbest_cmd))
    app.add_handler(CommandHandler("twotimewc", twotimewc_cmd))
    app.add_handler(CommandHandler("bestwcmatches", bestwcmatches_cmd))
    app.add_handler(CommandHandler("priciest", priciest_cmd))
    app.add_handler(CommandHandler("birthdays", birthdays_cmd))
    app.add_handler(CommandHandler("onthisday", onthisday_cmd))
    app.add_handler(CommandHandler("compareleagues", compare_leagues_cmd))
    app.add_handler(CommandHandler("ntxi", ntxi_cmd))
    app.add_handler(CommandHandler("unbeaten", unbeaten_cmd))
    app.add_handler(CommandHandler("bigwins", bigwins_cmd))
    app.add_handler(CommandHandler("families", families_cmd))
    app.add_handler(CommandHandler("history", history_cmd))
    app.add_handler(CommandHandler("ahlywc", ahlywc_cmd))
    app.add_handler(CommandHandler("wc2026", wc2026_cmd))
    app.add_handler(CommandHandler("pray", pray_cmd))
    app.add_handler(CommandHandler("weather", weather_cmd))
    app.add_handler(CommandHandler("convert", convert_cmd))
    app.add_handler(CommandHandler("hijri", hijri_cmd))
    app.add_handler(CommandHandler("calc", calc_cmd))
    app.add_handler(CommandHandler("joke", joke_cmd))
    app.add_handler(CommandHandler("worldclock", worldclock_cmd))
    app.add_handler(CommandHandler("azkar", azkar_cmd))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, unknown_text))
    logger.info("موسوعة الكورة شغالة")
    app.run_polling()


if __name__ == "__main__":
    main()
