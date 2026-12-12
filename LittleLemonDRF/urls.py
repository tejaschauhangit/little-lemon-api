  from django.urls import path, re_path 
from . import views 
  
urlpatterns = [ 
    re_path(r'^menu-items/?$', views.MenuItemsView.as_view()), 
    re_path(r'^menu-items/(?P<pk>\d+)/?$', views.MenuItemDetailView.as_view()), 
    re_path(r'^categories/?$', views.CategoriesView.as_view()), 
    re_path(
        r'^groups/manager/users/?$',
        views.GroupUsersView.as_view(group_name='Manager'),
    ),
    re_path(
        r'^groups/manager/users/(?P<user_id>\d+)/?$',
        views.GroupUserDetailView.as_view(group_name='Manager'),
    ),
    re_path(
        r'^groups/delivery-crew/users/?$',
        views.GroupUsersView.as_view(group_name='Delivery crew'),
    ),
    re_path(
        r'^groups/delivery-crew/users/(?P<user_id>\d+)/?$',
        views.GroupUserDetailView.as_view(group_name='Delivery crew'),
    ),
    re_path(r'^cart/menu-items/?$', views.CartView.as_view()),
    re_path(r'^orders/?$', views.OrdersView.as_view()),
    re_path(r'^orders/(?P<pk>\d+)/?$', views.OrderDetailView.as_view()),
    path('ratings', views.RatingsView.as_view()), 
] 