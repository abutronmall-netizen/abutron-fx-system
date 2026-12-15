import os, sys, asyncio
from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError
async def main():
    code = sys.stdin.readline().strip()
    c = TelegramClient('/opt/abutron-tg/david', int(os.environ['TELEGRAM_API_ID']), os.environ['TELEGRAM_API_HASH'])
    await c.connect()
    if not await c.is_user_authorized():
        pch = open('/opt/abutron-tg/.pch').read().strip()
        try:
            await c.sign_in(phone=os.environ['TELEGRAM_PHONE'], code=code, phone_code_hash=pch)
        except SessionPasswordNeededError:
            print("NEED_2FA"); await c.disconnect(); return
    print("AUTHORIZED")
    n=0
    async for d in c.iter_dialogs():
        if d.is_group or d.is_channel:
            n+=1
            if 'vip' in (d.name or '').lower(): print("VIP_MATCH:", d.name, "| channel" if d.is_channel and not d.is_group else "| group")
    print("groups_channels:", n)
    await c.disconnect()
asyncio.run(main())
