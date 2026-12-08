from django.urls import path

from . import views

app_name = 'pricing'

urlpatterns = [
    path('', views.catalog_home, name='home'),
    path('books/new/', views.book_form, name='book_create'),
    path('books/<int:pk>/', views.book_detail, name='book_detail'),
    path('books/<int:pk>/edit/', views.book_form, name='book_edit'),
    path('books/<int:book_pk>/items/new/', views.item_form, name='item_create'),
    path('books/<int:book_pk>/items/<int:pk>/edit/', views.item_form, name='item_edit'),
    path('items/<int:pk>/distributor-price/', views.item_distributor_price, name='item_distributor_price'),
    path('items/lookup/', views.item_lookup, name='item_lookup'),
    path('plans/new/', views.plan_form, name='plan_create'),
    path('plans/<int:pk>/', views.plan_detail, name='plan_detail'),
    path('plans/<int:pk>/edit/', views.plan_form, name='plan_edit'),
    path('plans/<int:pk>/items/add/', views.plan_item_add, name='plan_item_add'),
    path('plans/<int:pk>/items/<int:item_pk>/remove/', views.plan_item_remove, name='plan_item_remove'),
    path('contracts/<int:contract_pk>/apply-plan/', views.contract_apply_plan, name='contract_apply_plan'),
]
