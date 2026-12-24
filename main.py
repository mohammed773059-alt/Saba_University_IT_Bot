# --- الجزء 1 ---
import os
import io
import csv
import sqlite3
import threading
import logging
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
import telebot
from flask import Flask
from telebot.types import (
    ReplyKeyboardMarkup, KeyboardButton,
    InlineKeyboardMarkup, InlineKeyboardButton,
)

try:
    import psycopg2
    from psycopg2.extras import RealDictCursor
except ImportError:
    psycopg2 = None
    RealDictCursor = None

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)
app = Flask(__name__)

@app.route("/")
def home():
    return "Saba University IT Bot is running online!"

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)
USE_PG = bool(DATABASE_URL and psycopg2)

try:
    ADMIN_ID = int(os.getenv("ADMIN_USER_ID", "0").strip() or "0")
except ValueError:
    logger.error("ADMIN_USER_ID must be numeric.")
    ADMIN_ID = 0

bot = telebot.TeleBot(TOKEN) if TOKEN else None
DB_FILE = "library.db"
SEMESTERS = ["الفصل الدراسي الأول", "الفصل الدراسي الثاني"]
CATEGORIES = ["المحاضرات", "شروحات فيديو", "التكاليف", "ملفات PDF", "الملحقات"]
ATT_CAT_IDX = CATEGORIES.index("الملحقات")
CANCEL_BTN = "❌ إلغاء والرجوع"
DONE_UPLOAD_BTN = "✅ حفظ وإنهاء الرفع"

# --- الجزء 2 ---
HOME_ITEMS = [
    "📚 المواد التعليمية", "📎 الملحقات",
    "🔍 بحث في المكتبة", "🆕 آخر الإضافات",
    "⭐ حقيبتي (المفضلة)", "⏳ الاختبارات والتكاليف",
    "📅 الجدول الدراسي", "🔔 التذكيرات",
    "❓ طرح السؤال", "💬 متابعة السؤال",
    "📤 مساهمة بملخص", "👨‍💻 مطور البوت",
]
ADMIN_ITEMS = [
    "➕ إضافة محتوى", "🗑️ حذف محتوى",
    "📚 إدارة المواد", "⏳ إدارة الاختبارات",
    "📅 تحديث الجدول", "🔔 إرسال تذكير",
    "💬 أسئلة الطلاب", "📥 مساهمات الطلاب",
    "📊 الإحصائيات والنشاط", "⚙️ إعدادات النظام",
    "🏠 القائمة الرئيسية",
]
user_states = {}
user_data = {}

def _sql(query):
    return query.replace("?", "%s") if USE_PG else query

def get_conn():
    if USE_PG:
        try:
            return psycopg2.connect(DATABASE_URL, cursor_factory=RealDictCursor)
        except Exception:
            clean = DATABASE_URL.replace("&channel_binding=require", "").replace("?channel_binding=require", "")
            return psycopg2.connect(clean, cursor_factory=RealDictCursor)
    c = sqlite3.connect(DB_FILE, timeout=30, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c

@contextmanager
def db():
    conn = get_conn()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def q_exec(sql, params=()):
    with db() as conn:
        cur = conn.cursor()
        cur.execute(_sql(sql), params)

# --- الجزء 3 ---
def q_insert(sql, params=()):
    with db() as conn:
        cur = conn.cursor()
        if USE_PG:
            cur.execute(_sql(sql) + " RETURNING id", params)
            row = cur.fetchone()
            return row["id"] if row else 0
        cur.execute(sql, params)
        return cur.lastrowid

def q_one(sql, params=()):
    with db() as conn:
        cur = conn.cursor()
        cur.execute(_sql(sql), params)
        return cur.fetchone()

def q_all(sql, params=()):
    with db() as conn:
        cur = conn.cursor()
        cur.execute(_sql(sql), params)
        return cur.fetchall()

def init_db():
    pk = "SERIAL PRIMARY KEY" if USE_PG else "INTEGER PRIMARY KEY AUTOINCREMENT"
    tables = [
        f"CREATE TABLE IF NOT EXISTS content (id {pk}, semester TEXT, subject TEXT, category TEXT, doctor TEXT, title TEXT, notes TEXT, content_type TEXT, file_id TEXT, text_content TEXT, added_by TEXT DEFAULT '', created_at TEXT DEFAULT '')",
        "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, content_type TEXT, file_id TEXT, text_content TEXT)",
        f"CREATE TABLE IF NOT EXISTS questions (id {pk}, user_id BIGINT, username TEXT, question TEXT, answer TEXT, status TEXT DEFAULT 'قيد المراجعة')",
        f"CREATE TABLE IF NOT EXISTS reminders (id {pk}, reminder TEXT, date_str TEXT)",
        "CREATE TABLE IF NOT EXISTS reminder_reads (reminder_id INTEGER, user_id BIGINT, full_name TEXT, username TEXT, read_at TEXT, PRIMARY KEY (reminder_id, user_id))",
        f"CREATE TABLE IF NOT EXISTS custom_subjects (id {pk}, semester TEXT, name TEXT)",
        "CREATE TABLE IF NOT EXISTS user_preferences (user_id BIGINT PRIMARY KEY, semester TEXT)",
        "CREATE TABLE IF NOT EXISTS users (user_id BIGINT PRIMARY KEY, full_name TEXT DEFAULT '', username TEXT DEFAULT '', joined_at TEXT DEFAULT '', is_banned INTEGER DEFAULT 0)",
        "CREATE TABLE IF NOT EXISTS favorites (user_id BIGINT, content_id INTEGER, created_at TEXT DEFAULT '', PRIMARY KEY (user_id, content_id))",
        f"CREATE TABLE IF NOT EXISTS exams (id {pk}, title TEXT, subject TEXT, due_date TEXT, notes TEXT DEFAULT '')",
        f"CREATE TABLE IF NOT EXISTS contributions (id {pk}, user_id BIGINT, full_name TEXT, username TEXT, semester TEXT, subject TEXT, category TEXT, title TEXT, content_type TEXT, file_id TEXT, text_content TEXT, status TEXT DEFAULT 'pending', created_at TEXT DEFAULT '')",
        f"CREATE TABLE IF NOT EXISTS activity_logs (id {pk}, user_id BIGINT, full_name TEXT, username TEXT, action TEXT, details TEXT, content_id INTEGER DEFAULT 0, created_at TEXT DEFAULT '')",
        "CREATE TABLE IF NOT EXISTS admins (user_id BIGINT PRIMARY KEY, full_name TEXT DEFAULT '', added_at TEXT DEFAULT '')",
    ]
    for t in tables:
        q_exec(t)
    for col in [
        "ALTER TABLE users ADD COLUMN is_banned INTEGER DEFAULT 0",
        "ALTER TABLE content ADD COLUMN added_by TEXT DEFAULT ''",
        "ALTER TABLE content ADD COLUMN created_at TEXT DEFAULT ''",
    ]:
        try:
            q_exec(col)
        except Exception:
            pass

# --- الجزء 4 ---
def init_default_subjects():
    defaults = {
        "الفصل الدراسي الأول": [
            "مهارة اللغة العربية", "مهارة اللغة الإنجليزية", "التفاضل والتكامل",
            "الفيزياء العامة وحوسبة", "مقدمة في الحوسبة", "مهارات الحاسوب",
        ],
        "الفصل الدراسي الثاني": [
            "مهارة اللغة العربية 102", "مهارة اللغة الإنجليزية 102", "البرمجة وحل المسائل",
            "الرياضيات المتقطعة", "المنطق الرقمي وتنظيم الحاسوب", "مهارات عامة",
        ],
    }
    for sem, subs in defaults.items():
        row = q_one("SELECT COUNT(*) AS cnt FROM custom_subjects WHERE semester = ?", (sem,))
        if row and row["cnt"] == 0:
            for s in subs:
                q_exec("INSERT INTO custom_subjects (semester, name) VALUES (?, ?)", (sem, s))

init_db()
init_default_subjects()

def now_dt():
    return datetime.utcnow() + timedelta(hours=3)

def now_str():
    return now_dt().strftime("%Y-%m-%d %H:%M")

def is_owner(uid):
    return ADMIN_ID != 0 and uid == ADMIN_ID

def is_admin(uid):
    if is_owner(uid):
        return True
    try:
        return bool(q_one("SELECT 1 AS ok FROM admins WHERE user_id = ?", (uid,)))
    except Exception:
        return False

def is_banned(uid):
    if is_owner(uid):
        return False
    try:
        r = q_one("SELECT is_banned FROM users WHERE user_id = ?", (uid,))
        return bool(r and r["is_banned"] == 1)
    except Exception:
        return False

def is_maintenance():
    try:
        r = q_one("SELECT text_content FROM settings WHERE key = 'maintenance'")
        return bool(r and r["text_content"] == "1")
    except Exception:
        return False

# --- الجزء 5 ---
def register_user(user):
    if not user:
        return
    try:
        fn = " ".join(filter(None, [user.first_name, user.last_name])).strip() or "مستخدم"
        un = f"@{user.username}" if user.username else ""
        q_exec(
            "INSERT INTO users (user_id, full_name, username, joined_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (user_id) DO UPDATE SET full_name = EXCLUDED.full_name, username = EXCLUDED.username",
            (user.id, fn, un, now_str()),
        )
    except Exception as e:
        logger.error(f"register_user error: {e}")

def log_activity(user, action, details="", content_id=0):
    if not user:
        return
    try:
        fn = " ".join(filter(None, [user.first_name, user.last_name])).strip() or "مستخدم"
        un = f"@{user.username}" if user.username else ""
        q_exec(
            "INSERT INTO activity_logs (user_id, full_name, username, action, details, content_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (user.id, fn, un, action, details[:250], content_id, now_str()),
        )
    except Exception as e:
        logger.error(f"log_activity error: {e}")

def get_user_semester(uid):
    r = q_one("SELECT semester FROM user_preferences WHERE user_id = ?", (uid,))
    return r["semester"] if r else None

def set_user_semester(uid, sem):
    q_exec(
        "INSERT INTO user_preferences (user_id, semester) VALUES (?, ?) "
        "ON CONFLICT (user_id) DO UPDATE SET semester = EXCLUDED.semester",
        (uid, sem),
    )

def get_subjects_by_sem(sem):
    rows = q_all("SELECT name FROM custom_subjects WHERE semester = ? ORDER BY id ASC", (sem,))
    return list(dict.fromkeys(r["name"] for r in rows))

def kb(items, cols=2):
    m = ReplyKeyboardMarkup(resize_keyboard=True, row_width=cols)
    for i in range(0, len(items), cols):
        m.row(*[KeyboardButton(x) for x in items[i:i + cols]])
    return m

CANCEL_KB = kb([CANCEL_BTN], cols=1)
BULK_KB = kb([DONE_UPLOAD_BTN, CANCEL_BTN], cols=1)

# --- الجزء 6 ---
def safe_edit(cid, mid, text, markup=None):
    try:
        bot.edit_message_text(text, chat_id=cid, message_id=mid, reply_markup=markup)
    except Exception as e:
        if "message is not modified" not in str(e).lower():
            bot.send_message(cid, text, reply_markup=markup)

def extract_media(m):
    if m.document: return "document", m.document.file_id, m.caption or ""
    if m.photo: return "photo", m.photo[-1].file_id, m.caption or ""
    if m.video: return "video", m.video.file_id, m.caption or ""
    if m.audio: return "audio", m.audio.file_id, m.caption or ""
    if m.voice: return "voice", m.voice.file_id, m.caption or ""
    if m.text: return "text", "", m.text.strip()
    return None, "", ""

def send_stored_item(cid, ctype, fid, tcontent, caption="", reply_markup=None):
    if ctype == "text":
        txt = f"{caption}\n\n{tcontent}".strip() if caption else tcontent
        bot.send_message(cid, txt, reply_markup=reply_markup)
    elif ctype == "photo":
        bot.send_photo(cid, fid, caption=caption[:1024], reply_markup=reply_markup)
    elif ctype == "document":
        bot.send_document(cid, fid, caption=caption[:1024], reply_markup=reply_markup)
    elif ctype == "video":
        bot.send_video(cid, fid, caption=caption[:1024], reply_markup=reply_markup)
    elif ctype == "audio":
        bot.send_audio(cid, fid, caption=caption[:1024], reply_markup=reply_markup)
    elif ctype == "voice":
        bot.send_voice(cid, fid, caption=caption[:1024], reply_markup=reply_markup)

def send_home(cid):
    user_states.pop(cid, None)
    user_data.pop(cid, None)
    if bot:
        bot.send_message(
            cid,
            "🎓 جامعة إقليم سبأ — كلية تكنولوجيا المعلومات\n"
            "💻 قسم تكنولوجيا المعلومات (IT) — المستوى الأول (موازي)\n\n"
            "اختر الخدمة التي تريدها:",
            reply_markup=kb(HOME_ITEMS),
        )

def send_admin_home(cid):
    user_states[cid] = "admin_menu"
    user_data.pop(cid, None)
    if bot:
        bot.send_message(cid, "🔐 لوحة الإدارة — اختر العملية المطلوبة:", reply_markup=kb(ADMIN_ITEMS))

def send_semesters_inline(cid, title, prefix, edit_msg_id=None, back_cb="admin_home"):
    m = InlineKeyboardMarkup()
    for i, s in enumerate(SEMESTERS):
        m.add(InlineKeyboardButton(f"🎓 {s}", callback_data=f"{prefix}{i}"))
    lbl = "🏠 الرئيسية" if back_cb == "go_home" else "🔙 رجوع"
    m.add(InlineKeyboardButton(lbl, callback_data=back_cb))
    safe_edit(cid, edit_msg_id, title, m) if edit_msg_id else bot.send_message(cid, title, reply_markup=m)

# --- الجزء 7 ---
def check_blocked_or_maint(cid, uid, cb_id=None):
    if is_banned(uid):
        msg = "🚫 تم تقييد وصولك إلى هذا البوت من قِبل الإدارة."
        bot.answer_callback_query(cb_id, msg, show_alert=True) if cb_id else bot.send_message(cid, msg)
        return True
    if is_maintenance() and not is_admin(uid):
        msg = "🛠️ البوت حالياً في وضع الصيانة والتحديث، سنعود للعمل قريباً!"
        bot.answer_callback_query(cb_id, msg, show_alert=True) if cb_id else bot.send_message(cid, msg)
        return True
    return False

def show_subjects_for_user(cid, uid, attachments_only=False, edit_msg_id=None):
    sem = get_user_semester(uid)
    flag = 1 if attachments_only else 0
    if not sem:
        m = InlineKeyboardMarkup()
        for i, s in enumerate(SEMESTERS):
            m.add(InlineKeyboardButton(f"🎓 {s}", callback_data=f"setsem_{i}_{flag}"))
        m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
        txt = "👋 أهلاً بك! يرجى اختيار فصلك الدراسي (يمكنك تغييره لاحقاً):"
        return safe_edit(cid, edit_msg_id, txt, m) if edit_msg_id else bot.send_message(cid, txt, reply_markup=m)
    subs = get_subjects_by_sem(sem)
    m = InlineKeyboardMarkup()
    if not subs:
        txt = f"📚 {sem}\n\n⏳ لا توجد مواد دراسية مضافة في هذا الفصل حالياً."
    else:
        sem_idx = SEMESTERS.index(sem) if sem in SEMESTERS else 0
        p = "submat_" if attachments_only else "sub_"
        for i, s in enumerate(subs):
            m.add(InlineKeyboardButton(f"📖 {s}", callback_data=f"{p}{sem_idx}_{i}"))
        txt = f"📎 ملحقات مواد ({sem}):\nاختر المادة:" if attachments_only else f"📚 مواد ({sem}):\nاختر المادة التعليمية:"
    m.add(InlineKeyboardButton("🔄 تغيير الفصل", callback_data=f"change_sem_{flag}"), InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
    safe_edit(cid, edit_msg_id, txt, m) if edit_msg_id else bot.send_message(cid, txt, reply_markup=m)

def show_subject_categories(cid, mid, sem_idx, sub_idx):
    sem, subs = SEMESTERS[sem_idx], get_subjects_by_sem(SEMESTERS[sem_idx])
    if sub_idx >= len(subs):
        return False
    m = InlineKeyboardMarkup()
    for idx, cat in enumerate(CATEGORIES):
        icon = "📎" if idx == ATT_CAT_IDX else "📂"
        m.add(InlineKeyboardButton(f"{icon} {cat}", callback_data=f"cat_{sem_idx}_{sub_idx}_{idx}_0"))
    m.add(InlineKeyboardButton("🔙 رجوع للمواد", callback_data="back_subs_0"), InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
    safe_edit(cid, mid, f"📚 {subs[sub_idx]} ({sem})\nاختر القسم:", m)
    return True

# --- الجزء 8 ---
def show_category_items(cid, mid, sem_idx, sub_idx, cat_idx, from_att):
    sem, subs = SEMESTERS[sem_idx], get_subjects_by_sem(SEMESTERS[sem_idx])
    if sub_idx >= len(subs):
        return False
    sub, cat = subs[sub_idx], CATEGORIES[cat_idx]
    rows = q_all(
        "SELECT MIN(id) AS min_id, title FROM content WHERE semester = ? AND subject = ? AND category = ? GROUP BY title ORDER BY min_id ASC",
        (sem, sub, cat),
    )
    m = InlineKeyboardMarkup()
    if not rows:
        txt = f"📚 {sub} ➔ {cat}\n\n⏳ لا توجد محتويات مضافة في هذا القسم حالياً."
    else:
        icon = "📎" if cat_idx == ATT_CAT_IDX else "📖"
        for r in rows:
            m.add(InlineKeyboardButton(f"{icon} {r['title']}", callback_data=f"lec_{r['min_id']}_{sem_idx}_{sub_idx}_{cat_idx}_{from_att}"))
        txt = f"📚 {sub} ➔ {cat}\nاختر العنوان المطلوب:"
    b_lbl = "🔙 رجوع للمواد" if from_att == 1 else "🔙 رجوع للأقسام"
    b_cb = "back_subs_1" if from_att == 1 else f"sub_{sem_idx}_{sub_idx}"
    m.add(InlineKeyboardButton(b_lbl, callback_data=b_cb), InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
    safe_edit(cid, mid, txt, m)
    return True

def show_lecture_preview(cid, mid, item_id, sem_idx, sub_idx, cat_idx, from_att):
    ref = q_one("SELECT semester, subject, category, title FROM content WHERE id = ?", (item_id,))
    if not ref:
        return False
    m = InlineKeyboardMarkup()
    m.add(InlineKeyboardButton("📄 عرض المحتوى", callback_data=f"show_{item_id}_{sem_idx}_{sub_idx}_{cat_idx}_{from_att}"))
    m.add(InlineKeyboardButton("🔙 رجوع للقائمة", callback_data=f"cat_{sem_idx}_{sub_idx}_{cat_idx}_{from_att}"), InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
    safe_edit(cid, mid, f"📚 المادة: {ref['subject']}\n📂 القسم: {ref['category']}\n📖 العنوان: {ref['title']}", m)
    return True

def is_fav(uid, item_id):
    return bool(q_one("SELECT 1 AS ok FROM favorites WHERE user_id = ? AND content_id = ?", (uid, item_id)))

def send_content_by_id(cid, user, item_id, back_btns=None):
    ref = q_one("SELECT semester, subject, category, title FROM content WHERE id = ?", (item_id,))
    if not ref:
        bot.send_message(cid, "⚠️ لم يعد هذا المحتوى موجوداً.")
        return False
    rows = q_all(
        "SELECT * FROM content WHERE semester = ? AND subject = ? AND category = ? AND title = ? ORDER BY id ASC",
        (ref["semester"], ref["subject"], ref["category"], ref["title"]),
    )
    log_activity(user, "عرض محتوى", f"{ref['subject']} ➔ {ref['category']} ➔ {ref['title']}", content_id=item_id)
    for r in rows:
        cap = f"🎓 {r['semester']}\n📚 {r['subject']}\n📖 {r['title']}\n📂 {r['category']}\n👨‍🏫 الدكتور: {r['doctor']}"
        if r["notes"] and r["notes"].strip() not in ["لا يوجد", "-", ""]:
            cap += f"\n📝 ملاحظات: {r['notes']}"
        send_stored_item(cid, r["content_type"], r["file_id"], r["text_content"], caption=cap)
    m = InlineKeyboardMarkup()
    fav_lbl = "❌ إزالة من المفضلة" if is_fav(user.id, item_id) else "⭐ حفظ في المفضلة"
    m.add(InlineKeyboardButton(fav_lbl, callback_data=f"fav_{item_id}"))
    if back_btns:
        m.row(*back_btns)
    m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
    bot.send_message(cid, "✅ تم عرض المحتوى بالكامل:", reply_markup=m)
    return True

# --- الجزء 9 ---
def show_latest_additions(cid, edit_msg_id=None):
    rows = q_all(
        "SELECT MAX(id) AS max_id, subject, category, title FROM content "
        "GROUP BY semester, subject, category, title ORDER BY max_id DESC LIMIT 10"
    )
    m = InlineKeyboardMarkup()
    if not rows:
        txt = "🆕 لا توجد محتويات مضافة حديثاً حتى الآن."
    else:
        txt = "🆕 آخر 10 إضافات في المكتبة (اضغط للعرض المباشر):"
        for r in rows:
            lbl = f"📌 {r['subject']} | {r['title']}"[:55]
            m.add(InlineKeyboardButton(lbl, callback_data=f"open_{r['max_id']}"))
    m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
    safe_edit(cid, edit_msg_id, txt, m) if edit_msg_id else bot.send_message(cid, txt, reply_markup=m)

def show_favorites(cid, uid, edit_msg_id=None):
    rows = q_all(
        "SELECT c.id, c.subject, c.title FROM favorites f JOIN content c ON c.id = f.content_id "
        "WHERE f.user_id = ? ORDER BY f.created_at DESC LIMIT 20",
        (uid,),
    )
    m = InlineKeyboardMarkup()
    if not rows:
        txt = "⭐ حقيبتك (المفضلة) فارغة حالياً.\nيمكنك حفظ أي محاضرة بالضغط على زر (⭐ حفظ في المفضلة) أسفلها."
    else:
        txt = "⭐ حقيبتي (المحتويات المحفوظة للمراجعة):"
        for r in rows:
            m.add(InlineKeyboardButton(f"⭐ {r['subject']} | {r['title']}"[:55], callback_data=f"open_{r['id']}"))
    m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
    safe_edit(cid, edit_msg_id, txt, m) if edit_msg_id else bot.send_message(cid, txt, reply_markup=m)

def format_countdown(due_str):
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            target = datetime.strptime(due_str.strip(), fmt)
            diff = target - now_dt()
            if diff.total_seconds() <= 0:
                return "انتهى الموعد ⏰"
            days = diff.days
            hrs = diff.seconds // 3600
            return f"متبقي {days} يوم و {hrs} ساعة ⏳"
        except ValueError:
            continue
    return due_str

def show_exams(cid, edit_msg_id=None, admin_mode=False):
    rows = q_all("SELECT * FROM exams ORDER BY due_date ASC LIMIT 20")
    m = InlineKeyboardMarkup()
    if not rows:
        txt = "⏳ لا توجد مواعيد اختبارات أو تكاليف مضافة حالياً."
    else:
        lines = ["⏳ مواعيد الاختبارات والتكاليف القادمة:\n"]
        for r in rows:
            cd = format_countdown(r["due_date"])
            line = f"📌 {r['title']} — ({r['subject']})\n📅 الموعد: {r['due_date']} | {cd}"
            if r["notes"] and r["notes"].strip() not in ["لا يوجد", "-", ""]:
                line += f"\n📝 {r['notes']}"
            lines.append(line + "\n━━━━━━━━━━━━")
            if admin_mode:
                m.add(InlineKeyboardButton(f"🗑️ حذف: {r['title']}"[:45], callback_data=f"delexam_{r['id']}"))
        txt = "\n".join(lines)
    if admin_mode:
        m.add(InlineKeyboardButton("➕ إضافة موعد اختبار/تكليف", callback_data="adm_add_exam"))
        m.add(InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home"))
    else:
        m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
    safe_edit(cid, edit_msg_id, txt, m) if edit_msg_id else bot.send_message(cid, txt, reply_markup=m)

def do_search(cid, user, query):
    like = f"%{query.lower()}%"
    rows = q_all(
        "SELECT MIN(id) AS min_id, subject, category, title FROM content "
        "WHERE LOWER(title) LIKE ? OR LOWER(subject) LIKE ? OR LOWER(doctor) LIKE ? OR LOWER(notes) LIKE ? "
        "GROUP BY subject, category, title ORDER BY min_id DESC LIMIT 15",
        (like, like, like, like),
    )
    log_activity(user, "بحث", query)
    m = InlineKeyboardMarkup()
    if not rows:
        bot.send_message(cid, f"🔍 لم يتم العثور على نتائج مطابقة لـ «{query}».", reply_markup=kb(HOME_ITEMS))
        return
    for r in rows:
        m.add(InlineKeyboardButton(f"📄 {r['subject']} | {r['title']}"[:55], callback_data=f"open_{r['min_id']}"))
    m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
    bot.send_message(cid, f"🔍 نتائج البحث عن «{query}» ({len(rows)}):", reply_markup=m)
    bot.send_message(cid, "اختر النتيجة من الأعلى أو استخدم القائمة:", reply_markup=kb(HOME_ITEMS))

# --- الجزء 10 ---
def show_admin_stats(cid, edit_msg_id=None):
    u_cnt = q_one("SELECT COUNT(*) AS c FROM users")["c"]
    c_cnt = q_one("SELECT COUNT(*) AS c FROM content")["c"]
    q_all_c = q_one("SELECT COUNT(*) AS c FROM questions")["c"]
    q_wait = q_one("SELECT COUNT(*) AS c FROM questions WHERE status != 'تم الرد'")["c"]
    r_cnt = q_one("SELECT COUNT(*) AS c FROM reminders")["c"]
    a_cnt = q_one("SELECT COUNT(*) AS c FROM activity_logs")["c"]
    p_cnt = q_one("SELECT COUNT(*) AS c FROM contributions WHERE status = 'pending'")["c"]
    db_mode = "Neon PostgreSQL (دائمة ☁️)" if USE_PG else "SQLite محلية ⚠️"
    txt = (
        f"📊 إحصائيات البوت ({db_mode}):\n\n"
        f"👥 المشتركين: {u_cnt}\n"
        f"📚 المحتويات المرفوعة: {c_cnt}\n"
        f"📋 إجمالي التحركات المسجلة: {a_cnt}\n"
        f"❓ أسئلة الطلاب: {q_all_c} (بانتظار الرد: {q_wait})\n"
        f"📥 مساهمات بانتظار المراجعة: {p_cnt}\n"
        f"🔔 التذكيرات المرسلة: {r_cnt}"
    )
    m = InlineKeyboardMarkup()
    m.add(InlineKeyboardButton("👥 قائمة المشتركين وسجل كل طالب", callback_data="adm_users_0"))
    m.add(InlineKeyboardButton("📋 آخر تحركات الطلاب", callback_data="adm_recent_act"), InlineKeyboardButton("🔥 الأكثر طلباً", callback_data="adm_top_cnt"))
    m.add(InlineKeyboardButton("👁️ من قرأ التذكيرات", callback_data="adm_rem_list"), InlineKeyboardButton("📥 تصدير Excel (CSV)", callback_data="adm_export_csv"))
    m.add(InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home"))
    safe_edit(cid, edit_msg_id, txt, m) if edit_msg_id else bot.send_message(cid, txt, reply_markup=m)

def show_users_page(cid, mid, page):
    per = 10
    offset = page * per
    total = q_one("SELECT COUNT(*) AS c FROM users")["c"]
    rows = q_all("SELECT * FROM users ORDER BY joined_at DESC LIMIT ? OFFSET ?", (per, offset))
    m = InlineKeyboardMarkup()
    if not rows:
        txt = "👥 لا يوجد مشتركين مسجلين حتى الآن."
    else:
        txt = f"👥 المشتركين (الإجمالي: {total}) — صفحة {page + 1}\nاضغط على أي طالب لعرض سجل تحركاته الكامل:"
        for r in rows:
            ban = "🚫 " if r["is_banned"] == 1 else "👤 "
            un = f" ({r['username']})" if r["username"] else ""
            m.add(InlineKeyboardButton(f"{ban}{r['full_name'] or 'مستخدم'}{un}"[:50], callback_data=f"adm_uact_{r['user_id']}"))
    nav = []
    if page > 0: nav.append(InlineKeyboardButton("➡️ السابق", callback_data=f"adm_users_{page - 1}"))
    if offset + per < total: nav.append(InlineKeyboardButton("⬅️ التالي", callback_data=f"adm_users_{page + 1}"))
    if nav: m.row(*nav)
    m.add(InlineKeyboardButton("🔙 للإحصائيات", callback_data="adm_stats"), InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home"))
    safe_edit(cid, mid, txt, m)

def show_user_activity(cid, mid, target_uid):
    u = q_one("SELECT * FROM users WHERE user_id = ?", (target_uid,))
    logs = q_all("SELECT action, details, created_at FROM activity_logs WHERE user_id = ? ORDER BY id DESC LIMIT 20", (target_uid,))
    if not u:
        return False
    status = "🚫 محظور" if u["is_banned"] == 1 else "✅ نشط"
    lines = [f"👤 {u['full_name']} {u['username']} (ID: {target_uid})\n📅 الانضمام: {u['joined_at']} | الحالة: {status}\n\n📋 آخر تحركاته:"]
    if not logs:
        lines.append("لا توجد تحركات مسجلة بعد.")
    else:
        for lg in logs:
            det = f": {lg['details']}" if lg["details"] else ""
            lines.append(f"• [{lg['created_at']}] {lg['action']}{det}")
    m = InlineKeyboardMarkup()
    b_lbl = "✅ فك الحظر عن الطالب" if u["is_banned"] == 1 else "🚫 حظر هذا الطالب"
    m.add(InlineKeyboardButton(b_lbl, callback_data=f"toggle_ban_{target_uid}"))
    m.add(InlineKeyboardButton("🔙 لقائمة المشتركين", callback_data="adm_users_0"), InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home"))
    safe_edit(cid, mid, "\n".join(lines)[:4000], m)
    return True

def show_recent_activity(cid, mid):
    logs = q_all("SELECT full_name, username, action, details, created_at FROM activity_logs ORDER BY id DESC LIMIT 25")
    lines = ["📋 آخر 25 حركة داخل البوت:\n"]
    if not logs:
        lines.append("لا توجد تحركات مسجلة حتى الآن.")
    else:
        for lg in logs:
            who = f"{lg['full_name']} ({lg['username']})" if lg["username"] else lg["full_name"]
            det = f" — {lg['details']}" if lg["details"] else ""
            lines.append(f"• {who}: {lg['action']}{det}\n  🕒 {lg['created_at']}")
    m = InlineKeyboardMarkup()
    m.add(InlineKeyboardButton("🔄 تحديث", callback_data="adm_recent_act"))
    m.add(InlineKeyboardButton("🔙 للإحصائيات", callback_data="adm_stats"), InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home"))
    safe_edit(cid, mid, "\n".join(lines)[:4000], m)

def show_top_content(cid, mid):
    rows = q_all("SELECT content_id, MAX(details) AS details, COUNT(*) AS cnt FROM activity_logs WHERE content_id > 0 GROUP BY content_id ORDER BY cnt DESC LIMIT 10")
    lines = ["🔥 أكثر 10 محاضرات وملفات طلباً:\n"]
    if not rows:
        lines.append("لا توجد إحصائيات تحميل بعد.")
    else:
        for i, r in enumerate(rows, start=1):
            lines.append(f"{i}. {r['details']} — ({r['cnt']} مرة)")
    m = InlineKeyboardMarkup()
    m.add(InlineKeyboardButton("🔙 للإحصائيات", callback_data="adm_stats"), InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home"))
    safe_edit(cid, mid, "\n".join(lines)[:4000], m)

# --- الجزء 11 ---
def export_users_csv(cid):
    rows = q_all("SELECT user_id, full_name, username, joined_at, is_banned FROM users ORDER BY joined_at DESC")
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["User ID", "Full Name", "Username", "Joined At", "Banned"])
    for r in rows:
        w.writerow([r["user_id"], r["full_name"], r["username"], r["joined_at"], "Yes" if r["is_banned"] else "No"])
    bio = io.BytesIO(buf.getvalue().encode("utf-8-sig"))
    bio.name = f"saba_it_users_{now_dt().strftime('%Y%m%d')}.csv"
    bot.send_document(cid, bio, caption=f"📥 قائمة المشتركين الكاملة ({len(rows)} طالب) — تفتح مباشرة في Excel.")

def show_reminders_report_list(cid, mid):
    rows = q_all("SELECT id, reminder, date_str FROM reminders ORDER BY id DESC LIMIT 10")
    m = InlineKeyboardMarkup()
    txt = "🔔 لا توجد تذكيرات مرسلة حتى الآن." if not rows else "👁️ اختر التذكير لمعرفة من ضغط (✅ تم الاطلاع):"
    for r in rows:
        m.add(InlineKeyboardButton(f"🔔 #{r['id']} - {r['reminder'][:28]}", callback_data=f"remreads_{r['id']}"))
    m.add(InlineKeyboardButton("🔙 للإحصائيات", callback_data="adm_stats"), InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home"))
    safe_edit(cid, mid, txt, m)

def show_reminder_readers(cid, mid, rem_id):
    rem = q_one("SELECT reminder, date_str FROM reminders WHERE id = ?", (rem_id,))
    if not rem: return False
    readers = q_all("SELECT full_name, username, read_at FROM reminder_reads WHERE reminder_id = ? ORDER BY read_at DESC", (rem_id,))
    lines = [f"🔔 التذكير #{rem_id} ({rem['date_str']}):\n{rem['reminder'][:120]}\n", f"👁️ عدد من اطلع عليه: {len(readers)}\n"]
    for i, r in enumerate(readers[:30], start=1):
        un = f" ({r['username']})" if r["username"] else ""
        lines.append(f"{i}. {r['full_name']}{un} — {r['read_at']}")
    m = InlineKeyboardMarkup()
    m.add(InlineKeyboardButton("🔄 تحديث", callback_data=f"remreads_{rem_id}"))
    m.add(InlineKeyboardButton("🔙 للتذكيرات", callback_data="adm_rem_list"), InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home"))
    safe_edit(cid, mid, "\n".join(lines)[:4000], m)
    return True

def show_manage_subjects(cid, edit_msg_id=None):
    m = InlineKeyboardMarkup()
    m.add(InlineKeyboardButton("➕ إضافة مادة جديدة", callback_data="adm_back_addsub"))
    m.add(InlineKeyboardButton("✏️ تعديل اسم مادة", callback_data="adm_back_editsub"))
    m.add(InlineKeyboardButton("❌ حذف مادة نهائياً", callback_data="adm_back_delsub"))
    m.add(InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home"))
    txt = "📚 إدارة المواد الدراسية — اختر العملية المطلوبة:"
    safe_edit(cid, edit_msg_id, txt, m) if edit_msg_id else bot.send_message(cid, txt, reply_markup=m)

def show_system_settings(cid, uid, edit_msg_id=None):
    if not is_owner(uid):
        txt = "⚠️ إعدادات النظام الحساسة (الصيانة، الحظر، المشرفين) مخصصة لمالك البوت فقط."
        return safe_edit(cid, edit_msg_id, txt) if edit_msg_id else bot.send_message(cid, txt)
    maint = is_maintenance()
    m_txt = "🟢 إيقاف وضع الصيانة (تشغيل البوت)" if maint else "🛠️ تفعيل وضع الصيانة"
    status = "🔴 مفعل (متوقف عن الطلاب)" if maint else "🟢 متوقف (يعمل للجميع)"
    m = InlineKeyboardMarkup()
    m.add(InlineKeyboardButton(m_txt, callback_data="toggle_maint"))
    m.add(InlineKeyboardButton("🚫 حظر مستخدم بالـ ID", callback_data="adm_ban_prompt"), InlineKeyboardButton("✅ فك حظر بالـ ID", callback_data="adm_unban_prompt"))
    m.add(InlineKeyboardButton("👥 إدارة المشرفين المساعدين", callback_data="adm_admins_list"))
    m.add(InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home"))
    txt = f"⚙️ إعدادات النظام:\n\n🛠️ وضع الصيانة: {status}"
    safe_edit(cid, edit_msg_id, txt, m) if edit_msg_id else bot.send_message(cid, txt, reply_markup=m)

def show_pending_contributions(cid):
    rows = q_all("SELECT * FROM contributions WHERE status = 'pending' ORDER BY id ASC LIMIT 10")
    if not rows:
        return bot.send_message(cid, "📥 لا توجد مساهمات طلابية جديدة بانتظار المراجعة.")
    for r in rows:
        cap = f"📥 مساهمة طالب رقم #{r['id']}\n👤 الطالب: {r['full_name']} {r['username']}\n🎓 {r['semester']} | 📚 {r['subject']}\n📂 {r['category']} | 📖 {r['title']}"
        mk = InlineKeyboardMarkup()
        mk.add(InlineKeyboardButton("✅ قبول ونشر في المكتبة", callback_data=f"appr_contrib_{r['id']}"), InlineKeyboardButton("❌ رفض", callback_data=f"rej_contrib_{r['id']}"))
        send_stored_item(cid, r["content_type"], r["file_id"], r["text_content"], caption=cap, reply_markup=mk)

# --- الجزء 12 ---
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
        p = data.split("_")
        chosen = SEMESTERS[int(p[1])]
        set_user_semester(uid, chosen)
        log_activity(c.from_user, "اختيار فصل", chosen)
        bot.answer_callback_query(c.id, f"✅ تم تحديد {chosen} بنجاح!")
        show_subjects_for_user(cid, uid, attachments_only=(int(p[2]) == 1), edit_msg_id=mid)
        return True, True
    if data.startswith("change_sem_"):
        f = int(data.split("_")[2])
        m = InlineKeyboardMarkup()
        for i, s in enumerate(SEMESTERS): m.add(InlineKeyboardButton(f"🎓 {s}", callback_data=f"setsem_{i}_{f}"))
        m.add(InlineKeyboardButton("🔙 رجوع للمواد", callback_data=f"back_subs_{f}"), InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
        safe_edit(cid, mid, "🔄 اختر الفصل الدراسي الجديد:", m)
        return True, False
    if data.startswith("sub_"):
        p = data.split("_")
        if not show_subject_categories(cid, mid, int(p[1]), int(p[2])):
            bot.answer_callback_query(c.id, "⚠️ المادة غير موجودة.", show_alert=True); return True, True
        return True, False
    if data.startswith("submat_"):
        p = data.split("_")
        if not show_category_items(cid, mid, int(p[1]), int(p[2]), ATT_CAT_IDX, 1):
            bot.answer_callback_query(c.id, "⚠️ المادة غير موجودة.", show_alert=True); return True, True
        return True, False
    if data.startswith("cat_"):
        p = data.split("_")
        show_category_items(cid, mid, int(p[1]), int(p[2]), int(p[3]), int(p[4]))
        return True, False
    if data.startswith("lec_"):
        p = data.split("_")
        if not show_lecture_preview(cid, mid, int(p[1]), int(p[2]), int(p[3]), int(p[4]), int(p[5])):
            bot.answer_callback_query(c.id, "⚠️ لم يعد هذا المحتوى موجوداً.", show_alert=True); return True, True
        return True, False
    if data.startswith("show_"):
        p = data.split("_")
        bot.answer_callback_query(c.id, "⏳ جارٍ إرسال المحتوى...")
        b_list = [InlineKeyboardButton("🔙 للمحاضرات", callback_data=f"cat_{p[2]}_{p[3]}_{p[4]}_{p[5]}")]
        b_list.append(InlineKeyboardButton("🔙 للمواد", callback_data="back_subs_1") if int(p[5]) == 1 else InlineKeyboardButton("🔙 للأقسام", callback_data=f"sub_{p[2]}_{p[3]}"))
        send_content_by_id(cid, c.from_user, int(p[1]), back_btns=b_list)
        return True, True
    if data.startswith("open_"):
        bot.answer_callback_query(c.id, "⏳ جارٍ إرسال المحتوى...")
        send_content_by_id(cid, c.from_user, int(data.split("_")[1]))
        return True, True
    if data.startswith("fav_"):
        item_id = int(data.split("_")[1])
        if is_fav(uid, item_id):
            q_exec("DELETE FROM favorites WHERE user_id = ? AND content_id = ?", (uid, item_id))
            msg, new_lbl = "❌ تمت الإزالة من المفضلة.", "⭐ حفظ في المفضلة"
        else:
            q_exec("INSERT INTO favorites (user_id, content_id, created_at) VALUES (?, ?, ?) ON CONFLICT (user_id, content_id) DO NOTHING", (uid, item_id, now_str()))
            msg, new_lbl = "⭐ تم الحفظ في حقيبتك (المفضلة)!", "❌ إزالة من المفضلة"
        try: bot.edit_message_reply_markup(cid, mid, reply_markup=InlineKeyboardMarkup().add(InlineKeyboardButton(new_lbl, callback_data=f"fav_{item_id}")).add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home")))
        except Exception: pass
        bot.answer_callback_query(c.id, msg)
        return True, True
    if data.startswith("readrem_"):
        rem_id = int(data.split("_")[1])
        fn = " ".join(filter(None, [c.from_user.first_name, c.from_user.last_name])).strip() or "مستخدم"
        un = f"@{c.from_user.username}" if c.from_user.username else ""
        q_exec("INSERT INTO reminder_reads (reminder_id, user_id, full_name, username, read_at) VALUES (?, ?, ?, ?, ?) ON CONFLICT (reminder_id, user_id) DO NOTHING", (rem_id, uid, fn, un, now_str()))
        log_activity(c.from_user, "الاطلاع على تذكير", f"تذكير #{rem_id}")
        try: bot.edit_message_reply_markup(cid, mid, reply_markup=InlineKeyboardMarkup().add(InlineKeyboardButton("✅ تم الاطلاع بنجاح", callback_data="noop")))
        except Exception: pass
        bot.answer_callback_query(c.id, "✅ تم تسجيل اطلاعك، شكراً لك!")
        return True, True
    if data.startswith("contrib_sem_"):
        si = int(data.split("_")[2])
        subs, m = get_subjects_by_sem(SEMESTERS[si]), InlineKeyboardMarkup()
        for i, s in enumerate(subs): m.add(InlineKeyboardButton(f"📖 {s}", callback_data=f"contrib_sub_{si}_{i}"))
        m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
        safe_edit(cid, mid, f"📤 مساهمة بملخص ({SEMESTERS[si]})\nاختر المادة:", m)
        return True, False
    if data.startswith("contrib_sub_"):
        p = data.split("_")
        si, subi = int(p[2]), int(p[3])
        m = InlineKeyboardMarkup()
        for i, cat in enumerate(CATEGORIES): m.add(InlineKeyboardButton(f"📂 {cat}", callback_data=f"contrib_cat_{si}_{subi}_{i}"))
        m.add(InlineKeyboardButton("🔙 للمواد", callback_data=f"contrib_sem_{si}"), InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
        safe_edit(cid, mid, "📤 اختر القسم المناسب لمساهمتك:", m)
        return True, False
    if data.startswith("contrib_cat_"):
        p = data.split("_")
        sem = SEMESTERS[int(p[2])]
        user_data[cid] = {"semester": sem, "subject": get_subjects_by_sem(sem)[int(p[3])], "category": CATEGORIES[int(p[4])]}
        user_states[cid] = "contrib_title"
        bot.send_message(cid, "📖 اكتب عنواناً واضحاً للملخص أو الشرح الذي تود المساهمة به:", reply_markup=CANCEL_KB)
        return True, False
    return False, False

# --- الجزء 13 ---
def handle_admin_cb_1(c):
    cid, uid, mid, data = c.message.chat.id, c.from_user.id, c.message.message_id, c.data
    if data == "admin_home":
        bot.answer_callback_query(c.id); send_admin_home(cid); return True, True
    if data == "adm_subs_menu":
        show_manage_subjects(cid, edit_msg_id=mid); return True, False
    if data == "adm_back_addc":
        send_semesters_inline(cid, "➕ اختر الفصل الدراسي لإضافة المحتوى:", "admin_sem_", edit_msg_id=mid); return True, False
    if data == "adm_back_delc":
        send_semesters_inline(cid, "🗑️ اختر الفصل الدراسي لحذف محتوى منه:", "delc_sem_", edit_msg_id=mid); return True, False
    if data == "adm_back_addsub":
        send_semesters_inline(cid, "➕ اختر الفصل لإضافة مادة جديدة:", "addsub_sem_", edit_msg_id=mid, back_cb="adm_subs_menu"); return True, False
    if data == "adm_back_editsub":
        send_semesters_inline(cid, "✏️ اختر الفصل لتعديل اسم مادة:", "editsub_sem_", edit_msg_id=mid, back_cb="adm_subs_menu"); return True, False
    if data == "adm_back_delsub":
        send_semesters_inline(cid, "❌ اختر الفصل لحذف مادة منه:", "delsub_sem_", edit_msg_id=mid, back_cb="adm_subs_menu"); return True, False
    if data.startswith("admin_sem_"):
        si = int(data.split("_")[2])
        subs, m = get_subjects_by_sem(SEMESTERS[si]), InlineKeyboardMarkup()
        for i, s in enumerate(subs): m.add(InlineKeyboardButton(s, callback_data=f"admin_sub_{si}_{i}"))
        m.add(InlineKeyboardButton("🔙 للفصول", callback_data="adm_back_addc"), InlineKeyboardButton("🔙 الإدارة", callback_data="admin_home"))
        safe_edit(cid, mid, f"➕ إضافة محتوى ({SEMESTERS[si]})\nاختر المادة:", m)
        return True, False
    if data.startswith("admin_sub_"):
        p = data.split("_"); si, subi = int(p[2]), int(p[3])
        m = InlineKeyboardMarkup()
        for i, cat in enumerate(CATEGORIES): m.add(InlineKeyboardButton(cat, callback_data=f"admin_cat_{si}_{subi}_{i}"))
        m.add(InlineKeyboardButton("🔙 للمواد", callback_data=f"admin_sem_{si}"), InlineKeyboardButton("🔙 الإدارة", callback_data="admin_home"))
        safe_edit(cid, mid, f"➕ المادة: {get_subjects_by_sem(SEMESTERS[si])[subi]}\nاختر القسم:", m)
        return True, False
    if data.startswith("admin_cat_"):
        p = data.split("_"); sem = SEMESTERS[int(p[2])]
        user_data[cid] = {"semester": sem, "subject": get_subjects_by_sem(sem)[int(p[3])], "category": CATEGORIES[int(p[4])], "files": []}
        user_states[cid] = "admin_add_doc"
        bot.send_message(cid, "👨‍🏫 اكتب اسم الدكتور (أو أرسل: لا يوجد):", reply_markup=CANCEL_KB)
        return True, False
    if data.startswith("notify_new_"):
        item_id = int(data.split("_")[2])
        ref = q_one("SELECT subject, category, title FROM content WHERE id = ?", (item_id,))
        if not ref:
            bot.answer_callback_query(c.id, "⚠️ لم يتم العثور على المحتوى.", show_alert=True); return True, True
        users = q_all("SELECT user_id FROM users WHERE is_banned = 0")
        mk = InlineKeyboardMarkup().add(InlineKeyboardButton("📄 فتح المحتوى مباشرة", callback_data=f"open_{item_id}"))
        msg = f"🆕 تم رفع محتوى جديد في البوت!\n\n📚 المادة: {ref['subject']}\n📂 القسم: {ref['category']}\n📖 العنوان: {ref['title']}"
        ok = 0
        for u in users:
            try: bot.send_message(u["user_id"], msg, reply_markup=mk); ok += 1
            except Exception: pass
        safe_edit(cid, mid, f"✅ تم إرسال إشعار المحتوى الجديد بنجاح إلى ({ok}) طالب.")
        return True, False
    if data.startswith("addsub_sem_"):
        user_data[cid] = {"new_sub_sem": SEMESTERS[int(data.split("_")[2])]}
        user_states[cid] = "admin_save_new_subject"
        bot.send_message(cid, "📚 أرسل اسم المادة الجديدة الآن:", reply_markup=CANCEL_KB)
        return True, False
    if data.startswith("editsub_sem_"):
        si = int(data.split("_")[2]); subs, m = get_subjects_by_sem(SEMESTERS[si]), InlineKeyboardMarkup()
        for i, s in enumerate(subs): m.add(InlineKeyboardButton(f"✏️ {s}", callback_data=f"doeditsub_{si}_{i}"))
        m.add(InlineKeyboardButton("🔙 للفصول", callback_data="adm_back_editsub"), InlineKeyboardButton("🔙 الإدارة", callback_data="admin_home"))
        safe_edit(cid, mid, "✏️ اختر المادة المراد تعديلها:", m)
        return True, False
    if data.startswith("doeditsub_"):
        p = data.split("_"); sem = SEMESTERS[int(p[1])]
        old_s = get_subjects_by_sem(sem)[int(p[2])]
        user_data[cid] = {"edit_old_name": old_s, "edit_sem": sem}
        user_states[cid] = "admin_save_edit_subject"
        bot.send_message(cid, f"✏️ الاسم الحالي: {old_s}\nأرسل الاسم الجديد الآن:", reply_markup=CANCEL_KB)
        return True, False
    if data.startswith("delsub_sem_"):
        si = int(data.split("_")[2]); subs, m = get_subjects_by_sem(SEMESTERS[si]), InlineKeyboardMarkup()
        for i, s in enumerate(subs): m.add(InlineKeyboardButton(f"❌ {s}", callback_data=f"dodelsub_{si}_{i}"))
        m.add(InlineKeyboardButton("🔙 للفصول", callback_data="adm_back_delsub"), InlineKeyboardButton("🔙 الإدارة", callback_data="admin_home"))
        safe_edit(cid, mid, "❌ اختر المادة المراد حذفها نهائياً:", m)
        return True, False
    if data.startswith("dodelsub_"):
        if not is_owner(uid):
            bot.answer_callback_query(c.id, "⚠️ حذف المواد متاح لمالك البوت فقط.", show_alert=True); return True, True
        p = data.split("_"); si, sem = int(p[1]), SEMESTERS[int(p[1])]
        target = get_subjects_by_sem(sem)[int(p[2])]
        q_exec("DELETE FROM custom_subjects WHERE semester = ? AND name = ?", (sem, target))
        q_exec("DELETE FROM content WHERE semester = ? AND subject = ?", (sem, target))
        bot.answer_callback_query(c.id, "✅ تم حذف المادة!", show_alert=True)
        safe_edit(cid, mid, f"✅ تم حذف ({target}) وكل محتوياتها.", InlineKeyboardMarkup().add(InlineKeyboardButton("🔙 للمواد", callback_data=f"delsub_sem_{si}"), InlineKeyboardButton("🔙 الإدارة", callback_data="admin_home")))
        return True, True
    if data.startswith("delc_sem_"):
        si = int(data.split("_")[2]); subs, m = get_subjects_by_sem(SEMESTERS[si]), InlineKeyboardMarkup()
        for i, s in enumerate(subs): m.add(InlineKeyboardButton(s, callback_data=f"delc_sub_{si}_{i}"))
        m.add(InlineKeyboardButton("🔙 للفصول", callback_data="adm_back_delc"), InlineKeyboardButton("🔙 الإدارة", callback_data="admin_home"))
        safe_edit(cid, mid, "🗑️ اختر المادة لحذف محتوى منها:", m)
        return True, False
    if data.startswith("delc_sub_"):
        p = data.split("_"); si, subi = int(p[2]), int(p[3])
        m = InlineKeyboardMarkup()
        for i, cat in enumerate(CATEGORIES): m.add(InlineKeyboardButton(cat, callback_data=f"delc_cat_{si}_{subi}_{i}"))
        m.add(InlineKeyboardButton("🔙 للمواد", callback_data=f"delc_sem_{si}"), InlineKeyboardButton("🔙 الإدارة", callback_data="admin_home"))
        safe_edit(cid, mid, "🗑️ اختر القسم:", m)
        return True, False
    if data.startswith("delc_cat_"):
        p = data.split("_"); si, subi, ci = int(p[2]), int(p[3]), int(p[4])
        sem, sub, cat = SEMESTERS[si], get_subjects_by_sem(SEMESTERS[si])[subi], CATEGORIES[ci]
        rows = q_all("SELECT id, title FROM content WHERE semester = ? AND subject = ? AND category = ?", (sem, sub, cat))
        m = InlineKeyboardMarkup()
        for r in rows: m.add(InlineKeyboardButton(f"❌ {r['title']} (#{r['id']})", callback_data=f"delfinal_{r['id']}_{si}_{subi}_{ci}"))
        m.add(InlineKeyboardButton("🔙 للأقسام", callback_data=f"delc_sub_{si}_{subi}"), InlineKeyboardButton("🔙 الإدارة", callback_data="admin_home"))
        safe_edit(cid, mid, "🗑️ اختر المحتوى المراد حذفه:" if rows else "⏳ لا توجد محتويات هنا.", m)
        return True, False
    if data.startswith("delfinal_"):
        p = data.split("_")
        q_exec("DELETE FROM content WHERE id = ?", (int(p[1]),))
        bot.answer_callback_query(c.id, "✅ تم الحذف!", show_alert=True)
        safe_edit(cid, mid, "✅ تم حذف المحتوى بنجاح.", InlineKeyboardMarkup().add(InlineKeyboardButton("🔙 للقائمة", callback_data=f"delc_cat_{p[2]}_{p[3]}_{p[4]}"), InlineKeyboardButton("🔙 الإدارة", callback_data="admin_home")))
        return True, True
    return False, False

# --- الجزء 14 ---
def handle_admin_cb_2(c):
    cid, uid, mid, data = c.message.chat.id, c.from_user.id, c.message.message_id, c.data
    if data == "adm_stats": show_admin_stats(cid, edit_msg_id=mid); return True, False
    if data.startswith("adm_users_"): show_users_page(cid, mid, int(data.split("_")[2])); return True, False
    if data.startswith("adm_uact_"):
        if not show_user_activity(cid, mid, int(data.split("_")[2])):
            bot.answer_callback_query(c.id, "⚠️ المستخدم غير موجود.", show_alert=True); return True, True
        return True, False
    if data == "adm_recent_act": show_recent_activity(cid, mid); return True, False
    if data == "adm_top_cnt": show_top_content(cid, mid); return True, False
    if data == "adm_export_csv":
        bot.answer_callback_query(c.id, "⏳ جارٍ تجهيز ملف Excel...")
        export_users_csv(cid); return True, True
    if data == "adm_rem_list": show_reminders_report_list(cid, mid); return True, False
    if data.startswith("remreads_"): show_reminder_readers(cid, mid, int(data.split("_")[1])); return True, False
    if data == "adm_add_exam":
        user_states[cid] = "admin_exam_subj"; user_data[cid] = {}
        bot.send_message(cid, "📚 اكتب اسم المادة الخاصة بالاختبار أو التكليف:", reply_markup=CANCEL_KB)
        return True, False
    if data.startswith("delexam_"):
        q_exec("DELETE FROM exams WHERE id = ?", (int(data.split("_")[1]),))
        bot.answer_callback_query(c.id, "✅ تم حذف الموعد!", show_alert=True)
        show_exams(cid, edit_msg_id=mid, admin_mode=True); return True, True
    if data.startswith("appr_contrib_"):
        rid = int(data.split("_")[2])
        r = q_one("SELECT * FROM contributions WHERE id = ? AND status = 'pending'", (rid,))
        if not r: bot.answer_callback_query(c.id, "⚠️ تمت معالجة هذه المساهمة مسبقاً.", show_alert=True); return True, True
        new_id = q_insert(
            "INSERT INTO content (semester, subject, category, doctor, title, notes, content_type, file_id, text_content, added_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (r["semester"], r["subject"], r["category"], f"مساهمة الطالب: {r['full_name']}", r["title"], "مساهمة طلابية معتمدة", r["content_type"], r["file_id"], r["text_content"], str(r["user_id"]), now_str()),
        )
        q_exec("UPDATE contributions SET status = 'approved' WHERE id = ?", (rid,))
        try: bot.send_message(r["user_id"], f"🎉 تم قبول ونشر مساهمتك ({r['title']}) في مادة ({r['subject']})! شكراً لتعاونك مع دفعتك.")
        except Exception: pass
        mk = InlineKeyboardMarkup().add(InlineKeyboardButton("📢 إشعار الطلاب بهذا المحتوى", callback_data=f"notify_new_{new_id}"))
        bot.send_message(cid, f"✅ تم اعتماد ونشر المساهمة #{rid} بنجاح.", reply_markup=mk)
        return True, False
    if data.startswith("rej_contrib_"):
        rid = int(data.split("_")[2])
        r = q_one("SELECT user_id, title FROM contributions WHERE id = ?", (rid,))
        q_exec("UPDATE contributions SET status = 'rejected' WHERE id = ?", (rid,))
        if r:
            try: bot.send_message(r["user_id"], f"ℹ️ نعتذر، لم يتم قبول المساهمة ({r['title']}) حالياً. شكراً لمبادرتك!")
            except Exception: pass
        bot.answer_callback_query(c.id, "❌ تم رفض المساهمة.", show_alert=True)
        return True, True
    if data.startswith("replyq_"):
        qid = int(data.split("_")[1]); user_states[cid] = f"replying_q_{qid}"
        bot.send_message(cid, f"💬 اكتب إجابتك للسؤال #{qid} الآن:", reply_markup=CANCEL_KB)
        return True, False
    if data == "adm_settings": show_system_settings(cid, uid, edit_msg_id=mid); return True, False
    if data == "toggle_maint":
        if not is_owner(uid): bot.answer_callback_query(c.id, "⚠️ لمالك البوت فقط.", show_alert=True); return True, True
        nv = "0" if is_maintenance() else "1"
        q_exec("INSERT INTO settings (key, content_type, file_id, text_content) VALUES ('maintenance', 'text', '', ?) ON CONFLICT (key) DO UPDATE SET text_content = EXCLUDED.text_content", (nv,))
        show_system_settings(cid, uid, edit_msg_id=mid); return True, False
    if data.startswith("toggle_ban_"):
        if not is_owner(uid): bot.answer_callback_query(c.id, "⚠️ لمالك البوت فقط.", show_alert=True); return True, True
        tuid = int(data.split("_")[2])
        if is_owner(tuid): bot.answer_callback_query(c.id, "⚠️ لا يمكن حظر المالك!", show_alert=True); return True, True
        cur = q_one("SELECT is_banned FROM users WHERE user_id = ?", (tuid,))
        nv = 0 if (cur and cur["is_banned"] == 1) else 1
        q_exec("UPDATE users SET is_banned = ? WHERE user_id = ?", (nv, tuid))
        bot.answer_callback_query(c.id, "🚫 تم الحظر!" if nv else "✅ تم فك الحظر!", show_alert=True)
        show_user_activity(cid, mid, tuid); return True, True
    if data in ("adm_ban_prompt", "adm_unban_prompt"):
        if not is_owner(uid): bot.answer_callback_query(c.id, "⚠️ لمالك البوت فقط.", show_alert=True); return True, True
        user_states[cid] = "admin_ban_id" if data == "adm_ban_prompt" else "admin_unban_id"
        bot.send_message(cid, "🔢 أرسل رقم الـ ID الخاص بالمستخدم الآن:", reply_markup=CANCEL_KB); return True, False
    if data == "adm_admins_list":
        if not is_owner(uid): bot.answer_callback_query(c.id, "⚠️ لمالك البوت فقط.", show_alert=True); return True, True
        rows = q_all("SELECT * FROM admins ORDER BY added_at DESC")
        m = InlineKeyboardMarkup()
        for r in rows: m.add(InlineKeyboardButton(f"❌ إزالة مشرف: {r['full_name'] or r['user_id']}", callback_data=f"del_admin_{r['user_id']}"))
        m.add(InlineKeyboardButton("➕ إضافة مشرف جديد بالـ ID", callback_data="adm_add_admin"))
        m.add(InlineKeyboardButton("🔙 للإعدادات", callback_data="adm_settings"), InlineKeyboardButton("🔙 الإدارة", callback_data="admin_home"))
        safe_edit(cid, mid, f"👥 المشرفين المساعدين ({len(rows)}):", m); return True, False
    if data == "adm_add_admin":
        if not is_owner(uid): bot.answer_callback_query(c.id, "⚠️ لمالك البوت فقط.", show_alert=True); return True, True
        user_states[cid] = "admin_add_admin_id"
        bot.send_message(cid, "🔢 أرسل رقم الـ ID للشخص الذي تريد تعيينه مشرفاً مساعداً:", reply_markup=CANCEL_KB); return True, False
    if data.startswith("del_admin_"):
        if not is_owner(uid): bot.answer_callback_query(c.id, "⚠️ لمالك البوت فقط.", show_alert=True); return True, True
        q_exec("DELETE FROM admins WHERE user_id = ?", (int(data.split("_")[2]),))
        bot.answer_callback_query(c.id, "✅ تمت إزالة المشرف.", show_alert=True)
        show_system_settings(cid, uid, edit_msg_id=mid); return True, True
    return False, False

def handle_callback(c):
    register_user(c.from_user)
    if check_blocked_or_maint(c.message.chat.id, c.from_user.id, cb_id=c.id): return
    answered = False
    try:
        handled, answered = handle_student_cb(c)
        if not handled:
            if not is_admin(c.from_user.id):
                bot.answer_callback_query(c.id, "⚠️ هذا الإجراء مخصص للإدارة فقط.", show_alert=True); answered = True
            else:
                for fn in (handle_admin_cb_1, handle_admin_cb_2):
                    handled, answered = fn(c)
                    if handled: break
        if not answered: bot.answer_callback_query(c.id)
    except Exception as e:
        logger.error(f"Callback error ({c.data}): {e}")
        if not answered:
            try: bot.answer_callback_query(c.id)
            except Exception: pass

# --- الجزء 15 ---
def start_cmd(m):
    register_user(m.from_user)
    if check_blocked_or_maint(m.chat.id, m.from_user.id): return
    log_activity(m.from_user, "دخول البوت", "/start")
    send_home(m.chat.id)

def handle_admin_access(m):
    register_user(m.from_user)
    if is_admin(m.from_user.id): send_admin_home(m.chat.id)
    else: bot.send_message(m.chat.id, "⚠️ هذه القائمة خاصة بإدارة البوت فقط.")

def handle_admin_menu_btn(m, txt):
    cid, uid = m.chat.id, m.from_user.id
    user_states[cid] = "admin_menu"; user_data.pop(cid, None)
    if txt == "➕ إضافة محتوى": return send_semesters_inline(cid, "➕ اختر الفصل الدراسي لإضافة المحتوى:", "admin_sem_")
    if txt == "🗑️ حذف محتوى": return send_semesters_inline(cid, "🗑️ اختر الفصل الدراسي لحذف محتوى:", "delc_sem_")
    if txt == "📚 إدارة المواد": return show_manage_subjects(cid)
    if txt == "⏳ إدارة الاختبارات": return show_exams(cid, admin_mode=True)
    if txt == "📊 الإحصائيات والنشاط": return show_admin_stats(cid)
    if txt == "📥 مساهمات الطلاب": return show_pending_contributions(cid)
    if txt == "⚙️ إعدادات النظام": return show_system_settings(cid, uid)
    if txt == "📅 تحديث الجدول":
        user_states[cid] = "admin_save_schedule"
        return bot.send_message(cid, "📅 أرسل الجدول الدراسي الجديد (صورة، PDF، أو نص):", reply_markup=CANCEL_KB)
    if txt == "🔔 إرسال تذكير":
        user_states[cid] = "admin_send_reminder"
        return bot.send_message(cid, "🔔 اكتب نص التذكير لإرساله لجميع المشتركين الآن:", reply_markup=CANCEL_KB)
    if txt == "💬 أسئلة الطلاب":
        rows = q_all("SELECT * FROM questions ORDER BY id DESC LIMIT 15")
        if not rows: return bot.send_message(cid, "📭 لا توجد أسئلة حالياً.")
        for r in rows:
            icon = "✅" if r["status"] == "تم الرد" else "⏳"
            msg = f"❓ سؤال #{r['id']} ({icon} {r['status']})\n👤 الطالب: {r['username'] or r['user_id']}\n📝 السؤال:\n{r['question']}"
            if r["answer"]: msg += f"\n\n💬 الرد:\n{r['answer']}"
            bot.send_message(cid, msg, reply_markup=InlineKeyboardMarkup().add(InlineKeyboardButton(f"💬 الرد على #{r['id']}", callback_data=f"replyq_{r['id']}")))

def handle_home_menu_btn(m, txt):
    cid, uid = m.chat.id, m.from_user.id
    user_states.pop(cid, None); user_data.pop(cid, None)
    if txt == "📚 المواد التعليمية": return show_subjects_for_user(cid, uid, attachments_only=False)
    if txt == "📎 الملحقات": return show_subjects_for_user(cid, uid, attachments_only=True)
    if txt == "🆕 آخر الإضافات": log_activity(m.from_user, "تصفح", "آخر الإضافات"); return show_latest_additions(cid)
    if txt == "⭐ حقيبتي (المفضلة)": return show_favorites(cid, uid)
    if txt == "⏳ الاختبارات والتكاليف": log_activity(m.from_user, "تصفح", "الاختبارات والتكاليف"); return show_exams(cid)
    if txt == "🔍 بحث في المكتبة":
        user_states[cid] = "search_lib"
        return bot.send_message(cid, "🔍 اكتب كلمة البحث الآن (اسم محاضرة، مادة، أو دكتور):", reply_markup=CANCEL_KB)
    if txt == "📤 مساهمة بملخص":
        return send_semesters_inline(cid, "📤 شكراً لمبادرتك! اختر الفصل الدراسي للملخص:", "contrib_sem_", back_cb="go_home")
    if txt == "📅 الجدول الدراسي":
        log_activity(m.from_user, "عرض", "الجدول الدراسي")
        row = q_one("SELECT * FROM settings WHERE key = 'schedule'")
        if not row: return bot.send_message(cid, "📅 لم يتم رفع الجدول الدراسي بعد.")
        return send_stored_item(cid, row["content_type"], row["file_id"], row["text_content"], caption="📅 الجدول الدراسي — قسم تكنولوجيا المعلومات (IT) موازي")
    if txt == "❓ طرح السؤال":
        user_states[cid] = "ask_q"
        return bot.send_message(cid, "❓ اكتب سؤالك الآن وسيتم إرساله للإدارة:", reply_markup=CANCEL_KB)
    if txt == "💬 متابعة السؤال":
        rows = q_all("SELECT * FROM questions WHERE user_id = ? ORDER BY id DESC LIMIT 10", (uid,))
        if not rows: return bot.send_message(cid, "📭 لم تقم بطرح أي أسئلة بعد.")
        parts = ["💬 سجل أسئلتك:\n"] + [f"🔹 #{r['id']} ({'✅' if r['status']=='تم الرد' else '⏳'} {r['status']})\n❓ {r['question']}\n💡 {r['answer'] or 'لم يتم الرد بعد'}\n━━━━━━━━━━━━" for r in rows]
        return bot.send_message(cid, "\n".join(parts))
    if txt == "🔔 التذكيرات":
        rows = q_all("SELECT * FROM reminders ORDER BY id DESC LIMIT 10")
        if not rows: return bot.send_message(cid, "🔔 لا توجد تذكيرات حالياً.")
        parts = ["🔔 آخر التذكيرات:\n"] + [f"📌 {r['reminder']}\n🕒 {r['date_str']}\n━━━━━━━━━━━━" for r in rows]
        return bot.send_message(cid, "\n".join(parts))
    if txt == "👨‍💻 مطور البوت":
        return bot.send_message(cid, "👨‍💻 مطور البوت:\nم/ محمد الظاهر\n\n🎓 جامعة إقليم سبأ — كلية تكنولوجيا المعلومات\n💻 قسم تكنولوجيا المعلومات (IT) — المستوى الأول (موازي)")

def handle_states_1(m, st, txt):
    cid, uid = m.chat.id, m.from_user.id
    if st == "search_lib":
        if not txt: return bot.send_message(cid, "⚠️ اكتب كلمة للبحث.", reply_markup=CANCEL_KB) or True
        user_states.pop(cid, None); do_search(cid, m.from_user, txt); return True
    if st == "ask_q":
        if not txt: return bot.send_message(cid, "⚠️ اكتب سؤالك كنص.", reply_markup=CANCEL_KB) or True
        un = f"@{m.from_user.username}" if m.from_user.username else (m.from_user.first_name or str(uid))
        qid = q_insert("INSERT INTO questions (user_id, username, question) VALUES (?, ?, ?)", (uid, un, txt))
        log_activity(m.from_user, "طرح سؤال", f"سؤال #{qid}")
        user_states.pop(cid, None)
        bot.send_message(cid, f"✅ تم استلام سؤالك (رقم #{qid}).", reply_markup=kb(HOME_ITEMS))
        if ADMIN_ID:
            try: bot.send_message(ADMIN_ID, f"📩 سؤال جديد (#{qid}) من {un}:\n\n{txt}", reply_markup=InlineKeyboardMarkup().add(InlineKeyboardButton(f"💬 الرد على #{qid}", callback_data=f"replyq_{qid}")))
            except Exception: pass
        return True
    if st.startswith("replying_q_") and is_admin(uid):
        if not txt: return bot.send_message(cid, "⚠️ أرسل الرد كنص.", reply_markup=CANCEL_KB) or True
        qid = int(st.replace("replying_q_", ""))
        row = q_one("SELECT user_id, question FROM questions WHERE id = ?", (qid,))
        if row:
            q_exec("UPDATE questions SET answer = ?, status = 'تم الرد' WHERE id = ?", (txt, qid))
            try: bot.send_message(row["user_id"], f"📩 تم الرد على سؤالك (#{qid}):\n\n❓ {row['question']}\n💬 الإجابة:\n{txt}")
            except Exception: pass
        user_states[cid] = "admin_menu"
        bot.send_message(cid, f"✅ تم حفظ وإرسال الرد للسؤال #{qid}.", reply_markup=kb(ADMIN_ITEMS))
        return True
    if st == "contrib_title":
        if not txt: return bot.send_message(cid, "⚠️ اكتب العنوان كنص.", reply_markup=CANCEL_KB) or True
        user_data.setdefault(cid, {})["title"] = txt; user_states[cid] = "contrib_file"
        bot.send_message(cid, "📎 أرسل الآن ملف الملخص (PDF، صورة، فيديو، أو نص):", reply_markup=CANCEL_KB); return True
    if st == "contrib_file":
        ct, fid, tc = extract_media(m)
        if not ct: return bot.send_message(cid, "⚠️ نوع الملف غير مدعوم.", reply_markup=CANCEL_KB) or True
        d = user_data.get(cid, {})
        fn = " ".join(filter(None, [m.from_user.first_name, m.from_user.last_name])).strip() or "طالب"
        un = f"@{m.from_user.username}" if m.from_user.username else ""
        rid = q_insert("INSERT INTO contributions (user_id, full_name, username, semester, subject, category, title, content_type, file_id, text_content, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (uid, fn, un, d.get("semester", ""), d.get("subject", ""), d.get("category", ""), d.get("title", "ملخص"), ct, fid, tc, now_str()))
        log_activity(m.from_user, "إرسال مساهمة", d.get("title", ""))
        user_states.pop(cid, None); user_data.pop(cid, None)
        bot.send_message(cid, "✅ تم استلام مساهمتك بنجاح! ستظهر للطلاب فور مراجعتها من الإدارة.", reply_markup=kb(HOME_ITEMS))
        if ADMIN_ID:
            try: bot.send_message(ADMIN_ID, f"📥 وصلت مساهمة طلابية جديدة (#{rid}) من {fn}.\nراجعها من زر (📥 مساهمات الطلاب).")
            except Exception: pass
        return True
    if st == "admin_add_doc" and is_admin(uid):
        if not txt: return bot.send_message(cid, "⚠️ اكتب اسم الدكتور.", reply_markup=CANCEL_KB) or True
        user_data.setdefault(cid, {})["doctor"] = txt; user_states[cid] = "admin_add_title"
        bot.send_message(cid, "📖 اكتب عنوان المحاضرة أو الملف:", reply_markup=CANCEL_KB); return True
    if st == "admin_add_title" and is_admin(uid):
        if not txt: return bot.send_message(cid, "⚠️ اكتب العنوان.", reply_markup=CANCEL_KB) or True
        user_data.setdefault(cid, {})["title"] = txt; user_states[cid] = "admin_add_notes"
        bot.send_message(cid, "📝 اكتب ملاحظات إضافية (أو: لا يوجد):", reply_markup=CANCEL_KB); return True
    if st == "admin_add_notes" and is_admin(uid):
        if not txt: return bot.send_message(cid, "⚠️ اكتب الملاحظات أو (لا يوجد).", reply_markup=CANCEL_KB) or True
        user_data.setdefault(cid, {})["notes"] = txt; user_data[cid]["files"] = []; user_states[cid] = "admin_add_files"
        bot.send_message(cid, "📦 الرفع الجماعي جاهز!\nأرسل الآن ملفاً واحداً أو عدة ملفات/صور/فيديوهات/نصوص متتالية، وعند الانتهاء اضغط (✅ حفظ وإنهاء الرفع):", reply_markup=BULK_KB)
        return True
    if st == "admin_add_files" and is_admin(uid):
        d = user_data.get(cid, {})
        if txt == DONE_UPLOAD_BTN:
            files = d.get("files", [])
            if not files: return bot.send_message(cid, "⚠️ لم ترسل أي ملف بعد! أرسل ملفاً واحداً على الأقل أو اضغط إلغاء.", reply_markup=BULK_KB) or True
            first_id = 0
            for ct, fid, tc in files:
                nid = q_insert("INSERT INTO content (semester, subject, category, doctor, title, notes, content_type, file_id, text_content, added_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (d.get("semester", ""), d.get("subject", ""), d.get("category", ""), d.get("doctor", "لا يوجد"), d.get("title", "بدون عنوان"), d.get("notes", "لا يوجد"), ct, fid, tc, str(uid), now_str()))
                if not first_id: first_id = nid
            user_states[cid] = "admin_menu"; user_data.pop(cid, None)
            bot.send_message(cid, f"✅ تم حفظ ({len(files)}) ملف/محتوى في المكتبة بنجاح!", reply_markup=kb(ADMIN_ITEMS))
            mk = InlineKeyboardMarkup().add(InlineKeyboardButton("📢 إرسال إشعار للطلاب الآن", callback_data=f"notify_new_{first_id}"), InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home"))
            bot.send_message(cid, "هل تريد إرسال إشعار فوري للطلاب بوجود هذا المحتوى الجديد؟", reply_markup=mk)
            return True
        ct, fid, tc = extract_media(m)
        if not ct: return bot.send_message(cid, "⚠️ نوع غير مدعوم.", reply_markup=BULK_KB) or True
        d.setdefault("files", []).append((ct, fid, tc))
        bot.send_message(cid, f"✅ تم استلام الملف رقم ({len(d['files'])}).\nأرسل ملفاً آخر أو اضغط (✅ حفظ وإنهاء الرفع).", reply_markup=BULK_KB)
        return True
    return False

# --- الجزء 16 (الأخير) ---
def handle_states_2(m, st, txt):
    cid, uid = m.chat.id, m.from_user.id
    if st == "admin_save_new_subject" and is_admin(uid):
        if not txt: return bot.send_message(cid, "⚠️ اكتب اسم المادة.", reply_markup=CANCEL_KB) or True
        sem = user_data.get(cid, {}).get("new_sub_sem", SEMESTERS[0])
        if q_one("SELECT 1 AS ok FROM custom_subjects WHERE semester = ? AND name = ?", (sem, txt)):
            bot.send_message(cid, f"⚠️ المادة ({txt}) موجودة مسبقاً.", reply_markup=kb(ADMIN_ITEMS))
        else:
            q_exec("INSERT INTO custom_subjects (semester, name) VALUES (?, ?)", (sem, txt))
            bot.send_message(cid, f"✅ تم إضافة المادة ({txt}) بنجاح.", reply_markup=kb(ADMIN_ITEMS))
        user_states[cid] = "admin_menu"; user_data.pop(cid, None); return True
    if st == "admin_save_edit_subject" and is_admin(uid):
        if not txt: return bot.send_message(cid, "⚠️ اكتب الاسم الجديد.", reply_markup=CANCEL_KB) or True
        old_n, sem = user_data.get(cid, {}).get("edit_old_name", ""), user_data.get(cid, {}).get("edit_sem", "")
        q_exec("UPDATE custom_subjects SET name = ? WHERE semester = ? AND name = ?", (txt, sem, old_n))
        q_exec("UPDATE content SET subject = ? WHERE semester = ? AND subject = ?", (txt, sem, old_n))
        user_states[cid] = "admin_menu"; user_data.pop(cid, None)
        bot.send_message(cid, f"✅ تم التعديل إلى ({txt}) بنجاح.", reply_markup=kb(ADMIN_ITEMS)); return True
    if st == "admin_save_schedule" and is_admin(uid):
        ct, fid, tc = extract_media(m)
        if not ct: return bot.send_message(cid, "⚠️ أرسل صورة أو PDF أو نص للجدول.", reply_markup=CANCEL_KB) or True
        q_exec("INSERT INTO settings (key, content_type, file_id, text_content) VALUES ('schedule', ?, ?, ?) ON CONFLICT (key) DO UPDATE SET content_type = EXCLUDED.content_type, file_id = EXCLUDED.file_id, text_content = EXCLUDED.text_content", (ct, fid, tc))
        user_states[cid] = "admin_menu"; bot.send_message(cid, "✅ تم تحديث الجدول الدراسي بنجاح!", reply_markup=kb(ADMIN_ITEMS)); return True
    if st == "admin_send_reminder" and is_admin(uid):
        if not txt: return bot.send_message(cid, "⚠️ اكتب نص التذكير.", reply_markup=CANCEL_KB) or True
        rem_id = q_insert("INSERT INTO reminders (reminder, date_str) VALUES (?, ?)", (txt, now_str()))
        all_u = q_all("SELECT user_id, full_name, username FROM users WHERE is_banned = 0")
        ok, fail = [], []
        rem_kb = InlineKeyboardMarkup().add(InlineKeyboardButton("✅ تم الاطلاع", callback_data=f"readrem_{rem_id}"))
        for u in all_u:
            lbl = f"{u['full_name'] or 'مستخدم'} ({u['username'] or u['user_id']})"
            try: bot.send_message(u["user_id"], f"🔔 تذكير جديد:\n\n{txt}", reply_markup=rem_kb); ok.append(lbl)
            except Exception: fail.append(lbl)
        user_states[cid] = "admin_menu"
        rep = [f"✅ تم إرسال التذكير (#{rem_id})\n📨 استلمه ({len(ok)}) | ❌ لم يصل ({len(fail)})"]
        bot.send_message(cid, "تم العودة للوحة الإدارة.", reply_markup=kb(ADMIN_ITEMS))
        bot.send_message(cid, "\n".join(rep), reply_markup=InlineKeyboardMarkup().add(InlineKeyboardButton("👁️ من قرأ التذكير", callback_data=f"remreads_{rem_id}"), InlineKeyboardButton("🔙 لوحة الإدارة", callback_data="admin_home")))
        return True
    if st == "admin_exam_subj" and is_admin(uid):
        if not txt: return bot.send_message(cid, "⚠️ اكتب اسم المادة.", reply_markup=CANCEL_KB) or True
        user_data[cid] = {"subject": txt}; user_states[cid] = "admin_exam_title"
        bot.send_message(cid, "📝 اكتب عنوان الاختبار أو التكليف (مثال: اختبار نصفي):", reply_markup=CANCEL_KB); return True
    if st == "admin_exam_title" and is_admin(uid):
        if not txt: return bot.send_message(cid, "⚠️ اكتب العنوان.", reply_markup=CANCEL_KB) or True
        user_data[cid]["title"] = txt; user_states[cid] = "admin_exam_date"
        bot.send_message(cid, "📅 اكتب الموعد بصيغة: YYYY-MM-DD HH:MM\nمثال: 2027-01-15 09:00", reply_markup=CANCEL_KB); return True
    if st == "admin_exam_date" and is_admin(uid):
        if not txt: return bot.send_message(cid, "⚠️ اكتب التاريخ.", reply_markup=CANCEL_KB) or True
        user_data[cid]["due_date"] = txt; user_states[cid] = "admin_exam_notes"
        bot.send_message(cid, "📌 اكتب ملاحظات إضافية (القاعة، المطلوب.. أو: لا يوجد):", reply_markup=CANCEL_KB); return True
    if st == "admin_exam_notes" and is_admin(uid):
        d = user_data.get(cid, {})
        q_exec("INSERT INTO exams (title, subject, due_date, notes) VALUES (?, ?, ?, ?)", (d.get("title", ""), d.get("subject", ""), d.get("due_date", ""), txt or "لا يوجد"))
        user_states[cid] = "admin_menu"; user_data.pop(cid, None)
        bot.send_message(cid, "✅ تم إضافة موعد الاختبار/التكليف بنجاح!", reply_markup=kb(ADMIN_ITEMS)); return True
    if st in ("admin_ban_id", "admin_unban_id", "admin_add_admin_id") and is_owner(uid):
        if not txt.isdigit(): return bot.send_message(cid, "⚠️ أرسل رقم ID صحيحاً (أرقام فقط).", reply_markup=CANCEL_KB) or True
        tid = int(txt)
        if st == "admin_ban_id":
            if is_owner(tid): bot.send_message(cid, "⚠️ لا يمكن حظر مالك البوت!", reply_markup=kb(ADMIN_ITEMS))
            else:
                q_exec("INSERT INTO users (user_id, full_name, joined_at, is_banned) VALUES (?, 'مستخدم', ?, 1) ON CONFLICT (user_id) DO UPDATE SET is_banned = 1", (tid, now_str()))
                bot.send_message(cid, f"🚫 تم حظر المستخدم ({tid}) بنجاح.", reply_markup=kb(ADMIN_ITEMS))
        elif st == "admin_unban_id":
            q_exec("UPDATE users SET is_banned = 0 WHERE user_id = ?", (tid,))
            bot.send_message(cid, f"✅ تم فك الحظر عن ({tid}).", reply_markup=kb(ADMIN_ITEMS))
        else:
            u = q_one("SELECT full_name FROM users WHERE user_id = ?", (tid,))
            q_exec("INSERT INTO admins (user_id, full_name, added_at) VALUES (?, ?, ?) ON CONFLICT (user_id) DO UPDATE SET full_name = EXCLUDED.full_name", (tid, u["full_name"] if u else str(tid), now_str()))
            bot.send_message(cid, f"✅ تم تعيين ({tid}) كمشرف مساعد بنجاح! يمكنه الآن إرسال /admin.", reply_markup=kb(ADMIN_ITEMS))
        user_states[cid] = "admin_menu"; return True
    return False

def handle_all_msgs(m):
    cid, uid = m.chat.id, m.from_user.id
    register_user(m.from_user)
    if check_blocked_or_maint(cid, uid): return
    txt = m.text.strip() if m.text else ""
    st = user_states.get(cid)
    if txt in [CANCEL_BTN, "إلغاء", "/cancel", "cancel"]:
        user_states.pop(cid, None); user_data.pop(cid, None)
        if is_admin(uid) and st and st not in ("ask_q", "search_lib", "contrib_title", "contrib_file"):
            return bot.send_message(cid, "✅ تم الإلغاء والرجوع للوحة الإدارة.", reply_markup=kb(ADMIN_ITEMS))
        return bot.send_message(cid, "✅ تم الإلغاء والرجوع للقائمة الرئيسية.", reply_markup=kb(HOME_ITEMS))
    if st == "admin_add_files" and is_admin(uid):
        handle_states_1(m, st, txt); return
    if txt == "🏠 القائمة الرئيسية": return send_home(cid)
    if is_admin(uid) and txt in ADMIN_ITEMS: return handle_admin_menu_btn(m, txt)
    if txt in HOME_ITEMS: return handle_home_menu_btn(m, txt)
    if st and (handle_states_1(m, st, txt) or handle_states_2(m, st, txt)): return
    menu = ADMIN_ITEMS if (is_admin(uid) and st == "admin_menu") else HOME_ITEMS
    bot.send_message(cid, "اختر من الأزرار بالأسفل أو أرسل /start للعودة للقائمة الرئيسية.", reply_markup=kb(menu))

if bot:
    bot.register_message_handler(start_cmd, commands=["start"])
    bot.register_message_handler(handle_admin_access, commands=["admin"])
    bot.register_message_handler(handle_admin_access, func=lambda m: bool(m.text and m.text.strip().lower() in ["admin", "ادمن", "أدمن", "⚙️ لوحة الإدارة"]))
    bot.register_callback_query_handler(handle_callback, func=lambda c: True)
    bot.register_message_handler(handle_all_msgs, func=lambda m: True, content_types=["text", "document", "video", "photo", "audio", "voice"])

def run_bot():
    if not bot: logger.error("TELEGRAM_BOT_TOKEN غير مضبوط!"); return
    try: bot.remove_webhook()
    except Exception as e: logger.warning(e)
    while True:
        try: bot.infinity_polling(timeout=20, long_polling_timeout=10, skip_pending=True)
        except Exception as e: logger.error(f"Polling error: {e}"); time.sleep(5)

_bot_started = False
if not _bot_started and bot:
    _bot_started = True
    threading.Thread(target=run_bot, daemon=True).start()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))
