import os
import sqlite3
import threading
import logging
import time
from datetime import datetime
import telebot
from flask import Flask
from telebot.types import ReplyKeyboardMarkup, KeyboardButton, InlineKeyboardMarkup, InlineKeyboardButton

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
HOME_ITEMS = [
    "📚 المواد التعليمية", "📎 الملحقات", "📅 الجدول الدراسي",
    "❓ طرح السؤال", "💬 متابعة السؤال", "🔔 التذكيرات", "👨‍💻 مطور البوت"
]
ADMIN_ITEMS = [
    "➕ إضافة محتوى", "🗑️ حذف محتوى", "📚 إضافة مادة جديدة",
    "✏️ تعديل مادة", "❌ حذف مادة", "📅 تحديث الجدول",
    "🔔 إرسال تذكير", "💬 أسئلة الطلاب", "🏠 القائمة الرئيسية"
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
        conn.execute("CREATE TABLE IF NOT EXISTS users (user_id INTEGER PRIMARY KEY)")

def init_default_subjects():
    default_subs = {
        "الفصل الدراسي الأول": ["مهارة اللغة العربية", "مهارة اللغة الإنجليزية", "التفاضل والتكامل", "الفيزياء العامة وحوسبة", "مقدمة في الحوسبة", "مهارات الحاسوب"],
        "الفصل الدراسي الثاني": ["مهارة اللغة العربية 102", "مهارة اللغة الإنجليزية 102", "البرمجة وحل المسائل", "الرياضيات المتقطعة", "المنطق الرقمي وتنظيم الحاسوب", "مهارات عامة"]
    }
    with db() as conn:
        for sem, subs in default_subs.items():
            if conn.execute("SELECT COUNT(*) FROM custom_subjects WHERE semester = ?", (sem,)).fetchone()[0] == 0:
                for s in subs:
                    conn.execute("INSERT INTO custom_subjects (semester, name) VALUES (?, ?)", (sem, s))

init_db()
init_default_subjects()

def register_user(user_id):
    try:
        with db() as conn:
            conn.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (user_id,))
    except Exception as e:
        logger.error(e)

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
# --- الجزء 3 ---
def kb(items, cols=2):
    m = ReplyKeyboardMarkup(resize_keyboard=True, row_width=cols)
    for i in range(0, len(items), cols):
        m.row(*[KeyboardButton(x) for x in items[i:i+cols]])
    return m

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
    elif content_type == "photo": bot.send_photo(chat_id, file_id, caption=caption[:1024])
    elif content_type == "document": bot.send_document(chat_id, file_id, caption=caption[:1024])
    elif content_type == "video": bot.send_video(chat_id, file_id, caption=caption[:1024])
    elif content_type == "audio": bot.send_audio(chat_id, file_id, caption=caption[:1024])
    elif content_type == "voice": bot.send_voice(chat_id, file_id, caption=caption[:1024])

def send_home(chat_id):
    user_states.pop(chat_id, None)
    user_data.pop(chat_id, None)
    if bot:
        bot.send_message(chat_id, "🎓 جامعة إقليم سبأ — كلية تكنولوجيا المعلومات\n💻 قسم تكنولوجيا المعلومات (IT) — المستوى الأول (موازي)\n\nاختر الخدمة التي تريدها:", reply_markup=kb(HOME_ITEMS))

def show_subjects_for_user(chat_id, user_id, attachments_only=False):
    sem = get_user_semester(user_id)
    if not sem:
        m = InlineKeyboardMarkup()
        cb_p = "setsematt_" if attachments_only else "setsem_"
        for i, s in enumerate(SEMESTERS):
            m.add(InlineKeyboardButton(f"🎓 {s}", callback_data=f"{cb_p}{i}"))
        bot.send_message(chat_id, "👋 أهلاً بك! يرجى اختيار فصلك الدراسي (لمرة واحدة ويمكنك تغييره لاحقاً):", reply_markup=m)
        return
    subs = get_subjects_by_sem(sem)
    m = InlineKeyboardMarkup()
    if not subs:
        m.add(InlineKeyboardButton("🔄 تغيير الفصل الدراسي", callback_data="change_my_sem"), InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
        bot.send_message(chat_id, f"📚 {sem}\n\n⏳ لا توجد مواد دراسية مضافة حالياً.", reply_markup=m)
    else:
        sem_idx = SEMESTERS.index(sem) if sem in SEMESTERS else 0
        p = "submat_" if attachments_only else "sub_"
        for i, s in enumerate(subs):
            m.add(InlineKeyboardButton(f"📖 {s}", callback_data=f"{p}{sem_idx}_{i}"))
        m.add(InlineKeyboardButton("🔄 تغيير الفصل", callback_data="change_my_sem"), InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
        hdr = f"📎 ملحقات مواد ({sem}):\nاختر المادة:" if attachments_only else f"📚 مواد ({sem}):\nاختر المادة التعليمية:"
        bot.send_message(chat_id, hdr, reply_markup=m)
# --- الجزء 4 ---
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
    @bot.message_handler(func=lambda m: m.text and m.text.strip().lower() in ["admin", "ادمن", "أدمن", "⚙️ لوحة الإدارة"])
    def handle_admin_access(m):
        register_user(m.from_user.id)
        if ADMIN_ID != 0 and m.from_user.id == ADMIN_ID:
            user_states[m.chat.id] = "admin_menu"
            user_data.pop(m.chat.id, None)
            bot.send_message(m.chat.id, "🔐 أهلاً بك في لوحة الإدارة، اختر العملية المطلوبة:", reply_markup=kb(ADMIN_ITEMS))
        else:
            bot.send_message(m.chat.id, "⚠️ تنبيه: هذه القائمة خاصة بإدارة البوت فقط، ولا يمكنك الوصول إليها.")

    @bot.callback_query_handler(func=lambda c: True)
    def cb(c):
        cid, uid, data, answered = c.message.chat.id, c.from_user.id, c.data, False
        try:
            if data == "go_home":
                bot.answer_callback_query(c.id)
                answered = True
                send_home(cid)
            elif data.startswith("setsem_") or data.startswith("setsematt_"):
                is_att = data.startswith("setsematt_")
                chosen_sem = SEMESTERS[int(data.split("_")[1])]
                set_user_semester(uid, chosen_sem)
                bot.answer_callback_query(c.id, f"✅ تم تحديد {chosen_sem} بنجاح!")
                answered = True
                show_subjects_for_user(cid, uid, attachments_only=is_att)
            elif data == "change_my_sem":
                m = InlineKeyboardMarkup()
                for i, s in enumerate(SEMESTERS):
                    m.add(InlineKeyboardButton(f"🎓 {s}", callback_data=f"setsem_{i}"))
                m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
                bot.edit_message_text("🔄 اختر الفصل الدراسي الجديد:", chat_id=cid, message_id=c.message.message_id, reply_markup=m)
# --- الجزء 5 ---
            elif data.startswith("sub_") or data.startswith("submat_"):
                parts = data.split("_")
                is_att = data.startswith("submat_")
                sem = SEMESTERS[int(parts[1])]
                subs = get_subjects_by_sem(sem)
                sub_idx = int(parts[2])
                if sub_idx >= len(subs):
                    bot.answer_callback_query(c.id, "⚠️ المادة غير موجودة.", show_alert=True)
                    return
                sub = subs[sub_idx]
                user_data.setdefault(cid, {}).update({"semester": sem, "subject": sub})
                m = InlineKeyboardMarkup()
                if is_att:
                    user_data[cid]["category"] = "الملحقات"
                    with db() as conn:
                        rows = conn.execute("SELECT MIN(id) AS min_id, title FROM content WHERE semester = ? AND subject = ? AND category = 'الملحقات' GROUP BY title ORDER BY min_id ASC", (sem, sub)).fetchall()
                    if not rows:
                        m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
                        bot.edit_message_text(f"📎 ملحقات مادة: {sub}\n\n⏳ لا توجد ملحقات مضافة حالياً.", chat_id=cid, message_id=c.message.message_id, reply_markup=m)
                    else:
                        for r in rows:
                            m.add(InlineKeyboardButton(f"📎 {r['title']}", callback_data=f"attlec_{r['min_id']}"))
                        m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
                        bot.edit_message_text(f"📎 ملحقات مادة: {sub}\nاختر المحاضرة أو الملحق:", chat_id=cid, message_id=c.message.message_id, reply_markup=m)
                else:
                    for idx, cat in enumerate(CATEGORIES):
                        m.add(InlineKeyboardButton(f"📂 {cat}", callback_data=f"cat_{idx}"))
                    m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
                    bot.edit_message_text(f"📚 {sub} ({sem})\nاختر القسم:", chat_id=cid, message_id=c.message.message_id, reply_markup=m)
            elif data.startswith("cat_"):
                cat = CATEGORIES[int(data.split("_")[1])]
                sem = user_data.get(cid, {}).get("semester", "")
                sub = user_data.get(cid, {}).get("subject", "")
                user_data.setdefault(cid, {})["category"] = cat
                with db() as conn:
                    rows = conn.execute("SELECT MIN(id) AS min_id, title FROM content WHERE semester = ? AND subject = ? AND category = ? GROUP BY title ORDER BY min_id ASC", (sem, sub, cat)).fetchall()
                m = InlineKeyboardMarkup()
                if not rows:
                    m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
                    bot.edit_message_text(f"📚 {sub} ➔ {cat}\n\n⏳ لا توجد محتويات مضافة حالياً.", chat_id=cid, message_id=c.message.message_id, reply_markup=m)
                else:
                    for r in rows:
                        m.add(InlineKeyboardButton(f"📖 {r['title']}", callback_data=f"lec_{r['min_id']}"))
                    m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
                    bot.edit_message_text(f"📚 {sub} ➔ {cat}\nاختر المحاضرة:", chat_id=cid, message_id=c.message.message_id, reply_markup=m)
# --- الجزء 6 ---
            elif data.startswith("lec_") or data.startswith("attlec_"):
                item_id = int(data.split("_")[1])
                with db() as conn:
                    ref = conn.execute("SELECT semester, subject, category, title FROM content WHERE id = ?", (item_id,)).fetchone()
                if not ref:
                    bot.answer_callback_query(c.id, "⚠️ لم يعد هذا المحتوى موجوداً.", show_alert=True)
                    return
                user_data.setdefault(cid, {}).update({"semester": ref["semester"], "subject": ref["subject"], "category": ref["category"], "current_lecture": ref["title"]})
                m = InlineKeyboardMarkup()
                m.add(InlineKeyboardButton("📄 عرض المحتوى", callback_data="show_all"))
                m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
                bot.edit_message_text(f"📚 المادة: {ref['subject']}\n📂 القسم: {ref['category']}\n📖 العنوان: {ref['title']}", chat_id=cid, message_id=c.message.message_id, reply_markup=m)
            elif data == "show_all":
                d = user_data.get(cid, {})
                with db() as conn:
                    rows = conn.execute("SELECT * FROM content WHERE semester = ? AND subject = ? AND category = ? AND title = ? ORDER BY id ASC", (d.get("semester", ""), d.get("subject", ""), d.get("category", ""), d.get("current_lecture", ""))).fetchall()
                if not rows:
                    bot.send_message(cid, "⏳ لا توجد ملفات مرتبطة بهذا العنوان.")
                else:
                    for r in rows:
                        cap = f"🎓 {r['semester']}\n📚 {r['subject']}\n📖 {r['title']}\n📂 {r['category']}\n👨‍🏫 الدكتور: {r['doctor']}"
                        if r["notes"] and r["notes"].strip() not in ["لا يوجد", "-", ""]:
                            cap += f"\n📝 ملاحظات: {r['notes']}"
                        send_stored_item(cid, r["content_type"], r["file_id"], r["text_content"], caption=cap)
            elif uid != ADMIN_ID:
                bot.answer_callback_query(c.id, "⚠️ هذا الإجراء مخصص للأدمن فقط.", show_alert=True)
                answered = True
            elif data.startswith("admin_sem_"):
                sem_idx = int(data.split("_")[2])
                sem = SEMESTERS[sem_idx]
                user_data.setdefault(cid, {})["semester"] = sem
                subs = get_subjects_by_sem(sem)
                m = InlineKeyboardMarkup()
                if not subs:
                    m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
                    bot.edit_message_text(f"⏳ لا توجد مواد في ({sem}). أضف مادة أولاً.", chat_id=cid, message_id=c.message.message_id, reply_markup=m)
                else:
                    for i, s in enumerate(subs):
                        m.add(InlineKeyboardButton(s, callback_data=f"admin_sub_{sem_idx}_{i}"))
                    m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
                    bot.edit_message_text(f"➕ إضافة محتوى في ({sem})\nاختر المادة:", chat_id=cid, message_id=c.message.message_id, reply_markup=m)
            elif data.startswith("admin_sub_"):
                parts = data.split("_")
                sem, sub = SEMESTERS[int(parts[2])], get_subjects_by_sem(SEMESTERS[int(parts[2])])[int(parts[3])]
                user_data.setdefault(cid, {}).update({"semester": sem, "subject": sub})
                m = InlineKeyboardMarkup()
                for idx, cat in enumerate(CATEGORIES):
                    m.add(InlineKeyboardButton(cat, callback_data=f"admin_cat_{idx}"))
                m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
                bot.edit_message_text(f"➕ المادة: {sub} ({sem})\nاختر القسم:", chat_id=cid, message_id=c.message.message_id, reply_markup=m)
# --- الجزء 7 ---
            elif data.startswith("admin_cat_"):
                cat = CATEGORIES[int(data.split("_")[2])]
                user_data.setdefault(cid, {})["category"] = cat
                user_states[cid] = "admin_add_doc"
                bot.send_message(cid, f"📚 الفصل: {user_data[cid]['semester']}\n📖 المادة: {user_data[cid]['subject']}\n📂 القسم: {cat}\n\n👨‍🏫 اكتب اسم الدكتور (أو أرسل: لا يوجد)\nللإلغاء أرسل /cancel:")
            elif data.startswith("addsub_sem_"):
                sem = SEMESTERS[int(data.split("_")[2])]
                user_data.setdefault(cid, {})["new_sub_sem"] = sem
                user_states[cid] = "admin_save_new_subject"
                bot.send_message(cid, f"📚 أرسل اسم المادة الجديدة لإضافتها إلى ({sem})\n(أو /cancel للإلغاء):")
            elif data.startswith("editsub_sem_"):
                sem_idx = int(data.split("_")[2])
                sem, subs, m = SEMESTERS[sem_idx], get_subjects_by_sem(SEMESTERS[sem_idx]), InlineKeyboardMarkup()
                if not subs:
                    m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
                    bot.edit_message_text(f"⏳ لا توجد مواد لتعديلها في ({sem}).", chat_id=cid, message_id=c.message.message_id, reply_markup=m)
                else:
                    for i, s in enumerate(subs):
                        m.add(InlineKeyboardButton(f"✏️ {s}", callback_data=f"doeditsub_{sem_idx}_{i}"))
                    m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
                    bot.edit_message_text(f"✏️ اختر المادة المراد تعديل اسمها في ({sem}):", chat_id=cid, message_id=c.message.message_id, reply_markup=m)
            elif data.startswith("doeditsub_"):
                parts = data.split("_")
                sem = SEMESTERS[int(parts[1])]
                old_sub = get_subjects_by_sem(sem)[int(parts[2])]
                user_data.setdefault(cid, {}).update({"edit_old_name": old_sub, "edit_sem": sem})
                user_states[cid] = "admin_save_edit_subject"
                bot.send_message(cid, f"✏️ المادة الحالية: {old_sub}\n\nأرسل الاسم الجديد للمادة الآن (أو /cancel للإلغاء):")
            elif data.startswith("delsub_sem_"):
                sem_idx = int(data.split("_")[2])
                sem, subs, m = SEMESTERS[sem_idx], get_subjects_by_sem(SEMESTERS[sem_idx]), InlineKeyboardMarkup()
                if not subs:
                    m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
                    bot.edit_message_text(f"⏳ لا توجد مواد لحذفها في ({sem}).", chat_id=cid, message_id=c.message.message_id, reply_markup=m)
                else:
                    for i, s in enumerate(subs):
                        m.add(InlineKeyboardButton(f"❌ {s}", callback_data=f"dodelsub_{sem_idx}_{i}"))
                    m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
                    bot.edit_message_text(f"❌ اختر المادة المراد حذفها نهائياً من ({sem}):", chat_id=cid, message_id=c.message.message_id, reply_markup=m)
            elif data.startswith("dodelsub_"):
                parts = data.split("_")
                sem = SEMESTERS[int(parts[1])]
                target_sub = get_subjects_by_sem(sem)[int(parts[2])]
                with db() as conn:
                    conn.execute("DELETE FROM custom_subjects WHERE semester = ? AND name = ?", (sem, target_sub))
                    conn.execute("DELETE FROM content WHERE semester = ? AND subject = ?", (sem, target_sub))
                bot.answer_callback_query(c.id, f"✅ تم حذف مادة {target_sub} بنجاح!", show_alert=True)
                answered = True
                bot.edit_message_text(f"✅ تم حذف المادة ({target_sub}) وكل محتوياتها بنجاح.", chat_id=cid, message_id=c.message.message_id, reply_markup=InlineKeyboardMarkup().add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home")))
# --- الجزء 8 ---
            elif data.startswith("delc_sem_"):
                sem_idx = int(data.split("_")[2])
                sem, subs, m = SEMESTERS[sem_idx], get_subjects_by_sem(SEMESTERS[sem_idx]), InlineKeyboardMarkup()
                if not subs:
                    m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
                    bot.edit_message_text(f"⏳ لا توجد مواد في ({sem}).", chat_id=cid, message_id=c.message.message_id, reply_markup=m)
                else:
                    for i, s in enumerate(subs):
                        m.add(InlineKeyboardButton(s, callback_data=f"delc_sub_{sem_idx}_{i}"))
                    m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
                    bot.edit_message_text(f"🗑️ حذف محتوى من ({sem})\nاختر المادة:", chat_id=cid, message_id=c.message.message_id, reply_markup=m)
            elif data.startswith("delc_sub_"):
                parts = data.split("_")
                sem = SEMESTERS[int(parts[2])]
                sub = get_subjects_by_sem(sem)[int(parts[3])]
                user_data.setdefault(cid, {}).update({"del_semester": sem, "del_subject": sub})
                m = InlineKeyboardMarkup()
                for idx, cat in enumerate(CATEGORIES):
                    m.add(InlineKeyboardButton(cat, callback_data=f"delc_cat_{idx}"))
                m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
                bot.edit_message_text(f"🗑️ حذف محتوى من مادة: {sub}\nاختر القسم:", chat_id=cid, message_id=c.message.message_id, reply_markup=m)
            elif data.startswith("delc_cat_"):
                cat = CATEGORIES[int(data.split("_")[2])]
                sem, sub = user_data.get(cid, {}).get("del_semester", ""), user_data.get(cid, {}).get("del_subject", "")
                with db() as conn:
                    rows = conn.execute("SELECT id, title FROM content WHERE semester = ? AND subject = ? AND category = ?", (sem, sub, cat)).fetchall()
                m = InlineKeyboardMarkup()
                if not rows:
                    m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
                    bot.edit_message_text(f"⏳ لا توجد محتويات في ({sub} ➔ {cat}) للحذف.", chat_id=cid, message_id=c.message.message_id, reply_markup=m)
                else:
                    for r in rows:
                        m.add(InlineKeyboardButton(f"❌ حذف: {r['title']} (#{r['id']})", callback_data=f"delfinal_{r['id']}"))
                    m.add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home"))
                    bot.edit_message_text(f"🗑️ اختر المحتوى المراد حذفه من ({sub} - {cat}):", chat_id=cid, message_id=c.message.message_id, reply_markup=m)
            elif data.startswith("delfinal_"):
                with db() as conn:
                    conn.execute("DELETE FROM content WHERE id = ?", (int(data.split("_")[1]),))
                bot.answer_callback_query(c.id, "✅ تم الحذف بنجاح!", show_alert=True)
                answered = True
                bot.edit_message_text("✅ تم حذف المحتوى المحدد بنجاح.", chat_id=cid, message_id=c.message.message_id, reply_markup=InlineKeyboardMarkup().add(InlineKeyboardButton("🏠 الرئيسية", callback_data="go_home")))
            elif data.startswith("replyq_"):
                qid = int(data.split("_")[1])
                user_states[cid] = f"replying_q_{qid}"
                bot.send_message(cid, f"💬 اكتب إجابتك للسؤال رقم ({qid}) الآن مباشرة (أو /cancel للإلغاء):")
            if not answered:
                bot.answer_callback_query(c.id)
        except Exception as e:
            logger.error(f"Callback error ({data}): {e}")
            if not answered:
                try: bot.answer_callback_query(c.id)
                except Exception: pass
# --- الجزء 9 ---
    @bot.message_handler(func=lambda m: True, content_types=["text", "document", "video", "photo", "audio", "voice"])
    def all_msgs(m):
        cid, uid = m.chat.id, m.from_user.id
        register_user(uid)
        txt = m.text.strip() if m.text else ""
        st = user_states.get(cid)
        if txt.lower() in ["/cancel", "cancel", "إلغاء", "❌ إلغاء"]:
            user_states.pop(cid, None)
            user_data.pop(cid, None)
            menu = ADMIN_ITEMS if (uid == ADMIN_ID and st and st != "ask_q") else HOME_ITEMS
            bot.send_message(cid, "❌ تم الإلغاء بنجاح.", reply_markup=kb(menu))
            return
        if txt == "🏠 القائمة الرئيسية":
            send_home(cid)
            return
        if uid == ADMIN_ID and txt in ADMIN_ITEMS:
            user_states[cid] = "admin_menu"
            user_data.pop(cid, None)
            if txt == "➕ إضافة محتوى": return send_semesters_inline(cid, "➕ اختر الفصل الدراسي لإضافة المحتوى:", "admin_sem_")
            if txt == "🗑️ حذف محتوى": return send_semesters_inline(cid, "🗑️ اختر الفصل الدراسي لحذف محتوى منه:", "delc_sem_")
            if txt == "📚 إضافة مادة جديدة": return send_semesters_inline(cid, "📚 اختر الفصل الدراسي لإضافة المادة الجديدة:", "addsub_sem_")
            if txt == "✏️ تعديل مادة": return send_semesters_inline(cid, "✏️ اختر الفصل الدراسي لتعديل مادة فيه:", "editsub_sem_")
            if txt == "❌ حذف مادة": return send_semesters_inline(cid, "❌ اختر الفصل الدراسي لحذف مادة منه:", "delsub_sem_")
            if txt == "📅 تحديث الجدول":
                user_states[cid] = "admin_save_schedule"
                return bot.send_message(cid, "📅 أرسل الجدول الدراسي الجديد الآن (صورة، ملف PDF، أو نص)\nللإلغاء أرسل /cancel:")
            if txt == "🔔 إرسال تذكير":
                user_states[cid] = "admin_send_reminder"
                return bot.send_message(cid, "🔔 اكتب نص التذكير الذي تريد حفظه وإرساله للطلاب الآن (أو /cancel للإلغاء):")
            if txt == "💬 أسئلة الطلاب":
                with db() as conn:
                    rows = conn.execute("SELECT * FROM questions ORDER BY id DESC LIMIT 15").fetchall()
                if not rows: return bot.send_message(cid, "📭 لا توجد أسئلة من الطلاب حالياً.")
                for r in rows:
                    icon = "✅" if r["status"] == "تم الرد" else "⏳"
                    msg = f"❓ سؤال رقم #{r['id']} ({icon} {r['status']})\n👤 الطالب: {r['username'] or r['user_id']}\n📝 السؤال:\n{r['question']}"
                    if r["answer"]: msg += f"\n\n💬 الرد:\n{r['answer']}"
                    markup = InlineKeyboardMarkup().add(InlineKeyboardButton(f"💬 الرد على السؤال #{r['id']}", callback_data=f"replyq_{r['id']}"))
                    bot.send_message(cid, msg, reply_markup=markup)
                return
        if txt in HOME_ITEMS:
            user_states.pop(cid, None)
            user_data.pop(cid, None)
            if txt == "📚 المواد التعليمية": return show_subjects_for_user(cid, uid, attachments_only=False)
            if txt == "📎 الملحقات": return show_subjects_for_user(cid, uid, attachments_only=True)
            if txt == "📅 الجدول الدراسي":
                with db() as conn: row = conn.execute("SELECT * FROM settings WHERE key = 'schedule'").fetchone()
                if not row: return bot.send_message(cid, "📅 لم يتم رفع الجدول الدراسي بعد.")
                return send_stored_item(cid, row["content_type"], row["file_id"], row["text_content"], caption="📅 الجدول الدراسي — قسم تكنولوجيا المعلومات (IT) موازي")
# --- الجزء 10 ---
            if txt == "❓ طرح السؤال":
                user_states[cid] = "ask_q"
                return bot.send_message(cid, "❓ اكتب سؤالك الآن وسيتم إرساله لإدارة البوت، ويمكنك متابعة الرد من زر (💬 متابعة السؤال).\nللإلغاء أرسل /cancel:")
            if txt == "💬 متابعة السؤال":
                with db() as conn: rows = conn.execute("SELECT * FROM questions WHERE user_id = ? ORDER BY id DESC LIMIT 10", (uid,)).fetchall()
                if not rows: return bot.send_message(cid, "📭 لم تقم بطرح أي أسئلة حتى الآن.")
                parts = ["💬 سجل أسئلتك الأخيرة:\n"]
                for r in rows:
                    icon = "✅" if r["status"] == "تم الرد" else "⏳"
                    parts.append(f"🔹 سؤال #{r['id']} ({icon} {r['status']})\n❓ سؤالك: {r['question']}\n💡 الرد: {r['answer'] or 'لم يتم الرد بعد'}\n━━━━━━━━━━━━")
                return bot.send_message(cid, "\n".join(parts))
            if txt == "🔔 التذكيرات":
                with db() as conn: rows = conn.execute("SELECT * FROM reminders ORDER BY id DESC LIMIT 10").fetchall()
                if not rows: return bot.send_message(cid, "🔔 لا توجد تذكيرات مضافة حالياً.")
                parts = ["🔔 آخر التذكيرات والإعلانات:\n"] + [f"📌 {r['reminder']}\n🕒 {r['date_str']}\n━━━━━━━━━━━━" for r in rows]
                return bot.send_message(cid, "\n".join(parts))
            if txt == "👨‍💻 مطور البوت":
                return bot.send_message(cid, "👨‍💻 مطور البوت:\nم/ محمد الظاهر\n\n🎓 جامعة إقليم سبأ — كلية تكنولوجيا المعلومات\n💻 قسم تكنولوجيا المعلومات (IT) — المستوى الأول (النظام الموازي)\n\nتم تطوير هذا البوت لخدمة طلاب الدفعة وتسهيل الوصول للمحاضرات والملخصات والملحقات الدراسية.")
        if st and st.startswith("replying_q_") and uid == ADMIN_ID:
            if not txt: return bot.send_message(cid, "⚠️ يرجى إرسال الرد كنص.")
            qid = int(st.replace("replying_q_", ""))
            with db() as conn:
                row = conn.execute("SELECT user_id, question FROM questions WHERE id = ?", (qid,)).fetchone()
                if row: conn.execute("UPDATE questions SET answer = ?, status = 'تم الرد' WHERE id = ?", (txt, qid))
            user_states[cid] = "admin_menu"
            if row:
                try: bot.send_message(row["user_id"], f"📩 تم الرد على سؤالك رقم (#{qid}):\n\n❓ سؤالك: {row['question']}\n💬 الإجابة:\n{txt}")
                except Exception as e: logger.error(e)
                return bot.send_message(cid, f"✅ تم حفظ الإجابة وإرسالها للطالب للسؤال رقم (#{qid}).", reply_markup=kb(ADMIN_ITEMS))
            return bot.send_message(cid, "⚠️ لم يتم العثور على السؤال.", reply_markup=kb(ADMIN_ITEMS))
        if st == "ask_q":
            if not txt: return bot.send_message(cid, "⚠️ يرجى كتابة سؤالك كنص (أو /cancel للإلغاء).")
            uname = f"@{m.from_user.username}" if m.from_user.username else (m.from_user.first_name or str(uid))
            with db() as conn: qid = conn.execute("INSERT INTO questions (user_id, username, question) VALUES (?, ?, ?)", (uid, uname, txt)).lastrowid
            user_states.pop(cid, None)
            bot.send_message(cid, f"✅ تم استلام سؤالك بنجاح (رقم #{qid}).\nسيتم الرد عليك قريباً.", reply_markup=kb(HOME_ITEMS))
            if ADMIN_ID:
                try:
                    mk = InlineKeyboardMarkup().add(InlineKeyboardButton(f"💬 الرد على السؤال #{qid}", callback_data=f"replyq_{qid}"))
                    bot.send_message(ADMIN_ID, f"📩 سؤال جديد رقم (#{qid})\n👤 من: {uname} (ID: {uid})\n\n📝 السؤال:\n{txt}", reply_markup=mk)
                except Exception as e: logger.error(e)
            return
        if st == "admin_add_doc" and uid == ADMIN_ID:
            if not txt: return bot.send_message(cid, "⚠️ اكتب اسم الدكتور كنص (أو: لا يوجد).")
            user_data.setdefault(cid, {})["doctor"] = txt
            user_states[cid] = "admin_add_title"
            return bot.send_message(cid, "📖 اكتب عنوان المحاضرة أو الملف الآن:")
# --- الجزء 11 ---
        if st == "admin_add_title" and uid == ADMIN_ID:
            if not txt: return bot.send_message(cid, "⚠️ اكتب العنوان كنص.")
            user_data.setdefault(cid, {})["title"] = txt
            user_states[cid] = "admin_add_notes"
            return bot.send_message(cid, "📝 اكتب أي ملاحظات إضافية (أو أرسل: لا يوجد):")
        if st == "admin_add_notes" and uid == ADMIN_ID:
            if not txt: return bot.send_message(cid, "⚠️ اكتب الملاحظات كنص (أو: لا يوجد).")
            user_data.setdefault(cid, {})["notes"] = txt
            user_states[cid] = "admin_add_file"
            return bot.send_message(cid, "📎 أرسل الآن المحتوى (ملف PDF، صورة، فيديو، صوت، أو رسالة نصية/رابط):")
        if st == "admin_add_file" and uid == ADMIN_ID:
            ctype, fid, tcontent = extract_media(m)
            if not ctype: return bot.send_message(cid, "⚠️ نوع الرسالة غير مدعوم.")
            d = user_data.get(cid, {})
            with db() as conn:
                conn.execute("INSERT INTO content (semester, subject, category, doctor, title, notes, content_type, file_id, text_content) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (d.get("semester", ""), d.get("subject", ""), d.get("category", ""), d.get("doctor", "لا يوجد"), d.get("title", "بدون عنوان"), d.get("notes", "لا يوجد"), ctype, fid, tcontent))
            user_states[cid] = "admin_menu"
            user_data.pop(cid, None)
            return bot.send_message(cid, "✅ تم حفظ المحتوى وإضافته للمكتبة بنجاح!", reply_markup=kb(ADMIN_ITEMS))
        if st == "admin_save_new_subject" and uid == ADMIN_ID:
            if not txt: return bot.send_message(cid, "⚠️ يرجى كتابة اسم المادة الجديدة كنص.")
            sem = user_data.get(cid, {}).get("new_sub_sem", SEMESTERS[0])
            with db() as conn:
                if conn.execute("SELECT 1 FROM custom_subjects WHERE semester = ? AND name = ?", (sem, txt)).fetchone():
                    bot.send_message(cid, f"⚠️ المادة ({txt}) موجودة مسبقاً في ({sem}).", reply_markup=kb(ADMIN_ITEMS))
                else:
                    conn.execute("INSERT INTO custom_subjects (semester, name) VALUES (?, ?)", (sem, txt))
                    bot.send_message(cid, f"✅ تم إضافة المادة ({txt}) إلى ({sem}) بنجاح.", reply_markup=kb(ADMIN_ITEMS))
            user_states[cid] = "admin_menu"
            user_data.pop(cid, None)
            return
        if st == "admin_save_edit_subject" and uid == ADMIN_ID:
            if not txt: return bot.send_message(cid, "⚠️ يرجى كتابة الاسم الجديد للمادة كنص.")
            old_name, sem = user_data.get(cid, {}).get("edit_old_name", ""), user_data.get(cid, {}).get("edit_sem", "")
            with db() as conn:
                conn.execute("UPDATE custom_subjects SET name = ? WHERE semester = ? AND name = ?", (txt, sem, old_name))
                conn.execute("UPDATE content SET subject = ? WHERE semester = ? AND subject = ?", (txt, sem, old_name))
            user_states[cid] = "admin_menu"
            user_data.pop(cid, None)
            return bot.send_message(cid, f"✅ تم تعديل اسم المادة من ({old_name}) إلى ({txt}) بنجاح.", reply_markup=kb(ADMIN_ITEMS))
        if st == "admin_save_schedule" and uid == ADMIN_ID:
            ctype, fid, tcontent = extract_media(m)
            if not ctype: return bot.send_message(cid, "⚠️ يرجى إرسال صورة أو ملف PDF أو نص للجدول.")
            with db() as conn:
                conn.execute("INSERT OR REPLACE INTO settings (key, content_type, file_id, text_content) VALUES ('schedule', ?, ?, ?)", (ctype, fid, tcontent))
            user_states[cid] = "admin_menu"
            return bot.send_message(cid, "✅ تم تحديث الجدول الدراسي بنجاح!", reply_markup=kb(ADMIN_ITEMS))
# --- الجزء 12 (الأخير) ---
        if st == "admin_send_reminder" and uid == ADMIN_ID:
            if not txt: return bot.send_message(cid, "⚠️ يرجى كتابة نص التذكير.")
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
            with db() as conn:
                conn.execute("INSERT INTO reminders (reminder, date_str) VALUES (?, ?)", (txt, now_str))
                all_users = conn.execute("SELECT user_id FROM users").fetchall()
            sent = 0
            for u in all_users:
                try:
                    bot.send_message(u["user_id"], f"🔔 تذكير جديد:\n\n{txt}")
                    sent += 1
                except Exception:
                    pass
            user_states[cid] = "admin_menu"
            return bot.send_message(cid, f"✅ تم حفظ التذكير وإرساله إلى ({sent}) طالب بنجاح!", reply_markup=kb(ADMIN_ITEMS))
        bot.send_message(cid, "اختر من الأزرار بالأسفل أو أرسل /start للعودة للقائمة الرئيسية.", reply_markup=kb(HOME_ITEMS))

def run_bot():
    if not bot:
        logger.error("TELEGRAM_BOT_TOKEN غير مضبوط في متغيرات البيئة!")
        return
    try: bot.remove_webhook()
    except Exception as e: logger.warning(e)
    while True:
        try: bot.infinity_polling(timeout=20, long_polling_timeout=10, skip_pending=True)
        except Exception as e:
            logger.error(f"Polling error: {e}")
            time.sleep(5)

_bot_started = False
def start_bot_once():
    global _bot_started
    if not _bot_started and bot:
        _bot_started = True
        threading.Thread(target=run_bot, daemon=True).start()

start_bot_once()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))
