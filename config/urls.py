from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path, re_path
from django.views.static import serve

from accounts.forms import AdminLoginForm

admin.site.site_header = "Wanzam administration"
admin.site.site_title = "Wanzam admin"
admin.site.index_title = "Marketplace management"
admin.site.login_form = AdminLoginForm  # same sign-in attempt limits as the shop

urlpatterns = []
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
elif settings.SERVE_MEDIA:
    # Shared hosting: no separate web-server rule for uploads, so Django serves them (see SERVE_MEDIA).
    urlpatterns += [re_path(r"^media/(?P<path>.*)$", serve, {"document_root": settings.MEDIA_ROOT})]

urlpatterns += [
    path("admin/", admin.site.urls),
    path("accounts/", include("accounts.urls")),
    path("vendor/", include("stores.urls")),
    path("cart/", include("cart.urls")),
    path("orders/", include("orders.urls")),
    path("payments/", include("payments.urls")),
    path("parcels/", include("parcels.urls")),
    path("chat/", include("chat.urls")),
    path("", include("core.urls")),
    path("", include("catalog.urls")),
]

# A friendly page in the shop's colours when the site breaks (404, 403 and 400 use templates/<code>.html directly).
handler500 = "core.views.server_error"
