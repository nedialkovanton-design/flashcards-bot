import os
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart, CommandObject, Command
from aiogram.types import WebAppInfo, InlineKeyboardMarkup, InlineKeyboardButton
from dotenv import load_dotenv
from database import (
    register_user, is_user_allowed, create_invite, use_invite,
    get_active_deck, add_card, add_cards_bulk, add_note
)

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", 0))
WEBAPP_URL = os.getenv("WEBAPP_URL", "")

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

# Быстрое добавление словаря / списка карточек текстом через чат
@dp.message(F.text & ~F.text.startswith("/start") & ~F.text.startswith("/invite"))
async def handle_text_words(message: types.Message):
    if not await is_user_allowed(message.from_user.id):
        return

    raw_text = message.text or ""
    if raw_text.startswith("/words"):
        raw_text = raw_text.replace("/words", "", 1).strip()

    if not raw_text:
        await message.answer(
            "Отправьте список слов (каждая пара с новой строки) в формате:\n"
            "`word | перевод`\n"
            "или\n"
            "`word - перевод`\n\n"
            "Можно добавить пример после `||`:\n"
            "`word | перевод || Example sentence`",
            parse_mode="Markdown"
        )
        return

    pairs = []
    for line in raw_text.splitlines():
        line = line.strip()
        if not line:
            continue
        # Убираем возможную нумерацию в начале строки (например, "1. " или "- ")
        line = re.sub(r"^(?:\d+[\.\)]\s*|[\-\•\*]\s+)", "", line)

        if "|" in line:
            front, back = [p.strip() for p in line.split("|", 1)]
        else:
            # Разделяем по длинному тире (—, –) или дефису с пробелами по бокам (" - ")
            parts = re.split(r"\s+(?:—|–|-)\s+", line, maxsplit=1)
            if len(parts) != 2:
                continue
            front, back = parts[0].strip(), parts[1].strip()

        if front and back:
            # Если передан пример через "||", красиво оформляем его с новой строки курсивом
            if "||" in back:
                trans, example = [p.strip() for p in back.split("||", 1)]
                back = f"{trans}\n\n*{example}*"
            pairs.append((front, back))

    if not pairs:
        return

    active_deck = await get_active_deck(message.from_user.id)
    if not active_deck:
        await message.answer("Сначала откройте нужный раздел в Mini App, чтобы бот знал, куда сохранить слова.")
        return

    await add_cards_bulk(active_deck[0], pairs)
    await message.answer(
        f"✅ Добавлено карточек в раздел **«{active_deck[1]}»**: **{len(pairs)}** шт.",
        parse_mode="Markdown"
    )
