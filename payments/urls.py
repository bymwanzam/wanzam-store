from django.urls import path

from . import views

app_name = "payments"

urlpatterns = [
    path("order/<str:number>/pay/", views.pay_order, name="pay_order"),
    path("payswitch/return/", views.payswitch_return, name="payswitch_return"),
]
