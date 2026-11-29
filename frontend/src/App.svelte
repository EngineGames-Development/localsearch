<script lang="ts">
  import { onMount, tick } from "svelte";
  import { api, type Mode, type Result, type Status } from "./lib/api";
  import ResultItem from "./components/ResultItem.svelte";
  import PreviewPane from "./components/PreviewPane.svelte";
  import StatusBar from "./components/StatusBar.svelte";
  import Settings from "./components/Settings.svelte";

  const MODES: { id: Mode; label: string; hint: string }[] = [
    { id: "hybrid", label: "All", hint: "Words + meaning" },
    { id: "keyword", label: "Words", hint: "Exact words only" },
    { id: "semantic", label: "Meaning", hint: "Similar meaning only" },
  ];
  const isMac = navigator.platform.toLowerCase().includes("mac");

  let input: HTMLInputElement;
  let list: HTMLUListElement | undefined = $state();
  let preview: PreviewPane | undefined = $state();

  let query = $state(new URLSearchParams(location.search).get("q") ?? "");
  let mode = $state<Mode>((localStorage.getItem("ls.mode") as Mode) || "hybrid");
  let results = $state<Result[]>([]);
  let isRecent = $state(true);
  let sel = $state(0);
  let snip = $state(0);
  let loading = $state(false);
  let error = $state<string | null>(null);
  let ms = $state<number | null>(null);
  let status = $state<Status | null>(null);
  let showPreview = $state(localStorage.getItem("ls.preview") !== "0");
  let showHelp = $state(false);
  let showSettings = $state(false);
  let toast = $state<string | null>(null);

  const current = $derived(results[sel] ?? null);
  const currentPage = $derived(current?.snippets[snip]?.page ?? current?.snippets[0]?.page ?? null);

  // --- search -----------------------------------------------------------------
  let ctrl: AbortController | null = null;
  let timer: ReturnType<typeof setTimeout>;
  $effect(() => {
    const q = query.trim(), m = mode;
    localStorage.setItem("ls.mode", m);
    const url = new URL(location.href);
    q ? url.searchParams.set("q", q) : url.searchParams.delete("q");
    history.replaceState(null, "", url);
    clearTimeout(timer);
    timer = setTimeout(() => run(q, m), q ? 110 : 0);
  });

  // Re-run the current search when the indexer records a change (new/edited/deleted file).
  // The baseline is taken from the first status seen, even if it has no changes yet.
  let lastChange: number | null | undefined; // undefined = no status seen yet
  let refreshTimer: ReturnType<typeof setTimeout>;
  $effect(() => {
    if (!status) return;
    const at = status.recent?.[0]?.at ?? null;
    if (lastChange === undefined) { lastChange = at; return; }
    if (at === lastChange) return;
    lastChange = at;
    clearTimeout(refreshTimer);
    refreshTimer = setTimeout(() => run(query.trim(), mode, true), 400);
  });

  async function run(q: string, m: Mode, quiet = false) {
    ctrl?.abort();
    const c = (ctrl = new AbortController());
    const keepId = current?.id;
    if (!quiet) loading = true;
    error = null;
    const t0 = performance.now();
    try {
      const res = q ? await api.search(q, m, c.signal) : await api.recent(c.signal);
      if (c.signal.aborted) return;
      results = res.results;
      isRecent = !q;
      if (!quiet) ms = q ? Math.round(performance.now() - t0) : null;
      const keep = results.findIndex((r) => r.id === keepId);
      if (keep >= 0 && (q || quiet)) {
        if (keep !== sel) snip = 0;
        sel = keep;
      } else {
        sel = 0; snip = 0;
        if (!quiet) list?.scrollTo({ top: 0 });
      }
    } catch (e) {
      if (!c.signal.aborted) error = e instanceof Error ? e.message : String(e);
    } finally {
      if (!c.signal.aborted) loading = false;
    }
  }

  // --- actions ------------------------------------------------------------------
  async function select(i: number) {
    if (!results.length) return;
    sel = Math.max(0, Math.min(results.length - 1, i));
    snip = 0;
    await tick();
    list?.querySelector(`li[data-id="${results[sel].id}"]`)?.scrollIntoView({ block: "nearest" });
  }

  async function open(reveal = false) {
    if (!current) return;
    try {
      await api.open(current.id, reveal);
      flash(reveal ? "Shown in folder" : `Opened ${current.name}`);
    } catch (e) {
      flash(`Could not open: ${e instanceof Error ? e.message : e}`);
    }
  }

  function flash(msg: string) {
    toast = msg;
    setTimeout(() => { if (toast === msg) toast = null; }, 1800);
  }

  function setMode(m: Mode) { mode = m; input.focus(); }

  function togglePreview() {
    showPreview = !showPreview;
    localStorage.setItem("ls.preview", showPreview ? "1" : "0");
  }

  async function reindex() { await api.reindex(); flash("Rescanning folders…"); }

  // --- keyboard -----------------------------------------------------------------
  function onkey(e: KeyboardEvent) {
    const mod = isMac ? e.metaKey : e.ctrlKey;
    const inInput = document.activeElement === input;
    if (showSettings) return; // the dialog handles its own keys
    if (mod && e.key === ",") { e.preventDefault(); showHelp = false; showSettings = true; return; }

    if (showHelp && (e.key === "Escape" || (mod && e.key === "/"))) { showHelp = false; e.preventDefault(); return; }
    if (mod && e.key.toLowerCase() === "k") { e.preventDefault(); input.focus(); input.select(); return; }
    if (e.key === "/" && !mod && !inInput) { e.preventDefault(); input.focus(); return; }
    if (mod && e.key === "/") { e.preventDefault(); showHelp = !showHelp; return; }
    if (mod && e.key === ".") { e.preventDefault(); togglePreview(); return; }
    if (mod && e.shiftKey && e.key.toLowerCase() === "c") { e.preventDefault(); preview?.copyPath().then(() => flash("Path copied")); return; }
    if (e.altKey && ["1", "2", "3"].includes(e.key)) { e.preventDefault(); setMode(MODES[Number(e.key) - 1].id); return; }

    switch (e.key) {
      case "ArrowDown":
      case "ArrowUp": {
        e.preventDefault();
        const dir = e.key === "ArrowDown" ? 1 : -1;
        if (e.shiftKey) preview?.scroll(dir * 120);
        else select(mod ? (dir > 0 ? results.length - 1 : 0) : sel + dir);
        return;
      }
      case "PageDown":
      case "PageUp":
        e.preventDefault();
        preview?.scroll((e.key === "PageDown" ? 1 : -1) * 500);
        return;
      case "Tab":
        // Cycle through this result's snippets (jumps to the matching PDF page).
        if (inInput && current && current.snippets.length > 1) {
          e.preventDefault();
          const n = current.snippets.length;
          snip = (snip + (e.shiftKey ? n - 1 : 1)) % n;
        }
        return;
      case "Enter":
        if (current) { e.preventDefault(); open(mod); }
        return;
      case "Escape":
        e.preventDefault();
        if (query) { query = ""; input.focus(); } else input.blur();
        return;
    }
    // Typing anywhere goes to the search box.
    if (!inInput && e.key.length === 1 && !mod && !e.altKey) input.focus();
  }

  onMount(() => {
    input.focus();
    api.status().then((s) => (status = s)).catch(() => {});
    const stop = api.events((s) => (status = { ...status, ...s }));
    const poll = setInterval(() => api.status().then((s) => (status = s)).catch(() => {}), 10_000);
    return () => { stop(); clearInterval(poll); };
  });
</script>

<svelte:window onkeydown={onkey} />

<div class="app" class:nopreview={!showPreview}>
  <div class="bar">
    <svg class="glass" viewBox="0 0 24 24" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6.5" /><path d="M15.5 15.5 21 21" /></svg>
    <input
      bind:this={input}
      bind:value={query}
      placeholder="Search Documents & Downloads…   try: rechnung type:pdf nach:2026-01"
      spellcheck="false"
      autocomplete="off"
      aria-label="Search"
      role="combobox"
      aria-expanded="true"
      aria-controls="results"
    />
    {#if loading}<span class="spinner" aria-label="searching"></span>{/if}
    <div class="modes" role="tablist" aria-label="Search mode">
      {#each MODES as m, i}
        <button role="tab" aria-selected={mode === m.id} class:active={mode === m.id} title="{m.hint} (Alt+{i + 1})"
          onclick={() => setMode(m.id)} disabled={m.id === "semantic" && status != null && !status.semantic}>
          {m.label}
        </button>
      {/each}
    </div>
  </div>

  <main>
    <div class="results">
      {#if error}
        <div class="msg err">
          <p><strong>Can't reach the search server.</strong></p>
          <p>{error}</p>
          <p>Is <code>localsearch serve</code> running?</p>
        </div>
      {:else if results.length === 0 && !loading}
        <div class="msg">
          {#if query.trim()}
            <p><strong>No results for “{query.trim()}”</strong></p>
            <p>Try fewer words, another spelling, or the <em>Meaning</em> mode (Alt+3).</p>
          {:else}
            <p><strong>Nothing indexed yet.</strong></p>
            <p>Files from your folders appear here as they are scanned.</p>
          {/if}
        </div>
      {:else}
        {#if isRecent}<h3 class="section">Recently changed</h3>{/if}
        <ul id="results" role="listbox" bind:this={list}>
          {#each results as r, i (r.id)}
            <ResultItem {r} selected={i === sel} snippet={i === sel ? snip : 0} onselect={() => select(i)} onopen={() => { sel = i; open(); }} />
          {/each}
        </ul>
      {/if}
    </div>
    {#if showPreview}
      <PreviewPane bind:this={preview} result={current} {query} page={currentPage} {status} onopen={open} />
    {/if}
  </main>

  <StatusBar {status} count={isRecent ? null : results.length} {ms} onreindex={reindex} onhelp={() => (showHelp = true)}
             onsettings={() => (showSettings = true)} />

  {#if showSettings}
    <Settings
      onclose={() => { showSettings = false; input.focus(); }}
      onsaved={(changed) => {
        flash(changed.length ? "Settings saved" : "Nothing changed");
        if (changed.length) setTimeout(() => run(query.trim(), mode, true), 300);
      }} />
  {/if}

  {#if toast}<div class="toast" role="status">{toast}</div>{/if}

  {#if showHelp}
    <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
    <div class="overlay" onclick={() => (showHelp = false)}>
      <div class="help" role="dialog" tabindex="-1" aria-label="Keyboard shortcuts" onclick={(e) => e.stopPropagation()}>
        <h3>Keyboard</h3>
        <dl>
          <dt><kbd>Ctrl K</kbd> <kbd>/</kbd></dt><dd>Focus search</dd>
          <dt><kbd>↑</kbd> <kbd>↓</kbd></dt><dd>Move through results</dd>
          <dt><kbd>Ctrl ↑</kbd> <kbd>Ctrl ↓</kbd></dt><dd>First / last result</dd>
          <dt><kbd>Enter</kbd></dt><dd>Open file</dd>
          <dt><kbd>Ctrl Enter</kbd></dt><dd>Show in folder</dd>
          <dt><kbd>Tab</kbd> <kbd>Shift Tab</kbd></dt><dd>Next / previous match in file</dd>
          <dt><kbd>Shift ↑↓</kbd> <kbd>PgUp</kbd> <kbd>PgDn</kbd></dt><dd>Scroll preview</dd>
          <dt><kbd>Alt 1</kbd> <kbd>2</kbd> <kbd>3</kbd></dt><dd>All / Words / Meaning</dd>
          <dt><kbd>Ctrl Shift C</kbd></dt><dd>Copy path</dd>
          <dt><kbd>Ctrl .</kbd></dt><dd>Toggle preview</dd>
          <dt><kbd>Ctrl ,</kbd></dt><dd>Settings</dd>
          <dt><kbd>Esc</kbd></dt><dd>Clear search</dd>
        </dl>
        <h3>Filters</h3>
        <dl>
          <dt><code>"exact phrase"</code></dt><dd>Words in this order</dd>
          <dt><code>type:pdf</code> <code>type:md</code></dt><dd>File type (also <code>typ:</code>)</dd>
          <dt><code>in:downloads</code></dt><dd>Path contains (also <code>im:</code>)</dd>
          <dt><code>after:2026-01</code></dt><dd>Changed since (also <code>nach:</code>, <code>01.03.2026</code>)</dd>
          <dt><code>before:2026-06</code></dt><dd>Changed before (also <code>vor:</code>)</dd>
        </dl>
        {#if isMac}<p class="mac">On macOS use ⌘ instead of Ctrl.</p>{/if}
      </div>
    </div>
  {/if}
</div>

<style>
  .app { display: grid; grid-template-rows: auto minmax(0, 1fr) auto; height: 100%; overflow: hidden; }
  .bar { display: flex; align-items: center; gap: 10px; padding: 12px 16px; background: var(--panel); border-bottom: 1px solid var(--border); }
  .glass { width: 20px; height: 20px; fill: none; stroke: var(--faint); stroke-width: 2.2; stroke-linecap: round; flex-shrink: 0; }
  input { flex: 1; min-width: 0; border: none; outline: none; background: transparent; font-size: 19px; color: var(--text); padding: 4px 0; }
  input::placeholder { color: var(--faint); }
  .spinner { width: 14px; height: 14px; border: 2px solid var(--border); border-top-color: var(--accent); border-radius: 50%; animation: spin .7s linear infinite; }
  @keyframes spin { to { transform: rotate(360deg); } }
  .modes { display: flex; background: var(--panel-2); border-radius: 8px; padding: 2px; flex-shrink: 0; }
  .modes button { border: none; background: none; padding: 4px 10px; border-radius: 6px; font-size: 12.5px; color: var(--muted); cursor: pointer; }
  .modes button.active { background: var(--panel); color: var(--text); box-shadow: 0 1px 2px rgba(0,0,0,.1); }
  .modes button:disabled { opacity: .4; cursor: not-allowed; }

  main { display: grid; grid-template-columns: minmax(340px, 42%) minmax(0, 1fr); grid-template-rows: minmax(0, 1fr); min-height: 0; overflow: hidden; }
  .nopreview main { grid-template-columns: 1fr; }
  .results { border-right: 1px solid var(--border); overflow: hidden; display: flex; flex-direction: column; min-height: 0; background: var(--bg); }
  ul { list-style: none; margin: 0; padding: 6px 0 12px; overflow: auto; flex: 1; }
  .section { margin: 0; padding: 12px 18px 2px; font-size: 11px; text-transform: uppercase; letter-spacing: .06em; color: var(--faint); font-weight: 600; }
  .msg { margin: 48px 28px; color: var(--muted); }
  .msg p { margin: 4px 0; }
  .msg.err strong { color: #c0392b; }

  .toast { position: fixed; bottom: 44px; left: 50%; transform: translateX(-50%); background: var(--text); color: var(--bg); padding: 7px 14px; border-radius: 8px; font-size: 13px; box-shadow: var(--shadow); }
  .overlay { position: fixed; inset: 0; background: rgba(0,0,0,.35); display: grid; place-items: center; z-index: 10; }
  .help { background: var(--panel); border-radius: 14px; padding: 18px 22px; width: min(520px, 92vw); max-height: 86vh; overflow: auto; box-shadow: var(--shadow); }
  .help h3 { margin: 6px 0 8px; font-size: 13px; color: var(--muted); text-transform: uppercase; letter-spacing: .05em; }
  dl { display: grid; grid-template-columns: auto 1fr; gap: 7px 16px; margin: 0 0 14px; align-items: center; }
  dt { white-space: nowrap; } dd { margin: 0; color: var(--muted); }
  code { font-family: var(--mono); font-size: 12px; background: var(--panel-2); padding: 1px 5px; border-radius: 4px; }
  .mac { color: var(--faint); font-size: 12px; }
  @media (max-width: 760px) { main { grid-template-columns: 1fr; } main > :global(.preview) { display: none; } }
</style>
