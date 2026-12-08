from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

from accounts.forms import AdminLoginForm

admin.site.site_header = "Wanzam administration"
admin.site.site_title = "Wanzam admin"
admin.site.index_title = "Marketplace management"
admin.site.login_form = AdminLoginForm  # same sign-in attempt limits as the shop

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/", include("accounts.urls")),
    path("vendor/", include("stores.urls")),
    path("cart/", include("cart.urls")),
    path("orders/", include("orders.urls")),
    path("payments/", include("payments.urls")),
    path("parcels/", include("parcels.urls")),
    path("", include("core.urls")),
    path("", include("catalog.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
