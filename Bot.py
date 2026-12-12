import logging
import os
import traceback
import urllib.parse

import requests
import telebot
from bs4 import BeautifulSoup

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN topilmadi! Railway Variables bo'limiga BOT_TOKEN qo'shing.")
if not GEMINI_API_KEY:
    raise RuntimeError("GEMINI_API_KEY topilmadi! Railway Variables bo'limiga GEMINI_API_KEY qo'shing.")

bot = telebot.TeleBot(BOT_TOKEN)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
    )
}

MODELS_TO_TRY = [
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
]

CREATOR_TRIGGERS = (
    "seni kim yaratgan",
    "seni km yaratgan",
    "kim yaratgan",
    "km yaratgan",
    "yaratuvching kim",
    "yaratuvching km",
    "kim yasagan",
    "km yasagan",
    "avtoring kim",
    "muallifing kim",
)


def find_available_gemini_model() -> str | None:
    try:
        list_url = f"https://generativelanguage.googleapis.com/v1beta/models?key={GEMINI_API_KEY}"
        r = requests.get(list_url, timeout=15)
        if r.status_code != 200:
            return None
        models = r.json().get("models", [])
        for m in models:
            name = m.get("name", "")
            methods = m.get("supportedGenerationMethods", [])
            if "generateContent" in methods and "flash" in name.lower():
                return name.replace("models/", "", 1)
        for m in models:
            name = m.get("name", "")
            methods = m.get("supportedGenerationMethods", [])
            if "generateContent" in methods:
                return name.replace("models/", "", 1)
    except Exception:
        return None
    return None


def ask_gemini(prompt: str, system_instruction: str = "") -> str:
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.2},
    }
    if system_instruction:
        payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}

    candidates = list(MODELS_TO_TRY)
    auto_model = find_available_gemini_model()
    if auto_model and auto_model not in candidates:
        candidates.append(auto_model)

    errors = []
    for model_name in candidates:
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_name}:generateContent?key={GEMINI_API_KEY}"
        )
        resp = requests.post(url, json=payload, timeout=35)
        if resp.status_code == 200:
            data = resp.json()
            return data["candidates"][0]["content"]["parts"][0]["text"]
        errors.append(f"{model_name} -> HTTP {resp.status_code}: {resp.text[:180]}")

    raise RuntimeError(" | ".join(errors))


def search_lex_uz(query: str, max_docs: int = 2) -> str:
    encoded_query = urllib.parse.quote(query)
    search_url = f"https://lex.uz/search/all?form_id=3968&search_text={encoded_query}"

    collected_context = []

    try:
        resp = requests.get(search_url, headers=HEADERS, timeout=10)
        if resp.status_code != 200:
            logging.warning(f"Lex.uz status: {resp.status_code}")
            return ""

        soup = BeautifulSoup(resp.text, "html.parser")
        doc_links = []

        for a_tag in soup.find_all("a", href=True):
            href = a_tag["href"]
            if "/docs/" in href and href not in doc_links:
                full_url = "https://lex.uz" + href if href.startswith("/") else href
                title = a_tag.get_text(strip=True)
                if title and len(title) > 5:
                    doc_links.append((title, full_url))
            if len(doc_links) >= max_docs:
                break

        for title, url in doc_links:
            try:
                doc_resp = requests.get(url, headers=HEADERS, timeout=10)
                if doc_resp.status_code == 200:
                    doc_soup = BeautifulSoup(doc_resp.text, "html.parser")
                    paragraphs = doc_soup.find_all(
                        ["p", "div"],
                        class_=lambda c: c and ("ACT_TEXT" in c or "lx_p" in c),
                    )
                    if not paragraphs:
                        paragraphs = doc_soup.find_all("p")

                    text_chunks = [
                        p.get_text(" ", strip=True)
                        for p in paragraphs
                        if len(p.get_text(strip=True)) > 20
                    ]
                    doc_text = "\n".join(text_chunks[:25])

                    if doc_text:
                        collected_context.append(
                            f"HUJJAT NOMI: {title}\nHAVOLA: {url}\nMATN PARCHASI:\n{doc_text[:3000]}\n"
                        )
            except Exception as e:
                logging.warning(f"Hujjatni o'qishda xatolik ({url}): {e}")

    except Exception as e:
        logging.warning(f"Lex.uz qidiruvida xatolik: {e}")

    return "\n" + ("=" * 40) + "\n".join(collected_context)


SYSTEM_PROMPT = """
Sen O'zbekiston Respublikasi qonunchiligi bo'yicha professional huquqshunos-maslahatchi botsan.
Foydalanuvchi senga huquqiy savol yoki hayotiy vaziyat yuboradi. Senga qo'shimcha ravishda Lex.uz saytidan topilgan hujjat matnlari ham beriladi.

Javobni quyidagi tuzilmada yoz:
1. 📌 Qisqa javob: Savolga lo'nda va tushunarli xulosa (1-3 gap).
2. ⚖️ Huquqiy asos: Tegishli kodeks yoki qonun nomi, moddasi va Lex.uz havolasi (agar bo'lsa).
3. 💡 Asoslantirilgan yechim: Vaziyatga qarab qanday yo'l tutish kerakligi.
4. ⚠️ Eslatma: Qonunchilik o'zgarishlarini Lex.uz dan tekshirish va zaruratda yurist/advokatga murojaat qilish tavsiyasi.

Faqat O'zbekiston Respublikasi qonunchiligiga tayan va javobni o'zbek tilida yoz.
"""


def extract_keywords(question: str) -> str:
    try:
        res = ask_gemini(
            "Quyidagi huquqiy savoldan Lex.uz dan qidirish uchun 2-3 ta o'zbekcha kalit so'z yoz (faqat kalit so'zlar): "
            f"{question}"
        )
        return res.strip()
    except Exception as e:
        logging.warning(f"Kalit so'z olishda xato: {e}")
        return question[:50]


def generate_legal_answer(question: str) -> str:
    keywords = extract_keywords(question)
    logging.info(f"Lex.uz so'rovi: {keywords}")

    lex_context = search_lex_uz(keywords)

    prompt = f"""
Foydalanuvchi savoli:
{question}

Lex.uz saytidan topilgan ma'lumotlar:
{lex_context if lex_context.strip() else "Lex.uz matni yuklanmadi, O'zbekiston amaldagi qonunchiligi asosida javob ber."}
"""
    return ask_gemini(prompt, system_instruction=SYSTEM_PROMPT)


@bot.message_handler(commands=["start"])
def send_welcome(message):
    logging.info(f"/start keldi: {message.chat.id}")
    bot.reply_to(
        message,
        "Assalomu alaykum! Men Lex.uz bazasi asosida ishlovchi huquqiy yordamchi botman.\n\n"
        "Menga O'zbekiston qonunchiligiga oid savol yoki vaziyat yozing.",
    )


@bot.message_handler(func=lambda message: True)
def handle_question(message):
    text = (message.text or "").strip()
    if not text:
        bot.reply_to(message, "Iltimos, matn ko‘rinishida huquqiy savol yuboring.")
        return

    normalized_text = " ".join(text.lower().replace("?", "").split())
    if any(phrase in normalized_text for phrase in CREATOR_TRIGGERS):
        bot.reply_to(message, "Meni Asadbek Obidjonov yaratgan.")
        return

    logging.info(f"Savol keldi: {text}")
    wait_msg = bot.reply_to(
        message, "🔍 Lex.uz bazasidan tegishli qonun va moddalar izlanmoqda..."
    )

    try:
        answer = generate_legal_answer(text)

        if len(answer) > 4000:
            bot.delete_message(message.chat.id, wait_msg.message_id)
            for i in range(0, len(answer), 4000):
                bot.send_message(message.chat.id, answer[i : i + 4000])
        else:
            bot.edit_message_text(
                answer,
                chat_id=message.chat.id,
                message_id=wait_msg.message_id,
            )

    except Exception as e:
        err_trace = traceback.format_exc()
        logging.error(f"Xatolik: {e}\n{err_trace}")
        bot.edit_message_text(
            f"❌ Xatolik yuz berdi: {str(e)[:300]}",
            chat_id=message.chat.id,
            message_id=wait_msg.message_id,
        )


if __name__ == "__main__":
    print("Bot ishga tushdi...")
    bot.infinity_polling(skip_pending=True, timeout=20, long_polling_timeout=20)
