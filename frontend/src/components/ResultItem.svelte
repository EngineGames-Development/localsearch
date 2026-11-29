<script lang="ts">
  import { api, relTime, type Result } from "../lib/api";

  let { r, selected, snippet = 0, onselect, onopen }: {
    r: Result; selected: boolean; snippet?: number; onselect: () => void; onopen: () => void;
  } = $props();

  const ICON: Record<string, string> = { pdf: "PDF", text: "TXT", image: "IMG", other: "FILE" };
  const THUMB_EXTS = ["pdf", "png", "jpg", "jpeg", "webp", "gif", "bmp", "tif", "tiff", "heic", "heif"];
  let thumbFailed = $state(false);
  const hasThumb = $derived(!thumbFailed && THUMB_EXTS.includes(r.name.split(".").pop()?.toLowerCase() ?? ""));
  const ext = $derived(r.name.includes(".") ? r.name.split(".").pop()!.toUpperCase().slice(0, 4) : ICON[r.kind] ?? "FILE");
</script>

<!-- svelte-ignore a11y_click_events_have_key_events (keyboard handled globally) -->
<li class:selected role="option" aria-selected={selected} onclick={onselect} ondblclick={onopen} data-id={r.id}>
  {#if hasThumb}
    <span class="thumb"><img src={api.thumbUrl(r.id, r.mtime)} alt="" loading="lazy" onerror={() => (thumbFailed = true)} /></span>
  {:else}
    <span class="icon {r.kind}">{ext}</span>
  {/if}
  <div class="main">
    <div class="top">
      <span class="name">{r.name}</span>
      {#if r.matched.includes("keyword")}<span class="badge kw" title="Exact word match">word</span>{/if}
      {#if r.matched.includes("semantic")}<span class="badge sem" title="Similar meaning">meaning</span>{/if}
      <span class="time">{relTime(r.mtime)}</span>
    </div>
    <div class="folder" title={r.path}><span dir="ltr">{r.folder}</span></div>
    {#each r.snippets as s, i}
      {#if s.text.length && s.text.some(([t]) => t.trim())}
        <p class="snip" class:active={selected && i === snippet}>
          {#if s.page}<span class="loc">p.{s.page}</span>{:else if s.heading}<span class="loc">{s.heading}</span>{/if}
          {#each s.text as [t, hl]}{#if hl}<mark>{t}</mark>{:else}{t}{/if}{/each}
        </p>
      {/if}
    {/each}
  </div>
</li>

<style>
  li { display: flex; gap: 10px; padding: 9px 12px; border-radius: 8px; cursor: default; margin: 1px 6px; }
  li:hover { background: var(--panel-2); }
  li.selected { background: var(--sel); }
  .icon { flex: 0 0 34px; height: 40px; border-radius: 6px; display: grid; place-items: center; font: 600 9px/1 var(--mono); letter-spacing: .02em; color: white; background: #7c7c88; margin-top: 1px; }
  .icon.pdf { background: #d1453b; } .icon.text { background: #3c78d8; } .icon.image { background: #2f9e6e; }
  .thumb { flex: 0 0 34px; height: 40px; border-radius: 5px; overflow: hidden; background: var(--panel-2); border: 1px solid var(--border); margin-top: 1px; }
  .thumb img { width: 100%; height: 100%; object-fit: cover; object-position: top; display: block; }
  .main { min-width: 0; flex: 1; }
  .top { display: flex; align-items: center; gap: 6px; }
  .name { font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .time { margin-left: auto; color: var(--faint); font-size: 12px; white-space: nowrap; padding-left: 8px; }
  .badge { font-size: 10.5px; padding: 1px 6px; border-radius: 999px; font-weight: 500; white-space: nowrap; }
  .kw { background: var(--kw-soft); color: var(--kw); }
  .sem { background: var(--sem-soft); color: var(--sem); }
  .folder { color: var(--faint); font-size: 12px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; direction: rtl; text-align: left; }
  .snip { margin: 4px 0 0; color: var(--muted); font-size: 12.5px; display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; border-left: 2px solid transparent; padding-left: 6px; margin-left: -8px; }
  .snip.active { border-left-color: var(--accent); color: var(--text); }
  .loc { font-size: 11px; color: var(--accent); background: var(--accent-soft); border-radius: 4px; padding: 0 4px; margin-right: 5px; }
</style>
