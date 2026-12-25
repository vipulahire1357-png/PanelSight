"""Run the real setup handler in Chromium when a local browser is available."""
import functools
import http.server
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
from unittest import skipUnless

from django.test import SimpleTestCase

BROWSERS = (Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
            Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
            Path("/usr/bin/chromium"), Path("/usr/bin/google-chrome"))
BROWSER = next((p for p in BROWSERS if p.exists()), None)


class BrowserFormTests(SimpleTestCase):
    @skipUnless(BROWSER, "Local Chromium browser unavailable")
    def test_direct_and_dynamic_retry_forms(self):
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            shutil.copy(root / "webapp/tests/browser/setup_forms.html", folder / "index.html")
            shutil.copy(root / "webapp/static/webapp/js/setup.js", folder / "setup.js")
            shutil.copy(root / "webapp/static/webapp/js/interaction.js", folder / "interaction.js")
            class Handler(http.server.SimpleHTTPRequestHandler):
                def log_message(self, *args):
                    pass
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=temp))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = subprocess.run([str(BROWSER), "--headless=new", "--disable-gpu", "--no-first-run",
                    "--no-default-browser-check", "--disable-background-networking",
                    "--user-data-dir=" + str(folder / "profile"), "--virtual-time-budget=5000",
                    "--dump-dom", f"http://127.0.0.1:{server.server_port}/index.html"],
                    capture_output=True, text=True, timeout=45)
                self.assertIn('<pre id="result">PASS</pre>', result.stdout, result.stderr[-1000:] + result.stdout[-1500:])
            finally:
                server.shutdown()
                server.server_close()
                thread.join()

