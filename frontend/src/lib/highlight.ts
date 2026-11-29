// Diacritic-insensitive term highlighting for previews (mirrors the backend's FTS folding).
const FOLD: Record<string, string> = {
  a: "aàáâãäå", e: "eèéêë", i: "iìíîï", o: "oòóôõöø", u: "uùúûü", c: "cç", n: "nñ", y: "yýÿ",
};

function fold(s: string): string {
  return s.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
}

export function termRegex(terms: string[]): RegExp | null {
  const parts = [...new Set(terms.map(fold).filter((t) => t.length > 1))]
    .sort((a, b) => b.length - a.length)
    .map((t) => [...t].map((ch) => {
      const cls = FOLD[ch];
      return cls ? `[${cls}${cls.toUpperCase()}]` : ch.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    }).join(""));
  if (!parts.length) return null;
  return new RegExp(`(?<![\\p{L}\\p{N}])(?:${parts.join("|")})[\\p{L}\\p{N}]*`, "giu");
}

export type Seg = { text: string; hl: boolean };

export function splitText(text: string, re: RegExp | null): Seg[] {
  if (!re) return [{ text, hl: false }];
  const out: Seg[] = [];
  let last = 0;
  for (const m of text.matchAll(re)) {
    if (m.index! > last) out.push({ text: text.slice(last, m.index), hl: false });
    out.push({ text: m[0], hl: true });
    last = m.index! + m[0].length;
  }
  if (last < text.length) out.push({ text: text.slice(last), hl: false });
  return out;
}

/** Wrap matches inside already-sanitized DOM in <mark>; returns the first mark. */
export function highlightDom(root: HTMLElement, re: RegExp | null): HTMLElement | null {
  if (!re) return null;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const nodes: Text[] = [];
  while (walker.nextNode()) nodes.push(walker.currentNode as Text);
  let first: HTMLElement | null = null;
  for (const node of nodes) {
    const segs = splitText(node.data, re);
    if (segs.length < 2 && !segs[0]?.hl) continue;
    const frag = document.createDocumentFragment();
    for (const s of segs) {
      if (s.hl) {
        const m = document.createElement("mark");
        m.textContent = s.text;
        first ??= m;
        frag.append(m);
      } else frag.append(s.text);
    }
    node.replaceWith(frag);
  }
  return first;
}

export function matchesAny(text: string, re: RegExp | null): boolean {
  if (!re) return false;
  re.lastIndex = 0;
  const ok = re.test(text);
  re.lastIndex = 0;
  return ok;
}
