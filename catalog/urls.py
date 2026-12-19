from django.urls import path

from . import views

app_name = "catalog"

urlpatterns = [
    path("shop/", views.product_list, name="product_list"),
    path("category/<slug:slug>/", views.category, name="category"),
    path("product/<slug:slug>/", views.product_detail, name="product_detail"),
    path("product/<slug:slug>/review/", views.review_submit, name="review_submit"),
    path("wishlist/", views.wishlist, name="wishlist"),
    path("wishlist/<int:product_id>/", views.wishlist_toggle, name="wishlist_toggle"),
    path("stores/", views.store_list, name="store_list"),
    path("store/<slug:slug>/", views.store_detail, name="store_detail"),
    path("store/<slug:slug>/profile/", views.store_profile, name="store_profile"),
    path("store/<slug:slug>/follow/", views.store_follow, name="store_follow"),
]
