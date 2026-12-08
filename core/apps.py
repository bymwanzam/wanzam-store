from django.apps import AppConfig


class CoreConfig(AppConfig):
    name = 'core'

    def ready(self):
        from django.db.models.signals import post_delete, post_save

        from .models import ContactPhone, SiteSettings

        def clear(**kwargs):
            SiteSettings.clear_cache()

        for model in (SiteSettings, ContactPhone):
            post_save.connect(clear, sender=model, dispatch_uid=f"clear-site-settings-{model.__name__}-save")
            post_delete.connect(clear, sender=model, dispatch_uid=f"clear-site-settings-{model.__name__}-delete")
