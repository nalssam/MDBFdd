// The author's update key, made once:  node tools/release_key.js --key E:\mdbf\release-key.pem
//
// Makes an Ed25519 key pair for signing updates (see README, "자동 업데이트").
//   - the PRIVATE key is written OUTSIDE the project, ENCRYPTED with a passphrase that you type
//     in this console window (twice). Best place: a USB stick that is plugged in only while
//     publishing (--key E:\...). Default: %USERPROFILE%\.mdbf-ttukttak\release-key.pem.
//     Never inside the project, never in a Google Drive / OneDrive / Dropbox folder.
//     Never overwritten: run it again and it only reads the key it finds (and asks for its passphrase).
//   - the PUBLIC key goes into app/update.json ("publicKey"), the one place the app reads it
// Keep a second copy of the key file (another USB stick) and remember the passphrase. Without
// both no update can be published for the copies that are already installed; whoever has both
// can publish updates.
//
// Options:
//   --feed <https url>   also set "feed" in app/update.json (where latest.json will be found)
//   --key <file>         where the private key is (or MDBF_RELEASE_KEY, a path only)
//   --project <folder>   another copy of the project (tests)
//   --no-passphrase      TESTS ONLY: a throwaway key without passphrase (needs --key, never the default place)
// Needs Node.js 18+ in a console window (Command Prompt or PowerShell). No packages. (The installed
// Electron with ELECTRON_RUN_AS_NODE=1 does not do: it gets no console to type the passphrase in.)

'use strict';

const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const K = require('./keyfile');

function arg(name) {
  const i = process.argv.indexOf(name);
  return i > 0 && i + 1 < process.argv.length ? process.argv[i + 1] : null;
}
const flag = (name) => process.argv.includes(name);
function fail(text) { console.error(`[release_key] ${text}`); process.exit(1); }

async function main() {
  const project = path.resolve(arg('--project') || path.join(__dirname, '..'));
  const configFile = path.join(project, 'app', 'update.json');
  const keyArg = arg('--key') || process.env.MDBF_RELEASE_KEY || null;
  const keyFile = path.resolve(keyArg || K.defaultKeyFile());
  const feed = arg('--feed');
  const plain = flag('--no-passphrase');

  if (!fs.existsSync(configFile)) fail(`app/update.json not found in ${project}`);
  const where = K.placeProblem(keyFile, project);
  if (where) fail(where);
  if (plain && (!keyArg || path.resolve(keyArg).toLowerCase() === K.defaultKeyFile().toLowerCase())) {
    fail('--no-passphrase is for throwaway test keys only: give a test --key path (not the default place)');
  }
  if (feed !== null) {
    let u = null;
    try { u = new URL(feed); } catch { /* checked below */ }
    if (!u || !(u.protocol === 'https:' || (u.protocol === 'http:' && u.hostname === '127.0.0.1'))) fail('--feed must be an https address');
  }

  let privateKey;
  if (fs.existsSync(keyFile)) {
    try { privateKey = await K.loadPrivateKey(keyFile, { allowPlain: plain }); } catch (e) { fail(`cannot use ${keyFile}: ${e.message}`); }
    console.log(`using the existing private key: ${keyFile}`);
  } else {
    let passphrase = null;
    if (!plain) {
      try { passphrase = await K.newPassphrase(); } catch (e) { fail(e.message); }
    }
    privateKey = crypto.generateKeyPairSync('ed25519').privateKey;
    const text = plain ? privateKey.export({ type: 'pkcs8', format: 'pem' }) : K.encryptKey(privateKey, passphrase);
    if (!plain && K.decryptKey(text, passphrase).export({ type: 'pkcs8', format: 'der' }).compare(privateKey.export({ type: 'pkcs8', format: 'der' })) !== 0) fail('the encrypted key does not read back (should not happen)');
    fs.mkdirSync(path.dirname(keyFile), { recursive: true });
    // 'wx': never overwrite a key that appeared meanwhile
    fs.writeFileSync(keyFile, text, { flag: 'wx' });
    console.log(`made a new private key${plain ? ' WITHOUT passphrase (test key)' : ' (encrypted with your passphrase)'}: ${keyFile}`);
    if (!plain) console.log('  -> keep a second copy on another USB stick and remember the passphrase. Do not share it, do not put it in the project or a cloud folder.');
  }

  const publicKey = K.publicKeyText(privateKey);
  const config = JSON.parse(fs.readFileSync(configFile, 'utf8'));
  config.publicKey = publicKey;
  if (feed !== null) config.feed = feed.replace(/\/+$/, '');
  fs.writeFileSync(configFile, JSON.stringify(config, null, 2) + '\n');
  console.log(`public key written to app/update.json: ${publicKey}`);
  console.log(`feed in app/update.json: ${config.feed || '(empty: automatic updates stay off until you set it)'}`);
}

main().catch((e) => fail(e.message));
