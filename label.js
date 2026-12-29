// Finds a product from the words read on its label.
const IGNORED = new Set(['the', 'and', 'with', 'for', 'of', 'tslc', 'slow', 'life', 'co', 'store']);
const SIZE = /(\d+(?:\.\d+)?)\s*(ml|kg|gm|g|l)\b/gi;

function sizes(text) {
  return Array.from(text.matchAll(SIZE), ([, amount, unit]) => Number(amount) + unit.toLowerCase().replace('gm', 'g'));
}

function words(text) {
  const plain = text.replace(SIZE, ' ').normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  return (plain.match(/[a-z]{2,}/g) ?? []).filter(word => !IGNORED.has(word));
}

// Labels may split a word that the catalogue joins: "Lemon Grass", "Horse Tail".
function withPairs(list) {
  return [...new Set([...list, ...list.slice(1).map((word, index) => list[index] + word)])];
}

function distance(a, b, limit) {
  if (Math.abs(a.length - b.length) > limit) return limit + 1;
  let row = Array.from({ length: b.length + 1 }, (_, index) => index);
  for (let i = 1; i <= a.length; i++) {
    const next = [i];
    for (let j = 1; j <= b.length; j++) {
      next[j] = Math.min(row[j] + 1, next[j - 1] + 1, row[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
    }
    row = next;
  }
  return row[b.length];
}

// How much of a catalogue word was read, from 0 to 1. Cameras misread letters, so long words may differ a little;
// short ones (Rose) must be exact. A finger or the curve of a bottle often hides one end: "Eucaly" or "emary".
function credit(seen, word) {
  const allowed = word.length >= 8 ? 2 : word.length >= 5 ? 1 : 0;
  let best = 0;
  for (const item of seen) {
    if (item === word || (word.length >= 6 && item.includes(word)) || (allowed && distance(item, word, allowed) <= allowed)) return 1;
    // The letter beside the hidden part is often cut through and misread, so pieces are also tried without it.
    for (const piece of [item, item.slice(0, -1), item.slice(1)]) {
      if (piece.length < 3 || piece.length >= word.length) continue;
      const slack = piece === item && piece.length >= 5 ? 1 : 0;
      const fitsIn = word.startsWith(piece) || (piece.length >= (piece === item ? 4 : 5) && word.includes(piece))
        || (slack && (distance(piece, word.slice(0, piece.length), slack) <= slack || distance(piece, word.slice(-piece.length), slack) <= slack));
      // Three letters fit many words, so they only support other words.
      if (fitsIn) best = Math.max(best, piece.length / word.length * (piece.length === 3 ? 0.5 : 1));
    }
  }
  return best;
}

const CHOICES = 5;

/** The catalogue, with how much each word of a name says: Eucalyptus says more than Oil. */
function catalogue(products) {
  const named = products.map(product => ({ product, name: [...new Set(words(product.name))], sizes: sizes(product.name) }));
  const count = new Map();
  for (const { name } of named) for (const word of name) count.set(word, (count.get(word) ?? 0) + 1);
  const weight = new Map(Array.from(count, ([word, times]) => [word, Math.log(1 + products.length / times)]));
  // A telling word is one that few products share, unlike "Essential Oil".
  const telling = new Set(Array.from(count).filter(([, times]) => times <= Math.max(1, products.length / 4)).map(([word]) => word));
  return { named, weight, telling };
}

function readWords(text, { weight }) {
  const seen = withPairs(words(text));
  return new Map(Array.from(weight.keys(), word => [word, credit(seen, word)]).filter(([, part]) => part));
}

/** Products that fit the words read, best first. Too many equal fits give nothing: more of the label must show. */
function fits(read, seenSizes, { named, weight, telling }) {
  const scored = [];
  for (const { product, name, sizes: own } of named) {
    let total = 0;
    let found = 0;
    let sure = 0;
    for (const word of name) {
      const part = read.get(word) ?? 0;
      total += weight.get(word);
      found += part * weight.get(word);
      if (telling.has(word)) sure = Math.max(sure, part * weight.get(word));
    }
    if (sure >= 0.4 * Math.log(1 + named.length)) scored.push({ product, found, score: found / total, size: own.some(size => seenSizes.includes(size)) });
  }
  if (!scored.length) return [];
  // A name read in full wins over longer names that merely share its words.
  const full = scored.filter(entry => entry.score >= 0.9);
  const most = Math.max(...scored.map(entry => entry.found));
  const close = full.length ? full.filter(entry => entry.found >= most * 0.8) : [];
  // With part of the name hidden, "Rose" may be the start of "Rosehip": offer both and let the cashier choose.
  let chosen = close.length ? close : scored.filter(entry => entry.found >= most * 0.5);
  if (chosen.length > CHOICES) chosen = chosen.filter(entry => entry.found >= most * 0.75);
  chosen.sort((a, b) => Number(b.size) - Number(a.size) || b.found - a.found || b.score - a.score);
  return chosen.length > CHOICES ? [] : chosen;
}

/** Products whose name fits the text of one picture, best first. */
export function matchLabel(text, products) {
  const known = catalogue(products);
  return fits(readWords(text, known), sizes(text), known);
}

const MISSING = 'The label reader is not saved on this device yet. Connect to the internet and use Prepare for offline once. You can still search by name.';
let reader;

function loadReader() {
  reader ??= (async () => {
    const base = new URL('./node_modules/', import.meta.url).href;
    const { default: Tesseract } = await import(base + 'tesseract.js/dist/tesseract.esm.min.js');
    // Everything is served by the POS itself; no picture leaves the phone.
    const worker = await Tesseract.createWorker('eng', 1, {
      workerPath: base + 'tesseract.js/dist/worker.min.js', workerBlobURL: false,
      corePath: base + 'tesseract.js-core', langPath: base + '@tesseract.js-data/eng/4.0.0_best_int', cacheMethod: 'none',
      errorHandler: () => {},
    });
    return worker;
  })().catch(() => {
    reader = undefined;
    throw new Error(MISSING);
  });
  return reader;
}

// The camera takes these looks in turn. Names run up most of the labels, so the picture is usually turned.
// "part" is how much of the middle of the picture is read; mode 11 finds scattered text, mode 6 a block of it.
// "local" splits light from dark area by area; on real labels it reads the most, so it comes first.
export const LOOKS = [
  { turn: 90, part: 0.65, mode: '11', local: true },
  { turn: 90, part: 0.95, mode: '11', local: true },
  { turn: 0, part: 0.95, mode: '11', local: true },
  { turn: 90, part: 0.95, mode: '11' },
  { turn: 90, part: 0.95, mode: '6', local: true },
  { turn: 90, part: 0.65, mode: '6', local: true },
  { turn: 0, part: 0.65, mode: '11' },
  { turn: -90, part: 0.95, mode: '11', local: true },
];

/** Starts the label reader again and reads a drawn label with it. Files it needs are saved on the device on the way. */
export async function testLabelReader() {
  const old = await reader?.catch(() => {});
  reader = undefined;
  await old?.terminate();
  await loadReader();
  const canvas = document.createElement('canvas');
  canvas.width = 700;
  canvas.height = 200;
  const context = canvas.getContext('2d');
  context.fillStyle = '#fff';
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.fillStyle = '#000';
  context.font = '600 90px sans-serif';
  context.fillText('Lavender', 80, 130);
  const text = await readLabel(canvas, canvas.width, canvas.height);
  if (!/lavender/i.test(text)) throw new Error('The label reader did not read the test label.');
}

/** Text in the middle of a picture or video frame. */
export async function readLabel(source, width, height, { turn = 0, part = 0.95, mode = '11', invert = false, local = false } = {}) {
  const worker = await loadReader();
  const crop = { width: width * part, height: height * part };
  const scale = Math.min(2, 1100 / Math.max(crop.width, crop.height));
  const drawn = { width: Math.round(crop.width * scale), height: Math.round(crop.height * scale) };
  const canvas = document.createElement('canvas');
  canvas.width = turn ? drawn.height : drawn.width;
  canvas.height = turn ? drawn.width : drawn.height;
  const context = canvas.getContext('2d', { willReadFrequently: true });
  context.translate(canvas.width / 2, canvas.height / 2);
  context.rotate(turn * Math.PI / 180);
  context.drawImage(source, (width - crop.width) / 2, (height - crop.height) / 2, crop.width, crop.height,
    -drawn.width / 2, -drawn.height / 2, drawn.width, drawn.height);
  // Black and white with more contrast. Done by hand because Safari has no canvas filters.
  const image = context.getImageData(0, 0, canvas.width, canvas.height);
  for (let index = 0; index < image.data.length; index += 4) {
    const grey = (0.21 * image.data[index] + 0.72 * image.data[index + 1] + 0.07 * image.data[index + 2] - 128) * 1.3 + 128;
    image.data[index] = image.data[index + 1] = image.data[index + 2] = invert ? 255 - grey : grey;
  }
  context.putImageData(image, 0, 0);
  await worker.setParameters({ tessedit_pageseg_mode: mode, thresholding_method: local ? '2' : '0' });
  return (await worker.recognize(canvas)).data.text;
}

/**
 * Puts together what several looks read, as one look often catches only part of the name. A full name counts at
 * once. Part of a name must be read twice, so that noise in one picture never offers a product.
 */
export function labelVotes(products) {
  const known = catalogue(products);
  let looks = [];
  return text => {
    const look = { read: readWords(text, known), sizes: sizes(text) };
    const now = fits(look.read, look.sizes, known);
    if (now[0]?.score >= 0.9) {
      looks = [look];
      return now;
    }
    looks = [...looks, look].slice(-LOOKS.length);
    // Nothing that tells products apart in this picture: the label may have been taken away.
    if (![...look.read.keys()].some(word => known.telling.has(word))) return [];
    const together = new Map();
    for (const word of known.weight.keys()) {
      const parts = looks.map(({ read }) => read.get(word) ?? 0).filter(Boolean);
      if (parts.length >= 2) together.set(word, Math.max(...parts));
    }
    return fits(together, looks.flatMap(({ sizes: list }) => list), known);
  };
}

/** A decoder for createScanner: keeps reading and offers matches until one is tapped. */
export function labelDecoder(products, showMatches, showHint = () => {}) {
  return async () => {
    await loadReader();
    const vote = labelVotes(products);
    let frame = 0;
    let nothing = 0;
    return async (video, active) => {
      const text = await readLabel(video, video.videoWidth, video.videoHeight, LOOKS[frame++ % LOOKS.length]);
      if (!active()) return;
      const matches = vote(text);
      if (matches.length) {
        nothing = 0;
        showMatches(matches.map(match => match.product));
      } else if (++nothing === LOOKS.length) {
        showHint();
      }
    };
  };
}
