import os
import sqlite3
import threading
import logging
import time
from datetime import datetime
import telebot
from flask import Flask
from telebot.types import (
    ReplyKeyboardMarkup,
    KeyboardButton,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

app = Flask(__name__)


@app.route("/")
def home():
    return "Saba University IT Bot is running online!"


TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
try:
    ADMIN_ID = int(os.getenv("ADMIN_USER_ID", "0").strip() or "0")
except ValueError:
    logger.error("ADMIN_USER_ID يجب أن يكون رقماً صحيحاً فقط (Numeric ID).")
    ADMIN_ID = 0

bot = telebot.TeleBot(TOKEN) if TOKEN else None
DB_FILE = "library.db"

SEMESTERS = [
    "الفصل الدراسي الأول",
    "الفصل الدراسي الثاني",
]

CATEGORIES = [
    "المحاضرات",
    "شروحات فيديو",
    "التكاليف",
    "ملفات PDF",
    "الملحقات",
]

HOME_ITEMS = [
    "📚 المواد التعليمية",
    "📎 الملحقات",
    "📅 الجدول الدراسي",
    "❓ طرح السؤال",
    "💬 متابعة السؤال",
    "🔔 التذكيرات",
    "👨‍💻 مطور البوت",
]

ADMIN_ITEMS = [
    "➕ إضافة محتوى",
    "🗑️ حذف محتوى",
    "📚 إضافة مادة جديدة",
    "✏️ تعديل مادة",
    "❌ حذف مادة",
    "📅 تحديث الجدول",
    "🔔 إرسال تذكير",
    "💬 أسئلة الطلاب",
    "🏠 القائمة الرئيسية",
]

user_states = {}
user_data = {}


def db():
    c = sqlite3.connect(DB_FILE, timeout=30, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


def init_db():
    with db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS content (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                semester TEXT,
                subject TEXT,
                category TEXT,
                doctor TEXT,
                title TEXT,
                notes TEXT,
                content_type TEXT,
                file_id TEXT,
                text_content TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                content_type TEXT,
                file_id TEXT,
                text_content TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS questions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                username TEXT,
                question TEXT,
                answer TEXT,
                status TEXT DEFAULT 'قيد المراجعة'
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                reminder TEXT,
                date_str TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS custom_subjects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                semester TEXT,
                name TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_preferences (
                user_id INTEGER PRIMARY KEY,
                semester TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY
            )
            """
        )


def init_default_subjects():
    default_subs = {
        "الفصل الدراسي الأول": [
            "مهارة اللغة العربية",
            "مهارة اللغة الإنجليزية",
            "التفاضل والتكامل",
            "الفيزياء العامة وحوسبة",
            "مقدمة في الحوسبة",
            "مهارات الحاسوب",
        ],
        "الفصل الدراسي الثاني": [
            "مهارة اللغة العربية 102",
            "مهارة اللغة الإنجليزية 102",
            "البرمجة وحل المسائل",
            "الرياضيات المتقطعة",
            "المنطق الرقمي وتنظيم الحاسوب",
            "مهارات عامة",
        ],
    }
    with db() as conn:
        for sem, subs in default_subs.items():
            count = conn.execute(
                "SELECT COUNT(*) FROM custom_subjects WHERE semester = ?",
                (sem,),
            ).fetchone()[0]
            if count == 0:
                for s in subs:
                    conn.execute(
                        "INSERT INTO custom_subjects (semester, name) VALUES (?, ?)",
                        (sem, s),
                    )


init_db()
init_default_subjects()


def register_user(user_id):
    try:
        with db() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO users (user_id) VALUES (?)",
                (user_id,),
            )
    except Exception as e:
        logger.error(f"register_user error: {e}")


def get_user_semester(user_id):
    try:
        with db() as conn:
            row = conn.execute(
                "SELECT semester FROM user_preferences WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            if row:
                return row["semester"]
    except Exception as e:
        logger.error(f"get_user_semester error: {e}")
    return None


def set_user_semester(user_id, semester):
    with db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO user_preferences (user_id, semester) VALUES (?, ?)",
            (user_id, semester),
        )


def get_subjects_by_sem(semester):
    subs = []
    try:
        with db() as conn:
            rows = conn.execute(
                "SELECT name FROM custom_subjects WHERE semester = ? ORDER BY id ASC",
                (semester,),
            ).fetchall()
            for r in rows:
                if r["name"] not in subs:
                    subs.append(r["name"])
    except Exception as e:
        logger.error(f"get_subjects_by_sem error: {e}")
    return subs


def kb(items, cols=2):
    m = ReplyKeyboardMarkup(resize_keyboard=True, row_width=cols)
    for i in range(0, len(items), cols):
        m.row(*[KeyboardButton(x) for x in items[i : i + cols]])
    return m


def extract_media(m):
    """استخراج نوع المحتوى ومعرّف الملف أو النص من أي رسالة."""
    if m.document:
        return "document", m.document.file_id, m.caption or ""
    if m.photo:
        return "photo", m.photo[-1].file_id, m.caption or ""
    if m.video:
        return "video", m.video.file_id, m.caption or ""
    if m.audio:
        return "audio", m.audio.file_id, m.caption or ""
    if m.voice:
        return "voice", m.voice.file_id, m.caption or ""
    if m.text:
        return "text", "", m.text.strip()
    return None, "", ""


def send_stored_item(chat_id, content_type, file_id, text_content, caption=""):
    if content_type == "text":
        full_text = f"{caption}\n\n{text_content}".strip() if caption else text_content
        bot.send_message(chat_id, full_text)
    elif content_type == "photo":
        bot.send_photo(chat_id, file_id, caption=caption[:1024])
    elif content_type == "document":
        bot.send_document(chat_id, file_id, caption=caption[:1024])
    elif content_type == "video":
        bot.send_video(chat_id, file_id, caption=caption[:1024])
    elif content_type == "audio":
        bot.send_audio(chat_id, file_id, caption=caption[:1024])
    elif content_type == "voice":
        bot.send_voice(chat_id, file_id, caption=caption[:1024])


def send_home(chat_id):
    user_states.pop(chat_id, None)
    user_data.pop(chat_id, None)
    if bot:
        bot.send_message(
            chat_id,
            "🎓 جامعة إقليم سبأ — كلية تكنولوجيا المعلومات\n"
            "💻 قسم تكنولوجيا المعلومات (IT) — المستوى الأول (موازي)\n\n"
            "اختر الخدمة التي تريدها:",
            reply_markup=kb(HOME_ITEMS),
        )


def show_subjects_for_user(chat_id, user_id, attachments_only=False):
    sem = get_user_semester(user_id)
    if not sem:
        m = InlineKeyboardMarkup()
        for i, s in enumerate(SEMESTERS):
            cb_prefix = "setsematt_" if attachments_only else "setsem_"
            m.add(InlineKeyboardButton(f"🎓 {s}", callback_data=f"{cb_prefix}{i}"))
        bot.send_message(
            chat_id,
            "👋 أهلاً بك! يرجى اختيار فصلك الدراسي (لمرة واحدة ويمكنك تغييره لاحقاً):",
            reply_markup=m,
        )
        return

    subs = get_subjects_by_sem(sem)
    m = InlineKeyboardMarkup()
    if not subs:
        m.add(
            InlineKeyboardButton("🔄 تغيير الفصل الدراسي", callback_data="change_my_sem"),
            InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"),
        )
        bot.send_message(
            chat_id,
            f"📚 {sem}\n\n⏳ لا توجد مواد دراسية مضافة في هذا الفصل حالياً.",
            reply_markup=m,
        )
    else:
        sem_idx = SEMESTERS.index(sem) if sem in SEMESTERS else 0
        prefix = "submat_" if attachments_only else "sub_"
        for i, s in enumerate(subs):
            m.add(InlineKeyboardButton(f"📖 {s}", callback_data=f"{prefix}{sem_idx}_{i}"))
        m.add(
            InlineKeyboardButton("🔄 تغيير الفصل", callback_data="change_my_sem"),
            InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"),
        )
        header = f"📎 ملحقات مواد ({sem}):\nاختر المادة:" if attachments_only else f"📚 مواد ({sem}):\nاختر المادة التعليمية:"
        bot.send_message(chat_id, header, reply_markup=m)


def send_semesters_inline(chat_id, title, prefix):
    m = InlineKeyboardMarkup()
    for i, s in enumerate(SEMESTERS):
        m.add(InlineKeyboardButton(f"🎓 {s}", callback_data=f"{prefix}{i}"))
    m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
    bot.send_message(chat_id, title, reply_markup=m)


if bot:
    @bot.message_handler(commands=["start"])
    def start(m):
        register_user(m.from_user.id)
        send_home(m.chat.id)

    @bot.message_handler(commands=["admin"])
    @bot.message_handler(
        func=lambda m: m.text
        and m.text.strip().lower() in ["admin", "ادمن", "أدمن", "⚙️ لوحة الإدارة"]
    )
    def handle_admin_access(m):
        register_user(m.from_user.id)
        if ADMIN_ID != 0 and m.from_user.id == ADMIN_ID:
            user_states[m.chat.id] = "admin_menu"
            user_data.pop(m.chat.id, None)
            bot.send_message(
                m.chat.id,
                "🔐 أهلاً بك في لوحة الإدارة، اختر العملية المطلوبة:",
                reply_markup=kb(ADMIN_ITEMS),
            )
        else:
            bot.send_message(
                m.chat.id,
                "⚠️ تنبيه: هذه القائمة خاصة بإدارة البوت فقط، ولا يمكنك الوصول إليها.",
            )

    @bot.callback_query_handler(func=lambda c: True)
    def cb(c):
        cid = c.message.chat.id
        uid = c.from_user.id
        data = c.data
        answered = False

        try:
            # --- أزرار عامة وللطلاب ---
            if data == "go_home":
                bot.answer_callback_query(c.id)
                answered = True
                send_home(cid)

            elif data.startswith("setsem_") or data.startswith("setsematt_"):
                is_att = data.startswith("setsematt_")
                sem_idx = int(data.split("_")[1])
                chosen_sem = SEMESTERS[sem_idx]
                set_user_semester(uid, chosen_sem)
                bot.answer_callback_query(c.id, f"✅ تم تحديد {chosen_sem} بنجاح!")
                answered = True
                show_subjects_for_user(cid, uid, attachments_only=is_att)

            elif data == "change_my_sem":
                m = InlineKeyboardMarkup()
                for i, s in enumerate(SEMESTERS):
                    m.add(InlineKeyboardButton(f"🎓 {s}", callback_data=f"setsem_{i}"))
                m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
                bot.edit_message_text(
                    "🔄 اختر الفصل الدراسي الجديد:",
                    chat_id=cid,
                    message_id=c.message.message_id,
                    reply_markup=m,
                )

            elif data.startswith("sub_") or data.startswith("submat_"):
                parts = data.split("_")
                is_att = data.startswith("submat_")
                sem_idx = int(parts[1])
                sub_idx = int(parts[2])
                sem = SEMESTERS[sem_idx]
                subs = get_subjects_by_sem(sem)
                if sub_idx >= len(subs):
                    bot.answer_callback_query(c.id, "⚠️ المادة غير موجودة.", show_alert=True)
                    return
                sub = subs[sub_idx]
                user_data.setdefault(cid, {})["semester"] = sem
                user_data[cid]["subject"] = sub
                m = InlineKeyboardMarkup()

                if is_att:
                    user_data[cid]["category"] = "الملحقات"
                    with db() as conn:
                        rows = conn.execute(
                            """
                            SELECT MIN(id) AS min_id, title
                            FROM content
                            WHERE semester = ? AND subject = ? AND category = 'الملحقات'
                            GROUP BY title
                            ORDER BY min_id ASC
                            """,
                            (sem, sub),
                        ).fetchall()
                    if not rows:
                        m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
                        bot.edit_message_text(
                            f"📎 ملحقات مادة: {sub}\n\n⏳ لا توجد ملحقات مضافة حالياً.",
                            chat_id=cid,
                            message_id=c.message.message_id,
                            reply_markup=m,
                        )
                    else:
                        for r in rows:
                            m.add(
                                InlineKeyboardButton(
                                    f"📎 {r['title']}",
                                    callback_data=f"attlec_{r['min_id']}",
                                )
                            )
                        m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
                        bot.edit_message_text(
                            f"📎 ملحقات مادة: {sub}\nاختر المحاضرة أو الملحق:",
                            chat_id=cid,
                            message_id=c.message.message_id,
                            reply_markup=m,
                        )
                else:
                    for idx, cat in enumerate(CATEGORIES):
                        m.add(InlineKeyboardButton(f"📂 {cat}", callback_data=f"cat_{idx}"))
                    m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
                    bot.edit_message_text(
                        f"📚 {sub} ({sem})\nاختر القسم:",
                        chat_id=cid,
                        message_id=c.message.message_id,
                        reply_markup=m,
                    )

            elif data.startswith("cat_"):
                cat_idx = int(data.split("_")[1])
                cat = CATEGORIES[cat_idx]
                sem = user_data.get(cid, {}).get("semester", "")
                sub = user_data.get(cid, {}).get("subject", "")
                user_data.setdefault(cid, {})["category"] = cat
                with db() as conn:
                    rows = conn.execute(
                        """
                        SELECT MIN(id) AS min_id, title
                        FROM content
                        WHERE semester = ? AND subject = ? AND category = ?
                        GROUP BY title
                        ORDER BY min_id ASC
                        """,
                        (sem, sub, cat),
                    ).fetchall()
                m = InlineKeyboardMarkup()
                if not rows:
                    m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
                    bot.edit_message_text(
                        f"📚 {sub} ➔ {cat}\n\n⏳ لا توجد محتويات مضافة في هذا القسم حالياً.",
                        chat_id=cid,
                        message_id=c.message.message_id,
                        reply_markup=m,
                    )
                else:
                    for r in rows:
                        m.add(
                            InlineKeyboardButton(
                                f"📖 {r['title']}",
                                callback_data=f"lec_{r['min_id']}",
                            )
                        )
                    m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
                    bot.edit_message_text(
                        f"📚 {sub} ➔ {cat}\nاختر المحاضرة:",
                        chat_id=cid,
                        message_id=c.message.message_id,
                        reply_markup=m,
                    )

            elif data.startswith("lec_") or data.startswith("attlec_"):
                item_id = int(data.split("_")[1])
                with db() as conn:
                    ref = conn.execute(
                        "SELECT semester, subject, category, title FROM content WHERE id = ?",
                        (item_id,),
                    ).fetchone()
                if not ref:
                    bot.answer_callback_query(c.id, "⚠️ لم يعد هذا المحتوى موجوداً.", show_alert=True)
                    return
                user_data.setdefault(cid, {})["semester"] = ref["semester"]
                user_data[cid]["subject"] = ref["subject"]
                user_data[cid]["category"] = ref["category"]
                user_data[cid]["current_lecture"] = ref["title"]
                m = InlineKeyboardMarkup()
                m.add(InlineKeyboardButton("📄 عرض المحتوى", callback_data="show_all"))
                m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
                bot.edit_message_text(
                    f"📚 المادة: {ref['subject']}\n📂 القسم: {ref['category']}\n📖 العنوان: {ref['title']}",
                    chat_id=cid,
                    message_id=c.message.message_id,
                    reply_markup=m,
                )

            elif data == "show_all":
                sem = user_data.get(cid, {}).get("semester", "")
                sub = user_data.get(cid, {}).get("subject", "")
                cat = user_data.get(cid, {}).get("category", "")
                lec = user_data.get(cid, {}).get("current_lecture", "")
                with db() as conn:
                    rows = conn.execute(
                        """
                        SELECT * FROM content
                        WHERE semester = ? AND subject = ? AND category = ? AND title = ?
                        ORDER BY id ASC
                        """,
                        (sem, sub, cat, lec),
                    ).fetchall()
                if not rows:
                    bot.send_message(cid, "⏳ لا توجد ملفات مرتبطة بهذا العنوان.")
                else:
                    for r in rows:
                        cap = (
                            f"🎓 {r['semester']}\n"
                            f"📚 {r['subject']}\n"
                            f"📖 {r['title']}\n"
                            f"📂 {r['category']}\n"
                            f"👨‍🏫 الدكتور: {r['doctor']}"
                        )
                        if r["notes"] and r["notes"].strip() not in ["لا يوجد", "-", ""]:
                            cap += f"\n📝 ملاحظات: {r['notes']}"
                        send_stored_item(
                            cid,
                            r["content_type"],
                            r["file_id"],
                            r["text_content"],
                            caption=cap,
                        )

            # --- أزرار الإدارة فقط ---
            elif uid != ADMIN_ID:
                bot.an