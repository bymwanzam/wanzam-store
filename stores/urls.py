from django.urls import path

from . import views

app_name = "stores"

urlpatterns = [
    path("apply/", views.apply, name="apply"),
    path("pending/", views.pending, name="pending"),
    path("", views.dashboard, name="dashboard"),
    path("products/", views.product_list, name="product_list"),
    path("products/new/", views.product_create, name="product_create"),
    path("products/<int:pk>/edit/", views.product_edit, name="product_edit"),
    path("products/<int:pk>/delete/", views.product_delete, name="product_delete"),
    path("orders/", views.order_list, name="order_list"),
    path("orders/<str:number>/", views.order_detail, name="order_detail"),
    path("items/<int:pk>/status/", views.item_status, name="item_status"),
    path("settings/", views.settings_view, name="settings"),
    path("payouts/", views.payout_list, name="payouts"),
    path("payouts/<int:pk>/", views.payout_detail, name="payout_detail"),
    path("pos/", views.pos, name="pos"),
    path("pos/sales/", views.pos_sales, name="pos_sales"),
    path("pos/sales/<str:number>/", views.pos_receipt, name="pos_receipt"),
    path("pos/sales/<str:number>/void/", views.pos_void, name="pos_void"),
]
