/**
 * bionicReading — fixation-point guided reading mode.
 *
 * Fast algorithm that emphasizes the initial characters of each word to guide
 * eye saccades and improve reading speed / focus.
 */

export function bionicWord(word: string): string {
  // Strip trailing punctuation for calculating fixation length
  const match = word.match(/^([a-zA-Z0-9\u00C0-\u024F]+)(.*)$/);
  if (!match) return word;

  const stem = match[1];
  const trailing = match[2];
  const len = stem.length;

  let fixLen: number;
  if (len <= 3) {
    fixLen = 1;
  } else if (len <= 6) {
    fixLen = 2;
  } else if (len <= 9) {
    fixLen = 3;
  } else {
    fixLen = Math.ceil(len * 0.4);
  }

  const boldPart = stem.slice(0, fixLen);
  const rest = stem.slice(fixLen);
  return `<b>${boldPart}</b>${rest}${trailing}`;
}

export function formatBionicHtml(text: string): string {
  // Split preserving spaces and punctuation
  return text.replace(/\b[a-zA-Z0-9\u00C0-\u024F]+\b/g, (match) => {
    return bionicWord(match);
  });
}
