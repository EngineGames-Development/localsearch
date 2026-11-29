<script lang="ts">
  // Lazy pdf.js viewer: pages render when scrolled into view; matching text gets a highlight overlay.
  import { onDestroy } from "svelte";
  import * as pdfjs from "pdfjs-dist";
  import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
  import { matchesAny } from "../lib/highlight";

  pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

  let { url, page = 1, re = null }: { url: string; page?: number | null; re?: RegExp | null } = $props();

  let container: HTMLDivElement;
  let pages = $state<{ n: number; w: number; h: number }[]>([]);
  let error = $state<string | null>(null);
  let doc: pdfjs.PDFDocumentProxy | null = null;
  let observer: IntersectionObserver | null = null;
  const rendered = new Map<number, pdfjs.RenderTask | true>();
  let loadId = 0;

  async function load(u: string) {
    const id = ++loadId;
    cleanup();
    error = null;
    pages = [];
    try {
      const task = pdfjs.getDocument({ url: u, enableXfa: false });
      const d = await task.promise;
      if (id !== loadId) return void d.destroy();
      doc = d;
      const first = await d.getPage(1);
      const vp = first.getViewport({ scale: 1 });
      // Assume same size for all pages until rendered (keeps scroll positions stable).
      pages = Array.from({ length: d.numPages }, (_, i) => ({ n: i + 1, w: vp.width, h: vp.height }));
      await tick();
      setupObserver();
      scrollToPage(page ?? 1, false);
      await tick();
      scrollToPage(page ?? 1, false); // again after layout settles
    } catch (e) {
      if (id === loadId) error = e instanceof Error ? e.message : String(e);
    }
  }

  function tick() { return new Promise((r) => requestAnimationFrame(() => r(null))); }

  function setupObserver() {
    observer = new IntersectionObserver((entries) => {
      for (const en of entries) if (en.isIntersecting) renderPage(Number((en.target as HTMLElement).dataset.page));
    }, { root: container, rootMargin: "600px 0px" });
    container.querySelectorAll<HTMLElement>("[data-page]").forEach((el) => observer!.observe(el));
  }

  async function renderPage(n: number) {
    if (!doc || rendered.has(n)) return;
    rendered.set(n, true);
    const p = await doc.getPage(n);
    const slot = container?.querySelector<HTMLElement>(`[data-page="${n}"]`);
    if (!slot) return;
    const cssWidth = slot.clientWidth;
    const base = p.getViewport({ scale: 1 });
    const scale = cssWidth / base.width;
    const vp = p.getViewport({ scale: scale * (window.devicePixelRatio || 1) });
    const canvas = document.createElement("canvas");
    canvas.width = vp.width; canvas.height = vp.height;
    canvas.style.width = "100%";
    slot.style.aspectRatio = `${base.width} / ${base.height}`;
    const task = p.render({ canvas, canvasContext: canvas.getContext("2d")!, viewport: vp });
    rendered.set(n, task);
    try { await task.promise; } catch { return; }
    slot.querySelector("canvas")?.remove();
    slot.prepend(canvas);
    if (re) await drawHighlights(p, slot, scale);
  }

  async function drawHighlights(p: pdfjs.PDFPageProxy, slot: HTMLElement, scale: number) {
    const vp = p.getViewport({ scale });
    const content = await p.getTextContent();
    for (const item of content.items) {
      if (!("str" in item) || !matchesAny(item.str, re)) continue;
      const t = pdfjs.Util.transform(vp.transform, item.transform);
      const h = Math.hypot(t[2], t[3]);
      const box = document.createElement("div");
      box.className = "hl";
      Object.assign(box.style, { left: `${t[4]}px`, top: `${t[5] - h}px`, width: `${item.width * scale}px`, height: `${h * 1.15}px` });
      slot.append(box);
    }
  }

  function scrollToPage(n: number, smooth = true) {
    const el = container?.querySelector<HTMLElement>(`[data-page="${n}"]`);
    if (!el) return;
    const top = el.getBoundingClientRect().top - container.getBoundingClientRect().top + container.scrollTop - 12;
    container.scrollTo({ top, behavior: smooth ? "smooth" : "auto" });
  }

  function cleanup() {
    observer?.disconnect(); observer = null;
    for (const t of rendered.values()) if (t !== true) t.cancel();
    rendered.clear();
    doc?.destroy(); doc = null;
  }

  $effect(() => { load(url); });
  $effect(() => {
    const n = page, ready = pages.length;
    if (ready && n) requestAnimationFrame(() => scrollToPage(n));
  });
  onDestroy(() => { loadId++; cleanup(); });

  export function scrollBy(dy: number) { container?.scrollBy({ top: dy, behavior: "smooth" }); }
</script>

<div class="pdf" bind:this={container}>
  {#if error}
    <p class="err">Could not render PDF: {error}</p>
  {/if}
  {#each pages as p (p.n)}
    <div class="page" data-page={p.n} style:aspect-ratio="{p.w} / {p.h}">
      <span class="num">{p.n}</span>
    </div>
  {/each}
</div>

<style>
  .pdf { height: 100%; overflow: auto; padding: 12px; background: var(--panel-2); }
  .page { position: relative; background: white; margin: 0 auto 12px; max-width: 900px; box-shadow: var(--shadow); border-radius: 2px; overflow: hidden; }
  .page :global(canvas) { display: block; }
  .page :global(.hl) { position: absolute; background: rgba(255, 214, 0, .38); mix-blend-mode: multiply; border-radius: 2px; pointer-events: none; }
  .num { position: absolute; right: 8px; bottom: 6px; font-size: 11px; color: #999; }
  .err { color: var(--muted); padding: 20px; }
</style>
