from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from webapp.services.recomparison import recompute
from webapp.inspection_models import InspectionBatch, InspectionComparison

class Command(BaseCommand):
    help="Re-compare one stored batch offline. Dry-run by default."

    def add_arguments(self,parser):
        parser.add_argument("batch_id")
        parser.add_argument("--apply",action="store_true",help="Publish the new result and retain the previous report.")

    def handle(self,*args,**options):
        try:
            result=recompute(options["batch_id"],apply=options["apply"])
        except (ValueError,KeyError,OSError,ValidationError,InspectionBatch.DoesNotExist,InspectionComparison.DoesNotExist) as exc:
            raise CommandError("Batch unavailable or stored evidence failed validation.") from exc
        c=result["coverage"]
        self.stdout.write(f"{'Published' if options['apply'] else 'Dry run'}: "
            f"{result['verdict'] or 'Incomplete'}; "
            f"{sum(v['resolved'] for v in c.values())}/{sum(v['required'] for v in c.values())} "
            f"observations resolved; {len(result['findings'])} findings.")


