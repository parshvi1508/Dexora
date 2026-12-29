// Locate a judge's quote inside a document, by the rules the server uses to accept it
// (_locate in engines/faithfulness.py): case, spacing, typographic characters and punctuation
// around the quote do not matter, "..." may skip text, and a match never cuts a word or number.

const CHARS = new Map([
  ...[...'\u2018\u2019\u201a\u201b\u2032\u00b4`'].map((c) => [c, "'"]),
  ...[...'\u201c\u201d\u201e\u201f\u2033\u00ab\u00bb'].map((c) => [c, '"']),
  ...[...'\u2010\u2011\u2012\u2013\u2014\u2015\u2212'].map((c) => [c, '-']),
  ...[...'\u00ad\u200b\u200c\u200d\u2060\ufeff'].map((c) => [c, '']),
]);
const ELLIPSIS = /[[(]?\.{3,}[\])]?/;
const EDGES = /^[ "'.,;:]+|[ "'.,;:]+$/g;
const isDigit = (c) => /^\p{Nd}$/u.test(c);
// Scripts from Thai onwards mostly write words without spaces: no boundaries to check.
const inWord = (c) => /^[\p{L}\p{N}]$/u.test(c) && c.charCodeAt(0) < 0x0e00;

function normalise(text) {
  let out = '';
  const map = []; // map[i] = index in `text` of normalised unit i
  for (let i = 0; i < text.length; i++) {
    const plain = CHARS.has(text[i]) ? CHARS.get(text[i]) : text[i].normalize('NFKC').toLowerCase();
    for (const unit of plain.split('')) {
      const space = /\s/.test(unit);
      if (space && (!out || out.endsWith(' '))) continue;
      out += space ? ' ' : unit;
      map.push(i);
    }
  }
  return { out, map };
}

function find(needle, text, start) {
  for (let i = text.indexOf(needle, start); i !== -1; i = text.indexOf(needle, i + 1)) {
    const end = i + needle.length;
    const [first, last] = [needle[0], needle[needle.length - 1]];
    const at = (n) => text[n] ?? '';
    const cut = (inWord(first) && inWord(at(i - 1))) || (inWord(last) && inWord(at(end)))
      || (isDigit(first) && /[.,]/.test(at(i - 1)) && isDigit(at(i - 2)))
      || (isDigit(last) && /[.,]/.test(at(end)) && isDigit(at(end + 1)));
    if (!cut) return i;
  }
  return -1;
}

/** Returns [start, end) in `content`, or null when the quote is not there. */
export function findQuote(content, quote) {
  if (typeof content !== 'string' || typeof quote !== 'string') return null;
  const doc = normalise(content);
  const whole = normalise(quote).out.replace(EDGES, '');
  if (!whole) return null;
  const parts = whole.split(ELLIPSIS).map((part) => part.replace(EDGES, '')).filter(Boolean);
  for (const fragments of [[whole], parts]) {
    let start = -1;
    let end = 0;
    for (const fragment of fragments) {
      const at = find(fragment, doc.out, end);
      if (at === -1) { start = -1; break; }
      if (start === -1) start = at;
      end = at + fragment.length;
    }
    if (start !== -1) return [doc.map[start], doc.map[end - 1] + 1];
  }
  return null;
}
