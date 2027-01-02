import os
import secrets
import asyncpg
from datetime import datetime, timedelta
from dotenv import load_dotenv

load_dotenv()
DATABASE_URL = os.getenv("DATABASE_URL")

pool = None

async def get_pool():
    global pool
    if pool is None:
        pool = await asyncpg.create_pool(
            DATABASE_URL,
            min_size=1,
            max_size=5,
            timeout=30.0,
            command_timeout=30.0,
            max_inactive_connection_lifetime=60.0
        )
    return pool


async def init_db():
    p = await get_pool()
    async with p.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id BIGINT PRIMARY KEY,
                username TEXT,
                full_name TEXT,
                is_admin INTEGER DEFAULT 0,
                active_deck_id INTEGER DEFAULT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS invites (
                code TEXT PRIMARY KEY,
                created_by BIGINT,
                used_by BIGINT DEFAULT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS spheres (
                id SERIAL PRIMARY KEY,
                owner_id BIGINT,
                title TEXT NOT NULL,
                icon TEXT DEFAULT '📁',
                mode TEXT DEFAULT 'general',
                share_code TEXT UNIQUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await conn.execute("ALTER TABLE spheres ADD COLUMN IF NOT EXISTS mode TEXT DEFAULT 'general'")

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS decks (
                id SERIAL PRIMARY KEY,
                sphere_id INTEGER,
                owner_id BIGINT,
                title TEXT NOT NULL,
                share_code TEXT UNIQUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS cards (
                id SERIAL PRIMARY KEY,
                deck_id INTEGER,
                front_text TEXT NOT NULL,
                back_text TEXT NOT NULL,
                image_file_id TEXT DEFAULT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS quizzes (
                id SERIAL PRIMARY KEY,
                deck_id INTEGER,
                question TEXT NOT NULL,
                options_json TEXT NOT NULL,
                correct_indices TEXT NOT NULL,
                explanation TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS shared_access (
                id SERIAL PRIMARY KEY,
                user_id BIGINT,
                target_type TEXT CHECK(target_type IN ('sphere', 'deck')),
                target_id INTEGER,
                UNIQUE(user_id, target_type, target_id)
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS user_progress (
                user_id BIGINT,
                card_id INTEGER,
                repetitions INTEGER DEFAULT 0,
                interval INTEGER DEFAULT 0,
                ease_factor REAL DEFAULT 2.5,
                next_review TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (user_id, card_id)
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS quiz_progress (
                user_id BIGINT,
                quiz_id INTEGER,
                is_correct INTEGER DEFAULT 0,
                answered_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (user_id, quiz_id)
            )
        """)

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS notes (
                id SERIAL PRIMARY KEY,
                deck_id INTEGER,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

# --- Пользователи и инвайты ---
async def register_user(user_id: int, username: str, full_name: str, is_admin: bool = False):
    p = await get_pool()
    await p.execute(
        "INSERT INTO users (user_id, username, full_name, is_admin) VALUES ($1, $2, $3, $4) ON CONFLICT DO NOTHING",
        user_id, username, full_name, int(is_admin)
    )

async def is_user_allowed(user_id: int) -> bool:
    p = await get_pool()
    row = await p.fetchrow("SELECT 1 FROM users WHERE user_id = $1", user_id)
    return row is not None

async def create_invite(admin_id: int) -> str:
    code = secrets.token_urlsafe(6)
    p = await get_pool()
    await p.execute("INSERT INTO invites (code, created_by) VALUES ($1, $2)", code, admin_id)
    return code

async def use_invite(code: str, user_id: int, username: str, full_name: str) -> bool:
    p = await get_pool()
    async with p.acquire() as conn:
        row = await conn.fetchrow("SELECT used_by FROM invites WHERE code = $1", code)
        if not row or row["used_by"] is not None:
            return False
        await conn.execute("UPDATE invites SET used_by = $1 WHERE code = $2", user_id, code)
        await conn.execute(
            "INSERT INTO users (user_id, username, full_name, is_admin) VALUES ($1, $2, $3, 0) ON CONFLICT DO NOTHING",
            user_id, username, full_name
        )
        return True

# --- Сферы ---
async def get_user_spheres(user_id: int):
    p = await get_pool()
    query = """
        SELECT s.*, 1 as is_owner FROM spheres s WHERE s.owner_id = $1
        UNION
        SELECT s.*, 0 as is_owner FROM spheres s
        JOIN shared_access sa ON sa.target_id = s.id AND sa.target_type = 'sphere'
        WHERE sa.user_id = $1
        ORDER BY id DESC
    """
    rows = await p.fetch(query, user_id)
    return [dict(r) for r in rows]

async def create_sphere(user_id: int, title: str, icon: str, mode: str = "general"):
    share_code = "SPH-" + secrets.token_hex(3).upper()
    p = await get_pool()
    await p.execute(
        "INSERT INTO spheres (owner_id, title, icon, mode, share_code) VALUES ($1, $2, $3, $4, $5)",
        user_id, title, icon, mode, share_code
    )

async def update_sphere(user_id: int, sphere_id: int, title: str, icon: str, mode: str = "general"):
    p = await get_pool()
    await p.execute(
        "UPDATE spheres SET title = $1, icon = $2, mode = $3 WHERE id = $4 AND owner_id = $5",
        title, icon, mode, sphere_id, user_id
    )


async def delete_sphere(user_id: int, sphere_id: int):
    p = await get_pool()
    async with p.acquire() as conn:
        is_owner = await conn.fetchval("SELECT 1 FROM spheres WHERE id = $1 AND owner_id = $2", sphere_id, user_id)
        if is_owner:
            deck_ids = [r["id"] for r in await conn.fetch("SELECT id FROM decks WHERE sphere_id = $1", sphere_id)]
            if deck_ids:
                await conn.execute("DELETE FROM user_progress WHERE card_id IN (SELECT id FROM cards WHERE deck_id = ANY($1::int[]))", deck_ids)
                await conn.execute("DELETE FROM cards WHERE deck_id = ANY($1::int[])", deck_ids)
                await conn.execute("DELETE FROM quiz_progress WHERE quiz_id IN (SELECT id FROM quizzes WHERE deck_id = ANY($1::int[]))", deck_ids)
                await conn.execute("DELETE FROM quizzes WHERE deck_id = ANY($1::int[])", deck_ids)
                await conn.execute("DELETE FROM shared_access WHERE target_type = 'deck' AND target_id = ANY($1::int[])", deck_ids)
                await conn.execute("DELETE FROM decks WHERE sphere_id = $1", sphere_id)
                await conn.execute("DELETE FROM notes WHERE deck_id = ANY($1::int[])", deck_ids)
            await conn.execute("DELETE FROM shared_access WHERE target_type = 'sphere' AND target_id = $1", sphere_id)
            await conn.execute("DELETE FROM spheres WHERE id = $1", sphere_id)
        else:
            await conn.execute("DELETE FROM shared_access WHERE user_id = $1 AND target_type = 'sphere' AND target_id = $2", user_id, sphere_id)

# --- Разделы / Колоды ---
async def get_decks(user_id: int, sphere_id: int):
    p = await get_pool()
    if sphere_id == 0:
        query = """
            SELECT d.*, 0 as is_owner,
            (SELECT COUNT(*) FROM cards c WHERE c.deck_id = d.id) as total_cards,
            (SELECT COUNT(*) FROM quizzes q WHERE q.deck_id = d.id) as total_quizzes
            FROM decks d
            JOIN shared_access sa ON sa.target_id = d.id AND sa.target_type = 'deck'
            WHERE sa.user_id = $1
            ORDER BY d.id DESC
        """
        rows = await p.fetch(query, user_id)
    else:
        query = """
            SELECT d.*, CASE WHEN d.owner_id = $1 THEN 1 ELSE 0 END as is_owner,
            (SELECT COUNT(*) FROM cards c WHERE c.deck_id = d.id) as total_cards,
            (SELECT COUNT(*) FROM quizzes q WHERE q.deck_id = d.id) as total_quizzes
            FROM decks d WHERE d.sphere_id = $2
            ORDER BY d.id DESC
        """
        rows = await p.fetch(query, user_id, sphere_id)
    return [dict(r) for r in rows]


async def create_deck(user_id: int, sphere_id: int, title: str):
    share_code = "DCK-" + secrets.token_hex(3).upper()
    p = await get_pool()
    deck_id = await p.fetchval(
        "INSERT INTO decks (sphere_id, owner_id, title, share_code) VALUES ($1, $2, $3, $4) RETURNING id",
        sphere_id, user_id, title, share_code
    )
    await p.execute("UPDATE users SET active_deck_id = $1 WHERE user_id = $2", deck_id, user_id)

async def update_deck(user_id: int, deck_id: int, title: str):
    p = await get_pool()
    await p.execute(
        "UPDATE decks SET title = $1 WHERE id = $2 AND owner_id = $3",
        title, deck_id, user_id
    )

async def delete_deck(user_id: int, deck_id: int):
    p = await get_pool()
    async with p.acquire() as conn:
        is_owner = await conn.fetchval("SELECT 1 FROM decks WHERE id = $1 AND owner_id = $2", deck_id, user_id)
        if is_owner:
            await conn.execute("DELETE FROM user_progress WHERE card_id IN (SELECT id FROM cards WHERE deck_id = $1)", deck_id)
            await conn.execute("DELETE FROM cards WHERE deck_id = $1", deck_id)
            await conn.execute("DELETE FROM quiz_progress WHERE quiz_id IN (SELECT id FROM quizzes WHERE deck_id = $1)", deck_id)
            await conn.execute("DELETE FROM quizzes WHERE deck_id = $1", deck_id)
            await conn.execute("DELETE FROM shared_access WHERE target_type = 'deck' AND target_id = $1", deck_id)
            await conn.execute("DELETE FROM decks WHERE id = $1", deck_id)
            await conn.execute("DELETE FROM notes WHERE deck_id = $1", deck_id)
        else:
            await conn.execute("DELETE FROM shared_access WHERE user_id = $1 AND target_type = 'deck' AND target_id = $2", user_id, deck_id)

async def join_by_share_code(user_id: int, code: str) -> dict:
    code = code.strip().upper()
    p = await get_pool()
    if code.startswith("SPH-"):
        row = await p.fetchrow("SELECT id, title, owner_id FROM spheres WHERE share_code = $1", code)
        if not row:
            return {"ok": False, "error": "Сфера с таким кодом не найдена"}
        if row["owner_id"] == user_id:
            return {"ok": False, "error": "Это ваша собственная сфера"}
        await p.execute(
            "INSERT INTO shared_access (user_id, target_type, target_id) VALUES ($1, 'sphere', $2) ON CONFLICT DO NOTHING",
            user_id, row["id"]
        )
        return {"ok": True, "message": f"Подключена сфера «{row['title']}»"}
    elif code.startswith("DCK-"):
        row = await p.fetchrow("SELECT id, title, owner_id FROM decks WHERE share_code = $1", code)
        if not row:
            return {"ok": False, "error": "Раздел с таким кодом не найден"}
        if row["owner_id"] == user_id:
            return {"ok": False, "error": "Это ваш собственный раздел"}
        await p.execute(
            "INSERT INTO shared_access (user_id, target_type, target_id) VALUES ($1, 'deck', $2) ON CONFLICT DO NOTHING",
            user_id, row["id"]
        )
        return {"ok": True, "message": f"Подключен раздел «{row['title']}»"}
    return {"ok": False, "error": "Неверный формат кода (нужен SPH-... или DCK-...)"}

# --- Карточки и обучение (SM-2) ---
async def add_card(deck_id: int, front: str, back: str, image_file_id: str = None) -> int:
    p = await get_pool()
    return await p.fetchval(
        "INSERT INTO cards (deck_id, front_text, back_text, image_file_id) VALUES ($1, $2, $3, $4) RETURNING id",
        deck_id, front, back, image_file_id
    )

async def get_card_by_id(card_id: int):
    p = await get_pool()
    row = await p.fetchrow("""
        SELECT c.*, d.title AS deck_title, d.owner_id
        FROM cards c
        JOIN decks d ON c.deck_id = d.id
        WHERE c.id = $1
    """, card_id)
    return dict(row) if row else None


async def add_cards_bulk(deck_id: int, cards: list[tuple[str, str]]):
    p = await get_pool()
    async with p.acquire() as conn:
        await conn.executemany(
            "INSERT INTO cards (deck_id, front_text, back_text) VALUES ($1, $2, $3)",
            [(deck_id, front, back) for front, back in cards]
        )

async def get_deck_cards(deck_id: int):
    p = await get_pool()
    rows = await p.fetch("SELECT * FROM cards WHERE deck_id = $1 ORDER BY id DESC", deck_id)
    return [dict(r) for r in rows]

async def update_card(user_id: int, card_id: int, front: str, back: str):
    p = await get_pool()
    await p.execute("""
        UPDATE cards SET front_text = $1, back_text = $2
        WHERE id = $3 AND deck_id IN (SELECT id FROM decks WHERE owner_id = $4)
    """, front, back, card_id, user_id)

async def delete_card(user_id: int, card_id: int):
    p = await get_pool()
    async with p.acquire() as conn:
        is_owner = await conn.fetchval("""
            SELECT 1 FROM cards c JOIN decks d ON c.deck_id = d.id
            WHERE c.id = $1 AND d.owner_id = $2
        """, card_id, user_id)
        if is_owner:
            await conn.execute("DELETE FROM user_progress WHERE card_id = $1", card_id)
            await conn.execute("DELETE FROM cards WHERE id = $1", card_id)

async def get_due_cards(user_id: int, deck_id: int):
    now = datetime.utcnow()
    p = await get_pool()
    await p.execute("UPDATE users SET active_deck_id = $1 WHERE user_id = $2", deck_id, user_id)
    query = """
        SELECT c.* FROM cards c
        LEFT JOIN user_progress up ON up.card_id = c.id AND up.user_id = $1
        WHERE c.deck_id = $2 AND (up.next_review IS NULL OR up.next_review <= $3 OR COALESCE(up.repetitions, 0) = 0)
        ORDER BY RANDOM()
    """
    rows = await p.fetch(query, user_id, deck_id, now)
    return [dict(r) for r in rows]

async def get_sphere_mix_cards(user_id: int, sphere_id: int, limit: int = 25):
    now = datetime.utcnow()
    p = await get_pool()
    if sphere_id == 0:
        decks = await p.fetch("""
            SELECT d.id, (SELECT COUNT(*) FROM cards c WHERE c.deck_id = d.id) AS total
            FROM decks d
            JOIN shared_access sa ON sa.target_id = d.id AND sa.target_type = 'deck'
            WHERE sa.user_id = $1
        """, user_id)
    else:
        decks = await p.fetch("""
            SELECT d.id, (SELECT COUNT(*) FROM cards c WHERE c.deck_id = d.id) AS total
            FROM decks d
            WHERE d.sphere_id = $1
        """, sphere_id)

    non_empty = [d for d in decks if d["total"] > 0]
    if not non_empty:
        return []

    total_in_sphere = sum(d["total"] for d in non_empty)
    target_total = min(limit, total_in_sphere)

    # Распределяем квоту пропорционально размеру каждого раздела (минимум 1 карточка на раздел)
    quotas = {}
    for d in non_empty:
        quotas[d["id"]] = max(1, round((d["total"] / total_in_sphere) * target_total))

    # Корректируем сумму, если из-за округления она вышла больше target_total
    while sum(quotas.values()) > target_total:
        biggest_id = max(quotas, key=lambda k: quotas[k])
        if quotas[biggest_id] > 1:
            quotas[biggest_id] -= 1
        else:
            break

    mix = []
    async with p.acquire() as conn:
        for deck_id, q_limit in quotas.items():
            rows = await conn.fetch("""
                SELECT c.*, d.title AS deck_title
                FROM cards c
                JOIN decks d ON d.id = c.deck_id
                LEFT JOIN user_progress up ON up.card_id = c.id AND up.user_id = $1
                WHERE c.deck_id = $2
                ORDER BY
                    CASE WHEN (up.next_review IS NULL OR up.next_review <= $3 OR COALESCE(up.repetitions, 0) = 0) THEN 0 ELSE 1 END,
                    RANDOM()
                LIMIT $4
            """, user_id, deck_id, now, q_limit)
            mix.extend(dict(r) for r in rows)

    import random
    random.shuffle(mix)
    return mix


async def review_card(user_id: int, card_id: int, quality: int):
    p = await get_pool()
    row = await p.fetchrow(
        "SELECT repetitions, interval, ease_factor FROM user_progress WHERE user_id = $1 AND card_id = $2",
        user_id, card_id
    )
    reps, interval, ef = (row["repetitions"], row["interval"], row["ease_factor"]) if row else (0, 0, 2.5)

    if quality < 3:
        reps = 0
        interval = 1
    else:
        if reps == 0:
            interval = 1
        elif reps == 1:
            interval = 6
        else:
            interval = round(interval * ef)
        reps += 1

    ef = max(1.3, ef + (0.1 - (5 - quality) * (0.08 + (5 - quality) * 0.02)))
    next_review = datetime.utcnow() + timedelta(days=interval)

    await p.execute("""
        INSERT INTO user_progress (user_id, card_id, repetitions, interval, ease_factor, next_review)
        VALUES ($1, $2, $3, $4, $5, $6)
        ON CONFLICT(user_id, card_id) DO UPDATE SET
            repetitions=EXCLUDED.repetitions,
            interval=EXCLUDED.interval,
            ease_factor=EXCLUDED.ease_factor,
            next_review=EXCLUDED.next_review
    """, user_id, card_id, reps, interval, ef, next_review)

async def get_active_deck(user_id: int):
    p = await get_pool()
    row = await p.fetchrow("""
        SELECT d.id, d.title, COALESCE(s.mode, 'general') AS sphere_mode
        FROM users u
        JOIN decks d ON u.active_deck_id = d.id
        LEFT JOIN spheres s ON d.sphere_id = s.id
        WHERE u.user_id = $1 AND d.owner_id = $1
    """, user_id)
    return (row["id"], row["title"], row["sphere_mode"]) if row else None


async def find_duplicate_card(deck_id: int, front_clean: str):
    p = await get_pool()
    row = await p.fetchrow("""
        SELECT id, front_text, back_text FROM cards
        WHERE deck_id = $1
          AND LOWER(TRIM(SPLIT_PART(front_text, '[', 1))) = LOWER($2)
        LIMIT 1
    """, deck_id, front_clean.strip())
    return dict(row) if row else None

async def update_card_bot(card_id: int, front: str, back: str):
    p = await get_pool()
    await p.execute(
        "UPDATE cards SET front_text = $1, back_text = $2 WHERE id = $3",
        front, back, card_id
    )


# --- Тесты (Quizzes) ---
async def get_deck_quizzes(deck_id: int):
    p = await get_pool()
    rows = await p.fetch("SELECT * FROM quizzes WHERE deck_id = $1 ORDER BY id ASC", deck_id)
    return [dict(r) for r in rows]

async def get_sphere_mix_quizzes(user_id: int, sphere_id: int, limit: int = 20):
    p = await get_pool()
    if sphere_id == 0:
        decks = await p.fetch("""
            SELECT d.id, (SELECT COUNT(*) FROM quizzes q WHERE q.deck_id = d.id) AS total
            FROM decks d
            JOIN shared_access sa ON sa.target_id = d.id AND sa.target_type = 'deck'
            WHERE sa.user_id = $1
        """, user_id)
    else:
        decks = await p.fetch("""
            SELECT d.id, (SELECT COUNT(*) FROM quizzes q WHERE q.deck_id = d.id) AS total
            FROM decks d
            WHERE d.sphere_id = $1
        """, sphere_id)

    non_empty = [d for d in decks if d["total"] > 0]
    if not non_empty:
        return []

    total_in_sphere = sum(d["total"] for d in non_empty)
    target_total = min(limit, total_in_sphere)

    quotas = {}
    for d in non_empty:
        quotas[d["id"]] = max(1, round((d["total"] / total_in_sphere) * target_total))

    while sum(quotas.values()) > target_total:
        biggest_id = max(quotas, key=lambda k: quotas[k])
        if quotas[biggest_id] > 1:
            quotas[biggest_id] -= 1
        else:
            break

    mix = []
    async with p.acquire() as conn:
        for deck_id, q_limit in quotas.items():
            rows = await conn.fetch("""
                SELECT q.*, d.title AS deck_title
                FROM quizzes q
                JOIN decks d ON d.id = q.deck_id
                LEFT JOIN quiz_progress qp ON qp.quiz_id = q.id AND qp.user_id = $1
                WHERE q.deck_id = $2
                ORDER BY
                    CASE WHEN (qp.is_correct IS NULL OR qp.is_correct = 0) THEN 0 ELSE 1 END,
                    RANDOM()
                LIMIT $3
            """, user_id, deck_id, q_limit)
            mix.extend(dict(r) for r in rows)

    import random
    random.shuffle(mix)
    return mix



async def add_quiz(deck_id: int, question: str, options_json: str, correct_indices: str, explanation: str = ""):
    p = await get_pool()
    await p.execute(
        "INSERT INTO quizzes (deck_id, question, options_json, correct_indices, explanation) VALUES ($1, $2, $3, $4, $5)",
        deck_id, question, options_json, correct_indices, explanation
    )

async def add_quizzes_bulk(deck_id: int, items: list[tuple]):
    p = await get_pool()
    async with p.acquire() as conn:
        await conn.executemany(
            "INSERT INTO quizzes (deck_id, question, options_json, correct_indices, explanation) VALUES ($1, $2, $3, $4, $5)",
            [(deck_id, q, opts, corr, expl) for q, opts, corr, expl in items]
        )

async def delete_quiz(user_id: int, quiz_id: int):
    p = await get_pool()
    await p.execute("""
        DELETE FROM quizzes WHERE id = $1 AND deck_id IN (SELECT id FROM decks WHERE owner_id = $2)
    """, quiz_id, user_id)



# --- Конспекты (.md файлы) ---
async def get_deck_notes(deck_id: int):
    p = await get_pool()
    rows = await p.fetch("SELECT id, deck_id, title, created_at FROM notes WHERE deck_id = $1 ORDER BY id DESC", deck_id)
    return [dict(r) for r in rows]

async def get_note_detail(note_id: int):
    p = await get_pool()
    row = await p.fetchrow("SELECT * FROM notes WHERE id = $1", note_id)
    return dict(row) if row else None

async def add_note(deck_id: int, title: str, content: str):
    p = await get_pool()
    await p.execute(
        "INSERT INTO notes (deck_id, title, content) VALUES ($1, $2, $3)",
        deck_id, title, content
    )

async def delete_note(user_id: int, note_id: int):
    p = await get_pool()
    await p.execute("""
        DELETE FROM notes WHERE id = $1 AND deck_id IN (SELECT id FROM decks WHERE owner_id = $2)
    """, note_id, user_id)


# --- Статистика и прогресс ---
async def save_quiz_answer(user_id: int, quiz_id: int, is_correct: bool):
    p = await get_pool()
    await p.execute("""
        INSERT INTO quiz_progress (user_id, quiz_id, is_correct, answered_at)
        VALUES ($1, $2, $3, CURRENT_TIMESTAMP)
        ON CONFLICT(user_id, quiz_id) DO UPDATE SET
            is_correct = EXCLUDED.is_correct,
            answered_at = CURRENT_TIMESTAMP
    """, user_id, quiz_id, int(is_correct))

async def get_deck_stats(user_id: int, deck_id: int):
    now = datetime.utcnow()
    p = await get_pool()
    total_cards = await p.fetchval("SELECT COUNT(*) FROM cards WHERE deck_id = $1", deck_id) or 0
    studied_cards = await p.fetchval("""
        SELECT COUNT(*) FROM user_progress up
        JOIN cards c ON c.id = up.card_id
        WHERE up.user_id = $1 AND c.deck_id = $2 AND up.repetitions > 0
    """, user_id, deck_id) or 0
    due_cards = await p.fetchval("""
        SELECT COUNT(*) FROM cards c
        LEFT JOIN user_progress up ON up.card_id = c.id AND up.user_id = $1
        WHERE c.deck_id = $2 AND (up.next_review IS NULL OR up.next_review <= $3 OR COALESCE(up.repetitions, 0) = 0)
    """, user_id, deck_id, now) or 0

    total_quizzes = await p.fetchval("SELECT COUNT(*) FROM quizzes WHERE deck_id = $1", deck_id) or 0
    answered_quizzes = await p.fetchval("""
        SELECT COUNT(*) FROM quiz_progress qp
        JOIN quizzes q ON q.id = qp.quiz_id
        WHERE qp.user_id = $1 AND q.deck_id = $2
    """, user_id, deck_id) or 0
    correct_quizzes = await p.fetchval("""
        SELECT COUNT(*) FROM quiz_progress qp
        JOIN quizzes q ON q.id = qp.quiz_id
        WHERE qp.user_id = $1 AND q.deck_id = $2 AND qp.is_correct = 1
    """, user_id, deck_id) or 0

    return {
        "total_cards": total_cards,
        "studied_cards": studied_cards,
        "due_cards": due_cards,
        "total_quizzes": total_quizzes,
        "answered_quizzes": answered_quizzes,
        "correct_quizzes": correct_quizzes,
    }

async def reset_deck_progress(user_id: int, deck_id: int):
    p = await get_pool()
    async with p.acquire() as conn:
        await conn.execute("""
            DELETE FROM user_progress
            WHERE user_id = $1 AND card_id IN (SELECT id FROM cards WHERE deck_id = $2)
        """, user_id, deck_id)
        await conn.execute("""
            DELETE FROM quiz_progress
            WHERE user_id = $1 AND quiz_id IN (SELECT id FROM quizzes WHERE deck_id = $2)
        """, user_id, deck_id)


# --- Функции для навигации и тренажёра в чате бота ---
async def set_active_deck(user_id: int, deck_id: int) -> str | None:
    p = await get_pool()
    row = await p.fetchrow("""
        SELECT d.title FROM decks d
        WHERE d.id = $1 AND d.owner_id = $2
    """, deck_id, user_id)
    if not row:
        return None
    await p.execute("UPDATE users SET active_deck_id = $1 WHERE user_id = $2", deck_id, user_id)
    return row["title"]

async def get_owned_spheres_and_decks(user_id: int):
    p = await get_pool()
    spheres = await p.fetch("SELECT id, title, icon, mode FROM spheres WHERE owner_id = $1 ORDER BY id DESC", user_id)
    decks = await p.fetch("""
        SELECT d.id, d.sphere_id, d.title,
               (SELECT COUNT(*) FROM cards c WHERE c.deck_id = d.id) AS total_cards
        FROM decks d
        WHERE d.owner_id = $1
        ORDER BY d.id DESC
    """, user_id)
    return [dict(s) for s in spheres], [dict(d) for d in decks]

async def get_user_due_summary(user_id: int):
    now = datetime.utcnow()
    p = await get_pool()
    rows = await p.fetch("""
        SELECT s.icon, s.title AS sphere_title, d.id AS deck_id, d.title AS deck_title,
               COUNT(c.id) AS due_count
        FROM cards c
        JOIN decks d ON c.deck_id = d.id
        JOIN spheres s ON d.sphere_id = s.id
        LEFT JOIN user_progress up ON up.card_id = c.id AND up.user_id = $1
        WHERE (d.owner_id = $1 OR EXISTS (
            SELECT 1 FROM shared_access sa
            WHERE sa.user_id = $1 AND ((sa.target_type = 'deck' AND sa.target_id = d.id) OR (sa.target_type = 'sphere' AND sa.target_id = s.id))
        ))
        AND (up.next_review IS NULL OR up.next_review <= $2 OR COALESCE(up.repetitions, 0) = 0)
        GROUP BY s.id, s.icon, s.title, d.id, d.title
        HAVING COUNT(c.id) > 0
        ORDER BY due_count DESC
    """, user_id, now)
    return [dict(r) for r in rows]

async def get_random_due_card(user_id: int):
    now = datetime.utcnow()
    p = await get_pool()
    row = await p.fetchrow("""
        SELECT c.*, d.title AS deck_title, s.icon AS sphere_icon
        FROM cards c
        JOIN decks d ON c.deck_id = d.id
        JOIN spheres s ON d.sphere_id = s.id
        LEFT JOIN user_progress up ON up.card_id = c.id AND up.user_id = $1
        WHERE (d.owner_id = $1 OR EXISTS (
            SELECT 1 FROM shared_access sa
            WHERE sa.user_id = $1 AND ((sa.target_type = 'deck' AND sa.target_id = d.id) OR (sa.target_type = 'sphere' AND sa.target_id = s.id))
        ))
        AND (up.next_review IS NULL OR up.next_review <= $2 OR COALESCE(up.repetitions, 0) = 0)
        ORDER BY RANDOM()
        LIMIT 1
    """, user_id, now)
    return dict(row) if row else None

async def delete_cards_bulk(user_id: int, card_ids: list[int]):
    if not card_ids:
        return
    p = await get_pool()
    async with p.acquire() as conn:
        owned_ids = [
            r["id"] for r in await conn.fetch("""
                SELECT c.id FROM cards c
                JOIN decks d ON c.deck_id = d.id
                WHERE c.id = ANY($1::int[]) AND d.owner_id = $2
            """, card_ids, user_id)
        ]
        if owned_ids:
            await conn.execute("DELETE FROM user_progress WHERE card_id = ANY($1::int[])", owned_ids)
            await conn.execute("DELETE FROM cards WHERE id = ANY($1::int[])", owned_ids)

async def delete_quizzes_bulk(user_id: int, quiz_ids: list[int]):
    if not quiz_ids:
        return
    p = await get_pool()
    async with p.acquire() as conn:
        owned_ids = [
            r["id"] for r in await conn.fetch("""
                SELECT q.id FROM quizzes q
                JOIN decks d ON q.deck_id = d.id
                WHERE q.id = ANY($1::int[]) AND d.owner_id = $2
            """, quiz_ids, user_id)
        ]
        if owned_ids:
            await conn.execute("DELETE FROM quiz_progress WHERE quiz_id = ANY($1::int[])", owned_ids)
            await conn.execute("DELETE FROM quizzes WHERE id = ANY($1::int[])", owned_ids)
