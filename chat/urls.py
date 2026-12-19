from django.urls import path

from . import views

app_name = "chat"

urlpatterns = [
    path("messages/", views.visitor_messages, name="messages"),
    path("send/", views.visitor_send, name="send"),
    path("team/", views.inbox, name="inbox"),
    path("team/waiting/", views.inbox_count, name="inbox_count"),
    path("team/<int:pk>/", views.conversation, name="conversation"),
    path("team/<int:pk>/messages/", views.conversation_messages, name="conversation_messages"),
]
