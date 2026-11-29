<script lang="ts">
  import DOMPurify from "dompurify";
  import { marked } from "marked";
  import { api, fmtSize, relTime, terms, type Preview, type Result, type Status } from "../lib/api";
  import { highlightDom, splitText, termRegex } from "../lib/highlight";
  import PdfView from "./PdfView.svelte";

  let { result, query, page = null, status = null, onopen }: {
    result: Result | null; query: string; page?: number | null; status?: Status | null; onopen: (reveal: boolean) => void;
  } = $props();

  const MAX_TEXT = 400_000;
  const IMAGE_EXTS = [".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"];

  let meta = $state<Preview | null>(null);
  let raw = $state<string | null>(null);
  let error = $state<string | null>(null);
  let loading = $state(false);
  let body: HTMLDivElement | undefined = $state();
  let mdEl: HTMLElement | undefined = $state();
  let pdf: PdfView | undefined = $state();
  let copied = $state(false);

  const re = $derived(termRegex(terms(query)));
  const isMd = $derived(meta && [".md", ".markdown"].includes(meta.ext));
  const isImg = $derived(meta && IMAGE_EXTS.includes(meta.ext));
  const isPdf = $derived(meta?.ext === ".pdf");
  const html = $derived(isMd && raw != null ? DOMPurify.sanitize(marked.parse(raw, { async: false }) as string, {
    FORBID_TAGS: ["style", "form", "input", "iframe"], FORBID_ATTR: ["style"],
  }) : "");

  // Reload only when the file itself changes, not when the result list is refreshed.
  const fileId = $derived(result?.id ?? null);
  const fileMtime = $derived(result?.mtime ?? 0);

  let ctrl: AbortController | null = null;
  $effect(() => {
    const id = fileId;
    void fileMtime;
    ctrl?.abort();
    meta = null; raw = null; error = null;
    if (id == null) return;
    const r = { id };
    const c = (ctrl = new AbortController());
    loading = true;
    const t = setTimeout(async () => {
      try {
        const m = await api.preview(r.id, c.signal);
        meta = m;
        if (m.ext !== ".pdf" && !IMAGE_EXTS.includes(m.ext)) {
          if (m.size <= MAX_TEXT) {
            const res = await fetch(api.fileUrl(r.id), { signal: c.signal });
            raw = res.ok ? await res.text() : null;
          }
          raw ??= m.chunks.map((ch) => ch.text).join("\n\n"); // big files: indexed text
        }
      } catch (e) {
        if (!c.signal.aborted) error = e instanceof Error ? e.message : String(e);
      } finally {
        if (!c.signal.aborted) loading = false;
      }
    }, 60); // let fast arrow-key scrolling skip intermediate files
    return () => { clearTimeout(t); c.abort(); };
  });

  // Markdown: highlight inside sanitized DOM, then jump to the first match.
  $effect(() => {
    if (mdEl && html) {
      mdEl.innerHTML = html;
      mdEl.querySelectorAll("a").forEach((a) => { a.target = "_blank"; a.rel = "noopener noreferrer"; });
      mdEl.querySelectorAll("img").forEach((img) => {
        if (!/^(data:|https?:)/.test(img.getAttribute("src") ?? "")) img.remove(); // local relative images can't resolve
      });
      highlightDom(mdEl, re)?.scrollIntoView({ block: "center" });
    }
  });
  // Plain text: jump to the first match.
  $effect(() => {
    if (raw != null && !isMd && body) requestAnimationFrame(() => body?.querySelector("mark")?.scrollIntoView({ block: "center" }));
  });

  export async function copyPath() {
    if (!result) return;
    await navigator.clipboard.writeText(result.path);
    copied = true; setTimeout(() => (copied = false), 1200);
  }

  export function scroll(dy: number) {
    if (isPdf) pdf?.scrollBy(dy);
    else body?.scrollBy({ top: dy, behavior: "smooth" });
  }
</script>

<section class="preview">
  {#if !result}
    <div class="empty">
      <p>Select a result to preview it.</p>
    </div>
  {:else}
    <header>
      <div class="title">
        <h2 title={result.name}>{result.name}</h2>
        <p class="path" title={result.path}>{result.folder}</p>
        {#if meta}
          <p class="facts">{fmtSize(meta.size)} · modified {relTime(meta.mtime)}{#if meta.status === "empty"} · no text found{/if}</p>
        {/if}
      </div>
      <div class="actions">
        <button onclick={() => onopen(false)} title="Open (Enter)">Open <kbd>↵</kbd></button>
        <button onclick={() => onopen(true)} title="Show in folder (Ctrl+Enter)">Show in folder <kbd>Ctrl ↵</kbd></button>
        <button onclick={copyPath} title="Copy path (Ctrl+Shift+C)">{copied ? "Copied" : "Copy path"}</button>
      </div>
    </header>
    <div class="body" bind:this={body}>
      {#if error}
        <p class="note">Preview unavailable: {error}</p>
      {:else if meta?.status === "error"}
        <p class="note">This file could not be read: {meta.error}</p>
      {:else if isPdf}
        <PdfView bind:this={pdf} url={api.fileUrl(result.id)} {page} {re} />
      {:else if isImg}
        <div class="img"><img src={api.fileUrl(result.id)} alt={result.name} /></div>
        {#if meta?.chunks.some((c) => c.text.trim())}
          <h4 class="ocr-h">Recognised text</h4>
          <pre class="ocr">{#each splitText(meta.chunks.map((c) => c.text).join("\n\n"), re) as s}{#if s.hl}<mark>{s.text}</mark>{:else}{s.text}{/if}{/each}</pre>
        {:else if meta}
          <p class="note">No text recognised in this image{#if status?.ocr === "none"} — no OCR engine installed{/if}.</p>
        {/if}
      {:else if isMd && raw != null}
        <article class="md" bind:this={mdEl}></article>
      {:else if raw != null}
        <pre>{#each splitText(raw, re) as s}{#if s.hl}<mark>{s.text}</mark>{:else}{s.text}{/if}{/each}</pre>
      {:else if loading}
        <p class="note">Loading…</p>
      {/if}
    </div>
  {/if}
</section>

<style>
  .preview { display: flex; flex-direction: column; height: 100%; min-width: 0; background: var(--panel); }
  .empty { margin: auto; color: var(--faint); }
  header { display: flex; gap: 12px; align-items: flex-start; justify-content: space-between; padding: 14px 16px 12px; border-bottom: 1px solid var(--border); }
  .title { min-width: 0; }
  h2 { margin: 0; font-size: 15px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .path, .facts { margin: 2px 0 0; color: var(--muted); font-size: 12px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .facts { color: var(--faint); }
  .actions { display: flex; gap: 6px; flex-shrink: 0; }
  .actions button { display: inline-flex; gap: 6px; align-items: center; border: 1px solid var(--border); background: var(--panel); border-radius: 7px; padding: 5px 9px; font-size: 12px; cursor: pointer; white-space: nowrap; }
  .actions button:hover { background: var(--panel-2); }
  .body { flex: 1; overflow: auto; min-height: 0; }
  .body:has(:global(.pdf)) { overflow: hidden; }
  .note { color: var(--muted); padding: 20px; }
  pre { margin: 0; padding: 16px 18px; font: 12.5px/1.55 var(--mono); white-space: pre-wrap; word-break: break-word; }
  .img { padding: 16px; display: grid; place-items: center; background: var(--panel-2); }
  .ocr-h { margin: 14px 18px 0; font-size: 11px; text-transform: uppercase; letter-spacing: .06em; color: var(--faint); }
  .ocr { padding-top: 6px; }
  .img img { max-width: 100%; max-height: 80vh; box-shadow: var(--shadow); border-radius: 4px; }
  .md { padding: 8px 24px 32px; max-width: 760px; line-height: 1.6; }
  .md :global(h1), .md :global(h2), .md :global(h3) { line-height: 1.25; margin: 1.2em 0 .4em; }
  .md :global(pre) { background: var(--panel-2); padding: 10px 12px; border-radius: 8px; overflow: auto; font: 12.5px/1.5 var(--mono); }
  .md :global(code) { font-family: var(--mono); font-size: .92em; }
  .md :global(a) { color: var(--accent); }
  .md :global(table) { border-collapse: collapse; }
  .md :global(td), .md :global(th) { border: 1px solid var(--border); padding: 4px 8px; }
  .md :global(blockquote) { margin: 0; padding-left: 12px; border-left: 3px solid var(--border); color: var(--muted); }
</style>
