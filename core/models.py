from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver
from django.utils import timezone

from core.sms import normalize_phone, validate_phone

IMAGE_MAX_BYTES = 4 * 1024 * 1024


def validate_image_size(image):
    if image and getattr(image, "size", 0) > IMAGE_MAX_BYTES:
        raise ValidationError("Images must be 4 MB or smaller.")


def validate_link(value):
    """Buttons may link inside the site ('/shop/') or to a full http(s) address, nothing else."""
    if value and not (
        (value.startswith("/") and not value.startswith("//")) or value.startswith(("https://", "http://"))
    ):
        raise ValidationError("Use a site path like /shop/ or a full address starting with https://")


class BannerQuerySet(models.QuerySet):
    def live(self, now=None):
        """Switched on and inside its schedule (blank dates mean no limit)."""
        now = now or timezone.now()
        return self.filter(is_active=True).filter(
            Q(starts_at__isnull=True) | Q(starts_at__lte=now), Q(ends_at__isnull=True) | Q(ends_at__gt=now)
        )


class Banner(models.Model):
    """One slide in the home page slider."""

    title = models.CharField(max_length=90)
    subtitle = models.CharField(max_length=200, blank=True)
    eyebrow = models.CharField("small label", max_length=40, blank=True, help_text='Shown above the title, e.g. "New".')
    image = models.ImageField(
        upload_to="banners/", blank=True, validators=[validate_image_size],
        help_text="Wide image, about 1600 x 600 px. Keep the left side calm: the text sits there. "
                  "Leave empty for the brand colour background.",
    )
    image_mobile = models.ImageField(
        "phone image", upload_to="banners/", blank=True, validators=[validate_image_size],
        help_text="Optional, about 800 x 800 px. Used on phones instead of the wide image.",
    )
    show_text = models.BooleanField(
        default=True,
        help_text="Untick if the image already has the words on it. The title is then read out to screen readers "
                  "and the whole banner links to the first button's address.",
    )
    button_text = models.CharField(max_length=30, blank=True)
    button_url = models.CharField("button link", max_length=200, blank=True, validators=[validate_link])
    second_button_text = models.CharField(max_length=30, blank=True)
    second_button_url = models.CharField("second button link", max_length=200, blank=True, validators=[validate_link])
    sort_order = models.PositiveIntegerField("order", default=0, help_text="Lower numbers come first.")
    is_active = models.BooleanField("switched on", default=True)
    starts_at = models.DateTimeField("show from", null=True, blank=True)
    ends_at = models.DateTimeField("show until", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = BannerQuerySet.as_manager()

    class Meta:
        ordering = ["sort_order", "-created_at"]

    def __str__(self):
        return self.title

    def clean(self):
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            raise ValidationError({"ends_at": "Must be after 'show from'."})
        for text, url in (("button_text", "button_url"), ("second_button_text", "second_button_url")):
            if bool(getattr(self, text)) != bool(getattr(self, url)):
                raise ValidationError({url: "Give the button both a label and a link (or neither)."})
        if not self.show_text and not self.image:
            raise ValidationError({"image": "Add an image, or tick 'show text'."})


def validate_web_address(value):
    if value and not value.startswith(("https://", "http://")):
        raise ValidationError("Use a full address starting with https://")


class SiteSettings(models.Model):
    """The website's name, logo, contact details and footer, edited in the admin. There is only ever one."""

    CACHE_KEY = "core:site-settings:v1"

    site_name = models.CharField("website name", max_length=60, default="Wanzam",
                                 help_text="Shown in the header, footer, page titles, emails and text messages.")
    logo = models.ImageField(
        upload_to="site/", blank=True, validators=[validate_image_size],
        help_text="Square works best, at least 128 x 128 px (PNG with a clear background). "
                  "Leave empty to use the first letter of the name on the brand colours.",
    )
    show_name_with_logo = models.BooleanField(
        "show the name next to the logo", default=True,
        help_text="Untick if your logo already has the name in it.",
    )
    tagline = models.CharField("footer description", max_length=200, blank=True,
                               default="A marketplace for trusted local sellers. Shop with confidence and pay the way you prefer.")

    contact_email = models.EmailField("contact email", blank=True, default="contact@wanzam.com")
    whatsapp = models.CharField("WhatsApp number", max_length=30, blank=True, validators=[validate_phone],
                                help_text="Optional. Shown as a WhatsApp chat link, e.g. 024 123 4567.")
    address = models.CharField(max_length=200, blank=True, help_text="Office or shop address, optional.")
    opening_hours = models.CharField(max_length=100, blank=True, default="Mon–Sat, 8am–6pm")

    copyright_text = models.CharField(
        "rights reserved line", max_length=150, default="All rights reserved.",
        help_text='Shown after "© year website name" at the bottom of every page.',
    )
    designed_by = models.CharField("designed by (name)", max_length=80, blank=True,
                                   help_text='Leave empty to hide the "Designed by" credit.')
    designed_by_url = models.CharField("designed by (link)", max_length=200, blank=True, validators=[validate_web_address],
                                       help_text="Optional web address the name links to, e.g. https://example.com")
    seasonal_theme = models.CharField(
        max_length=12, default="auto",
        choices=[("auto", "Automatic: Christmas from 1 December to 6 January"),
                 ("christmas", "Christmas, now"), ("off", "Off")],
        help_text="Snow and Christmas lights on the header, a festive greeting and a snowy footer.",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "site settings"
        verbose_name_plural = "site settings"

    def __str__(self):
        return "Site settings"

    def save(self, *args, **kwargs):
        self.pk = 1  # only one row
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        pass  # never delete the settings

    @property
    def christmas(self):
        """Whether the Christmas look is on today."""
        if self.seasonal_theme == "auto":
            today = timezone.localdate()
            return (today.month == 12) or (today.month == 1 and today.day <= 6)
        return self.seasonal_theme == "christmas"

    @property
    def initial(self):
        return (self.site_name or "W").strip()[:1].upper()

    @property
    def whatsapp_link(self):
        number = normalize_phone(self.whatsapp) if self.whatsapp else ""
        return f"https://wa.me/{number}" if number else ""

    @classmethod
    def load(cls):
        """The settings, cached. Created with the defaults the first time."""
        from django.core.cache import cache
        data = cache.get(cls.CACHE_KEY)
        if data is None:
            from django.conf import settings as conf
            obj, _ = cls.objects.get_or_create(pk=1, defaults={"site_name": conf.SITE_NAME})
            data = {"settings": obj, "phones": list(ContactPhone.objects.filter(is_active=True))}
            cache.set(cls.CACHE_KEY, data, 5 * 60)  # short, so a stale copy can't linger
        return data["settings"], data["phones"]

    @classmethod
    def name(cls):
        """The website name for emails, texts and payment descriptions."""
        try:
            return cls.load()[0].site_name
        except Exception:  # database not ready (e.g. during migrations)
            from django.conf import settings as conf
            return conf.SITE_NAME

    @classmethod
    def clear_cache(cls):
        from django.core.cache import cache
        cache.delete(cls.CACHE_KEY)


class ContactPhone(models.Model):
    """A phone number customers can call. Several numbers rotate in the contact carousel."""

    settings = models.ForeignKey(SiteSettings, on_delete=models.CASCADE, related_name="phones", default=1)
    label = models.CharField(max_length=40, help_text='Who answers, e.g. "Customer care", "Sellers", "Parcels".')
    number = models.CharField(max_length=30, validators=[validate_phone], help_text="As you want it shown, e.g. 024 123 4567.")
    is_whatsapp = models.BooleanField("also on WhatsApp", default=False)
    sort_order = models.PositiveIntegerField("order", default=0)
    is_active = models.BooleanField("show", default=True)

    class Meta:
        ordering = ["sort_order", "pk"]
        verbose_name = "contact phone number"

    def __str__(self):
        return f"{self.label}: {self.number}"

    @property
    def tel(self):
        number = normalize_phone(self.number)
        return f"+{number}" if number else self.number

    @property
    def whatsapp_link(self):
        number = normalize_phone(self.number)
        return f"https://wa.me/{number}" if (self.is_whatsapp and number) else ""


class HelpTopic(models.Model):
    """A question in the Help Center and the header's Help menu, e.g. "Cancel an order". Edited in the admin."""

    CACHE_KEY = "core:help-topics:v1"

    title = models.CharField(max_length=80)
    slug = models.SlugField(max_length=80, unique=True, help_text="Part of the link, e.g. /help/#cancel-an-order.")
    body = models.TextField(help_text="Plain text. Leave a blank line between paragraphs. Lines starting with "
                                      "\"1.\", \"2.\"... become numbered steps.")
    sort_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField("shown", default=True)

    class Meta:
        ordering = ["sort_order", "title"]

    def __str__(self):
        return self.title

    @classmethod
    def shown(cls):
        """Topics for the Help menu, cached (cleared when a topic is saved)."""
        from django.core.cache import cache
        topics = cache.get(cls.CACHE_KEY)
        if topics is None:
            topics = [{"title": t.title, "slug": t.slug} for t in cls.objects.filter(is_active=True)]
            cache.set(cls.CACHE_KEY, topics, 10 * 60)
        return topics

    @classmethod
    def clear_cache(cls):
        from django.core.cache import cache
        cache.delete(cls.CACHE_KEY)


@receiver([post_save, post_delete], sender=HelpTopic)
def _help_topic_changed(**kwargs):
    # After commit, so another server process can't re-cache the old list in between.
    transaction.on_commit(HelpTopic.clear_cache)
