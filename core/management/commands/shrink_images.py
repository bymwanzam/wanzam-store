"""Shrink pictures that were uploaded before uploads were shrunk automatically.

    python manage.py shrink_images --dry-run   # list what would change, change nothing
    python manage.py shrink_images             # do it

Each big picture is replaced by a smaller copy and the record is pointed at it; the old file is then
deleted. Safe to run again: pictures that are already small are skipped.
"""
from django.apps import apps
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand

from core.images import LIMITS, shrink_bytes


class Command(BaseCommand):
    help = "Make already-uploaded logos, product photos and banners smaller so pages load faster."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Only list what would be shrunk.")

    def handle(self, *args, dry_run=False, **options):
        before = after = count = 0
        for (app, model_name, field_name), max_side in LIMITS.items():
            model = apps.get_model(app, model_name)
            for obj in model.objects.exclude(**{field_name: ""}).exclude(**{f"{field_name}__isnull": True}).iterator():
                file = getattr(obj, field_name)
                try:
                    with file.open("rb"):
                        data = file.read()
                except (FileNotFoundError, OSError):
                    self.stdout.write(self.style.WARNING(f"Missing file, skipped: {file.name}"))
                    continue
                result = shrink_bytes(data, max_side, file.name)
                if not result:
                    continue
                new_data, new_name = result
                count += 1
                before += len(data)
                after += len(new_data)
                self.stdout.write(f"{file.name}: {len(data) // 1024} KB -> {len(new_data) // 1024} KB")
                if dry_run:
                    continue
                old_name = file.name
                file.save(new_name, ContentFile(new_data), save=False)  # a new file next to the old one
                model.objects.filter(pk=obj.pk).update(**{field_name: file.name})
                if file.name != old_name:
                    file.storage.delete(old_name)

        from core.models import SiteSettings
        SiteSettings.clear_cache()  # the cached settings hold the logo's address
        verb = "Would shrink" if dry_run else "Shrank"
        self.stdout.write(self.style.SUCCESS(
            f"{verb} {count} picture(s): {before / 1048576:.1f} MB -> {after / 1048576:.1f} MB."
        ))
