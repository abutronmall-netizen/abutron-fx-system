import os, sys, asyncio
from telethon import TelegramClient
async def main():
    pw = sys.stdin.readline().rstrip('\n')
    c = TelegramClient('/opt/abutron-tg/david', int(os.environ['TELEGRAM_API_ID']), os.environ['TELEGRAM_API_HASH'])
    await c.connect()
    if not await c.is_user_authorized():
        await c.sign_in(password=pw)
    print("AUTHORIZED" if await c.is_user_authorized() else "NOT_AUTHORIZED")
    n=0
    async for d in c.iter_dialogs():
        if d.is_group or d.is_channel:
            n+=1
            if 'vip' in (d.name or '').lower(): print("VIP_MATCH:", d.name, "| channel" if d.is_channel and not d.is_group else "| group")
    print("groups_channels:", n)
    await c.disconnect()
asyncio.run(main())
