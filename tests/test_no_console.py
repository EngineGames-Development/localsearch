"""The tray runs under pythonw.exe: no console, sys.stdout/stderr are None. Everything must still work."""
import os
import subprocess
import sys
import textwrap
from pathlib import Path


def test_server_starts_without_console(tmp_path):
    docs = tmp_path / "docs"; docs.mkdir()
    (docs / "a.md").write_text("Pythonw Testdokument", encoding="utf-8")
    cfg = tmp_path / "c.toml"
    cfg.write_text(f"roots = ['{docs}']\ndata_dir = '{tmp_path / 'data'}'\nport = 7792\nsemantic = false\nocr_engine = 'off'\n",
                   encoding="utf-8")
    code = textwrap.dedent(f"""
        import sys, threading, time, urllib.request
        sys.stdout = None; sys.stderr = None               # exactly what pythonw.exe provides
        result = open(r"{tmp_path / 'result.txt'}", "w")
        try:
            from localsearch import cli
            t = threading.Thread(target=cli.main, args=(["--config", r"{cfg}", "serve"],), daemon=True)
            t.start()
            ok = False
            for _ in range(100):
                time.sleep(0.1)
                try:
                    req = urllib.request.Request("http://127.0.0.1:7792/", headers={{"Host": "127.0.0.1:7792"}})
                    ok = urllib.request.urlopen(req, timeout=1).status == 200
                    break
                except Exception:
                    pass
            result.write("served" if ok else "not served")
        except BaseException as e:
            result.write("crashed: " + repr(e))
        result.close()
    """)
    backend = Path(__file__).parents[1] / "backend"
    subprocess.run([sys.executable, "-c", code], cwd=tmp_path, timeout=60, env={**os.environ, "PYTHONPATH": str(backend)})
    assert (tmp_path / "result.txt").read_text() == "served"
    log = tmp_path / "data" / "localsearch.log"
    assert log.exists()                                    # output went to the log file, not nowhere
