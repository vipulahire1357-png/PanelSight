import os
import subprocess
import sys
import tempfile
from pathlib import Path
from django.conf import settings
from django.test import SimpleTestCase

class RestartTests(SimpleTestCase):
    def test_records_and_evidence_survive_separate_processes(self):
        with tempfile.TemporaryDirectory() as folder:
            env = dict(os.environ, PANEL_DB_PATH=str(Path(folder) / "test.sqlite3"),
                       PANEL_MEDIA_ROOT=str(Path(folder) / "media"))
            def command(*args):
                return subprocess.run([sys.executable, "manage.py", *args], cwd=settings.BASE_DIR,
                                      env=env, capture_output=True, text=True, check=True)
            command("migrate", "--noinput")
            command("shell", "-c",
                    "import uuid; from django.core.files.uploadedfile import SimpleUploadedFile; "
                    "from webapp.services.projects import create_project; "
                    "from webapp.services.verticals import create_vertical; "
                    "from webapp.services.references import prepare_image; "
                    "from webapp.tests.fixtures import image_bytes; "
                    "p=create_project('Restart'); v=create_vertical(p.id,'P','V','Operator'); "
                    "prepare_image(vertical_id=v.id,device_name='Name',"
                    "upload=SimpleUploadedFile('test.png',image_bytes()),"
                    "box=dict(x=0,y=0,width=100,height=100),submission_key=uuid.uuid4())")
            result = command("shell", "-c",
                    "from webapp.models import ReferenceImage; "
                    "from webapp.services.storage import read_evidence; "
                    "r=ReferenceImage.objects.get(vertical__project__name='Restart'); "
                    "assert read_evidence(r.crop_path,r.crop_sha256); print(r.state)")
            self.assertIn("prepared", result.stdout)
