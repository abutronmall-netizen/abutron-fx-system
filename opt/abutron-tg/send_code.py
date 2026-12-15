import os, asyncio
from telethon import TelegramClient
async def main():
    c = TelegramClient('/opt/abutron-tg/david', int(os.environ['TELEGRAM_API_ID']), os.environ['TELEGRAM_API_HASH'])
    await c.connect()
    if await c.is_user_authorized():
        print("ALREADY_AUTHORIZED"); return
    r = await c.send_code_request(os.environ['TELEGRAM_PHONE'])
    open('/opt/abutron-tg/.pch','w').write(r.phone_code_hash)
    print("CODE_SENT", type(r.type).__name__)
    await c.disconnect()
asyncio.run(main())
