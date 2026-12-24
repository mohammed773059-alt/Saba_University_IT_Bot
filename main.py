# --- الجزء 1 ---
import os
import sqlite3
import threading
import logging
import time
from datetime import datetime
import telebot
from flask import Flask
from telebot.types import (
    ReplyKeyboardMarkup, KeyboardButton,
    InlineKeyboardMarkup, InlineKeyboardButton,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)
app = Flask(__name__)

@app.route("/")
def home():
    return "Saba University IT Bot is running online!"

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
try:
    ADMIN_ID = int(os.getenv("ADMIN_USER_ID", "0").strip() or "0")
except ValueError:
    logger.error("ADMIN_USER_ID must be a numeric ID.")
    ADMIN_ID = 0

bot = telebot.TeleBot(TOKEN) if TOKEN else None
DB_FILE = "library.db"
SEMESTERS = ["الفصل الدراسي الأول", "الفصل الدراسي الثاني"]
CATEGORIES = ["المحاضرات", "شروحات فيديو", "التكاليف", "ملفات PDF", "الملحقات"]
ATT_CAT_IDX = CATEGORIES.index("الملحقات")
CANCEL_BTN = "❌ إلغاء والرجوع"
HOME_ITEMS = [
    "📚 المواد التعليمية", "📎 الملحقات", "📅 الجدول الدراسي",
    "❓ طرح السؤال", "💬 متابعة السؤال", "🔔 التذكيرات", "👨‍💻 مطور البوت",
]
ADMIN_ITEMS = [
    "➕ إضافة محتوى", "🗑️ حذف محتوى", "📚 إضافة مادة جديدة",
    "✏️ تعديل مادة", "❌ حذف مادة", "📅 تحديث الجدول",
    "🔔 إرسال تذكير", "💬 أسئلة الطلاب", "📊 المشتركين والإحصائيات",
    "🏠 القائمة الرئيسية",
]
user_states = {}
user_data = {}

def db():
    c = sqlite3.connect(DB_FILE, timeout=30, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c

# --- الجزء 2 ---
def init_db():
    with db() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS content (id INTEGER PRIMARY KEY AUTOINCREMENT, semester TEXT, subject TEXT, category TEXT, doctor TEXT, title TEXT, notes TEXT, content_type TEXT, file_id TEXT, text_content TEXT)")
        conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, content_type TEXT, file_id TEXT, text_content TEXT)")
        conn.execute("CREATE TABLE IF NOT EXISTS questions (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, username TEXT, question TEXT, answer TEXT, status TEXT DEFAULT 'قيد المراجعة')")
        conn.execute("CREATE TABLE IF NOT EXISTS reminders (id INTEGER PRIMARY KEY AUTOINCREMENT, reminder TEXT, date_str TEXT)")
        conn.execute("CREATE TABLE IF NOT EXISTS custom_subjects (id INTEGER PRIMARY KEY AUTOINCREMENT, semester TEXT, name TEXT)")
        conn.execute("CREATE TABLE IF NOT EXISTS user_preferences (user_id INTEGER PRIMARY KEY, semester TEXT)")
        conn.execute("CREATE TABLE IF NOT EXISTS users (user_id INTEGER PRIMARY KEY, full_name TEXT DEFAULT '', username TEXT DEFAULT '', joined_at TEXT DEFAULT '')")
        conn.execute("CREATE TABLE IF NOT EXISTS reminder_reads (reminder_id INTEGER, user_id INTEGER, full_name TEXT, username TEXT, read_at TEXT, PRIMARY KEY (reminder_id, user_id))")
        for col_sql in [
            "ALTER TABLE users ADD COLUMN full_name TEXT DEFAULT ''",
            "ALTER TABLE users ADD COLUMN username TEXT DEFAULT ''",
            "ALTER TABLE users ADD COLUMN joined_at TEXT DEFAULT ''",
        ]:
            try:
                conn.execute(col_sql)
            except Exception:
                pass

def init_default_subjects():
    default_subs = {
        "الفصل الدراسي الأول": [
            "مهارة اللغة العربية", "مهارة اللغة الإنجليزية", "التفاضل والتكامل",
            "الفيزياء العامة وحوسبة", "مقدمة في الحوسبة", "مهارات الحاسوب",
        ],
        "الفصل الدراسي الثاني": [
            "مهارة اللغة العربية 102", "مهارة اللغة الإنجليزية 102", "البرمجة وحل المسائل",
            "الرياضيات المتقطعة", "المنطق الرقمي وتنظيم الحاسوب", "مهارات عامة",
        ],
    }
    with db() as conn:
        for sem, subs in default_subs.items():
            if conn.execute("SELECT COUNT(*) FROM custom_subjects WHERE semester = ?", (sem,)).fetchone()[0] == 0:
                for s in subs:
                    conn.execute("INSERT INTO custom_subjects (semester, name) VALUES (?, ?)", (sem, s))

init_db()
init_default_subjects()

# --- الجزء 3 ---
def register_user(user):
    if not user:
        return
    try:
        full_name = " ".join(filter(None, [user.first_name, user.last_name])).strip() or "مستخدم"
        uname = f"@{user.username}" if user.username else ""
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        with db() as conn:
            if conn.execute("SELECT 1 FROM users WHERE user_id = ?", (user.id,)).fetchone():
                conn.execute("UPDATE users SET full_name = ?, username = ? WHERE user_id = ?", (full_name, uname, user.id))
            else:
                conn.execute("INSERT INTO users (user_id, full_name, username, joined_at) VALUES (?, ?, ?, ?)", (user.id, full_name, uname, now_str))
    except Exception as e:
        logger.error(f"register_user error: {e}")

def get_user_semester(user_id):
    try:
        with db() as conn:
            row = conn.execute("SELECT semester FROM user_preferences WHERE user_id = ?", (user_id,)).fetchone()
            return row["semester"] if row else None
    except Exception:
        return None

def set_user_semester(user_id, semester):
    with db() as conn:
        conn.execute("INSERT OR REPLACE INTO user_preferences (user_id, semester) VALUES (?, ?)", (user_id, semester))

def get_subjects_by_sem(semester):
    try:
        with db() as conn:
            rows = conn.execute("SELECT name FROM custom_subjects WHERE semester = ? ORDER BY id ASC", (semester,)).fetchall()
            return list(dict.fromkeys(r["name"] for r in rows))
    except Exception:
        return []

def kb(items, cols=2):
    m = ReplyKeyboardMarkup(resize_keyboard=True, row_width=cols)
    for i in range(0, len(items), cols):
        m.row(*[KeyboardButton(x) for x in items[i:i + cols]])
    return m

CANCEL_KB = kb([CANCEL_BTN], cols=1)

def safe_edit(cid, mid, text, markup=None):
    try:
        bot.edit_message_text(text, chat_id=cid, message_id=mid, reply_markup=markup)
    except Exception as e:
        if "message is not modified" not in str(e).lower():
            bot.send_message(cid, text, reply_markup=markup)

# --- الجزء 4 ---
def extract_media(m):
    if m.document: return "document", m.document.file_id, m.caption or ""
    if m.photo: return "photo", m.photo[-1].file_id, m.caption or ""
    if m.video: return "video", m.video.file_id, m.caption or ""
    if m.audio: return "audio", m.audio.file_id, m.caption or ""
    if m.voice: return "voice", m.voice.file_id, m.caption or ""
    if m.text: return "text", "", m.text.strip()
    return None, "", ""

def send_stored_item(chat_id, content_type, file_id, text_content, caption=""):
    if content_type == "text":
        bot.send_message(chat_id, f"{caption}\n\n{text_content}".strip() if caption else text_content)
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

def send_admin_home(chat_id):
    user_states[chat_id] = "admin_menu"
    user_data.pop(chat_id, None)
    if bot:
        bot.send_message(chat_id, "🔐 لوحة الإدارة — اختر العملية المطلوبة:", reply_markup=kb(ADMIN_ITEMS))

def send_semesters_inline(chat_id, title, prefix, edit_msg_id=None):
    m = InlineKeyboardMarkup()
    for i, s in enumerate(SEMESTERS):
        m.add(InlineKeyboardButton(f"🎓 {s}", callback_data=f"{prefix}{i}"))
    m.add(InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home"))
    if edit_msg_id:
        safe_edit(chat_id, edit_msg_id, title, m)
    else:
        bot.send_message(chat_id, title, reply_markup=m)

# --- الجزء 5 ---
def show_subjects_for_user(chat_id, user_id, attachments_only=False, edit_msg_id=None):
    sem = get_user_semester(user_id)
    flag = 1 if attachments_only else 0
    if not sem:
        m = InlineKeyboardMarkup()
        for i, s in enumerate(SEMESTERS):
            m.add(InlineKeyboardButton(f"🎓 {s}", callback_data=f"setsem_{i}_{flag}"))
        m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
        txt = "👋 أهلاً بك! يرجى اختيار فصلك الدراسي (يمكنك تغييره لاحقاً في أي وقت):"
        safe_edit(chat_id, edit_msg_id, txt, m) if edit_msg_id else bot.send_message(chat_id, txt, reply_markup=m)
        return
    subs = get_subjects_by_sem(sem)
    m = InlineKeyboardMarkup()
    if not subs:
        m.add(
            InlineKeyboardButton("🔄 تغيير الفصل الدراسي", callback_data=f"change_sem_{flag}"),
            InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"),
        )
        txt = f"📚 {sem}\n\n⏳ لا توجد مواد دراسية مضافة في هذا الفصل حالياً."
    else:
        sem_idx = SEMESTERS.index(sem) if sem in SEMESTERS else 0
        p = "submat_" if attachments_only else "sub_"
        for i, s in enumerate(subs):
            m.add(InlineKeyboardButton(f"📖 {s}", callback_data=f"{p}{sem_idx}_{i}"))
        m.add(
            InlineKeyboardButton("🔄 تغيير الفصل", callback_data=f"change_sem_{flag}"),
            InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"),
        )
        txt = f"📎 ملحقات مواد ({sem}):\nاختر المادة:" if attachments_only else f"📚 مواد ({sem}):\nاختر المادة التعليمية:"
    safe_edit(chat_id, edit_msg_id, txt, m) if edit_msg_id else bot.send_message(chat_id, txt, reply_markup=m)

def show_subject_categories(cid, mid, sem_idx, sub_idx):
    sem = SEMESTERS[sem_idx]
    subs = get_subjects_by_sem(sem)
    if sub_idx >= len(subs):
        return False
    sub = subs[sub_idx]
    m = InlineKeyboardMarkup()
    for idx, cat in enumerate(CATEGORIES):
        icon = "📎" if idx == ATT_CAT_IDX else "📂"
        m.add(InlineKeyboardButton(f"{icon} {cat}", callback_data=f"cat_{sem_idx}_{sub_idx}_{idx}_0"))
    m.add(
        InlineKeyboardButton("🔙 رجوع للمواد", callback_data="back_subs_0"),
        InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"),
    )
    safe_edit(cid, mid, f"📚 {sub} ({sem})\nاختر القسم:", m)
    return True

# --- الجزء 6 ---
def show_category_items(cid, mid, sem_idx, sub_idx, cat_idx, from_att):
    sem = SEMESTERS[sem_idx]
    subs = get_subjects_by_sem(sem)
    if sub_idx >= len(subs):
        return False
    sub = subs[sub_idx]
    cat = CATEGORIES[cat_idx]
    with db() as conn:
        rows = conn.execute(
            "SELECT MIN(id) AS min_id, title FROM content WHERE semester = ? AND subject = ? AND category = ? GROUP BY title ORDER BY min_id ASC",
            (sem, sub, cat),
        ).fetchall()
    m = InlineKeyboardMarkup()
    if not rows:
        txt = f"📚 {sub} ➔ {cat}\n\n⏳ لا توجد محتويات مضافة في هذا القسم حالياً."
    else:
        icon = "📎" if cat_idx == ATT_CAT_IDX else "📖"
        for r in rows:
            m.add(InlineKeyboardButton(f"{icon} {r['title']}", callback_data=f"lec_{r['min_id']}_{sem_idx}_{sub_idx}_{cat_idx}_{from_att}"))
        txt = f"📚 {sub} ➔ {cat}\nاختر العنوان المطلوب:"
    back_label = "🔙 رجوع للمواد" if from_att == 1 else "🔙 رجوع للأقسام"
    back_cb = "back_subs_1" if from_att == 1 else f"sub_{sem_idx}_{sub_idx}"
    m.add(InlineKeyboardButton(back_label, callback_data=back_cb), InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
    safe_edit(cid, mid, txt, m)
    return True

def show_lecture_preview(cid, mid, item_id, sem_idx, sub_idx, cat_idx, from_att):
    with db() as conn:
        ref = conn.execute("SELECT semester, subject, category, title FROM content WHERE id = ?", (item_id,)).fetchone()
    if not ref:
        return False
    m = InlineKeyboardMarkup()
    m.add(InlineKeyboardButton("📄 عرض المحتوى", callback_data=f"show_{item_id}_{sem_idx}_{sub_idx}_{cat_idx}_{from_att}"))
    m.add(
        InlineKeyboardButton("🔙 رجوع للقائمة", callback_data=f"cat_{sem_idx}_{sub_idx}_{cat_idx}_{from_att}"),
        InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"),
    )
    txt = f"📚 المادة: {ref['subject']}\n📂 القسم: {ref['category']}\n📖 العنوان: {ref['title']}"
    safe_edit(cid, mid, txt, m)
    return True

# --- الجزء 7 ---
def send_lecture_files(cid, item_id, sem_idx, sub_idx, cat_idx, from_att):
    with db() as conn:
        ref = conn.execute("SELECT semester, subject, category, title FROM content WHERE id = ?", (item_id,)).fetchone()
        if not ref:
            return False
        rows = conn.execute(
            "SELECT * FROM content WHERE semester = ? AND subject = ? AND category = ? AND title = ? ORDER BY id ASC",
            (ref["semester"], ref["subject"], ref["category"], ref["title"]),
        ).fetchall()
    if not rows:
        bot.send_message(cid, "⏳ لا توجد ملفات مرتبطة بهذا العنوان.")
    else:
        for r in rows:
            cap = f"🎓 {r['semester']}\n📚 {r['subject']}\n📖 {r['title']}\n📂 {r['category']}\n👨‍🏫 الدكتور: {r['doctor']}"
            if r["notes"] and r["notes"].strip() not in ["لا يوجد", "-", ""]:
                cap += f"\n📝 ملاحظات: {r['notes']}"
            send_stored_item(cid, r["content_type"], r["file_id"], r["text_content"], caption=cap)
    m = InlineKeyboardMarkup()
    m.add(InlineKeyboardButton("🔙 رجوع للمحاضرات", callback_data=f"cat_{sem_idx}_{sub_idx}_{cat_idx}_{from_att}"))
    if from_att == 1:
        m.add(InlineKeyboardButton("🔙 رجوع للمواد", callback_data="back_subs_1"), InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
    else:
        m.add(InlineKeyboardButton("🔙 رجوع للأقسام", callback_data=f"sub_{sem_idx}_{sub_idx}"), InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
    bot.send_message(cid, "✅ تم عرض المحتوى بالكامل، يمكنك الرجوع أو التصفح من هنا:", reply_markup=m)
    return True

def show_admin_stats(cid, edit_msg_id=None):
    with db() as conn:
        u_cnt = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        c_cnt = conn.execute("SELECT COUNT(*) FROM content").fetchone()[0]
        q_all = conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0]
        q_wait = conn.execute("SELECT COUNT(*) FROM questions WHERE status != 'تم الرد'").fetchone()[0]
        r_cnt = conn.execute("SELECT COUNT(*) FROM reminders").fetchone()[0]
    txt = (
        "📊 إحصائيات البوت الحالية:\n\n"
        f"👥 عدد المشتركين: {u_cnt}\n"
        f"📚 إجمالي المحتويات المرفوعة: {c_cnt}\n"
        f"❓ أسئلة الطلاب: {q_all} (قيد الانتظار: {q_wait})\n"
        f"🔔 التذكيرات المرسلة: {r_cnt}"
    )
    m = InlineKeyboardMarkup()
    m.add(InlineKeyboardButton("👥 عرض قائمة المشتركين", callback_data="adm_users_0"))
    m.add(InlineKeyboardButton("👁️ من قرأ التذكيرات", callback_data="adm_rem_list"))
    m.add(InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home"))
    safe_edit(cid, edit_msg_id, txt, m) if edit_msg_id else bot.send_message(cid, txt, reply_markup=m)

# --- الجزء 8 ---
def show_users_page(cid, mid, page):
    per_page = 20
    offset = page * per_page
    with db() as conn:
        total = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        rows = conn.execute("SELECT * FROM users ORDER BY joined_at DESC LIMIT ? OFFSET ?", (per_page, offset)).fetchall()
    if not rows:
        txt = "👥 لا يوجد مشتركين مسجلين حتى الآن."
    else:
        lines = [f"👥 قائمة المشتركين (الإجمالي: {total}) — صفحة {page + 1}:\n"]
        for i, r in enumerate(rows, start=offset + 1):
            uname = f" | {r['username']}" if r["username"] else ""
            jdate = f" | {r['joined_at']}" if r["joined_at"] else ""
            lines.append(f"{i}. {r['full_name'] or 'مستخدم'}{uname} (ID: {r['user_id']}){jdate}")
        txt = "\n".join(lines)
    m = InlineKeyboardMarkup()
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("➡️ السابق", callback_data=f"adm_users_{page - 1}"))
    if offset + per_page < total:
        nav.append(InlineKeyboardButton("⬅️ التالي", callback_data=f"adm_users_{page + 1}"))
    if nav:
        m.row(*nav)
    m.add(InlineKeyboardButton("🔙 رجوع للإحصائيات", callback_data="adm_stats"), InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home"))
    safe_edit(cid, mid, txt, m)

def show_reminders_report_list(cid, mid):
    with db() as conn:
        rows = conn.execute("SELECT id, reminder, date_str FROM reminders ORDER BY id DESC LIMIT 10").fetchall()
    m = InlineKeyboardMarkup()
    if not rows:
        txt = "🔔 لا توجد تذكيرات مرسلة حتى الآن."
    else:
        txt = "👁️ اختر التذكير لمعرفة من ضغط على (✅ تم الاطلاع):"
        for r in rows:
            short = r["reminder"][:28] + ("..." if len(r["reminder"]) > 28 else "")
            m.add(InlineKeyboardButton(f"🔔 #{r['id']} - {short}", callback_data=f"remreads_{r['id']}"))
    m.add(InlineKeyboardButton("🔙 رجوع للإحصائيات", callback_data="adm_stats"), InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home"))
    safe_edit(cid, mid, txt, m)

def show_reminder_readers(cid, mid, rem_id):
    with db() as conn:
        rem = conn.execute("SELECT reminder, date_str FROM reminders WHERE id = ?", (rem_id,)).fetchone()
        readers = conn.execute("SELECT full_name, username, user_id, read_at FROM reminder_reads WHERE reminder_id = ? ORDER BY read_at DESC", (rem_id,)).fetchall()
    if not rem:
        return False
    lines = [f"🔔 التذكير #{rem_id} ({rem['date_str']}):\n{rem['reminder'][:120]}\n", f"👁️ عدد من ضغط (تم الاطلاع): {len(readers)}\n"]
    for i, r in enumerate(readers[:30], start=1):
        uname = f" ({r['username']})" if r["username"] else ""
        lines.append(f"{i}. {r['full_name']}{uname} — {r['read_at']}")
    if len(readers) > 30:
        lines.append(f"... والمزيد ({len(readers) - 30} طالب)")
    m = InlineKeyboardMarkup()
    m.add(InlineKeyboardButton("🔄 تحديث القائمة", callback_data=f"remreads_{rem_id}"))
    m.add(InlineKeyboardButton("🔙 رجوع للتذكيرات", callback_data="adm_rem_list"), InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home"))
    safe_edit(cid, mid, "\n".join(lines), m)
    return True

# --- الجزء 9 ---
def start_cmd(m):
    register_user(m.from_user)
    send_home(m.chat.id)

def handle_admin_access(m):
    register_user(m.from_user)
    if ADMIN_ID != 0 and m.from_user.id == ADMIN_ID:
        send_admin_home(m.chat.id)
    else:
        bot.send_message(m.chat.id, "⚠️ تنبيه: هذه القائمة خاصة بإدارة البوت فقط، ولا يمكنك الوصول إليها.")

def handle_student_cb(c):
    cid, uid, mid, data = c.message.chat.id, c.from_user.id, c.message.message_id, c.data
    if data == "noop":
        bot.answer_callback_query(c.id, "✅ تم تسجيل اطلاعك مسبقاً.")
        return True, True
    if data == "go_home":
        bot.answer_callback_query(c.id)
        send_home(cid)
        return True, True
    if data.startswith("back_subs_"):
        show_subjects_for_user(cid, uid, attachments_only=(int(data.split("_")[2]) == 1), edit_msg_id=mid)
        return True, False
    if data.startswith("setsem_"):
        parts = data.split("_")
        chosen = SEMESTERS[int(parts[1])]
        from_att = int(parts[2])
        set_user_semester(uid, chosen)
        bot.answer_callback_query(c.id, f"✅ تم تحديد {chosen} بنجاح!")
        show_subjects_for_user(cid, uid, attachments_only=(from_att == 1), edit_msg_id=mid)
        return True, True
    if data.startswith("change_sem_"):
        from_att = int(data.split("_")[2])
        m = InlineKeyboardMarkup()
        for i, s in enumerate(SEMESTERS):
            m.add(InlineKeyboardButton(f"🎓 {s}", callback_data=f"setsem_{i}_{from_att}"))
        m.add(InlineKeyboardButton("🔙 رجوع للمواد", callback_data=f"back_subs_{from_att}"), InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
        safe_edit(cid, mid, "🔄 اختر الفصل الدراسي الجديد:", m)
        return True, False
    if data.startswith("sub_"):
        p = data.split("_")
        if not show_subject_categories(cid, mid, int(p[1]), int(p[2])):
            bot.answer_callback_query(c.id, "⚠️ المادة غير موجودة.", show_alert=True)
            return True, True
        return True, False
    if data.startswith("submat_"):
        p = data.split("_")
        if not show_category_items(cid, mid, int(p[1]), int(p[2]), ATT_CAT_IDX, 1):
            bot.answer_callback_query(c.id, "⚠️ المادة غير موجودة.", show_alert=True)
            return True, True
        return True, False
    if data.startswith("cat_"):
        p = data.split("_")
        show_category_items(cid, mid, int(p[1]), int(p[2]), int(p[3]), int(p[4]))
        return True, False
    if data.startswith("lec_"):
        p = data.split("_")
        if not show_lecture_preview(cid, mid, int(p[1]), int(p[2]), int(p[3]), int(p[4]), int(p[5])):
            bot.answer_callback_query(c.id, "⚠️ لم يعد هذا المحتوى موجوداً.", show_alert=True)
            return True, True
        return True, False
    if data.startswith("show_"):
        p = data.split("_")
        bot.answer_callback_query(c.id, "⏳ جارٍ إرسال المحتوى...")
        send_lecture_files(cid, int(p[1]), int(p[2]), int(p[3]), int(p[4]), int(p[5]))
        return True, True
    if data.startswith("readrem_"):
        rem_id = int(data.split("_")[1])
        u = c.from_user
        fn = " ".join(filter(None, [u.first_name, u.last_name])).strip() or "مستخدم"
        un = f"@{u.username}" if u.username else ""
        with db() as conn:
            conn.execute("INSERT OR IGNORE INTO reminder_reads (reminder_id, user_id, full_name, username, read_at) VALUES (?, ?, ?, ?, ?)", (rem_id, uid, fn, un, datetime.now().strftime("%Y-%m-%d %H:%M")))
        try:
            bot.edit_message_reply_markup(chat_id=cid, message_id=mid, reply_markup=InlineKeyboardMarkup().add(InlineKeyboardButton("✅ تم الاطلاع بنجاح", callback_data="noop")))
        except Exception:
            pass
        bot.answer_callback_query(c.id, "✅ تم تسجيل اطلاعك على التذكير، شكراً لك!")
        return True, True
    return False, False

# --- الجزء 10 ---
def handle_admin_cb_part1(c):
    cid, mid, data = c.message.chat.id, c.message.message_id, c.data
    if data == "admin_home":
        bot.answer_callback_query(c.id)
        send_admin_home(cid)
        return True, True
    if data == "adm_back_addc":
        send_semesters_inline(cid, "➕ اختر الفصل الدراسي لإضافة المحتوى:", "admin_sem_", edit_msg_id=mid)
        return True, False
    if data == "adm_back_delc":
        send_semesters_inline(cid, "🗑️ اختر الفصل الدراسي لحذف محتوى منه:", "delc_sem_", edit_msg_id=mid)
        return True, False
    if data == "adm_back_editsub":
        send_semesters_inline(cid, "✏️ اختر الفصل الدراسي لتعديل مادة فيه:", "editsub_sem_", edit_msg_id=mid)
        return True, False
    if data == "adm_back_delsub":
        send_semesters_inline(cid, "❌ اختر الفصل الدراسي لحذف مادة منه:", "delsub_sem_", edit_msg_id=mid)
        return True, False
    if data.startswith("admin_sem_"):
        sem_idx = int(data.split("_")[2])
        sem, subs, m = SEMESTERS[sem_idx], get_subjects_by_sem(SEMESTERS[sem_idx]), InlineKeyboardMarkup()
        for i, s in enumerate(subs):
            m.add(InlineKeyboardButton(s, callback_data=f"admin_sub_{sem_idx}_{i}"))
        m.add(InlineKeyboardButton("🔙 رجوع للفصول", callback_data="adm_back_addc"), InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home"))
        txt = f"➕ إضافة محتوى في ({sem})\nاختر المادة:" if subs else f"⏳ لا توجد مواد في ({sem}). أضف مادة أولاً."
        safe_edit(cid, mid, txt, m)
        return True, False
    if data.startswith("admin_sub_"):
        p = data.split("_")
        sem_idx, sub_idx = int(p[2]), int(p[3])
        sem, sub = SEMESTERS[sem_idx], get_subjects_by_sem(SEMESTERS[sem_idx])[sub_idx]
        m = InlineKeyboardMarkup()
        for idx, cat in enumerate(CATEGORIES):
            m.add(InlineKeyboardButton(cat, callback_data=f"admin_cat_{sem_idx}_{sub_idx}_{idx}"))
        m.add(InlineKeyboardButton("🔙 رجوع للمواد", callback_data=f"admin_sem_{sem_idx}"), InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home"))
        safe_edit(cid, mid, f"➕ المادة: {sub} ({sem})\nاختر القسم:", m)
        return True, False
    if data.startswith("admin_cat_"):
        p = data.split("_")
        sem = SEMESTERS[int(p[2])]
        sub = get_subjects_by_sem(sem)[int(p[3])]
        cat = CATEGORIES[int(p[4])]
        user_data[cid] = {"semester": sem, "subject": sub, "category": cat}
        user_states[cid] = "admin_add_doc"
        bot.send_message(cid, f"📚 الفصل: {sem}\n📖 المادة: {sub}\n📂 القسم: {cat}\n\n👨‍🏫 اكتب اسم الدكتور (أو أرسل: لا يوجد):", reply_markup=CANCEL_KB)
        return True, False
    if data.startswith("addsub_sem_"):
        sem = SEMESTERS[int(data.split("_")[2])]
        user_data[cid] = {"new_sub_sem": sem}
        user_states[cid] = "admin_save_new_subject"
        bot.send_message(cid, f"📚 أرسل اسم المادة الجديدة لإضافتها إلى ({sem}):", reply_markup=CANCEL_KB)
        return True, False
    return False, False
# --- الجزء 11 ---
def handle_admin_cb_part2(c):
    cid, mid, data = c.message.chat.id, c.message.message_id, c.data
    if data.startswith("editsub_sem_"):
        sem_idx = int(data.split("_")[2])
        sem, subs, m = SEMESTERS[sem_idx], get_subjects_by_sem(SEMESTERS[sem_idx]), InlineKeyboardMarkup()
        for i, s in enumerate(subs):
            m.add(InlineKeyboardButton(f"✏️ {s}", callback_data=f"doeditsub_{sem_idx}_{i}"))
        m.add(InlineKeyboardButton("🔙 رجوع للفصول", callback_data="adm_back_editsub"), InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home"))
        safe_edit(cid, mid, f"✏️ اختر المادة المراد تعديلها في ({sem}):" if subs else f"⏳ لا توجد مواد في ({sem}).", m)
        return True, False
    if data.startswith("doeditsub_"):
        p = data.split("_")
        sem = SEMESTERS[int(p[1])]
        old_sub = get_subjects_by_sem(sem)[int(p[2])]
        user_data[cid] = {"edit_old_name": old_sub, "edit_sem": sem}
        user_states[cid] = "admin_save_edit_subject"
        bot.send_message(cid, f"✏️ المادة الحالية: {old_sub}\n\nأرسل الاسم الجديد للمادة الآن:", reply_markup=CANCEL_KB)
        return True, False
    if data.startswith("delsub_sem_"):
        sem_idx = int(data.split("_")[2])
        sem, subs, m = SEMESTERS[sem_idx], get_subjects_by_sem(SEMESTERS[sem_idx]), InlineKeyboardMarkup()
        for i, s in enumerate(subs):
            m.add(InlineKeyboardButton(f"❌ {s}", callback_data=f"dodelsub_{sem_idx}_{i}"))
        m.add(InlineKeyboardButton("🔙 رجوع للفصول", callback_data="adm_back_delsub"), InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home"))
        safe_edit(cid, mid, f"❌ اختر المادة المراد حذفها نهائياً من ({sem}):" if subs else f"⏳ لا توجد مواد في ({sem}).", m)
        return True, False
    if data.startswith("dodelsub_"):
        p = data.split("_")
        sem_idx, sem = int(p[1]), SEMESTERS[int(p[1])]
        target = get_subjects_by_sem(sem)[int(p[2])]
        with db() as conn:
            conn.execute("DELETE FROM custom_subjects WHERE semester = ? AND name = ?", (sem, target))
            conn.execute("DELETE FROM content WHERE semester = ? AND subject = ?", (sem, target))
        bot.answer_callback_query(c.id, f"✅ تم حذف مادة {target} بنجاح!", show_alert=True)
        m = InlineKeyboardMarkup().add(InlineKeyboardButton("🔙 رجوع للمواد", callback_data=f"delsub_sem_{sem_idx}"), InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home"))
        safe_edit(cid, mid, f"✅ تم حذف المادة ({target}) وكل محتوياتها بنجاح.", m)
        return True, True
    if data.startswith("delc_sem_"):
        sem_idx = int(data.split("_")[2])
        sem, subs, m = SEMESTERS[sem_idx], get_subjects_by_sem(SEMESTERS[sem_idx]), InlineKeyboardMarkup()
        for i, s in enumerate(subs):
            m.add(InlineKeyboardButton(s, callback_data=f"delc_sub_{sem_idx}_{i}"))
        m.add(InlineKeyboardButton("🔙 رجوع للفصول", callback_data="adm_back_delc"), InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home"))
        safe_edit(cid, mid, f"🗑️ حذف محتوى من ({sem})\nاختر المادة:" if subs else f"⏳ لا توجد مواد في ({sem}).", m)
        return True, False
    if data.startswith("delc_sub_"):
        p = data.split("_")
        sem_idx, sub_idx = int(p[2]), int(p[3])
        sub = get_subjects_by_sem(SEMESTERS[sem_idx])[sub_idx]
        m = InlineKeyboardMarkup()
        for idx, cat in enumerate(CATEGORIES):
            m.add(InlineKeyboardButton(cat, callback_data=f"delc_cat_{sem_idx}_{sub_idx}_{idx}"))
        m.add(InlineKeyboardButton("🔙 رجوع للمواد", callback_data=f"delc_sem_{sem_idx}"), InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home"))
        safe_edit(cid, mid, f"🗑️ حذف محتوى من مادة: {sub}\nاختر القسم:", m)
        return True, False
    if data.startswith("delc_cat_"):
        p = data.split("_")
        sem_idx, sub_idx, cat_idx = int(p[2]), int(p[3]), int(p[4])
        sem, sub, cat = SEMESTERS[sem_idx], get_subjects_by_sem(SEMESTERS[sem_idx])[sub_idx], CATEGORIES[cat_idx]
        with db() as conn:
            rows = conn.execute("SELECT id, title FROM content WHERE semester = ? AND subject = ? AND category = ?", (sem, sub, cat)).fetchall()
        m = InlineKeyboardMarkup()
        for r in rows:
            m.add(InlineKeyboardButton(f"❌ حذف: {r['title']} (#{r['id']})", callback_data=f"delfinal_{r['id']}_{sem_idx}_{sub_idx}_{cat_idx}"))
        m.add(InlineKeyboardButton("🔙 رجوع للأقسام", callback_data=f"delc_sub_{sem_idx}_{sub_idx}"), InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home"))
        safe_edit(cid, mid, f"🗑️ اختر المحتوى المراد حذفه من ({sub} ➔ {cat}):" if rows else f"⏳ لا توجد محتويات في ({sub} ➔ {cat}).", m)
        return True, False
    return False, False

# --- الجزء 12 ---
def handle_admin_cb_part3(c):
    cid, mid, data = c.message.chat.id, c.message.message_id, c.data
    if data.startswith("delfinal_"):
        p = data.split("_")
        with db() as conn:
            conn.execute("DELETE FROM content WHERE id = ?", (int(p[1]),))
        bot.answer_callback_query(c.id, "✅ تم الحذف بنجاح!", show_alert=True)
        m = InlineKeyboardMarkup().add(
            InlineKeyboardButton("🔙 رجوع لقائمة الحذف", callback_data=f"delc_cat_{p[2]}_{p[3]}_{p[4]}"),
            InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home"),
        )
        safe_edit(cid, mid, "✅ تم حذف المحتوى المحدد بنجاح.", m)
        return True, True
    if data.startswith("replyq_"):
        qid = int(data.split("_")[1])
        user_states[cid] = f"replying_q_{qid}"
        bot.send_message(cid, f"💬 اكتب إجابتك للسؤال رقم ({qid}) الآن مباشرة في رسالة:", reply_markup=CANCEL_KB)
        return True, False
    if data == "adm_stats":
        show_admin_stats(cid, edit_msg_id=mid)
        return True, False
    if data.startswith("adm_users_"):
        show_users_page(cid, mid, int(data.split("_")[2]))
        return True, False
    if data == "adm_rem_list":
        show_reminders_report_list(cid, mid)
        return True, False
    if data.startswith("remreads_"):
        if not show_reminder_readers(cid, mid, int(data.split("_")[1])):
            bot.answer_callback_query(c.id, "⚠️ لم يتم العثور على التذكير.", show_alert=True)
            return True, True
        return True, False
    return False, False

def handle_callback(c):
    register_user(c.from_user)
    answered = False
    try:
        handled, answered = handle_student_cb(c)
        if not handled:
            if c.from_user.id != ADMIN_ID:
                bot.answer_callback_query(c.id, "⚠️ هذا الإجراء مخصص للأدمن فقط.", show_alert=True)
                answered = True
            else:
                for fn in (handle_admin_cb_part1, handle_admin_cb_part2, handle_admin_cb_part3):
                    handled, answered = fn(c)
                    if handled:
                        break
        if not answered:
            bot.answer_callback_query(c.id)
    except Exception as e:
        logger.error(f"Callback error ({c.data}): {e}")
        if not answered:
            try:
                bot.answer_callback_query(c.id)
            except Exception:
                pass

# --- الجزء 13 ---
def handle_admin_menu_btn(m, txt):
    cid = m.chat.id
    user_states[cid] = "admin_menu"
    user_data.pop(cid, None)
    if txt == "➕ إضافة محتوى": return send_semesters_inline(cid, "➕ اختر الفصل الدراسي لإضافة المحتوى:", "admin_sem_")
    if txt == "🗑️ حذف محتوى": return send_semesters_inline(cid, "🗑️ اختر الفصل الدراسي لحذف محتوى منه:", "delc_sem_")
    if txt == "📚 إضافة مادة جديدة": return send_semesters_inline(cid, "📚 اختر الفصل الدراسي لإضافة المادة الجديدة:", "addsub_sem_")
    if txt == "✏️ تعديل مادة": return send_semesters_inline(cid, "✏️ اختر الفصل الدراسي لتعديل مادة فيه:", "editsub_sem_")
    if txt == "❌ حذف مادة": return send_semesters_inline(cid, "❌ اختر الفصل الدراسي لحذف مادة منه:", "delsub_sem_")
    if txt == "📊 المشتركين والإحصائيات": return show_admin_stats(cid)
    if txt == "📅 تحديث الجدول":
        user_states[cid] = "admin_save_schedule"
        return bot.send_message(cid, "📅 أرسل الجدول الدراسي الجديد الآن (صورة، ملف PDF، أو نص):", reply_markup=CANCEL_KB)
    if txt == "🔔 إرسال تذكير":
        user_states[cid] = "admin_send_reminder"
        return bot.send_message(cid, "🔔 اكتب نص التذكير الذي تريد حفظه وإرساله لجميع المشتركين الآن:", reply_markup=CANCEL_KB)
    if txt == "💬 أسئلة الطلاب":
        with db() as conn:
            rows = conn.execute("SELECT * FROM questions ORDER BY id DESC LIMIT 15").fetchall()
        if not rows:
            return bot.send_message(cid, "📭 لا توجد أسئلة من الطلاب حالياً.")
        for r in rows:
            icon = "✅" if r["status"] == "تم الرد" else "⏳"
            msg = f"❓ سؤال رقم #{r['id']} ({icon} {r['status']})\n👤 الطالب: {r['username'] or r['user_id']}\n📝 السؤال:\n{r['question']}"
            if r["answer"]: msg += f"\n\n💬 الرد:\n{r['answer']}"
            mk = InlineKeyboardMarkup().add(InlineKeyboardButton(f"💬 الرد على السؤال #{r['id']}", callback_data=f"replyq_{r['id']}"))
            bot.send_message(cid, msg, reply_markup=mk)

def handle_home_menu_btn(m, txt):
    cid, uid = m.chat.id, m.from_user.id
    user_states.pop(cid, None)
    user_data.pop(cid, None)
    if txt == "📚 المواد التعليمية": return show_subjects_for_user(cid, uid, attachments_only=False)
    if txt == "📎 الملحقات": return show_subjects_for_user(cid, uid, attachments_only=True)
    if txt == "📅 الجدول الدراسي":
        with db() as conn: row = conn.execute("SELECT * FROM settings WHERE key = 'schedule'").fetchone()
        if not row: return bot.send_message(cid, "📅 لم يتم رفع الجدول الدراسي بعد.")
        return send_stored_item(cid, row["content_type"], row["file_id"], row["text_content"], caption="📅 الجدول الدراسي — قسم تكنولوجيا المعلومات (IT) موازي")
    if txt == "❓ طرح السؤال":
        user_states[cid] = "ask_q"
        return bot.send_message(cid, "❓ اكتب سؤالك الآن وسيتم إرساله لإدارة البوت، ويمكنك متابعة الرد من زر (💬 متابعة السؤال):", reply_markup=CANCEL_KB)
    if txt == "💬 متابعة السؤال":
        with db() as conn: rows = conn.execute("SELECT * FROM questions WHERE user_id = ? ORDER BY id DESC LIMIT 10", (uid,)).fetchall()
        if not rows: return bot.send_message(cid, "📭 لم تقم بطرح أي أسئلة حتى الآن.")
        parts = ["💬 سجل أسئلتك الأخيرة:\n"] + [f"🔹 سؤال #{r['id']} ({'✅' if r['status']=='تم الرد' else '⏳'} {r['status']})\n❓ سؤالك: {r['question']}\n💡 الرد: {r['answer'] or 'لم يتم الرد بعد'}\n━━━━━━━━━━━━" for r in rows]
        return bot.send_message(cid, "\n".join(parts))
    if txt == "🔔 التذكيرات":
        with db() as conn: rows = conn.execute("SELECT * FROM reminders ORDER BY id DESC LIMIT 10").fetchall()
        if not rows: return bot.send_message(cid, "🔔 لا توجد تذكيرات مضافة حالياً.")
        parts = ["🔔 آخر التذكيرات والإعلانات:\n"] + [f"📌 {r['reminder']}\n🕒 {r['date_str']}\n━━━━━━━━━━━━" for r in rows]
        return bot.send_message(cid, "\n".join(parts))
    if txt == "👨‍💻 مطور البوت":
        return bot.send_message(cid, "👨‍💻 مطور البوت:\nم/ محمد الظاهر\n\n🎓 جامعة إقليم سبأ — كلية تكنولوجيا المعلومات\n💻 قسم تكنولوجيا المعلومات (IT) — المستوى الأول (النظام الموازي)\n\nتم تطوير هذا البوت لخدمة طلاب الدفعة وتسهيل الوصول للمحاضرات والملخصات والملحقات الدراسية.")

# --- الجزء 14 ---
def handle_states_part1(m, st, txt):
    cid, uid = m.chat.id, m.from_user.id
    if st.startswith("replying_q_") and uid == ADMIN_ID:
        if not txt: return bot.send_message(cid, "⚠️ يرجى إرسال الرد كنص.", reply_markup=CANCEL_KB) or True
        qid = int(st.replace("replying_q_", ""))
        with db() as conn:
            row = conn.execute("SELECT user_id, question FROM questions WHERE id = ?", (qid,)).fetchone()
            if row: conn.execute("UPDATE questions SET answer = ?, status = 'تم الرد' WHERE id = ?", (txt, qid))
        user_states[cid] = "admin_menu"
        if row:
            try: bot.send_message(row["user_id"], f"📩 تم الرد على سؤالك رقم (#{qid}):\n\n❓ سؤالك: {row['question']}\n💬 الإجابة:\n{txt}")
            except Exception as e: logger.error(e)
            bot.send_message(cid, f"✅ تم حفظ الإجابة وإرسالها للطالب للسؤال رقم (#{qid}).", reply_markup=kb(ADMIN_ITEMS))
        else:
            bot.send_message(cid, "⚠️ لم يتم العثور على السؤال.", reply_markup=kb(ADMIN_ITEMS))
        return True
    if st == "ask_q":
        if not txt: return bot.send_message(cid, "⚠️ يرجى كتابة سؤالك كنص.", reply_markup=CANCEL_KB) or True
        uname = f"@{m.from_user.username}" if m.from_user.username else (m.from_user.first_name or str(uid))
        with db() as conn: qid = conn.execute("INSERT INTO questions (user_id, username, question) VALUES (?, ?, ?)", (uid, uname, txt)).lastrowid
        user_states.pop(cid, None)
        bot.send_message(cid, f"✅ تم استلام سؤالك بنجاح (رقم #{qid}).\nسيتم الرد عليك قريباً.", reply_markup=kb(HOME_ITEMS))
        if ADMIN_ID:
            try:
                mk = InlineKeyboardMarkup().add(InlineKeyboardButton(f"💬 الرد على السؤال #{qid}", callback_data=f"replyq_{qid}"))
                bot.send_message(ADMIN_ID, f"📩 سؤال جديد رقم (#{qid})\n👤 من: {uname} (ID: {uid})\n\n📝 السؤال:\n{txt}", reply_markup=mk)
            except Exception as e: logger.error(e)
        return True
    if st == "admin_add_doc" and uid == ADMIN_ID:
        if not txt: return bot.send_message(cid, "⚠️ اكتب اسم الدكتور كنص (أو: لا يوجد).", reply_markup=CANCEL_KB) or True
        user_data.setdefault(cid, {})["doctor"] = txt
        user_states[cid] = "admin_add_title"
        bot.send_message(cid, "📖 اكتب عنوان المحاضرة أو الملف الآن:", reply_markup=CANCEL_KB)
        return True
    if st == "admin_add_title" and uid == ADMIN_ID:
        if not txt: return bot.send_message(cid, "⚠️ اكتب العنوان كنص.", reply_markup=CANCEL_KB) or True
        user_data.setdefault(cid, {})["title"] = txt
        user_states[cid] = "admin_add_notes"
        bot.send_message(cid, "📝 اكتب أي ملاحظات إضافية (أو أرسل: لا يوجد):", reply_markup=CANCEL_KB)
        return True
    if st == "admin_add_notes" and uid == ADMIN_ID:
        if not txt: return bot.send_message(cid, "⚠️ اكتب الملاحظات كنص (أو: لا يوجد).", reply_markup=CANCEL_KB) or True
        user_data.setdefault(cid, {})["notes"] = txt
        user_states[cid] = "admin_add_file"
        bot.send_message(cid, "📎 أرسل الآن المحتوى (ملف PDF، صورة، فيديو، صوت، أو رسالة نصية/رابط):", reply_markup=CANCEL_KB)
        return True
    if st == "admin_add_file" and uid == ADMIN_ID:
        ctype, fid, tcontent = extract_media(m)
        if not ctype: return bot.send_message(cid, "⚠️ نوع الرسالة غير مدعوم.", reply_markup=CANCEL_KB) or True
        d = user_data.get(cid, {})
        with db() as conn:
            conn.execute("INSERT INTO content (semester, subject, category, doctor, title, notes, content_type, file_id, text_content) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (d.get("semester", ""), d.get("subject", ""), d.get("category", ""), d.get("doctor", "لا يوجد"), d.get("title", "بدون عنوان"), d.get("notes", "لا يوجد"), ctype, fid, tcontent))
        user_states[cid] = "admin_menu"
        user_data.pop(cid, None)
        bot.send_message(cid, "✅ تم حفظ المحتوى وإضافته للمكتبة بنجاح!", reply_markup=kb(ADMIN_ITEMS))
        return True
    return False

# --- الجزء 15 (الأخير) ---
def handle_states_part2(m, st, txt):
    cid, uid = m.chat.id, m.from_user.id
    if st == "admin_save_new_subject" and uid == ADMIN_ID:
        if not txt: return bot.send_message(cid, "⚠️ اكتب اسم المادة الجديدة كنص.", reply_markup=CANCEL_KB) or True
        sem = user_data.get(cid, {}).get("new_sub_sem", SEMESTERS[0])
        with db() as conn:
            if conn.execute("SELECT 1 FROM custom_subjects WHERE semester = ? AND name = ?", (sem, txt)).fetchone():
                bot.send_message(cid, f"⚠️ المادة ({txt}) موجودة مسبقاً في ({sem}).", reply_markup=kb(ADMIN_ITEMS))
            else:
                conn.execute("INSERT INTO custom_subjects (semester, name) VALUES (?, ?)", (sem, txt))
                bot.send_message(cid, f"✅ تم إضافة المادة ({txt}) إلى ({sem}) بنجاح.", reply_markup=kb(ADMIN_ITEMS))
        user_states[cid] = "admin_menu"
        user_data.pop(cid, None)
        return True
    if st == "admin_save_edit_subject" and uid == ADMIN_ID:
        if not txt: return bot.send_message(cid, "⚠️ اكتب الاسم الجديد للمادة كنص.", reply_markup=CANCEL_KB) or True
        old_n, sem = user_data.get(cid, {}).get("edit_old_name", ""), user_data.get(cid, {}).get("edit_sem", "")
        with db() as conn:
            conn.execute("UPDATE custom_subjects SET name = ? WHERE semester = ? AND name = ?", (txt, sem, old_n))
            conn.execute("UPDATE content SET subject = ? WHERE semester = ? AND subject = ?", (txt, sem, old_n))
        user_states[cid] = "admin_menu"
        user_data.pop(cid, None)
        bot.send_message(cid, f"✅ تم تعديل اسم المادة من ({old_n}) إلى ({txt}) بنجاح.", reply_markup=kb(ADMIN_ITEMS))
        return True
    if st == "admin_save_schedule" and uid == ADMIN_ID:
        ctype, fid, tcontent = extract_media(m)
        if not ctype: return bot.send_message(cid, "⚠️ أرسل صورة أو ملف PDF أو نص للجدول.", reply_markup=CANCEL_KB) or True
        with db() as conn:
            conn.execute("INSERT OR REPLACE INTO settings (key, content_type, file_id, text_content) VALUES ('schedule', ?, ?, ?)", (ctype, fid, tcontent))
        user_states[cid] = "admin_menu"
        bot.send_message(cid, "✅ تم تحديث الجدول الدراسي بنجاح!", reply_markup=kb(ADMIN_ITEMS))
        return True
    if st == "admin_send_reminder" and uid == ADMIN_ID:
        if not txt: return bot.send_message(cid, "⚠️ يرجى كتابة نص التذكير.", reply_markup=CANCEL_KB) or True
        with db() as conn:
            rem_id = conn.execute("INSERT INTO reminders (reminder, date_str) VALUES (?, ?)", (txt, datetime.now().strftime("%Y-%m-%d %H:%M"))).lastrowid
            all_users = conn.execute("SELECT user_id, full_name, username FROM users").fetchall()
        ok, fail = [], []
        rem_kb = InlineKeyboardMarkup().add(InlineKeyboardButton("✅ تم الاطلاع", callback_data=f"readrem_{rem_id}"))
        for u in all_users:
            lbl = f"{u['full_name'] or 'مستخدم'} ({u['username'] or u['user_id']})"
            try:
                bot.send_message(u["user_id"], f"🔔 تذكير جديد:\n\n{txt}", reply_markup=rem_kb)
                ok.append(lbl)
            except Exception:
                fail.append(lbl)
        user_states[cid] = "admin_menu"
        rep = [f"✅ تم إرسال التذكير رقم (#{rem_id})\n", f"📨 تم الاستلام ({len(ok)}):"] + [f"• {x}" for x in ok[:25]]
        if len(ok) > 25: rep.append(f"... و{len(ok) - 25} آخرين")
        if fail: rep += [f"\n❌ لم يصل ({len(fail)}):"] + [f"• {x}" for x in fail[:15]]
        bot.send_message(cid, "تم العودة للوحة الإدارة.", reply_markup=kb(ADMIN_ITEMS))
        mk = InlineKeyboardMarkup().add(InlineKeyboardButton("👁️ متابعة من قرأ التذكير", callback_data=f"remreads_{rem_id}"), InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home"))
        bot.send_message(cid, "\n".join(rep), reply_markup=mk)
        return True
    return False

def handle_all_msgs(m):
    cid, uid = m.chat.id, m.from_user.id
    register_user(m.from_user)
    txt = m.text.strip() if m.text else ""
    st = user_states.get(cid)
    if txt in [CANCEL_BTN, "إلغاء", "/cancel", "cancel"]:
        user_states.pop(cid, None)
        user_data.pop(cid, None)
        if uid == ADMIN_ID and st and st != "ask_q":
            return bot.send_message(cid, "✅ تم الإلغاء والرجوع للوحة الإدارة.", reply_markup=kb(ADMIN_ITEMS))
        return bot.send_message(cid, "✅ تم الإلغاء والرجوع للقائمة الرئيسية.", reply_markup=kb(HOME_ITEMS))
    if txt == "🏠 القائمة الرئيسية": return send_home(cid)
    if uid == ADMIN_ID and txt in ADMIN_ITEMS: return handle_admin_menu_btn(m, txt)
    if txt in HOME_ITEMS: return handle_home_menu_btn(m, txt)
    if st and (handle_states_part1(m, st, txt) or handle_states_part2(m, st, txt)): return
    menu = ADMIN_ITEMS if (uid == ADMIN_ID and st == "admin_menu") else HOME_ITEMS
    bot.send_message(cid, "اختر من الأزرار بالأسفل أو أرسل /start للعودة للقائمة الرئيسية.", reply_markup=kb(menu))

if bot:
    bot.register_message_handler(start_cmd, commands=["start"])
    bot.register_message_handler(handle_admin_access, commands=["admin"])
    bot.register_message_handler(handle_admin_access, func=lambda m: bool(m.text and m.text.strip().lower() in ["admin", "ادمن", "أدمن", "⚙️ لوحة الإدارة"]))
    bot.register_callback_query_handler(handle_callback, func=lambda c: True)
    bot.register_message_handler(handle_all_msgs, func=lambda m: True, content_types=["text", "document", "video", "photo", "audio", "voice"])

def run_bot():
    if not bot:
        logger.error("TELEGRAM_BOT_TOKEN غير مضبوط!")
        return
    try: bot.remove_webhook()
    except Exception as e: logger.warning(e)
    while True:
        try: bot.infinity_polling(timeout=20, long_polling_timeout=10, skip_pending=True)
        except Exception as e:
            logger.error(f"Polling error: {e}")
            time.sleep(5)

_bot_started = False
if not _bot_started and bot:
    _bot_started = True
    threading.Thread(target=run_bot, daemon=True).start()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))
