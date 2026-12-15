# READ-ONLY: pulls message history from two named chats. Never sends, joins, leaves, reacts or marks read.
import os, json, asyncio, datetime as dt
from telethon import TelegramClient
API_ID=int(os.environ['TELEGRAM_API_ID']); API_HASH=os.environ['TELEGRAM_API_HASH']
OUT='/var/lib/abutron-tg/history'; os.makedirs(OUT,exist_ok=True)
SINCE=dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=183)
def match(t):
    t=t or ''
    if 'FXTV' in t and 'VIP 3.0' in t: return 'fxtv_vip3'
    if 'FXTradingVision' in t: return 'fxtradingvision'
async def main():
    c=TelegramClient('/opt/abutron-tg/david', API_ID, API_HASH)
    await c.connect()
    assert await c.is_user_authorized()
    found={}
    async for d in c.iter_dialogs():
        k=match(d.name)
        if k and k not in found: found[k]=d
    for k,d in found.items():
        print('source',k,'type',type(d.entity).__name__)
        rows=[]
        async for m in c.iter_messages(d.entity, offset_date=None):
            if m.date < SINCE: break
            rows.append(dict(id=m.id, date=m.date.astimezone(dt.timezone.utc).isoformat(), text=m.message or '',
                 reply_to=(m.reply_to.reply_to_msg_id if m.reply_to else None),
                 edit_date=(m.edit_date.isoformat() if m.edit_date else None),
                 media=(type(m.media).__name__ if m.media else None), fwd=bool(m.fwd_from)))
        rows.reverse()
        with open(f'{OUT}/{k}.jsonl','w') as f:
            for r in rows: f.write(json.dumps(r,ensure_ascii=False)+'\n')
        print(k,len(rows),'msgs', rows[0]['date'] if rows else None, '->', rows[-1]['date'] if rows else None,
              'with_text',sum(1 for r in rows if r['text']),'media',sum(1 for r in rows if r['media']))
    await c.disconnect()
asyncio.run(main())
