from django.urls import path

from . import views

app_name = "payments"

urlpatterns = [
    path("order/<str:number>/pay/", views.pay_order, name="pay_order"),
    path("paystack/return/", views.paystack_return, name="paystack_return"),
    path("paystack/webhook/", views.paystack_webhook, name="paystack_webhook"),
]
