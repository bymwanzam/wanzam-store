from django.apps import AppConfig


class CoreConfig(AppConfig):
    name = 'core'

    def ready(self):
        from django.db import transaction
        from django.db.models.signals import post_delete, post_save, pre_save

        from .images import shrink_before_save

        # Shrink uploaded pictures (logos, product photos, banners) before they are saved.
        pre_save.connect(shrink_before_save, dispatch_uid="shrink-uploaded-images")

        from .models import ContactPhone, SiteSettings

        def clear(**kwargs):
            SiteSettings.clear_cache()
            # Again once the save is committed: with several server processes, a page loaded while the admin
            # was still saving could have put the old settings back into the cache.
            transaction.on_commit(SiteSettings.clear_cache)

        for model in (SiteSettings, ContactPhone):
            post_save.connect(clear, sender=model, dispatch_uid=f"clear-site-settings-{model.__name__}-save")
            post_delete.connect(clear, sender=model, dispatch_uid=f"clear-site-settings-{model.__name__}-delete")
