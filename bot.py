import os
import asyncio
import re
import json
import httpx
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart, CommandObject, Command
from aiogram.types import WebAppInfo, InlineKeyboardMarkup, InlineKeyboardButton
from dotenv import load_dotenv
from database import (
    register_user, is_user_allowed, create_invite, use_invite,
    get_active_deck, add_card, add_cards_bulk, add_note, find_duplicate_card, update_card_bot
)

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", 0))
WEBAPP_URL = os.getenv("WEBAPP_URL", "")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")


bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

def get_main_keyboard():
    if not WEBAPP_URL:
        return None
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🗂 Открыть карточки", web_app=WebAppInfo(url=WEBAPP_URL))]
    ])

@dp.message(CommandStart())
async def cmd_start(message: types.Message, command: CommandObject):
    user = message.from_user
    args = command.args

    if user.id == ADMIN_ID:
        await register_user(user.id, user.username, user.full_name, is_admin=True)
        await message.answer(
            f"Добро пожаловать, {user.first_name}!\n\n"
            "• Открыть карточки: кнопка ниже\n"
            "• Пригласить жену или коллегу: /invite\n"
            "• Добавить карточку с картинкой: отправьте фото с подписью `Вопрос | Ответ`",
            reply_markup=get_main_keyboard(),
            parse_mode="Markdown"
        )
        return

    if await is_user_allowed(user.id):
        await message.answer(
            f"С возвращением, {user.first_name}!",
            reply_markup=get_main_keyboard()
        )
        return

    if args and args.startswith("inv_"):
        invite_code = args.replace("inv_", "", 1)
        success = await use_invite(invite_code, user.id, user.username, user.full_name)
        if success:
            await message.answer(
                f"Доступ открыт, {user.first_name}! Нажмите кнопку ниже, чтобы создать свои сферы и карточки.",
                reply_markup=get_main_keyboard()
            )
            return

    await message.answer("⛔ Это приватный бот. Для доступа нужна персональная ссылка-приглашение.")

@dp.message(Command("invite"))
async def cmd_invite(message: types.Message):
    if message.from_user.id != ADMIN_ID:
        return
    code = await create_invite(message.from_user.id)
    bot_info = await bot.get_me()
    invite_link = f"https://t.me/{bot_info.username}?start=inv_{code}"
    await message.answer(
        f"🎟 Одноразовая ссылка-приглашение:\n\n{invite_link}\n\n"
        f"Или команда для ручного ввода в боте:\n<code>/start inv_{code}</code>",
        parse_mode="HTML"
    )


# Быстрое добавление карточки с картинкой через чат
@dp.message(F.photo)
async def handle_photo_card(message: types.Message):
    if not await is_user_allowed(message.from_user.id):
        return
    active_deck = await get_active_deck(message.from_user.id)
    if not active_deck:
        await message.answer("Сначала создайте и откройте свой раздел в Mini App, чтобы бот знал, куда сохранить карточку.")
        return

    caption = message.caption or ""
    if "|" not in caption:
        await message.answer("Чтобы сохранить фото как карточку, добавьте подпись в формате:\n`Вопрос | Ответ`", parse_mode="Markdown")
        return

    front, back = [part.strip() for part in caption.split("|", 1)]
    file_id = message.photo[-1].file_id
    await add_card(active_deck[0], front, back, image_file_id=file_id)
    await message.answer(f"✅ Карточка с фото добавлена в раздел **«{active_deck[1]}»**!", parse_mode="Markdown")

@dp.message(F.document)
async def handle_md_document(message: types.Message):
    if not await is_user_allowed(message.from_user.id):
        return
    doc = message.document
    if not doc.file_name or not doc.file_name.lower().endswith(".md"):
        return
    active_deck = await get_active_deck(message.from_user.id)
    if not active_deck:
        await message.answer("Сначала откройте нужный раздел в Mini App, чтобы бот знал, куда сохранить конспект.")
        return

    file = await bot.get_file(doc.file_id)
    file_bytes = await bot.download_file(file.file_path)
    content = file_bytes.read().decode("utf-8", errors="replace")
    title = doc.file_name.rsplit(".", 1)[0]

    await add_note(active_deck[0], title, content)
    await message.answer(f"📄 Конспект **«{title}»** сохранён в раздел **«{active_deck[1]}»**!", parse_mode="Markdown")

import re

async def generate_vocab_cards_gemini(raw_text: str) -> tuple[list[tuple[str, str]], str]:
    if not GEMINI_API_KEY:
        return [], "Не задан GEMINI_API_KEY"

    prompt = (
        "Ты помогаешь учить иностранные языки. Пользователь прислал слово, фразу или список слов.\n"
        "Для КАЖДОГО слова или фразы составь учебную флешкарту и верни СТРОГО JSON-массив объектов вида:\n"
        '[{"front": "...", "back": "..."}]\n\n'
        "Правила оформления:\n"
        "1. Определи язык автоматически.\n"
        "2. Поле front: исходное слово/фразу с транскрипцией в квадратных скобках (или с артиклем для существительных).\n"
        "3. Если слово НЕ глагол (существительное, прилагательное, наречие, фраза):\n"
        "   - В поле back укажи 2-3 основных перевода жирным шрифтом (**перевод**), затем ровно 3 естественных примера употребления курсивом с переводом на русский (• *Пример* — перевод).\n"
        "4. Если слово — НЕПРАВИЛЬНЫЙ ГЛАГОЛ (например, go, take, write, sehen, gehen и т.д.):\n"
        "   - В поле front укажи инфинитив + 3 формы и транскрипцию (например: `go — went — gone [ɡəʊ]`).\n"
        "   - В поле back укажи **перевод**, затем примеры употребления этих форм в разных временах (Present, Past Simple, Present Perfect / Future) с переводом на русский (минимум 3-4 примера).\n"
        "5. Если слово — ПРАВИЛЬНЫЙ ГЛАГОЛ:\n"
        "   - В поле back укажи **перевод**, затем примеры употребления этого глагола во всех основных временах (Present Simple, Present Continuous, Past Simple, Present Perfect, Future Simple) с переводом на русский.\n"
        "6. Верни ТОЛЬКО валидный JSON без markdown-обёрток и без лишнего текста.\n\n"
        f"Входной текст:\n{raw_text}"
    )

    sub = "generativelanguage"
    host = f"{sub}.googleapis.com"
    path = "/v1beta/models/gemini-3.5-flash-lite:generateContent"
    url = f"https://{host}{path}"

    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": GEMINI_API_KEY.strip()
    }
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.3,
            "responseMimeType": "application/json"
        }
    }

    last_err = ""
    async with httpx.AsyncClient(timeout=30.0) as client:
        for attempt in range(3):
            try:
                resp = await client.post(url, headers=headers, json=payload)
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                    last_err = f"HTTP {resp.status_code}"
                    await asyncio.sleep(1.5)
                    continue
                if resp.status_code != 200:
                    return [], f"HTTP {resp.status_code}: {resp.text[:180]}"

                data = resp.json()
                text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
                text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text).strip()
                items = json.loads(text)
                pairs = [
                    (
                        re.sub(r"<br\s*/?>", "\n", item["front"], flags=re.IGNORECASE).strip(),
                        re.sub(r"<br\s*/?>", "\n", item["back"], flags=re.IGNORECASE).strip()
                    )
                    for item in items if item.get("front") and item.get("back")
                ]
                return pairs, ""
            except Exception as e:
                last_err = str(e)
                if attempt < 2:
                    await asyncio.sleep(1.5)
                    continue

    return [], last_err

PENDING_DUPLICATES = {}

@dp.message(F.text & ~F.text.startswith("/start") & ~F.text.startswith("/invite"))
async def handle_text_words(message: types.Message):
    if not await is_user_allowed(message.from_user.id):
        return

    raw_text = (message.text or "").strip()
    if raw_text.startswith("/words"):
        raw_text = raw_text.replace("/words", "", 1).strip()

    if not raw_text:
        await message.answer(
            "Отправьте слово, фразу или список слов (каждое с новой строки) — я сам подберу перевод, транскрипцию и примеры.\n\n"
            "Также можно задать свой перевод вручную в формате:\n`слово | перевод || пример`",
            parse_mode="Markdown"
        )
        return

    active_deck = await get_active_deck(message.from_user.id)
    if not active_deck:
        await message.answer("Сначала откройте нужный раздел в Mini App, чтобы бот знал, куда сохранить слова.")
        return

    manual_pairs = []
    lines = [l.strip() for l in raw_text.splitlines() if l.strip()]
    all_manual = True

    for line in lines:
        clean_line = re.sub(r"^(?:\d+[\.\)]\s*|[\-\•\*]\s+)", "", line)
        if "|" in clean_line:
            front, back = [p.strip() for p in clean_line.split("|", 1)]
        else:
            parts = re.split(r"\s+(?:—|–|-)\s+", clean_line, maxsplit=1)
            if len(parts) == 2:
                front, back = parts[0].strip(), parts[1].strip()
            else:
                all_manual = False
                break

        if front and back:
            if "||" in back:
                trans, example = [p.strip() for p in back.split("||", 1)]
                back = f"{trans}\n\n*{example}*"
            manual_pairs.append((front, back))
        else:
            all_manual = False
            break

    if all_manual and manual_pairs:
        await add_cards_bulk(active_deck[0], manual_pairs)
        await message.answer(
            f"✅ Добавлено карточек в раздел **«{active_deck[1]}»**: **{len(manual_pairs)}** шт.",
            parse_mode="Markdown"
        )
        return

    if not GEMINI_API_KEY:
        await message.answer("⚠️ Не задан `GEMINI_API_KEY` в настройках сервера.", parse_mode="Markdown")
        return

    wait_msg = await message.answer("⏳ Подбираю перевод и примеры...")
    ai_pairs, err_msg = await generate_vocab_cards_gemini(raw_text)

    if not ai_pairs:
        await wait_msg.edit_text(f"❌ Не удалось сгенерировать карточки ({err_msg}).")
        return

    added_count = 0
    dups = []
    for front, back in ai_pairs:
        base_word = front.split("[")[0].split("—")[0].strip()
        existing = await find_duplicate_card(active_deck[0], base_word)
        if existing:
            dups.append((existing, front, back))
        else:
            await add_card(active_deck[0], front, back)
            added_count += 1

    if added_count > 0:
        await wait_msg.edit_text(
            f"✅ В раздел **«{active_deck[1]}»** добавлено новых карточек: **{added_count}**",
            parse_mode="Markdown"
        )
    else:
        await wait_msg.delete()

    for idx, (existing, front, back) in enumerate(dups):
        key = f"{message.from_user.id}_{message.message_id}_{idx}"
        PENDING_DUPLICATES[key] = (active_deck[0], existing, front, back)
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🔄 Обновить старую", callback_data=f"dup_upd:{key}"),
            InlineKeyboardButton(text="➕ Добавить новой", callback_data=f"dup_new:{key}")
        ]])
        await message.answer(
            f"⚠️ Слово **{front}** уже есть в разделе «{active_deck[1]}».\n\n"
            f"**Текущий перевод:**\n{existing['back_text'][:200]}...\n\nЧто сделать?",
            reply_markup=kb,
            parse_mode="Markdown"
        )

@dp.callback_query(F.data.startswith(("dup_upd:", "dup_new:")))
async def handle_duplicate_choice(callback: types.CallbackQuery):
    action, key = callback.data.split(":", 1)
    item = PENDING_DUPLICATES.pop(key, None)
    if not item:
        await callback.answer("Запрос устарел", show_alert=True)
        return

    deck_id, existing, new_front, new_back = item
    if action == "dup_upd":
        merged_back = f"{existing['back_text']}\n\n---\n{new_back}"
        await update_card_bot(existing["id"], new_front, merged_back)
        await callback.message.edit_text(f"🔄 Карточка **{new_front}** обновлена и дополнена!", parse_mode="Markdown")
    else:
        await add_card(deck_id, new_front, new_back)
        await callback.message.edit_text(f"➕ Карточка **{new_front}** добавлена отдельно!", parse_mode="Markdown")
    await callback.answer()
