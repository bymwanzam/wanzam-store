import io
import shutil
import tempfile
from decimal import Decimal

from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from PIL import Image

from catalog.models import Category, Product
from core.images import shrink_bytes
from core.models import SiteSettings
from stores.models import Store
from accounts.models import User

TMP = tempfile.mkdtemp()


def picture(size=(3000, 2000), mode="RGB", fmt="PNG", noisy=True):
    img = Image.effect_noise(size, 60).convert(mode) if noisy else Image.new(mode, size, (200, 30, 90, 0)[:len(mode)])
    if mode == "RGBA":
        img.putalpha(Image.new("L", size, 0))  # fully see-through, like a logo's background
    out = io.BytesIO()
    img.save(out, fmt)
    return out.getvalue()


@override_settings(MEDIA_ROOT=TMP)
class ShrinkTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP, ignore_errors=True)

    @classmethod
    def setUpTestData(cls):
        owner = User.objects.create_user("v@x.com", "pw-12345!")
        cls.store = Store.objects.create(owner=owner, name="S", status=Store.Status.APPROVED)
        cls.cat = Category.objects.create(name="C")

    def test_big_photo_upload_is_shrunk_to_jpeg(self):
        data = picture()
        p = Product.objects.create(store=self.store, category=self.cat, name="P", price=Decimal("1"), stock=1,
                                   image=SimpleUploadedFile("photo.png", data, content_type="image/png"))
        p.refresh_from_db()
        self.assertTrue(p.image.name.endswith(".jpg"))
        with Image.open(p.image.path) as img:
            self.assertEqual(max(img.size), 1600)
        self.assertLess(p.image.size, len(data))

    def test_logo_keeps_its_transparency(self):
        new = shrink_bytes(picture(mode="RGBA", noisy=False), 400, "logo.png")
        data, name = new
        self.assertEqual(name, "logo.png")
        with Image.open(io.BytesIO(data)) as img:
            self.assertEqual((max(img.size), img.mode), (400, "RGBA"))

    def test_small_pictures_are_left_alone(self):
        self.assertIsNone(shrink_bytes(picture(size=(300, 200), noisy=False), 1600, "small.png"))
        self.assertIsNone(shrink_bytes(b"not a picture", 1600, "x.png"))

    def test_command_shrinks_existing_pictures(self):
        settings = SiteSettings.load()[0]
        SiteSettings.objects.filter(pk=settings.pk).update(logo="")
        # Saved without the upload hook, as files uploaded before it existed.
        settings.logo.storage.save("site/big-logo.png", ContentFile(picture(size=(2400, 2400))))
        SiteSettings.objects.filter(pk=settings.pk).update(logo="site/big-logo.png")
        call_command("shrink_images", stdout=io.StringIO())
        settings.refresh_from_db()
        self.assertEqual(settings.logo.name, "site/big-logo.jpg")
        self.assertFalse(settings.logo.storage.exists("site/big-logo.png"))
        with Image.open(settings.logo.path) as img:
            self.assertEqual(max(img.size), 400)
        out = io.StringIO()
        call_command("shrink_images", stdout=out)  # nothing left to do
        self.assertIn("Shrank 0 picture(s)", out.getvalue())
