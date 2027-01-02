import os
import hmac
import hashlib
import json
from urllib.parse import parse_qsl
import httpx
from fastapi import FastAPI, Header, HTTPException, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from dotenv import load_dotenv
from database import (
    is_user_allowed, get_user_spheres, create_sphere, update_sphere, delete_sphere,
    get_decks, create_deck, update_deck, delete_deck,
    add_card, add_cards_bulk, get_deck_cards, update_card, delete_card,
    get_card_by_id, update_card_bot,
    get_due_cards, review_card, join_by_share_code,
    get_deck_quizzes, add_quiz, add_quizzes_bulk, delete_quiz,
    get_deck_notes, get_note_detail, add_note, delete_note,
    save_quiz_answer, get_deck_stats, reset_deck_progress,
    get_sphere_mix_cards, get_sphere_mix_quizzes, delete_cards_bulk, delete_quizzes_bulk
)

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN")

app = FastAPI()

def verify_telegram_user(init_data: str) -> int:
    if not init_data:
        raise HTTPException(status_code=401, detail="No initData")
    parsed = dict(parse_qsl(init_data))
    hash_val = parsed.pop("hash", None)
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
    secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    calc_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
    if calc_hash != hash_val:
        raise HTTPException(status_code=403, detail="Invalid signature")
    user_data = json.loads(parsed.get("user", "{}"))
    return int(user_data.get("id"))

class SphereIn(BaseModel):
    title: str
    icon: str = "📁"
    mode: str = "general"


class DeckIn(BaseModel):
    sphere_id: int
    title: str

class DeckUpdateIn(BaseModel):
    title: str

class CardIn(BaseModel):
    deck_id: int
    front: str
    back: str

class BulkCardsIn(BaseModel):
    deck_id: int
    cards: list[dict]

class CardUpdateIn(BaseModel):
    front: str
    back: str

class QuizIn(BaseModel):
    deck_id: int
    question: str
    options: list[str]
    correct: list[int]
    explanation: str = ""

class BulkQuizIn(BaseModel):
    deck_id: int
    quizzes: list[dict]

class ReviewIn(BaseModel):
    card_id: int
    quality: int

class QuizAnswerIn(BaseModel):
    quiz_id: int
    is_correct: bool


class JoinIn(BaseModel):
    code: str

# --- Сферы ---
@app.get("/api/spheres")
async def api_get_spheres(x_tg_data: str = Header(None)):
    uid = verify_telegram_user(x_tg_data)
    if not await is_user_allowed(uid):
        raise HTTPException(status_code=403, detail="Access denied")
    return await get_user_spheres(uid)

@app.post("/api/spheres")
async def api_create_sphere(data: SphereIn, x_tg_data: str = Header(None)):
    uid = verify_telegram_user(x_tg_data)
    await create_sphere(uid, data.title, data.icon, data.mode)
    return {"ok": True}

@app.put("/api/spheres/{sphere_id}")
async def api_update_sphere(sphere_id: int, data: SphereIn, x_tg_data: str = Header(None)):
    uid = verify_telegram_user(x_tg_data)
    await update_sphere(uid, sphere_id, data.title, data.icon, data.mode)
    return {"ok": True}


@app.delete("/api/spheres/{sphere_id}")
async def api_delete_sphere(sphere_id: int, x_tg_data: str = Header(None)):
    uid = verify_telegram_user(x_tg_data)
    await delete_sphere(uid, sphere_id)
    return {"ok": True}

# --- Разделы ---
@app.get("/api/decks/{sphere_id}")
async def api_get_decks(sphere_id: int, x_tg_data: str = Header(None)):
    uid = verify_telegram_user(x_tg_data)
    return await get_decks(uid, sphere_id)

@app.post("/api/decks")
async def api_create_deck(data: DeckIn, x_tg_data: str = Header(None)):
    uid = verify_telegram_user(x_tg_data)
    await create_deck(uid, data.sphere_id, data.title)
    return {"ok": True}

@app.put("/api/decks/{deck_id}")
async def api_update_deck(deck_id: int, data: DeckUpdateIn, x_tg_data: str = Header(None)):
    uid = verify_telegram_user(x_tg_data)
    await update_deck(uid, deck_id, data.title)
    return {"ok": True}

@app.delete("/api/decks/{deck_id}")
async def api_delete_deck(deck_id: int, x_tg_data: str = Header(None)):
    uid = verify_telegram_user(x_tg_data)
    await delete_deck(uid, deck_id)
    return {"ok": True}

# --- Карточки ---
@app.get("/api/cards/{deck_id}")
async def api_get_deck_cards(deck_id: int, x_tg_data: str = Header(None)):
    verify_telegram_user(x_tg_data)
    return await get_deck_cards(deck_id)

@app.post("/api/cards")
async def api_add_card(data: CardIn, x_tg_data: str = Header(None)):
    verify_telegram_user(x_tg_data)
    await add_card(data.deck_id, data.front, data.back)
    return {"ok": True}

@app.post("/api/cards/bulk")
async def api_add_cards_bulk(data: BulkCardsIn, x_tg_data: str = Header(None)):
    verify_telegram_user(x_tg_data)
    items = [(c["front"].strip(), c["back"].strip()) for c in data.cards if c.get("front") and c.get("back")]
    if items:
        await add_cards_bulk(data.deck_id, items)
    return {"ok": True, "count": len(items)}

@app.put("/api/cards/{card_id}")
async def api_update_card(card_id: int, data: CardUpdateIn, x_tg_data: str = Header(None)):
    uid = verify_telegram_user(x_tg_data)
    await update_card(uid, card_id, data.front, data.back)
    return {"ok": True}

@app.delete("/api/cards/{card_id}")
async def api_delete_card(card_id: int, x_tg_data: str = Header(None)):
    uid = verify_telegram_user(x_tg_data)
    await delete_card(uid, card_id)
    return {"ok": True}

class BulkDeleteIn(BaseModel):
    ids: list[int]

@app.post("/api/cards/bulk-delete")
async def api_delete_cards_bulk(data: BulkDeleteIn, x_tg_data: str = Header(None)):
    uid = verify_telegram_user(x_tg_data)
    await delete_cards_bulk(uid, data.ids)
    return {"ok": True}

@app.post("/api/quizzes/bulk-delete")
async def api_delete_quizzes_bulk(data: BulkDeleteIn, x_tg_data: str = Header(None)):
    uid = verify_telegram_user(x_tg_data)
    await delete_quizzes_bulk(uid, data.ids)
    return {"ok": True}


class DoctorCommentIn(BaseModel):
    comment: str
@app.post("/api/cards/{card_id}/doctor-comment")
async def api_card_doctor_comment(card_id: int, data: DoctorCommentIn, x_tg_data: str = Header(None)):
    uid = verify_telegram_user(x_tg_data)
    card = await get_card_by_id(card_id)
    if not card or card["owner_id"] != uid:
        raise HTTPException(status_code=404, detail="Card not found")

    from bot import merge_doctor_comment_gemini
    merged, err = await merge_doctor_comment_gemini(card["front_text"], card["back_text"], data.comment.strip())
    if not merged:
        raise HTTPException(status_code=500, detail=err or "AI error")

    await update_card_bot(card_id, merged["front"], merged["back"])
    return {"ok": True, "front": merged["front"], "back": merged["back"]}


# --- Тесты ---
@app.get("/api/quizzes/{deck_id}")
async def api_get_quizzes(deck_id: int, x_tg_data: str = Header(None)):
    verify_telegram_user(x_tg_data)
    return await get_deck_quizzes(deck_id)

@app.post("/api/quizzes")
async def api_add_quiz(data: QuizIn, x_tg_data: str = Header(None)):
    verify_telegram_user(x_tg_data)
    await add_quiz(
        data.deck_id, data.question,
        json.dumps(data.options, ensure_ascii=False),
        json.dumps(data.correct),
        data.explanation
    )
    return {"ok": True}

@app.post("/api/quizzes/bulk")
async def api_add_quizzes_bulk(data: BulkQuizIn, x_tg_data: str = Header(None)):
    verify_telegram_user(x_tg_data)
    items = [
        (
            q["question"].strip(),
            json.dumps(q["options"], ensure_ascii=False),
            json.dumps(q["correct"]),
            q.get("explanation", "").strip()
        )
        for q in data.quizzes if q.get("question") and q.get("options") and q.get("correct")
    ]
    if items:
        await add_quizzes_bulk(data.deck_id, items)
    return {"ok": True, "count": len(items)}

@app.delete("/api/quizzes/{quiz_id}")
async def api_delete_quiz(quiz_id: int, x_tg_data: str = Header(None)):
    uid = verify_telegram_user(x_tg_data)
    await delete_quiz(uid, quiz_id)
    return {"ok": True}



class NoteIn(BaseModel):
    deck_id: int
    title: str
    content: str

@app.get("/api/notes/{deck_id}")
async def api_get_notes(deck_id: int, x_tg_data: str = Header(None)):
    verify_telegram_user(x_tg_data)
    return await get_deck_notes(deck_id)

@app.get("/api/note/{note_id}")
async def api_get_note_detail(note_id: int, x_tg_data: str = Header(None)):
    verify_telegram_user(x_tg_data)
    note = await get_note_detail(note_id)
    if not note:
        raise HTTPException(status_code=404, detail="Note not found")
    return note

@app.post("/api/notes")
async def api_add_note(data: NoteIn, x_tg_data: str = Header(None)):
    verify_telegram_user(x_tg_data)
    await add_note(data.deck_id, data.title, data.content)
    return {"ok": True}

@app.delete("/api/notes/{note_id}")
async def api_delete_note(note_id: int, x_tg_data: str = Header(None)):
    uid = verify_telegram_user(x_tg_data)
    await delete_note(uid, note_id)
    return {"ok": True}



# --- Обучение и Шеринг ---
@app.get("/api/study/{deck_id}")
async def api_study(deck_id: int, x_tg_data: str = Header(None)):
    uid = verify_telegram_user(x_tg_data)
    return await get_due_cards(uid, deck_id)

@app.get("/api/study/sphere/{sphere_id}")
async def api_study_sphere_mix(sphere_id: int, x_tg_data: str = Header(None)):
    uid = verify_telegram_user(x_tg_data)
    return await get_sphere_mix_cards(uid, sphere_id)

@app.get("/api/quizzes/sphere/{sphere_id}")
async def api_quizzes_sphere_mix(sphere_id: int, x_tg_data: str = Header(None)):
    uid = verify_telegram_user(x_tg_data)
    return await get_sphere_mix_quizzes(uid, sphere_id)


@app.post("/api/review")
async def api_review(data: ReviewIn, x_tg_data: str = Header(None)):
    uid = verify_telegram_user(x_tg_data)
    await review_card(uid, data.card_id, data.quality)
    return {"ok": True}

@app.post("/api/quiz/answer")
async def api_quiz_answer(data: QuizAnswerIn, x_tg_data: str = Header(None)):
    uid = verify_telegram_user(x_tg_data)
    await save_quiz_answer(uid, data.quiz_id, data.is_correct)
    return {"ok": True}

@app.get("/api/stats/{deck_id}")
async def api_deck_stats(deck_id: int, x_tg_data: str = Header(None)):
    uid = verify_telegram_user(x_tg_data)
    return await get_deck_stats(uid, deck_id)

@app.delete("/api/stats/{deck_id}")
async def api_reset_deck_stats(deck_id: int, x_tg_data: str = Header(None)):
    uid = verify_telegram_user(x_tg_data)
    await reset_deck_progress(uid, deck_id)
    return {"ok": True}


@app.post("/api/join")
async def api_join(data: JoinIn, x_tg_data: str = Header(None)):
    uid = verify_telegram_user(x_tg_data)
    return await join_by_share_code(uid, data.code)

@app.get("/api/image/{file_id}")
async def api_get_image(file_id: str):
    async with httpx.AsyncClient() as client:
        r = await client.get(f"https://telegram.org{BOT_TOKEN}/getFile?file_id={file_id}")
        file_path = r.json()["result"]["file_path"]
        img = await client.get(f"https://telegram.org{BOT_TOKEN}/{file_path}")
        return Response(content=img.content, media_type="image/jpeg")

@app.get("/health")
async def health_check():
    return {"status": "ok"}

app.mount("/", StaticFiles(directory="static", html=True), name="static")
