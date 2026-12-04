// The author's update signing key on disk, shared by tools/release_key.js and tools/make_feed.js.
//
// The private key is always stored ENCRYPTED with a passphrase that is typed in a console window
// (never taken from the command line or an environment variable):
//   -----BEGIN MDBF ENCRYPTED RELEASE KEY-----
//   base64 of {"v":1,"kdf":"scrypt","N":131072,"r":8,"p":1,"salt","iv","tag","data"}
//   -----END MDBF ENCRYPTED RELEASE KEY-----
// data = AES-256-GCM of the Ed25519 key (PKCS#8 DER), key = scrypt(passphrase, salt).
// (Not OpenSSL's own encrypted PEM: Node can only make that with 2048 PBKDF2 rounds, which a
// stolen file does not survive for long. scrypt with N=2^17 costs ~0.3 s and 128 MB per guess.)
//
// A key without a passphrase (plain "BEGIN PRIVATE KEY") is accepted only with
// --allow-plain-key, which exists for throwaway test keys.
//
// The key file must not lie inside the project (it would travel in the zip) nor in a folder that
// a cloud drive copies elsewhere (Google Drive, OneDrive, Dropbox, iCloud): a USB stick that is
// plugged in only while publishing is the best place.

'use strict';

const crypto = require('crypto');
const fs = require('fs');
const os = require('os');
const path = require('path');

const ARMOR = 'MDBF ENCRYPTED RELEASE KEY';
const SCRYPT = { N: 131072, r: 8, p: 1 };
const MIN_PASSPHRASE = 10;

const defaultKeyFile = () => path.join(os.homedir(), '.mdbf-ttukttak', 'release-key.pem');

function inside(child, parent) {
  const rel = path.relative(path.resolve(parent).toLowerCase(), path.resolve(child).toLowerCase());
  return rel === '' || (!rel.startsWith('..') && !path.isAbsolute(rel));
}

// Returns the name of the cloud service whose folder holds this file, or null.
function syncedFolder(file) {
  const full = path.resolve(file);
  for (const name of ['OneDrive', 'OneDriveConsumer', 'OneDriveCommercial']) {
    const root = process.env[name];
    if (root && inside(full, root)) return 'OneDrive';
  }
  const parts = full.toLowerCase().split(/[\\/]+/);
  const names = [
    [/^onedrive( - .*)?$/, 'OneDrive'], [/^(google ?drive|my drive|내 드라이브|shared drives|공유 드라이브)$/, 'Google Drive'],
    [/^dropbox( \(.*\))?$/, 'Dropbox'], [/^icloud ?drive$/, 'iCloud'], [/^(nextcloud|mega|naver ?mybox|mybox)$/, 'cloud drive'],
  ];
  for (const part of parts) for (const [re, name] of names) if (re.test(part)) return name;
  // Google Drive for desktop shows the drive as its own drive letter, with "My Drive" at the top
  const root = path.parse(full).root;
  for (const marker of ['My Drive', '내 드라이브', 'Shared drives', '공유 드라이브', '.shortcut-targets-by-id']) {
    try { if (fs.existsSync(path.join(root, marker))) return 'Google Drive'; } catch { /* ignore */ }
  }
  return null;
}

// null when the place is fine, otherwise why not
function placeProblem(file, project) {
  if (inside(file, project)) return 'the private key must not live inside the project folder (it would end up in the zip)';
  const cloud = syncedFolder(file);
  if (cloud) return `the private key must not live in a ${cloud} folder (it would be copied to the cloud). Use a USB stick or %USERPROFILE%\\.mdbf-ttukttak`;
  return null;
}

// Reads a passphrase from the console without showing it. Rejects when there is no console
// (a pipe, an IDE's output pane): then nobody could type it in safely.
function askHidden(prompt) {
  return new Promise((resolve, reject) => {
    const input = process.stdin;
    if (!input.isTTY || typeof input.setRawMode !== 'function') { reject(Object.assign(new Error('no-console'), { code: 'no-console' })); return; }
    process.stderr.write(prompt);
    let text = '';
    const cleanup = () => { input.removeListener('data', onData); try { input.setRawMode(false); } catch { /* gone */ } input.pause(); };
    const onData = (chunk) => {
      for (const ch of String(chunk)) {
        if (ch === '\r' || ch === '\n') { cleanup(); process.stderr.write('\n'); resolve(text); return; }
        if (ch === '\u0003') { cleanup(); process.stderr.write('\n'); process.exit(130); }
        if (ch === '\b' || ch === '\u007f') { text = text.slice(0, -1); continue; }
        if (ch >= ' ') text += ch;
      }
    };
    input.setRawMode(true);
    input.setEncoding('utf8');
    input.on('data', onData);
    input.resume();
  });
}

const NO_CONSOLE = 'the passphrase can only be typed in a console window: run this in a Command Prompt or PowerShell window (not through a pipe, an editor\'s output pane or a script)';

function encryptKey(privateKey, passphrase) {
  const salt = crypto.randomBytes(16);
  const iv = crypto.randomBytes(12);
  const key = crypto.scryptSync(Buffer.from(passphrase.normalize('NFC'), 'utf8'), salt, 32, { ...SCRYPT, maxmem: 256 * 1024 * 1024 });
  const cipher = crypto.createCipheriv('aes-256-gcm', key, iv);
  const data = Buffer.concat([cipher.update(privateKey.export({ type: 'pkcs8', format: 'der' })), cipher.final()]);
  const body = { v: 1, kdf: 'scrypt', ...SCRYPT, salt: salt.toString('base64'), iv: iv.toString('base64'), tag: cipher.getAuthTag().toString('base64'), data: data.toString('base64') };
  const b64 = Buffer.from(JSON.stringify(body), 'utf8').toString('base64').replace(/.{1,64}/g, '$&\n');
  return `-----BEGIN ${ARMOR}-----\n${b64}-----END ${ARMOR}-----\n`;
}

// throws {code: 'bad-passphrase'} on a wrong passphrase
function decryptKey(text, passphrase) {
  const m = new RegExp(`-----BEGIN ${ARMOR}-----([\\s\\S]*?)-----END ${ARMOR}-----`).exec(text);
  if (!m) throw Object.assign(new Error('not an encrypted release key'), { code: 'not-ours' });
  const body = JSON.parse(Buffer.from(m[1].replace(/\s+/g, ''), 'base64').toString('utf8'));
  if (body.v !== 1 || body.kdf !== 'scrypt') throw Object.assign(new Error('unknown key format'), { code: 'not-ours' });
  const key = crypto.scryptSync(Buffer.from(passphrase.normalize('NFC'), 'utf8'), Buffer.from(body.salt, 'base64'), 32,
    { N: body.N, r: body.r, p: body.p, maxmem: 256 * 1024 * 1024 });
  const decipher = crypto.createDecipheriv('aes-256-gcm', key, Buffer.from(body.iv, 'base64'));
  decipher.setAuthTag(Buffer.from(body.tag, 'base64'));
  let der;
  try { der = Buffer.concat([decipher.update(Buffer.from(body.data, 'base64')), decipher.final()]); } catch {
    throw Object.assign(new Error('wrong passphrase'), { code: 'bad-passphrase' });
  }
  return crypto.createPrivateKey({ key: der, format: 'der', type: 'pkcs8' });
}

const kindOf = (text) => (text.includes(`BEGIN ${ARMOR}`) ? 'encrypted'
  : text.includes('BEGIN ENCRYPTED PRIVATE KEY') ? 'pkcs8-encrypted'
  : text.includes('BEGIN PRIVATE KEY') ? 'plain' : 'unknown');

// Loads the key file, asking for the passphrase in the console (3 tries).
async function loadPrivateKey(file, { allowPlain = false, prompt = 'Passphrase of the release key (비밀번호): ' } = {}) {
  const text = fs.readFileSync(file, 'utf8');
  const kind = kindOf(text);
  let key;
  if (kind === 'plain') {
    if (!allowPlain) throw Object.assign(new Error('this key has no passphrase. Only throwaway test keys may (--allow-plain-key). Make a protected key with: node tools/release_key.js'), { code: 'plain-key' });
    key = crypto.createPrivateKey(text);
  } else if (kind === 'encrypted' || kind === 'pkcs8-encrypted') {
    for (let attempt = 1; ; attempt++) {
      let pass;
      try { pass = await askHidden(prompt); } catch (e) { throw Object.assign(new Error(NO_CONSOLE), { code: e.code }); }
      try {
        key = kind === 'encrypted' ? decryptKey(text, pass) : crypto.createPrivateKey({ key: text, format: 'pem', passphrase: pass });
        break;
      } catch (e) {
        if (attempt >= 3) throw Object.assign(new Error('wrong passphrase (3 tries)'), { code: 'bad-passphrase' });
        process.stderr.write('wrong passphrase, try again\n');
      }
    }
  } else {
    throw Object.assign(new Error('not a key file'), { code: 'not-a-key' });
  }
  if (key.asymmetricKeyType !== 'ed25519') throw Object.assign(new Error('not an Ed25519 key'), { code: 'not-ed25519' });
  return key;
}

// Asks for a new passphrase twice.
async function newPassphrase() {
  for (;;) {
    let a, b;
    try {
      a = await askHidden(`New passphrase for the release key, ${MIN_PASSPHRASE} characters or more (새 비밀번호): `);
      if (a.length < MIN_PASSPHRASE) { process.stderr.write(`too short: ${MIN_PASSPHRASE} characters or more\n`); continue; }
      b = await askHidden('The same passphrase again (한 번 더): ');
    } catch (e) { throw Object.assign(new Error(NO_CONSOLE), { code: e.code }); }
    if (a === b) return a;
    process.stderr.write('the two passphrases differ, once more\n');
  }
}

const publicKeyText = (privateKey) => crypto.createPublicKey(privateKey).export({ type: 'spki', format: 'der' }).toString('base64');

module.exports = { defaultKeyFile, inside, syncedFolder, placeProblem, askHidden, encryptKey, decryptKey, kindOf, loadPrivateKey, newPassphrase, publicKeyText, MIN_PASSPHRASE };
