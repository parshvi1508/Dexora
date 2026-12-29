// Locate a judge's quote inside a document: exact first, then ignoring case and whitespace runs.

function normalise(text) {
  let out = '';
  const map = []; // map[i] = index in `text` of normalised unit i
  for (let i = 0; i < text.length; i++) {
    if (/\s/.test(text[i])) {
      if (out && !out.endsWith(' ')) { out += ' '; map.push(i); }
      continue;
    }
    for (const unit of text[i].toLowerCase()) { out += unit; map.push(i); }
  }
  return { out, map };
}

/** Returns [start, end) in `content`, or null when the quote is not there. */
export function findQuote(content, quote) {
  if (typeof content !== 'string' || typeof quote !== 'string' || !quote.trim()) return null;
  const exact = content.indexOf(quote);
  if (exact !== -1) return [exact, exact + quote.length];

  const doc = normalise(content);
  const needle = normalise(quote).out.trimEnd();
  const at = doc.out.indexOf(needle);
  if (at === -1) return null;
  return [doc.map[at], doc.map[at + needle.length - 1] + 1];
}
