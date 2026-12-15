'use strict';
// ABUTRON WhatsApp READ-ONLY signal reader (David Walker, 15 Dec 2026). Captures ONLY the group "Naardie FX LF Gold Signals 2".
// NEVER sends / reacts / marks read / joins / leaves / sets presence. Only socket calls used: requestPairingCode (link), groupFetchAllParticipating (read group names).
const fs = require('fs');
const path = require('path');
const { default: makeWASocket, useMultiFileAuthState, DisconnectReason, Browsers, fetchLatestBaileysVersion } = require('@whiskeysockets/baileys');
const pino = require('pino');

const DIR = '/var/lib/abutron-whatsapp';
const AUTH = path.join(DIR, 'auth');
const PHONE = (process.env.WA_PHONE || '<REDACTED>').replace(/\D/g, '');
const TARGET = (process.env.WA_GROUP || 'Naardie FX LF Gold Signals 2');
const norm = s => String(s || '').normalize('NFKC').replace(/\s+/g, ' ').trim().toLowerCase();
const MSGS = path.join(DIR, 'messages.jsonl');
const CODE_FILE = path.join(DIR, 'pairing-code.txt');
const STATUS = path.join(DIR, 'status.json');
const GROUPS = path.join(DIR, 'groups-seen.json');
const HIST = path.join(DIR, 'history.jsonl'); // history capture (read-only, added 15 Dec 2026)
const histKeys = new Set();
try { for (const l of fs.readFileSync(HIST, 'utf8').split('\n')) { if (!l) continue; try { histKeys.add(JSON.parse(l).wa_key); } catch (e) {} } } catch (e) {}
const REFRESH_MS = Number(process.env.WA_CODE_REFRESH_MS || 100000);
fs.mkdirSync(AUTH, { recursive: true, mode: 0o700 });

const log = (...a) => console.log(new Date().toISOString(), ...a);
const status = o => { try { fs.writeFileSync(STATUS, JSON.stringify(Object.assign({ updated_utc: new Date().toISOString() }, o)) + '\n', { mode: 0o600 }); } catch (e) {} };

// sequence number (numeric message id for the copier), continued from the last log line
let seq = 0; const seenKeys = new Set();
try {
  for (const l of fs.readFileSync(MSGS, 'utf8').split('\n')) { if (!l) continue; try { const j = JSON.parse(l); if (j.msg_id > seq) seq = j.msg_id; if (j.wa_key) seenKeys.add(j.wa_key); } catch (e) {} }
} catch (e) {}

const groupNames = {}; // jid -> subject
function saveGroups() { try { fs.writeFileSync(GROUPS, JSON.stringify({ updated_utc: new Date().toISOString(), target: TARGET, groups: Object.values(groupNames).sort() }, null, 1) + '\n', { mode: 0o600 }); } catch (e) {} }
function textOf(m) {
  if (!m) return { text: '', media: null };
  if (m.ephemeralMessage) return textOf(m.ephemeralMessage.message);
  if (m.viewOnceMessage) return textOf(m.viewOnceMessage.message);
  if (m.viewOnceMessageV2) return textOf(m.viewOnceMessageV2.message);
  if (m.documentWithCaptionMessage) return textOf(m.documentWithCaptionMessage.message);
  if (m.conversation) return { text: m.conversation, media: null };
  if (m.extendedTextMessage) return { text: m.extendedTextMessage.text || '', media: null };
  if (m.imageMessage) return { text: m.imageMessage.caption || '', media: 'image' };
  if (m.videoMessage) return { text: m.videoMessage.caption || '', media: 'video' };
  if (m.documentMessage) return { text: m.documentMessage.caption || '', media: 'document' };
  return { text: '', media: Object.keys(m)[0] || null };
}

let codeTimer = null; let sock = null; let stopping = false;
function stopCodeLoop() { if (codeTimer) { clearInterval(codeTimer); codeTimer = null; } }

async function start() {
  const { state, saveCreds } = await useMultiFileAuthState(AUTH);
  let version; try { version = (await fetchLatestBaileysVersion()).version; } catch (e) { version = undefined; }
  sock = makeWASocket({
    version, auth: state, logger: pino({ level: 'silent' }), printQRInTerminal: false,
    browser: Browsers.ubuntu('Chrome'), markOnlineOnConnect: false, syncFullHistory: false,
    shouldSyncHistoryMessage: () => true, generateHighQualityLinkPreview: false, getMessage: async () => undefined,
  });
  sock.ev.on('creds.update', saveCreds);

  async function newCode() {
    if (sock.authState.creds.registered) { stopCodeLoop(); return; }
    try {
      const code = await sock.requestPairingCode(PHONE);
      const pretty = code.length === 8 ? code.slice(0, 4) + '-' + code.slice(4) : code;
      fs.writeFileSync(CODE_FILE, pretty + '\n', { mode: 0o600 });
      fs.writeFileSync(path.join(DIR, 'pairing-code.meta.json'), JSON.stringify({ issued_utc: new Date().toISOString(), refresh_s: REFRESH_MS / 1000, note: 'new code every refresh until linked' }) + '\n', { mode: 0o600 });
      status({ state: 'WAITING_FOR_LINK', code_issued_utc: new Date().toISOString() });
      log('pairing code issued (see pairing-code.txt)');
    } catch (e) { log('requestPairingCode failed', String(e && e.message || e)); }
  }

  sock.ev.on('connection.update', async (u) => {
    const { connection, lastDisconnect, qr } = u;
    if ((qr || connection === 'connecting') && !sock.authState.creds.registered && !codeTimer && !global.__sched) { global.__sched = true;
      setTimeout(async () => { await newCode(); if (!codeTimer) codeTimer = setInterval(newCode, REFRESH_MS); global.__sched = false; }, 3000);
    }
    if (connection === 'open') {
      stopCodeLoop();
      try { fs.writeFileSync(CODE_FILE, 'LINKED\n', { mode: 0o600 }); } catch (e) {}
      status({ state: 'LINKED_OPEN' }); log('connection open (linked)');
      try { const all = await sock.groupFetchAllParticipating(); for (const g of Object.values(all)) groupNames[g.id] = g.subject; saveGroups();
        const hit = Object.values(groupNames).some(n => norm(n) === norm(TARGET)); log('groups known:', Object.keys(groupNames).length, 'target found:', hit); if (hit && !global.__hf) { global.__hf = true; [15000, 60000, 150000].forEach((d, i) => setTimeout(() => tryFetchHistory('a' + i), d)); } status({ state: 'LINKED_OPEN', groups: Object.keys(groupNames).length, target_found: hit });
      } catch (e) { log('group fetch failed', String(e && e.message || e)); }
    }
    if (connection === 'close') {
      stopCodeLoop();
      const code = lastDisconnect && lastDisconnect.error && lastDisconnect.error.output && lastDisconnect.error.output.statusCode;
      log('connection closed', code);
      if (code === DisconnectReason.loggedOut) { status({ state: 'LOGGED_OUT' }); log('logged out - clearing auth, will request a new pairing code'); try { fs.rmSync(AUTH, { recursive: true, force: true }); fs.mkdirSync(AUTH, { recursive: true, mode: 0o700 }); } catch (e) {} }
      if (!stopping) setTimeout(() => start().catch(e => { log('restart failed', e); process.exit(1); }), 2000);
    }
  });

  function recordHist(m, src) {
    try {
      const jid = m.key && m.key.remoteJid;
      if (!jid || !jid.endsWith('@g.us')) return false;
      const name = groupNames[jid];
      if (!name || norm(name) !== norm(TARGET)) return false;
      if (!m.message || m.message.protocolMessage || m.message.reactionMessage || m.message.senderKeyDistributionMessage && Object.keys(m.message).length === 1) return false;
      const wak = jid + '/' + m.key.id;
      if (histKeys.has(wak)) return false; histKeys.add(wak);
      const { text, media } = textOf(m.message);
      const ts = Number(m.messageTimestamp && m.messageTimestamp.toNumber ? m.messageTimestamp.toNumber() : m.messageTimestamp) || 0;
      const part = String(m.key.participant || '').replace(/\D/g, '');
      fs.appendFileSync(HIST, JSON.stringify({ source: src, wa_key: wak, group: name, posted_ts: ts, posted_utc: ts ? new Date(ts * 1000).toISOString() : null, sender_tail: part.slice(-4), fromMe: !!m.key.fromMe, text, media }) + '\n', { mode: 0o600 });
      return true;
    } catch (e) { log('hist record error', String(e && e.message || e)); return false; }
  }
  sock.ev.on('messaging-history.set', ({ messages, syncType, isLatest }) => {
    let n = 0; for (const m of messages || []) if (recordHist(m, 'history_set')) n++;
    log('messaging-history.set syncType', syncType, 'isLatest', isLatest, 'total', (messages || []).length, 'target', n);
  });
  // read-only on-demand history request (peer request to own phone; nothing is posted to any group)
  function tryFetchHistory(tag) {
    try {
      const jid = Object.keys(groupNames).find(j => norm(groupNames[j]) === norm(TARGET));
      if (!jid) { log('hist fetch: target jid unknown'); return; }
      const have = []; try { for (const l of fs.readFileSync(HIST, 'utf8').split('\n')) if (l) have.push(JSON.parse(l)); } catch (e) {}
      let anchor = have.filter(h => h.posted_ts).sort((a, b) => a.posted_ts - b.posted_ts)[0];
      const key = anchor ? { remoteJid: jid, id: anchor.wa_key.split('/')[1], fromMe: !!anchor.fromMe } : { remoteJid: jid, id: 'ABUTRONANCHOR' + tag, fromMe: false };
      const ts = anchor ? anchor.posted_ts : Math.floor(Date.now() / 1000);
      sock.fetchMessageHistory(50, key, ts).then(id => log('hist fetch requested', tag, String(id))).catch(e => log('hist fetch failed', tag, String(e && e.message || e)));
    } catch (e) { log('hist fetch error', String(e && e.message || e)); }
  }
  sock.ev.on('groups.upsert', gs => { for (const g of gs) groupNames[g.id] = g.subject; saveGroups(); });
  sock.ev.on('groups.update', us => { for (const g of us) if (g.subject) groupNames[g.id] = g.subject; saveGroups(); });

  sock.ev.on('messages.upsert', async ({ messages, type }) => {
    if (type !== 'notify') { for (const m of messages) recordHist(m, 'upsert_' + type); return; }
    for (const m of messages) { if (recordHist(m, 'live') && !global.__lf) { global.__lf = true; setTimeout(() => tryFetchHistory('live'), 3000); } }
    for (const m of messages) {
      try {
        const jid = m.key && m.key.remoteJid;
        if (!jid || !jid.endsWith('@g.us') || m.key.fromMe) continue;
        let name = groupNames[jid];
        if (!name) { try { const md = await sock.groupMetadata(jid); name = md.subject; groupNames[jid] = name; saveGroups(); } catch (e) { continue; } }
        if (norm(name) !== norm(TARGET)) continue;
        if (!m.message || m.message.protocolMessage || m.message.reactionMessage || m.message.senderKeyDistributionMessage && Object.keys(m.message).length === 1) continue;
        const wak = jid + '/' + m.key.id;
        if (seenKeys.has(wak)) continue; seenKeys.add(wak);
        const { text, media } = textOf(m.message);
        const ts = Number(m.messageTimestamp && m.messageTimestamp.toNumber ? m.messageTimestamp.toNumber() : m.messageTimestamp) || Math.floor(Date.now() / 1000);
        const part = String(m.key.participant || '').replace(/\D/g, '');
        seq += 1;
        const rec = { source: 'naardie', msg_id: seq, wa_key: wak, group: name, posted_ts: ts, posted_utc: new Date(ts * 1000).toISOString(), received_utc: new Date().toISOString(), sender_tail: part.slice(-4), text, media };
        fs.appendFileSync(MSGS, JSON.stringify(rec) + '\n', { mode: 0o600 });
        log('captured message', seq, 'len', text.length, media || '');
      } catch (e) { log('message handler error', String(e && e.message || e)); }
    }
  });
}

process.on('SIGTERM', () => { stopping = true; stopCodeLoop(); try { sock && sock.end(undefined); } catch (e) {} process.exit(0); });
process.on('unhandledRejection', e => log('unhandledRejection', String(e && e.message || e)));
status({ state: 'STARTING' });
start().catch(e => { log('fatal', e); process.exit(1); });
