import functools
import http.server
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
from unittest import skipUnless

from django.test import SimpleTestCase
from PIL import Image

from .test_browser_forms import BROWSER


class BrowserWorkspaceTests(SimpleTestCase):
    @skipUnless(BROWSER, "Local Chromium browser unavailable")
    def test_crop_and_evidence_workspace(self):
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            shutil.copy(root / "webapp/tests/browser/workspace.html", folder / "index.html")
            shutil.copy(root / "webapp/tests/browser/workspace_layout.html", folder / "layout.html")
            for name in ("interaction.js", "workspace.js", "crop.js", "viewer.js"):
                shutil.copy(root / "webapp/static/webapp/js" / name, folder / name)
            for name in ("app.css", "inspection.css"):
                shutil.copy(root / "webapp/static/webapp/css" / name, folder / name)
            image = Image.new("RGB", (120, 80), "white")
            exif = image.getexif()
            exif[0x0112] = 6
            image.save(folder / "oriented.jpg", exif=exif)
            (folder / "status.json").write_text('{"state":"completed"}', encoding="utf-8")

            class Handler(http.server.SimpleHTTPRequestHandler):
                def log_message(self, *args):
                    pass

            server = http.server.ThreadingHTTPServer(
                ("127.0.0.1", 0), functools.partial(Handler, directory=temp))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = subprocess.run([
                    str(BROWSER), "--headless=new", "--disable-gpu", "--no-first-run",
                    "--no-default-browser-check", "--disable-background-networking",
                    "--user-data-dir=" + str(folder / "profile"), "--window-size=1366,768",
                    "--virtual-time-budget=20000", "--dump-dom",
                    f"http://127.0.0.1:{server.server_port}/index.html",
                ], capture_output=True, text=True, timeout=60)
                self.assertIn('<pre id="result">PASS</pre>', result.stdout,
                              result.stdout[-2000:] + result.stderr[-500:])
            finally:
                server.shutdown()
                server.server_close()
                thread.join()
