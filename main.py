import os
import asyncio
import logging
import uvicorn
from database import init_db
from bot import bot, dp
from api import app

logging.basicConfig(level=logging.INFO)

async def main():
    await init_db()
    port = int(os.getenv("PORT", 8000))
    config = uvicorn.Config(app, host="0.0.0.0", port=port, log_level="info")
    server = uvicorn.Server(config)

    print(f"База готова. Запускаем бота и Mini App на порту {port}...")
    await asyncio.gather(
        dp.start_polling(bot),
        server.serve()
    )

if __name__ == "__main__":
    asyncio.run(main())
