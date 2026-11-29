<script lang="ts">
  import { onMount } from "svelte";
  import { api, type Settings } from "../lib/api";

  let { onclose, onsaved }: { onclose: () => void; onsaved: (changed: string[]) => void } = $props();

  let s = $state<Settings | null>(null);
  let roots = $state("");
  let ignore = $state("");
  let langs = $state("");
  let error = $state<string | null>(null);
  let saving = $state(false);
  let problems = $state<Awaited<ReturnType<typeof api.problems>> | null>(null);
  let dialog: HTMLDivElement;

  const lines = (t: string) => t.split("\n").map((l) => l.trim()).filter(Boolean);

  onMount(async () => {
    try {
      s = await api.config();
      roots = s.roots.join("\n");
      ignore = s.ignore.join("\n");
      langs = s.ocr_languages.join(", ");
      problems = await api.problems();
    } catch (e) {
      error = e instanceof Error ? e.message : String(e);
    }
    dialog?.querySelector<HTMLTextAreaElement>("textarea")?.focus();
  });

  async function save() {
    if (!s) return;
    saving = true; error = null;
    try {
      const res = await api.saveConfig({
        roots: lines(roots), ignore: lines(ignore), max_file_mb: s.max_file_mb, semantic: s.semantic,
        semantic_min_similarity: s.semantic_min_similarity, ocr_engine: s.ocr_engine,
        ocr_languages: langs.split(/[,\s+]+/).filter(Boolean),
      });
      onsaved(res.changed);
      onclose();
    } catch (e) {
      error = e instanceof Error ? e.message : String(e);
    } finally {
      saving = false;
    }
  }

  function onkey(e: KeyboardEvent) {
    e.stopPropagation(); // keep the search shortcuts out of the form
    if (e.key === "Escape") { e.preventDefault(); onclose(); }
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); save(); }
  }

  const count = (kind: string) => problems?.counts.filter((c) => c.kind === kind).reduce((a, c) => a + c.n, 0) ?? 0;
</script>

<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
<div class="overlay" onclick={onclose}>
  <div class="dialog" role="dialog" tabindex="-1" aria-label="Settings" bind:this={dialog}
       onclick={(e) => e.stopPropagation()} onkeydown={onkey}>
    <header>
      <h2>Settings</h2>
      <button class="x" onclick={onclose} aria-label="Close">×</button>
    </header>

    {#if !s && !error}
      <p class="muted">Loading…</p>
    {:else if s}
      <div class="body">
        <section>
          <label for="roots">Folders to search <span class="hint">one per line</span></label>
          <textarea id="roots" rows="3" wrap="off" bind:value={roots} spellcheck="false"></textarea>
          <label for="ignore">Ignore <span class="hint">file or folder patterns, one per line — e.g. <code>*.iso</code>, <code>node_modules/*</code></span></label>
          <textarea id="ignore" rows="4" bind:value={ignore} spellcheck="false"></textarea>
          <label class="inline">Skip files larger than
            <input type="number" min="1" bind:value={s.max_file_mb} /> MB</label>
        </section>

        <section>
          <h3>Search by meaning</h3>
          <label class="inline"><input type="checkbox" bind:checked={s.semantic} /> Find documents by meaning, not only exact words</label>
          <label for="sim">Strictness <span class="hint">higher = fewer, closer matches ({s.semantic_min_similarity.toFixed(2)})</span></label>
          <input id="sim" type="range" min="0.1" max="0.6" step="0.01" bind:value={s.semantic_min_similarity} disabled={!s.semantic} />
          <p class="muted small">Model: {s.model}</p>
        </section>

        <section>
          <h3>Text in images and scans (OCR)</h3>
          <label class="inline">Engine
            <select bind:value={s.ocr_engine}>
              <option value="auto">Automatic</option>
              <option value="tesseract">Tesseract</option>
              <option value="rapidocr">RapidOCR</option>
              <option value="off">Off</option>
            </select>
            <span class="muted small">in use: {s.ocr_active}</span>
          </label>
          <label class="inline">Languages <input type="text" bind:value={langs} placeholder="deu, eng" /> <span class="hint">Tesseract codes</span></label>
          {#if s.ocr_active === "none"}
            <p class="tip">For German text in images, install Tesseract: <code>winget install UB-Mannheim.TesseractOCR</code> and tick <em>German</em> in the installer.</p>
          {/if}
        </section>

        <section>
          <h3>Index</h3>
          {#if problems}
            <p class="muted">{count("pdf")} PDFs · {count("text")} text files · {count("image")} images</p>
            {#if problems.errors.length}
              <details>
                <summary>{problems.errors.length} files could not be read</summary>
                <ul class="errs">
                  {#each problems.errors as p}<li title={p.path}><strong>{p.name}</strong> — {p.error}</li>{/each}
                </ul>
              </details>
            {/if}
          {/if}
          <p class="muted small">Settings file: {s.config_file}<br />Index: {s.data_dir}</p>
        </section>
      </div>
    {/if}

    {#if error}<p class="err" role="alert">{error}</p>{/if}
    <footer>
      <span class="muted small">Changing folders or OCR rescans in the background.</span>
      <button onclick={onclose}>Cancel</button>
      <button class="primary" onclick={save} disabled={!s || saving}>{saving ? "Saving…" : "Save"} <kbd>Ctrl ↵</kbd></button>
    </footer>
  </div>
</div>

<style>
  .overlay { position: fixed; inset: 0; background: rgba(0,0,0,.35); display: grid; place-items: center; z-index: 20; }
  .dialog { background: var(--panel); border-radius: 14px; width: min(620px, 94vw); max-height: 88vh; display: flex; flex-direction: column; box-shadow: var(--shadow); }
  header { display: flex; align-items: center; justify-content: space-between; padding: 14px 20px 6px; }
  h2 { margin: 0; font-size: 16px; }
  h3 { margin: 0 0 6px; font-size: 13px; }
  .x { border: none; background: none; font-size: 22px; line-height: 1; color: var(--muted); cursor: pointer; }
  .body { overflow: auto; padding: 0 20px; }
  section { padding: 12px 0; border-bottom: 1px solid var(--border); }
  section:last-child { border-bottom: none; }
  label { display: block; font-size: 13px; margin: 8px 0 4px; }
  label.inline { display: flex; gap: 8px; align-items: center; }
  .hint { color: var(--faint); font-size: 12px; }
  textarea, input[type="text"], input[type="number"], select {
    font: 13px/1.4 var(--mono); color: var(--text); background: var(--panel-2); border: 1px solid var(--border); border-radius: 7px; padding: 6px 8px;
  }
  textarea { width: 100%; resize: vertical; }
  input[type="number"] { width: 80px; }
  input[type="text"] { width: 160px; }
  select { font-family: inherit; }
  input[type="range"] { width: 100%; accent-color: var(--accent); }
  .muted { color: var(--muted); margin: 4px 0; }
  .small { font-size: 12px; color: var(--faint); }
  .tip { background: var(--accent-soft); border-radius: 8px; padding: 8px 10px; font-size: 12.5px; }
  code { font-family: var(--mono); font-size: 12px; background: var(--panel-2); padding: 1px 4px; border-radius: 4px; }
  .errs { margin: 6px 0; padding-left: 18px; font-size: 12px; color: var(--muted); max-height: 160px; overflow: auto; }
  .err { color: #c0392b; margin: 8px 20px 0; font-size: 13px; }
  footer { display: flex; gap: 8px; align-items: center; justify-content: flex-end; padding: 12px 20px 16px; border-top: 1px solid var(--border); }
  footer .small { margin-right: auto; }
  footer button { border: 1px solid var(--border); background: var(--panel); border-radius: 8px; padding: 6px 14px; cursor: pointer; display: inline-flex; gap: 6px; align-items: center; }
  footer .primary { background: var(--accent); border-color: var(--accent); color: white; }
  footer .primary kbd { background: transparent; color: rgba(255,255,255,.8); border-color: rgba(255,255,255,.4); }
  footer button:disabled { opacity: .5; }
</style>
