// Keeps the words of this version of the terms in pages/terms-history, for the admin page and for what changed between two versions.
// After a change of pages/terms.html or pages/signup.html: change TERMS, then run
//   node terms-history.mjs <zoftiq.com/disclaimers.html>      (the file is in the StaffClock repository, under website/out)
// Without the file, the disclaimers already kept for this version stay. A version that was released is never written over by hand.
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';

const HERE = import.meta.dirname, PAGES = path.join(HERE, 'pages'), OUT = path.join(PAGES, 'terms-history');
const SERVER = ['server.mjs', 'shops.py'].map(f => path.join(HERE, f)).find(existsSync), PART = SERVER.endsWith('.py') ? 'stallmate' : 'documents';
export const VERSION = /\bTERMS = ['"]([^'"]+)['"]/.exec(readFileSync(SERVER, 'utf8'))[1];
const ENTITIES = { amp: '&', lt: '<', gt: '>', quot: '"', nbsp: ' ', '#39': "'" };
const plain = html => html.replace(/\s+/g, ' ').replace(/<li[^>]*>/g, '\n• ').replace(/<\/?(p|h\d|ul|ol|section|div|summary|details|main|br)\b[^>]*>/g, '\n').replace(/<[^>]+>/g, '')
  .replace(/&(#?\w+);/g, (all, e) => ENTITIES[e] ?? all).split('\n').map(l => l.trim()).filter(l => l && l !== '•');
const part = (html, re) => re.exec(html)[1];

/** The words as the pages have them now. */
export function words(terms, signup) {
  const know = plain(part(signup, /Good to know[^<]*<\/strong>\s*(<ul>[\s\S]*?<\/ul>)/)).map(l => l.replace(/^• /, ''));
  return { know, tick: plain(part(signup, /name="agree"[^>]*><span>([\s\S]*?)<\/span>/)).join(' '), note: plain(part(signup, /<small>(We keep a record[\s\S]*?)<\/small>/)).join(' '),
    pages: [{ title: 'Terms of service', text: plain(part(terms, /<main[^>]*>([\s\S]*)<\/main>/)).join('\n') }] };
}
/** This product's own part of the disclaimers page, and what is said for all products. */
export function disclaimers(html) {
  const main = part(html, /<main[^>]*>([\s\S]*)<\/main>/), at = main.indexOf('<h2 id="'), own = main.indexOf(`<h2 id="${PART}"`), next = main.indexOf('<h2', own + 5);
  const after = [...main.matchAll(/<h2(?! id=)[^>]*>/g)].map(m => m.index).find(i => i > own) ?? main.length;
  return { title: 'Disclaimers', text: plain(`${main.slice(main.indexOf('For all our apps'), at)}${main.slice(own, next < 0 ? undefined : next)}${main.slice(after)}`).join('\n') };
}
export function keep(version, now, page) {
  mkdirSync(OUT, { recursive: true });
  const file = path.join(OUT, `${version}.json`), old = !page && existsSync(file) && JSON.parse(readFileSync(file, 'utf8')).pages.find(p => p.title === 'Disclaimers');
  if (page || old) now.pages.push(page || old);
  writeFileSync(file, JSON.stringify({ version, ...now }, null, 1) + '\n');
  const all = readdirSync(OUT).filter(f => f !== 'index.json').map(f => f.slice(0, -5)).sort();
  writeFileSync(path.join(OUT, 'index.json'), JSON.stringify(all.map(v => ({ version: v, words: createHash('sha256').update(readFileSync(path.join(OUT, `${v}.json`))).digest('hex') })), null, 1) + '\n');
}
if (process.argv[1] === import.meta.filename) {
  keep(VERSION, words(readFileSync(path.join(PAGES, 'terms.html'), 'utf8'), readFileSync(path.join(PAGES, 'signup.html'), 'utf8')), process.argv[2] && disclaimers(readFileSync(process.argv[2], 'utf8')));
  console.log(`Kept ${VERSION}`);
}
