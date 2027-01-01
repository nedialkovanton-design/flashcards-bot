import os
import asyncio
import re
import json
import httpx
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart, CommandObject, Command
from aiogram.types import (
    WebAppInfo, InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton, MenuButtonWebApp, BotCommand
)
from dotenv import load_dotenv
from database import (
    register_user, is_user_allowed, create_invite, use_invite,
    get_active_deck, set_active_deck, add_card, add_cards_bulk, add_note,
    find_duplicate_card, update_card_bot, get_card_by_id,
    get_owned_spheres_and_decks, get_user_due_summary, get_random_due_card, review_card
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
        [InlineKeyboardButton(text="🗂 Открыть приложение", web_app=WebAppInfo(url=WEBAPP_URL))]
    ])

@dp.startup()
async def on_bot_startup():
    await bot.set_my_commands([
        BotCommand(command="info", description="📖 Инструкция и форматы карточек"),
        BotCommand(command="start", description="🚀 Перезапустить бота")
    ])
    if WEBAPP_URL:
        await bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(text="🗂 Приложение", web_app=WebAppInfo(url=WEBAPP_URL))
        )


def get_bottom_menu(is_admin: bool = False) -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="📂 Выбрать раздел"), KeyboardButton(text="🎲 Быстрая карточка")]
    ]
    if is_admin:
        rows.append([KeyboardButton(text="🎟 Пригласить"), KeyboardButton(text="ℹ️ Info")])
    else:
        rows.append([KeyboardButton(text="ℹ️ Info")])
    return ReplyKeyboardMarkup(
        keyboard=rows,
        resize_keyboard=True,
        is_persistent=True
    )


@dp.message(CommandStart())
async def cmd_start(message: types.Message, command: CommandObject):
    user = message.from_user
    args = command.args

    if user.id == ADMIN_ID:
        await register_user(user.id, user.username, user.full_name, is_admin=True)
        await message.answer(
            f"Добро пожаловать, {user.first_name}!\n\n"
            "• Открыть приложение: кнопка ниже или синяя кнопка слева от ввода\n"
            "• Пригласить жену или коллегу: кнопка **«🎟 Пригласить»** или /invite\n"
            "• Добавить карточку с картинкой: отправьте фото с подписью `Вопрос | Ответ`",
            reply_markup=get_main_keyboard(),
            parse_mode="Markdown"
        )
        await message.answer("Быстрое меню навигации подключено 👇", reply_markup=get_bottom_menu(is_admin=True))
        return

    if await is_user_allowed(user.id):
        await message.answer(
            f"С возвращением, {user.first_name}!",
            reply_markup=get_main_keyboard()
        )
        await message.answer("Быстрое меню навигации подключено 👇", reply_markup=get_bottom_menu(is_admin=False))
        return

    if args and args.startswith("inv_"):
        invite_code = args.replace("inv_", "", 1)
        success = await use_invite(invite_code, user.id, user.username, user.full_name)
        if success:
            await message.answer(
                f"Доступ открыт, {user.first_name}! Нажмите кнопку ниже, чтобы создать свои сферы и карточки.",
                reply_markup=get_main_keyboard()
            )
            await message.answer("Быстрое меню навигации подключено 👇", reply_markup=get_bottom_menu(is_admin=False))
            return

    await message.answer("⛔ Это приватный бот. Для доступа нужна персональная ссылка-приглашение.")

@dp.message(Command("info"))
@dp.message(F.text == "ℹ️ Info")
async def btn_info(message: types.Message):
    if not await is_user_allowed(message.from_user.id):
        return

    guide_text = (
        "📖 **Краткий гайд по боту Synapse**\n\n"
        "**1. С чего начать**\n"
        "• Нажмите **«📂 Выбрать раздел»**, чтобы указать, куда бот будет сохранять новые карточки и файлы (или просто откройте нужный раздел в Mini App по синей кнопке **«🗂 Приложение»** слева).\n\n"
        "**2. Как добавлять карточки через чат**\n"
        "• **Вручную (любой раздел):** напишите `Вопрос | Ответ` (можно списком с новой строки).\n"
        "• **С картинкой:** отправьте фото и в подписи укажите `Вопрос | Ответ`.\n"
        "• **Иностранные слова (в сфере «🗣 Язык»):** просто отправьте слово, фразу или список слов — ИИ сам добавит транскрипцию, перевод, формы глаголов и 3 примера.\n"
        "• **Клинический случай (в сфере «🏥 Практика»):** опишите наблюдение с обхода своими словами — ИИ обезличит данные, сформулирует задачу и сделает разбор по клинрекам. После разговора с врачом нажмите **«🩺 Добавить комментарий врача»**, чтобы дополнить карточку.\n\n"
        "**3. Конспекты (.md файлы)**\n"
        "• Отправьте `.md`-файл документом в чат — он сохранится во вкладку **«Файлы»** активного раздела.\n\n"
        "**4. Повторение и доступ**\n"
        "• **«🎲 Быстрая карточка»** — тренировка одной карточки прямо в чате по алгоритму SM-2.\n"
        "• Внутри Mini App можно делиться целыми сферами (`SPH-...`) и разделами (`DCK-...`) по коду доступа."
    )
    await message.answer(
        guide_text,
        reply_markup=get_main_keyboard(),
        parse_mode="Markdown"
    )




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

async def _call_gemini_json(prompt: str) -> tuple[dict | list | None, str]:
    if not GEMINI_API_KEY:
        return None, "Не задан GEMINI_API_KEY"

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
            "temperature": 0.25,
            "responseMimeType": "application/json"
        }
    }

    last_err = ""
    async with httpx.AsyncClient(timeout=35.0) as client:
        for attempt in range(3):
            try:
                resp = await client.post(url, headers=headers, json=payload)
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                    last_err = f"HTTP {resp.status_code}"
                    await asyncio.sleep(1.5)
                    continue
                if resp.status_code != 200:
                    return None, f"HTTP {resp.status_code}: {resp.text[:180]}"

                data = resp.json()
                text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
                text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text).strip()
                return json.loads(text), ""
            except Exception as e:
                last_err = str(e)
                if attempt < 2:
                    await asyncio.sleep(1.5)
    return None, last_err


async def generate_vocab_cards_gemini(raw_text: str) -> tuple[list[tuple[str, str]], str]:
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

    items, err = await _call_gemini_json(prompt)
    if not isinstance(items, list):
        return [], err or "Некорректный формат ответа ИИ"

    pairs = [
        (
            re.sub(r"<br\s*/?>", "\n", item["front"], flags=re.IGNORECASE).strip(),
            re.sub(r"<br\s*/?>", "\n", item["back"], flags=re.IGNORECASE).strip()
        )
        for item in items if isinstance(item, dict) and item.get("front") and item.get("back")
    ]
    return pairs, ""


async def generate_clinical_case_gemini(raw_text: str) -> tuple[dict | None, str]:
    prompt = (
        "Ты — клинический наставник по акушерству и гинекологии (уровень РНПЦ / доказательной медицины).\n"
        "Врач прислал сырое наблюдение с обхода или дежурства, когда тактика на практике отличалась от стандартных клинических рекомендаций.\n"
        "Верни СТРОГО JSON-объект вида:\n"
        '{"front": "...", "back": "..."}\n\n'
        "Правила оформления:\n"
        "1. АНОНИМИЗАЦИЯ: полностью удали или замени любые персональные данные (ФИО, инициалы, номера историй болезни, точные даты рождения, номера палат) на обезличенные (например: «Пациентка, 32 нед. беременности»).\n"
        "2. Поле front: краткая структурированная формулировка клинической ситуации и вопроса (чтобы повторять это как врачебный кейс).\n"
        "3. Поле back (используй аккуратный Markdown — жирный шрифт и маркированные списки):\n"
        "   - **📋 Суть наблюдения:** очищенная и грамотно сформулированная клиническая заметка.\n"
        "   - **🤖 Предварительный разбор ИИ (по гайдлайнам):** возможные причины отклонения от стандартного алгоритма (скрытые факторы риска, коморбидность, профилактика осложнений, особенности стационара 3-го уровня).\n"
        "   - **❓ Что уточнить у врача / заведующей:** 1–2 точечных вопроса.\n"
        "4. Пиши чётко, профессиональным медицинским языком без воды.\n\n"
        f"Наблюдение врача:\n{raw_text}"
    )
    res, err = await _call_gemini_json(prompt)
    if not isinstance(res, dict) or not res.get("front") or not res.get("back"):
        return None, err or "Некорректный формат ответа ИИ"
    return {
        "front": re.sub(r"<br\s*/?>", "\n", res["front"], flags=re.IGNORECASE).strip(),
        "back": re.sub(r"<br\s*/?>", "\n", res["back"], flags=re.IGNORECASE).strip(),
    }, ""


async def merge_doctor_comment_gemini(front: str, old_back: str, doctor_comment: str) -> tuple[dict | None, str]:
    prompt = (
        "Ты — клинический наставник по акушерству и гинекологии. У нас есть учебная карточка по клиническому случаю и реальное объяснение лечащего врача / заведующей отделением.\n"
        "Объедини их в эталонный клинический разбор и верни СТРОГО JSON-объект:\n"
        '{"front": "...", "back": "..."}\n\n'
        "Правила оформления:\n"
        "1. Сохрани строгую анонимность (никаких ФИО и номеров историй).\n"
        "2. Поле front: оставь клиническую ситуацию и вопрос (можно слегка уточнить вводные, если врач их дополнил).\n"
        "3. Поле back (Markdown):\n"
        "   - **🩺 Объяснение и тактика врача:** чётко зафиксируй реальную логику принятия решения.\n"
        "   - **📚 Клиническое обоснование и связь с протоколами:** сопоставь теорию с реальной тактикой, при необходимости скорректируй и дополни объяснение с точки зрения патогенеза и клинических рекомендаций.\n"
        "   - **💡 Ключевой вывод для практики:** 1–2 предложения.\n\n"
        f"Исходный вопрос (front):\n{front}\n\n"
        f"Предыдущий разбор (back):\n{old_back}\n\n"
        f"Комментарий врача:\n{doctor_comment}"
    )
    res, err = await _call_gemini_json(prompt)
    if not isinstance(res, dict) or not res.get("front") or not res.get("back"):
        return None, err or "Некорректный формат ответа ИИ"
    return {
        "front": re.sub(r"<br\s*/?>", "\n", res["front"], flags=re.IGNORECASE).strip(),
        "back": re.sub(r"<br\s*/?>", "\n", res["back"], flags=re.IGNORECASE).strip(),
    }, ""


# --- НИЖНЕЕ МЕНЮ БОТА И БЫСТРАЯ НАВИГАЦИЯ ---
@dp.message(F.text == "🎟 Пригласить")
async def btn_invite(message: types.Message):
    await cmd_invite(message)



@dp.message(F.text == "📂 Выбрать раздел")
async def btn_choose_deck(message: types.Message):
    uid = message.from_user.id
    if not await is_user_allowed(uid):
        return

    active = await get_active_deck(uid)
    active_info = f"Текущий активный раздел: **{active[1]}**\n\n" if active else "Активный раздел пока не выбран.\n\n"

    spheres, decks = await get_owned_spheres_and_decks(uid)
    if not spheres or not decks:
        await message.answer(
            f"{active_info}У вас пока нет созданных сфер или разделов. Создайте их в Mini App!",
            reply_markup=get_main_keyboard(),
            parse_mode="Markdown"
        )
        return

    buttons = []
    for s in spheres:
        s_decks = [d for d in decks if d["sphere_id"] == s["id"]]
        if not s_decks:
            continue
        mode_tag = " 🏥" if s.get("mode") == "clinical" else (" 🗣" if s.get("mode") == "language" else "")
        buttons.append([InlineKeyboardButton(
            text=f"{s['icon']} {s['title']}{mode_tag} ({len(s_decks)} разд.)",
            callback_data=f"pick_sph:{s['id']}"
        )])

    await message.answer(
        f"{active_info}Выберите сферу, чтобы переключить активный раздел для сохранения заметок, слов и файлов:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="Markdown"
    )

@dp.callback_query(F.data.startswith("pick_sph:"))
async def cb_pick_sphere(callback: types.CallbackQuery):
    uid = callback.from_user.id
    sphere_id = int(callback.data.split(":", 1)[1])
    spheres, decks = await get_owned_spheres_and_decks(uid)
    sphere = next((s for s in spheres if s["id"] == sphere_id), None)
    s_decks = [d for d in decks if d["sphere_id"] == sphere_id]

    if not sphere or not s_decks:
        await callback.answer("В этой сфере нет разделов", show_alert=True)
        return

    active = await get_active_deck(uid)
    active_id = active[0] if active else None

    buttons = []
    for d in s_decks:
        mark = "✅ " if d["id"] == active_id else "🗂 "
        buttons.append([InlineKeyboardButton(
            text=f"{mark}{d['title']} ({d['total_cards']} карт.)",
            callback_data=f"set_dck:{d['id']}"
        )])
    buttons.append([InlineKeyboardButton(text="← Назад к сферам", callback_data="back_sph_list")])

    await callback.message.edit_text(
        f"Сфера **{sphere['icon']} {sphere['title']}**\nВыберите раздел, который станет активным:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="Markdown"
    )
    await callback.answer()

@dp.callback_query(F.data == "back_sph_list")
async def cb_back_spheres(callback: types.CallbackQuery):
    uid = callback.from_user.id
    spheres, decks = await get_owned_spheres_and_decks(uid)
    buttons = []
    for s in spheres:
        s_decks = [d for d in decks if d["sphere_id"] == s["id"]]
        if not s_decks:
            continue
        mode_tag = " 🏥" if s.get("mode") == "clinical" else (" 🗣" if s.get("mode") == "language" else "")
        buttons.append([InlineKeyboardButton(
            text=f"{s['icon']} {s['title']}{mode_tag} ({len(s_decks)} разд.)",
            callback_data=f"pick_sph:{s['id']}"
        )])
    await callback.message.edit_text(
        "Выберите сферу, чтобы переключить активный раздел:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )
    await callback.answer()

@dp.callback_query(F.data.startswith("set_dck:"))
async def cb_set_deck(callback: types.CallbackQuery):
    uid = callback.from_user.id
    deck_id = int(callback.data.split(":", 1)[1])
    title = await set_active_deck(uid, deck_id)
    if not title:
        await callback.answer("Раздел не найден", show_alert=True)
        return

    active = await get_active_deck(uid)
    mode = active[2] if active else "general"
    hint = (
        "Теперь отправляйте наблюдения с обхода — я буду оформлять их как клинические кейсы."
        if mode == "clinical" else
        "Теперь все слова, фото и .md-файлы будут сохраняться в этот раздел."
    )
    await callback.message.edit_text(
        f"✅ Активный раздел переключён на **«{title}»**.\n\n{hint}",
        parse_mode="Markdown"
    )
    await callback.answer("Раздел выбран!")

@dp.message(F.text == "📊 На сегодня")
async def btn_due_summary(message: types.Message):
    uid = message.from_user.id
    if not await is_user_allowed(uid):
        return

    summary = await get_user_due_summary(uid)
    if not summary:
        await message.answer("🎉 На сегодня все карточки во всех сферах повторены!")
        return

    total_due = sum(item["due_count"] for item in summary)
    lines = [f"📊 **К повторению на сегодня: {total_due} карт.**\n"]
    for item in summary[:15]:
        lines.append(f"• {item['icon']} {item['sphere_title']} → **{item['deck_title']}**: {item['due_count']} шт.")

    await message.answer(
        "\n".join(lines),
        reply_markup=get_main_keyboard(),
        parse_mode="Markdown"
    )

@dp.message(F.text == "🎲 Быстрая карточка")
async def btn_quick_card(message: types.Message):
    uid = message.from_user.id
    if not await is_user_allowed(uid):
        return

    card = await get_random_due_card(uid)
    if not card:
        await message.answer("🎉 На сегодня карточек к повторению больше нет!")
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="👁 Показать ответ", callback_data=f"qcard_show:{card['id']}")
    ]])
    text = f"🗂 {card['sphere_icon']} {card['deck_title']}\n\n❓ {card['front_text']}"
    if card.get("image_file_id"):
        await message.answer_photo(photo=card["image_file_id"], caption=text, reply_markup=kb)
    else:
        await message.answer(text, reply_markup=kb)

@dp.callback_query(F.data.startswith("qcard_show:"))
async def cb_quick_card_show(callback: types.CallbackQuery):
    card_id = int(callback.data.split(":", 1)[1])
    card = await get_card_by_id(card_id)
    if not card:
        await callback.answer("Карточка не найдена", show_alert=True)
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🔴 Забыл", callback_data=f"qcard_rate:{card_id}:1"),
            InlineKeyboardButton(text="🟡 Сложно", callback_data=f"qcard_rate:{card_id}:3"),
        ],
        [
            InlineKeyboardButton(text="🔵 Хорошо", callback_data=f"qcard_rate:{card_id}:4"),
            InlineKeyboardButton(text="🟢 Легко", callback_data=f"qcard_rate:{card_id}:5"),
        ]
    ])
    full_text = f"🗂 {card['deck_title']}\n\n❓ {card['front_text']}\n\n💡 Ответ:\n{card['back_text']}"
    if len(full_text) > 1000 and callback.message.photo:
        full_text = full_text[:995] + "..."
    elif len(full_text) > 4000:
        full_text = full_text[:3995] + "..."

    if callback.message.photo:
        await callback.message.edit_caption(caption=full_text, reply_markup=kb)
    else:
        await callback.message.edit_text(text=full_text, reply_markup=kb)
    await callback.answer()

@dp.callback_query(F.data.startswith("qcard_rate:"))
async def cb_quick_card_rate(callback: types.CallbackQuery):
    _, card_id_str, q_str = callback.data.split(":")
    uid = callback.from_user.id
    await review_card(uid, int(card_id_str), int(q_str))
    await callback.answer("Оценка сохранена в SM-2!")

    # Сразу предлагаем следующую карточку
    next_c = await get_random_due_card(uid)
    if not next_c:
        if callback.message.photo:
            await callback.message.edit_caption(caption="🎉 Отлично! Все карточки на сегодня повторены.")
        else:
            await callback.message.edit_text("🎉 Отлично! Все карточки на сегодня повторены.")
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="👁 Показать ответ", callback_data=f"qcard_show:{next_c['id']}")
    ]])
    text = f"🗂 {next_c['sphere_icon']} {next_c['deck_title']}\n\n❓ {next_c['front_text']}"
    if next_c.get("image_file_id"):
        await callback.message.delete()
        await callback.message.answer_photo(photo=next_c["image_file_id"], caption=text, reply_markup=kb)
    else:
        if callback.message.photo:
            await callback.message.delete()
            await callback.message.answer(text, reply_markup=kb)
        else:
            await callback.message.edit_text(text, reply_markup=kb)




PENDING_DUPLICATES = {}
PENDING_DOCTOR_CARD_ID = {}


@dp.callback_query(F.data.startswith("add_doc_comment:"))
async def start_doctor_comment(callback: types.CallbackQuery):
    card_id = int(callback.data.split(":", 1)[1])
    uid = callback.from_user.id
    card = await get_card_by_id(card_id)
    if not card or card["owner_id"] != uid:
        await callback.answer("Карточка не найдена или была удалена.", show_alert=True)
        return

    PENDING_DOCTOR_CARD_ID[uid] = card_id
    await callback.message.answer(
        f"🩺 Напишите **объяснение врача / заведующей** для кейса из раздела «{card['deck_title']}».\n"
        "Я объединю его с разбором, при необходимости дополню обоснование по протоколам и обновлю эту же карточку.\n\n"
        "Для отмены отправьте `/cancel`.",
        parse_mode="Markdown"
    )
    await callback.answer()


@dp.message(F.text & ~F.text.startswith("/start") & ~F.text.startswith("/invite"))
async def handle_text_words(message: types.Message):
    uid = message.from_user.id
    if not await is_user_allowed(uid):
        return

    raw_text = (message.text or "").strip()

    if raw_text == "/cancel" and uid in PENDING_DOCTOR_CARD_ID:
        PENDING_DOCTOR_CARD_ID.pop(uid, None)
        await message.answer("❌ Ввод объяснения врача отменён.")
        return

    pending_card_id = PENDING_DOCTOR_CARD_ID.get(uid)
    if pending_card_id:
        card = await get_card_by_id(pending_card_id)
        if not card:
            PENDING_DOCTOR_CARD_ID.pop(uid, None)
            await message.answer("⚠️ Карточка не найдена в базе.")
            return

        wait_msg = await message.answer("⏳ Объединяю объяснение врача с разбором и обновляю карточку...")
        merged, err_msg = await merge_doctor_comment_gemini(card["front_text"], card["back_text"], raw_text)
        if not merged:
            await wait_msg.edit_text(f"❌ Не удалось обновить карточку ({err_msg}). Попробуйте ещё раз или /cancel.")
            return

        await update_card_bot(pending_card_id, merged["front"], merged["back"])
        PENDING_DOCTOR_CARD_ID.pop(uid, None)
        res_text = (
         f"✅ Карточка в разделе «{card['deck_title']}» обновлена!\n\n"
         f"**Ситуация и вопрос:**\n{merged['front']}\n\n"
         f"**Итоговый разбор:**\n{merged['back']}"
     )
        try:
            await wait_msg.edit_text(res_text, parse_mode="Markdown")
        except Exception:
         await wait_msg.edit_text(res_text.replace("**", "").replace("*", ""))
        return


    if raw_text.startswith("/words"):
        raw_text = raw_text.replace("/words", "", 1).strip()

    if not raw_text:
        await message.answer(
            "Отправьте слово, фразу или клиническое наблюдение (в зависимости от режима активного раздела).\n\n"
            "Также можно задать карточку вручную:\n`Вопрос | Ответ`",
            parse_mode="Markdown"
        )
        return

    active_deck = await get_active_deck(uid)
    if not active_deck:
        await message.answer("Сначала откройте нужный раздел в Mini App, чтобы бот знал, куда сохранить карточку.")
        return

    deck_id, deck_title, sphere_mode = active_deck

    # --- ВЕТКА 1: КЛИНИЧЕСКАЯ ПРАКТИКА (mode == 'clinical') ---
    if sphere_mode == "clinical":
        if not GEMINI_API_KEY:
            await message.answer("⚠️ Не задан `GEMINI_API_KEY` в настройках сервера.", parse_mode="Markdown")
            return

        wait_msg = await message.answer("🏥 Анонимизирую наблюдение и готовлю предварительный разбор...")
        case_data, err_msg = await generate_clinical_case_gemini(raw_text)
        if not case_data:
            await wait_msg.edit_text(f"❌ Не удалось разобрать случай ({err_msg}).")
            return

        card_id = await add_card(deck_id, case_data["front"], case_data["back"])
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🩺 Добавить комментарий врача", callback_data=f"add_doc_comment:{card_id}")
        ]])
        res_text = (
            f"✅ Клинический кейс сохранён в раздел «{deck_title}»!\n\n"
            f"**Ситуация и вопрос:**\n{case_data['front']}\n\n"
            f"**Предварительный разбор:**\n{case_data['back']}"
        )
        try:
            await wait_msg.edit_text(res_text, reply_markup=kb, parse_mode="Markdown")
        except Exception:
            await wait_msg.edit_text(res_text.replace("**", "").replace("*", ""), reply_markup=kb)
        return

    # --- ВЕТКА 2: РУЧНОЙ ВВОД И СЛОВАРЬ (general / language) ---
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
        await add_cards_bulk(deck_id, manual_pairs)
        await message.answer(
            f"✅ Добавлено карточек в раздел **«{deck_title}»**: **{len(manual_pairs)}** шт.",
            parse_mode="Markdown"
        )
        return

    if sphere_mode != "language" and len(raw_text) > 200:
        await message.answer(
            f"ℹ️ Сейчас выбран обычный раздел **«{deck_title}»** (режим «Общая / Медицина»), а сообщение похоже на длинную заметку или клинический случай.\n\n"
            "• Чтобы разобрать его как клинический кейс, переключитесь на раздел из сферы **🏥 Клиническая практика** через кнопку **«📂 Выбрать раздел»**.\n"
            "• Чтобы сохранить карточку вручную, используйте формат: `Вопрос | Ответ`.",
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
        existing = await find_duplicate_card(deck_id, base_word)
        if existing:
            dups.append((existing, front, back))
        else:
            await add_card(deck_id, front, back)
            added_count += 1

    if added_count > 0:
        await wait_msg.edit_text(
            f"✅ В раздел **«{deck_title}»** добавлено новых карточек: **{added_count}**",
            parse_mode="Markdown"
        )
    else:
        await wait_msg.delete()

    for idx, (existing, front, back) in enumerate(dups):
        key = f"{uid}_{message.message_id}_{idx}"
        PENDING_DUPLICATES[key] = (deck_id, existing, front, back)
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🔄 Обновить старую", callback_data=f"dup_upd:{key}"),
            InlineKeyboardButton(text="➕ Добавить новой", callback_data=f"dup_new:{key}")
        ]])
        await message.answer(
            f"⚠️ Слово **{front}** уже есть в разделе «{deck_title}».\n\n"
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

