from django.urls import path, re_path
from django.views.generic import RedirectView

from .views import auth, blog, catalog, chats, dashboard, deliveries, interest, manage, orders

app_name = 'panel'

urlpatterns = [
    path('login/', auth.login_page, name='login'),
    path('login/code/', auth.login_code, name='login-code'),
    path('login/forgot/', auth.forgot, name='forgot'),
    path('login/reset/', auth.reset, name='reset'),
    path('logout/', auth.log_out, name='logout'),

    path('', dashboard.dashboard, name='dashboard'),
    path('orders/', orders.orders, name='orders'),
    path('orders/stickers/', orders.labels, name='labels'),
    path('orders/<str:number>/place/', deliveries.set_place, name='set-place'),
    path('orders/<str:number>/invoice/', orders.invoice, name='invoice'),
    path('orders/<str:number>/', orders.order, name='order'),
    path('deliveries/', deliveries.deliveries, name='deliveries'),
    path('deliveries/area/', deliveries.pin_area, name='pin-area'),
    path('returns/', orders.returns, name='returns'),
    path('customers/', orders.customers, name='customers'),
    path('customers/<int:pk>/', orders.customer, name='customer'),
    path('chats/', chats.chats, name='chats'),

    path('products/', catalog.products, name='products'),
    path('products/new/', catalog.product, name='product-new'),
    path('products/<int:pk>/', catalog.product, name='product'),
    path('categories/', catalog.categories, name='categories'),
    path('subcategories/', catalog.subcategories, name='subcategories'),
    path('stock/', catalog.stock, name='stock'),
    path('stock/<int:pk>/', catalog.save_stock, name='save-stock'),

    path('interest/', interest.interest, name='interest'),
    path('coupons/', manage.coupons, name='coupons'),
    path('blog/', blog.posts, name='posts'),
    path('blog/new/', blog.post, name='post-new'),
    path('blog/<int:pk>/', blog.post, name='post'),
    path('editor/picture/', blog.upload_picture, name='editor-picture'),
    path('reports/', dashboard.reports, name='reports'),
    re_path(r'^reports/(?P<name>sales-by-day|best-sellers|sales-by-category)\.csv$', dashboard.report_file, name='report-file'),
    path('team/', manage.team, name='team'),
    path('app-problems/', manage.app_problems, name='app-problems'),
    path('settings/', manage.shop_settings, name='settings'),
    path('settings/clear-sample/', dashboard.clear_sample, name='clear-sample'),
    path('favicon.ico', RedirectView.as_view(url='/static/panel/favicon.ico')),
]
