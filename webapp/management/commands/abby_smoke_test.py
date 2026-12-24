import asyncio
from pathlib import Path
from django.core.management.base import BaseCommand, CommandError
from webapp.services.perception import generate_reference, open_client
from webapp.services.references import engine_settings
from inspection_engine.image_processing import load_image

class Command(BaseCommand):
    help = "Send one explicitly authorized local test image to ABBY."

    def add_arguments(self, parser):
        parser.add_argument("--image", required=True, help="Authorized, cropped test image path")
        parser.add_argument("--allow-live", action="store_true", help="Authorize sending this image to ABBY")

    def handle(self, *args, **options):
        if not options["allow_live"]:
            raise CommandError("Live requests require --allow-live and an authorized image.")
        cfg = engine_settings()
        if not cfg.has_api_key():
            raise CommandError("Set ABBY_API_KEY before running the live smoke test.")
        path = Path(options["image"])
        try:
            loaded = load_image(path, settings=cfg)
            data = loaded.source_bytes
            async def run():
                client = await open_client(cfg)
                try:
                    return await generate_reference(data, client, cfg)
                finally:
                    await client.aclose()
            metadata, _, _, incomplete = asyncio.run(run())
        except Exception as exc:
            from inspection_engine.redaction import redact
            raise CommandError(redact(str(exc), cfg.secrets())[:500]) from None
        self.stdout.write(f"Live ABBY response validated. Devices: {metadata['device_count']}. "
                          f"Essential processing completed: {not incomplete}.")
