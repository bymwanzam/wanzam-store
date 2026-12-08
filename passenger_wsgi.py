"""Entry point for cPanel "Setup Python App" (Phusion Passenger), e.g. Namecheap shared hosting.

Set the app's "Application startup file" to passenger_wsgi.py and "Application Entry point" to application.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

from django.core.wsgi import get_wsgi_application  # noqa: E402

application = get_wsgi_application()
