# localsearch

Local-first search for Documents and Downloads: keyword + semantic, German and English. Nothing leaves your machine.

## Status
- [x] Phase 1: indexing core (PDF, Markdown, text), FTS5 keyword search, filters, CLI
- [x] Phase 2: multilingual embeddings (`paraphrase-multilingual-MiniLM-L12-v2`, 220 MB) + sqlite-vec + hybrid ranking
- [x] Phase 3: real-time watcher + local API (`uv run localsearch serve`)
- [x] Phase 4: OCR for images and scanned PDF pages (Tesseract German+English, RapidOCR fallback)
- [x] Phase 5: Svelte UI (keyboard-driven, PDF/Markdown/text/image previews, live updates)
- [x] Phase 6: thumbnails, settings page (Ctrl+,), tray app with global hotkey and autostart

## Install (Windows): double-click `install.cmd`
It installs uv, Python packages, Tesseract with German, the search model, runs a self-test,
turns on start-with-Windows and starts the tray. Then press **Ctrl+Shift+Space** anywhere.
Progress and results are written to `install-log.txt`.

## Run manually (PowerShell)
```powershell
winget install astral-sh.uv
cd $HOME\localsearch
uv sync
uv run localsearch index            # first full scan
uv run localsearch search rechnung type:pdf nach:2026-01
uv run localsearch search "phone bill" --mode semantic   # finds German invoices
uv run localsearch status
uv run localsearch serve            # open http://127.0.0.1:7700 — watches folders live
uv run pytest
```

## Query syntax
| Filter | Example |
|---|---|
| phrase | `"Telekom GmbH"` |
| type | `type:pdf`, `type:md`, `type:docx` |
| folder | `in:downloads` / `im:steuer` |
| date | `after:2026-01`, `nach:01.03.2026`, `before:` / `vor:` |

Umlauts are folded, so `Steuererklarung` finds `Steuererklärung`. The last word is prefix-matched while you type.

Config: copy `config.example.toml` to `%LOCALAPPDATA%\localsearch\config.toml`. The index lives at `%LOCALAPPDATA%\localsearch\index.db`.

The first `index` downloads the model once to `%LOCALAPPDATA%\localsearch\models`. Without it, search falls back to keywords only. Results show `keyword`, `semantic` or both. Test with the real model: `$env:LOCALSEARCH_REAL_MODEL=1; uv run pytest tests/test_real_model.py`.

## Tray app (Windows): Spotlight-style hotkey
```powershell
uv sync --extra tray
uv run localsearch tray            # tray icon; Ctrl+Shift+Space opens search from anywhere
uv run localsearch autostart on    # start with Windows (no admin; `off` / `status` too)
```
The search opens as a frameless Edge/Chrome app window; pressing the hotkey again brings it to the front.
Tray menu: Open search · Rescan folders · Start with Windows · Quit. Starting `tray` twice just shows the window.

## API (127.0.0.1 only, token required via `x-token` header)
`GET /api/search?q=&mode=hybrid|keyword|semantic` · `GET /api/status` · `GET /api/events` (SSE) ·
`GET /api/preview/{id}` · `GET /api/file/{id}` · `GET /api/thumb/{id}` · `POST /api/open/{id}?reveal=true` ·
`POST /api/reindex` · `GET|PUT /api/config` · `GET /api/recent` · `GET /api/problems`

## UI
The built UI is in `frontend/dist` and is served by `localsearch serve`, so you only need Node.js to change it:
```powershell
cd frontend; npm install
npm run build                      # rebuild dist/
$env:LOCALSEARCH_TOKEN="dev"; uv run localsearch serve   # terminal 1
npm run dev                        # terminal 2 → http://localhost:5173 (hot reload)
```
Press `Ctrl /` in the UI for all shortcuts.

## OCR (text in images and scanned PDFs)
Best quality for German (umlauts, ß) comes from Tesseract:
```powershell
winget install UB-Mannheim.TesseractOCR
```
In the installer, under *Additional language data*, tick **German**. localsearch finds it in
`C:\Program Files\Tesseract-OCR` automatically. Check with `uv run localsearch status` (shows `ocr: tesseract:deu+eng`).

No Tesseract? `uv sync --extra ocr` installs RapidOCR (pip only; weaker on umlauts, ß is repaired).
iPhone photos (.heic): `uv sync --extra heic`. Installing or switching an OCR engine re-reads images and PDFs once.
Scanned PDFs are OCR'd up to 150 pages per file; the first scan of a folder full of photos takes a while.
