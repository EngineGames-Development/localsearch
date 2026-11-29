<script lang="ts">
  import type { Status } from "../lib/api";
  let { status, count, ms, onreindex, onhelp, onsettings }: {
    status: Status | null; count: number | null; ms: number | null; onreindex: () => void; onhelp: () => void;
    onsettings: () => void;
  } = $props();

  const label = $derived.by(() => {
    if (!status) return "connecting…";
    switch (status.phase) {
      case "scanning": return `scanning… ${status.scanned} files`;
      case "embedding": return `analysing meaning… ${status.embedded_pending} left`;
      case "watching": return status.queued ? `${status.queued} changes queued` : "up to date · watching folders";
      case "stopped": return "indexer stopped";
      default: return status.phase;
    }
  });
  const busy = $derived(status && ["scanning", "embedding", "starting"].includes(status.phase));
</script>

<footer>
  <span class="dot" class:busy class:off={!status}></span>
  <span>{label}</span>
  {#if status?.files != null}<span class="sep">·</span><span>{status.files.toLocaleString()} files</span>{/if}
  {#if status && !status.semantic}<span class="sep">·</span><span class="warn" title="Embedding model not available — keyword search only">keywords only</span>{/if}
  {#if status?.ocr === "none"}<span class="sep">·</span><span class="warn" title="Install Tesseract (German) to search text in images and scanned PDFs">no OCR</span>{/if}
  {#if status?.errors}<span class="sep">·</span><span class="warn">{status.errors} unreadable</span>{/if}
  <span class="grow"></span>
  {#if count != null}<span>{count} {count === 1 ? "result" : "results"}{#if ms != null}&nbsp;· {ms} ms{/if}</span><span class="sep">·</span>{/if}
  <button onclick={onreindex} title="Rescan all folders">Rescan</button>
  <button onclick={onsettings} title="Settings (Ctrl+,)">Settings</button>
  <button onclick={onhelp} title="Keyboard shortcuts (Ctrl+/)"><kbd>Ctrl /</kbd> shortcuts</button>
</footer>

<style>
  footer { display: flex; align-items: center; gap: 6px; padding: 6px 14px; border-top: 1px solid var(--border); background: var(--panel); color: var(--muted); font-size: 12px; white-space: nowrap; overflow: hidden; }
  .grow { flex: 1; }
  .sep { color: var(--faint); }
  .warn { color: #c27b12; }
  .dot { width: 7px; height: 7px; border-radius: 50%; background: #2f9e6e; flex-shrink: 0; }
  .dot.busy { background: #e0a100; animation: pulse 1s ease-in-out infinite; }
  .dot.off { background: var(--faint); }
  @keyframes pulse { 50% { opacity: .35; } }
  button { background: none; border: none; color: var(--muted); cursor: pointer; padding: 2px 4px; border-radius: 4px; font-size: 12px; display: inline-flex; gap: 5px; align-items: center; }
  button:hover { color: var(--text); background: var(--panel-2); }
</style>
