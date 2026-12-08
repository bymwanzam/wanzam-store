from django.urls import path

from . import views

app_name = "parcels"

urlpatterns = [
    path("", views.landing, name="landing"),
    path("quote.json", views.quote_json, name="quote_json"),
    path("send/", views.book, name="book"),
    path("track/", views.track, name="track"),
    path("track/<str:number>/", views.track_number, name="track_number"),
    path("mine/", views.my_parcels, name="list"),
    path("dispatch/", views.dispatch, name="dispatch"),
    path("rider/", views.rider_jobs, name="rider_jobs"),
    path("manage/<str:number>/", views.manage, name="manage"),
    path("<str:number>/", views.detail, name="detail"),
    path("<str:number>/pay/", views.pay, name="pay"),
    path("<str:number>/cancel/", views.cancel, name="cancel"),
    path("<str:number>/label/", views.label, name="label"),
]
