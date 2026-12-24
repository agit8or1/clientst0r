from django.urls import path

from . import views_calls, views_settings, views_webhook

app_name = 'telephony'

urlpatterns = [
    path('webhooks/<int:pk>/', views_webhook.webhook, name='webhook'),
    path('settings/', views_settings.settings_page, name='settings'),
    path('settings/connections/new/', views_settings.connection_edit, name='connection_new'),
    path('settings/connections/<int:pk>/', views_settings.connection_edit, name='connection_edit'),
    path('settings/connections/<int:pk>/rotate-secret/', views_settings.connection_rotate_secret,
         name='connection_rotate_secret'),
    path('settings/connections/<int:pk>/extensions/add/', views_settings.extension_add, name='extension_add'),
    path('settings/connections/<int:pk>/extensions/<int:ext_pk>/delete/', views_settings.extension_delete,
         name='extension_delete'),
    path('calls/', views_calls.call_list, name='call_list'),
    path('calls/<int:pk>/', views_calls.call_detail, name='call_detail'),
    path('calls/<int:pk>/confirm/', views_calls.call_confirm, name='call_confirm'),
    path('calls/<int:pk>/link/', views_calls.call_link, name='call_link'),
    path('calls/<int:pk>/ticket/', views_calls.call_ticket, name='call_ticket'),
    path('calls/<int:pk>/notes/', views_calls.call_notes, name='call_notes'),
    path('call/', views_calls.click_to_call, name='click_to_call'),
    path('me/active/', views_calls.me_active, name='me_active'),
]
