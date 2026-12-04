// The update feed for one release:  node tools/make_feed.js --zip dist/몽당분필뚝딱-0.3.2.zip --notes "..."
// (tools/make_release.py runs it by itself when app/update.json has a feed address.)
//
// Writes into the output folder (dist/ by default) the three files to upload to the feed address:
//   latest.json          {version, zip, size, sha256, notes, published[, min_from][, page]}
//   latest.json.sig      Ed25519 signature of latest.json's exact bytes (base64)
//   mdbf-ttukttak-<version>.zip   a copy of the zip under a plain ASCII name (some hosts, GitHub
//                        Releases among them, rename files with Korean names)
// Refuses to sign when the private key does not belong to the public key in app/update.json:
// the installed copies would refuse the update anyway.
//
// Options:
//   --zip <file>          the release zip (required)
//   --notes <text>        what is new, short and in plain Korean (shown to the teachers, 300 characters at most)
//   --version <x.y.z>     default: package.json
//   --min-from <x.y.z>    copies older than this do not update by themselves (they get a "직접 받기" link)
//   --page <https url>    where a teacher can download the zip by hand (shown with "직접 받기")
//   --out <folder>        default: <project>/dist
//   --key <file>          the private key (or MDBF_RELEASE_KEY, a path; default %USERPROFILE%\.mdbf-ttukttak\release-key.pem).
//                         Its passphrase is asked in this console window (never on the command line).
//   --allow-plain-key     TESTS ONLY: accept a throwaway key without passphrase
//   --project <folder>    another copy of the project (tests)

'use strict';

const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const K = require('./keyfile');

function arg(name) {
  const i = process.argv.indexOf(name);
  return i > 0 && i + 1 < process.argv.length ? process.argv[i + 1] : null;
}
function fail(text) { console.error(`[make_feed] ${text}`); process.exit(1); }
const versionOk = (v) => /^\d{1,4}\.\d{1,4}\.\d{1,6}$/.test(String(v || ''));

async function main() {
const project = path.resolve(arg('--project') || path.join(__dirname, '..'));
const zip = arg('--zip') && path.resolve(arg('--zip'));
const out = path.resolve(arg('--out') || path.join(project, 'dist'));
const keyFile = path.resolve(arg('--key') || process.env.MDBF_RELEASE_KEY || K.defaultKeyFile());
const version = arg('--version') || JSON.parse(fs.readFileSync(path.join(project, 'package.json'), 'utf8')).version;
const notes = String(arg('--notes') || '').replace(/\s+/g, ' ').trim();
const minFrom = arg('--min-from');
const page = arg('--page');

if (!zip || !fs.existsSync(zip)) fail('--zip <release zip> is required');
if (!versionOk(version)) fail(`not a version: ${version}`);
if (minFrom !== null && !versionOk(minFrom)) fail(`not a version: ${minFrom}`);
if (page !== null && !/^https:\/\//.test(page)) fail('--page must be an https address');
if (notes.length > 300) fail(`--notes is ${notes.length} characters; 300 at most`);
if (!notes) console.warn('[make_feed] no --notes: the teachers will only see the version number');
if (!fs.existsSync(keyFile)) fail(`no private key at ${keyFile} (plug in the USB stick, or make the key once with: node tools/release_key.js --key <file>)`);
const where = K.placeProblem(keyFile, project);
if (where) fail(where);

let privateKey;
try { privateKey = await K.loadPrivateKey(keyFile, { allowPlain: process.argv.includes('--allow-plain-key') }); } catch (e) { fail(e.message); }
const config = JSON.parse(fs.readFileSync(path.join(project, 'app', 'update.json'), 'utf8'));
const mine = K.publicKeyText(privateKey);
if (config.publicKey !== mine) fail('app/update.json has another public key than this private key: the installed copies would refuse this update. Run node tools/release_key.js with the right key, then build again.');

const bytes = fs.readFileSync(zip);
const name = `mdbf-ttukttak-${version}.zip`;
const manifest = {
  version,
  zip: name,
  size: bytes.length,
  sha256: crypto.createHash('sha256').update(bytes).digest('hex'),
  notes,
  published: new Date().toISOString(),
};
if (minFrom) manifest.min_from = minFrom;
if (page) manifest.page = page;

fs.mkdirSync(out, { recursive: true });
const body = Buffer.from(JSON.stringify(manifest, null, 2) + '\n', 'utf8');
const signature = crypto.sign(null, body, privateKey);
if (!crypto.verify(null, body, crypto.createPublicKey({ key: Buffer.from(config.publicKey, 'base64'), format: 'der', type: 'spki' }), signature)) fail('the signature does not verify (should not happen)');
if (path.resolve(zip) !== path.join(out, name)) fs.copyFileSync(zip, path.join(out, name));
fs.writeFileSync(path.join(out, 'latest.json'), body);
fs.writeFileSync(path.join(out, 'latest.json.sig'), signature.toString('base64') + '\n');

console.log(`feed for ${version} written to ${out}:`);
console.log(`  latest.json, latest.json.sig, ${name} (${(bytes.length / 1e6).toFixed(1)} MB, sha256 ${manifest.sha256})`);
console.log(`upload these three files to: ${config.feed || '(app/update.json has no feed address yet)'}`);
}

main().catch((e) => fail(e.message));
