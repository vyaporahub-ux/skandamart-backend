from django.conf import settings
from django.conf.urls.static import static
from django.urls import include, path, re_path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from api import pages
from api.payment_page import payment_page, payment_page_back, payment_page_done
from api.views import health, invoice_page, sitemap

urlpatterns = [
    path('admin/', include('panel.urls')),
    path('api/v1/', include('api.urls')),
    path('api/invoice/<str:token>/', invoice_page, name='invoice'),
    path('pay/<str:token>/', payment_page, name='payment-page'),
    path('pay/<str:token>/back/', payment_page_back, name='payment-page-back'),
    path('pay/<str:token>/done/', payment_page_done, name='payment-page-done'),
    path('health/', health),
    path('sitemap.xml', sitemap),

    # Pages of the website, filled in for search engines
    re_path(r'^product/(?P<slug>[-\w]+)/?$', pages.product),
    re_path(r'^category/(?P<slug>[-\w]+)/?$', pages.category),
    re_path(r'^category/(?P<slug>[-\w]+)/(?P<sub>[-\w]+)/?$', pages.category),
    re_path(r'^blog/?$', pages.blog),
    re_path(r'^blog/(?P<slug>[-\w]+)/?$', pages.post),
    re_path(r'^(?:product|category|blog)/', pages.missing),
]

if settings.DEBUG:
    urlpatterns += [
        path('api/schema/', SpectacularAPIView.as_view(), name='schema'),
        path('api/docs/', SpectacularSwaggerView.as_view(url_name='schema'), name='docs'),
        *static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT),
    ]
