from django.urls import path
from . import views
app_name = "disposal"
urlpatterns = [
    path("", views.disposal_list, name="list"),
    path("new/", views.disposal_create, name="create"),
    path("<int:pk>/edit/", views.disposal_update, name="update"),
    path("cart/", views.cart, name="cart"),
    path("cart/add/", views.cart_add, name="cart_add"),
    path("cart/remove/<int:asset_id>/", views.cart_remove, name="cart_remove"),
    path("cart/clear/", views.cart_clear, name="cart_clear"),
]
