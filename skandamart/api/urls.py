from django.urls import include, path
from rest_framework.routers import SimpleRouter

from . import views

router = SimpleRouter()
router.register('addresses', views.Addresses, basename='address')

urlpatterns = [
    path('auth/otp/send/', views.SendCode.as_view()),
    path('auth/otp/verify/', views.VerifyCode.as_view()),
    path('auth/logout/', views.Logout.as_view()),
    path('auth/logout-all/', views.LogoutAll.as_view()),
    path('me/', views.Me.as_view()),
    path('me/delete/', views.DeleteAccount.as_view()),
    path('me/delete/code/', views.DeleteCode.as_view()),
    path('app-problems/', views.ReportProblem.as_view()),
    path('me/email/', views.MyEmail.as_view()),
    path('me/email/verify/', views.MyEmailCode.as_view()),
    path('me/notifications/', views.MyNotices.as_view()),
    path('me/views/', views.MyViews.as_view()),
    path('me/device/', views.MyDevice.as_view()),
    path('places/here/', views.PlaceHere.as_view()),
    path('states/', views.States.as_view()),
    path('catalog/', views.Catalog.as_view()),
    path('categories/', views.Categories.as_view()),
    path('subcategories/', views.SubCategories.as_view()),
    path('products/', views.Products.as_view()),
    path('products/<slug:slug>/', views.ProductDetail.as_view()),
    path('products/<slug:slug>/seen/', views.ProductSeen.as_view()),
    path('blog/', views.Posts.as_view()),
    path('blog/<slug:slug>/', views.PostDetail.as_view()),
    path('cart/quote/', views.Quote.as_view()),
    path('orders/', views.Orders.as_view()),
    path('orders/<str:number>/', views.OrderDetail.as_view()),
    path('orders/<str:number>/pay/', views.PayOrder.as_view()),
    path('orders/<str:number>/cancel/', views.CancelOrder.as_view()),
    path('orders/<str:number>/return/', views.ReturnOrder.as_view()),
    path('payments/methods/', views.PaymentMethods.as_view()),
    path('payments/razorpay/done/', views.PaymentDone.as_view()),
    path('webhooks/razorpay/', views.razorpay_webhook),
    path('webhooks/whatsapp/', views.whatsapp_webhook),
    path('', include(router.urls)),
]
