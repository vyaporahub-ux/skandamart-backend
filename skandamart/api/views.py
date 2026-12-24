import json
import logging

from django.conf import settings
from django.core import signing
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Q
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.utils.decorators import method_decorator
from django.views.decorators.cache import cache_control, never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import condition, require_POST
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import generics, viewsets
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.codes import check_code, check_limit, clean_phone, client_ip, count_event, create_code, forget_code, wait_seconds
from accounts.authentication import read_token
from accounts.leave import check_can_leave, delete_account
from accounts.models import Address, AuthToken, User
from accounts.places import town_at
from accounts.states import STATES
from blog.models import Post
from blog.services import find_post, more_posts, post_data
from catalog.models import Category, ShopSettings
from catalog.services import catalog, category_data, find_product, product_data, subcategory_data, visible_products, visible_subcategories
from catalog.views_log import recent_products, record_view
from notifications.fast2sms import WhatsAppError, send_login_code
from notifications.inbox import SHOWN, as_data, notices
from notifications.models import Device
from notifications.services import record_update
from orders import razorpay, services
from orders.models import Invoice, Order, OrderItem, WebhookEvent
from orders.services import OrderError

from support.problems import record_problem

from . import serializers as s
from .pages import POSTS_ON_PAGE
from .seo import post_seo, product_seo

log = logging.getLogger('skandamart.api')


# --- Login ------------------------------------------------------------------

def _give_cookie(response, token):
    response.set_cookie(
        settings.CUSTOMER_COOKIE, token, max_age=settings.CUSTOMER_TOKEN_DAYS * 86400,
        httponly=True, samesite='Lax', secure=not settings.DEBUG, path='/api/',
    )
    return response


class SendCode(APIView):
    """Sends a 6-digit login code on WhatsApp."""

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(request=s.PhoneInput, responses=dict, tags=['Login'])
    def post(self, request):
        phone = clean_phone(request.data.get('phone'))
        if not phone:
            raise OrderError('Enter a valid 10-digit Indian mobile number.', 400)
        code = create_code('login', phone, client_ip(request))
        try:
            send_login_code(phone, code)
        except WhatsAppError as error:
            forget_code('login', phone)
            log.error('Login code not sent: %s', error)
            raise OrderError('We couldn’t send the WhatsApp message. Please try again.', 502) from error
        return Response({'ok': True, 'retryIn': wait_seconds(), 'testMode': not settings.WHATSAPP_LIVE})


class VerifyCode(APIView):
    """
    Checks the code and logs the shopper in, creating the account the first time.
    When `isNew` is true, ask for their name and save it with PATCH /me/.
    """

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(request=s.VerifyInput, responses=dict, tags=['Login'])
    def post(self, request):
        data = s.VerifyInput(data=request.data)
        data.is_valid(raise_exception=True)
        phone = clean_phone(data.validated_data['phone'])
        check_code('login', phone or '', data.validated_data['code'])
        user = User.objects.filter(phone=phone).first()
        if not user:
            try:
                with transaction.atomic():
                    user = User.objects.create_customer(phone)
            except IntegrityError:
                user = User.objects.get(phone=phone)
        if not user.is_active:
            raise OrderError('This account is blocked. Please contact us.', 403)
        token = AuthToken.issue(user)
        body = {'user': s.MeSerializer(user).data, 'isNew': not user.name}
        if data.validated_data['client'] == 'app':
            return Response({**body, 'token': token})
        return _give_cookie(Response(body), token)


class Logout(APIView):
    permission_classes = [AllowAny]

    @extend_schema(request=None, responses=dict, tags=['Login'])
    def post(self, request):
        if request.auth:
            request.auth.delete()
        response = Response({'ok': True})
        response.delete_cookie(settings.CUSTOMER_COOKIE, path='/api/')
        return response


class LogoutAll(APIView):
    """Logs the customer out on every phone and browser, also this one. For a lost or sold phone."""

    @extend_schema(request=None, responses=dict, tags=['Login'])
    def post(self, request):
        AuthToken.objects.filter(user=request.user).delete()
        response = Response({'ok': True})
        response.delete_cookie(settings.CUSTOMER_COOKIE, path='/api/')
        return response


class DeleteCode(APIView):
    """Sends a WhatsApp code that proves the customer wants their account deleted."""

    @extend_schema(request=None, responses=dict, tags=['Account'])
    def post(self, request):
        check_can_leave(request.user)
        phone = request.user.phone
        code = create_code('delete', phone, client_ip(request))
        try:
            send_login_code(phone, code)
        except WhatsAppError as error:
            forget_code('delete', phone)
            log.error('Code for deleting an account not sent: %s', error)
            raise OrderError('We couldn’t send the WhatsApp message. Please try again.', 502) from error
        return Response({'ok': True, 'retryIn': wait_seconds(), 'testMode': not settings.WHATSAPP_LIVE})


class DeleteAccount(APIView):
    """Deletes the account for good. Past orders and invoices stay with the shop, as tax law requires."""

    @extend_schema(request=s.CodeInput, responses=dict, tags=['Account'])
    def post(self, request):
        data = s.CodeInput(data=request.data)
        data.is_valid(raise_exception=True)
        check_can_leave(request.user)
        check_code('delete', request.user.phone, data.validated_data['code'])
        delete_account(request.user)
        response = Response({'ok': True})
        response.delete_cookie(settings.CUSTOMER_COOKIE, path='/api/')
        return response


class ReportProblem(APIView):
    """The mobile app says that something in it went wrong."""

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(request=s.ProblemInput, responses=dict, tags=['App'])
    def post(self, request):
        data = s.ProblemInput(data=request.data)
        data.is_valid(raise_exception=True)
        record_problem(**data.validated_data)
        return Response({'ok': True})


@extend_schema(tags=['Account'])
class Me(generics.RetrieveUpdateAPIView):
    serializer_class = s.MeSerializer
    http_method_names = ['get', 'patch']

    def get_object(self):
        return self.request.user

    def get(self, request, *args, **kwargs):
        response = super().get(request, *args, **kwargs)
        token = request.COOKIES.get(settings.CUSTOMER_COOKIE)
        # Using the shop renews the login, so the browser must keep its cookie longer too.
        return _give_cookie(response, token) if token and token == read_token(request) else response


class MyEmail(APIView):
    """Adds an email address in two steps, so that order emails only go to someone who wants them."""

    @extend_schema(request=s.EmailInput, responses=dict, tags=['Account'])
    def post(self, request):
        data = s.EmailInput(data=request.data)
        data.is_valid(raise_exception=True)
        email, target = data.validated_data['email'], f'{request.user.pk}:{data.validated_data["email"]}'
        code = create_code('email', target, client_ip(request))
        try:
            send_mail(f'{code} is your SkandaMart code', f'Use {code} to add this email address to your SkandaMart account.\n\nIt works for 5 minutes. If you didn’t ask for it, you can ignore this email.', None, [email])
        except OSError as error:
            forget_code('email', target)
            log.exception('Email code not sent')
            raise OrderError('We couldn’t send the email. Check the address and try again.', 502) from error
        return Response({'ok': True, 'retryIn': wait_seconds(), 'testMode': not settings.EMAIL_HOST_NAME})

    @extend_schema(responses=dict, tags=['Account'])
    def delete(self, request):
        request.user.contact_email = ''
        request.user.save(update_fields=['contact_email'])
        return Response(s.MeSerializer(request.user).data)


class MyEmailCode(APIView):
    @extend_schema(request=s.EmailCodeInput, responses=dict, tags=['Account'])
    def post(self, request):
        data = s.EmailCodeInput(data=request.data)
        data.is_valid(raise_exception=True)
        email, user = data.validated_data['email'], request.user
        check_code('email', f'{user.pk}:{email}', data.validated_data['code'])
        user.contact_email = email
        user.save(update_fields=['contact_email'])
        return Response(s.MeSerializer(user).data)


class MyDevice(APIView):
    """The app sends its Firebase token here, so this phone gets the shopper's order updates. Logging out ends them."""

    @extend_schema(request=s.DeviceInput, responses=dict, tags=['Account'])
    def put(self, request):
        data = s.DeviceInput(data=request.data)
        data.is_valid(raise_exception=True)
        token = data.validated_data['token']
        # A phone that was logged in to another account now belongs to this one.
        Device.objects.update_or_create(token=token, defaults={'login': request.auth})
        Device.objects.filter(login=request.auth).exclude(token=token).delete()  # Firebase has given this phone a new token
        return Response({'ok': True})


class MyNotices(APIView):
    """The notifications page: order updates and new products, newest first. POST marks them as seen."""

    @extend_schema(responses=dict, tags=['Account'])
    def get(self, request):
        return Response({'results': [as_data(n, request.user.notices_seen_at) for n in notices(request.user)[:SHOWN]]})

    @extend_schema(request=None, responses=dict, tags=['Account'])
    def post(self, request):
        User.objects.filter(pk=request.user.pk).update(notices_seen_at=timezone.now())
        return Response({'unread': 0})


class MyViews(APIView):
    """The products this customer looked at last. DELETE forgets them all."""

    @extend_schema(responses=dict, tags=['Account'])
    def get(self, request):
        return Response({'products': recent_products(request.user)})

    @extend_schema(responses=dict, tags=['Account'])
    def delete(self, request):
        request.user.product_views.all().delete()
        return Response({'products': []})


@extend_schema(tags=['Account'])
class Addresses(viewsets.ModelViewSet):
    """Delivery addresses. Latitude and longitude are optional and always go together."""

    serializer_class = s.AddressSerializer
    pagination_class = None
    http_method_names = ['get', 'post', 'put', 'patch', 'delete']
    queryset = Address.objects.none()

    def get_queryset(self):
        return Address.objects.filter(user=self.request.user)

    def perform_create(self, serializer):
        if self.get_queryset().count() >= 20:
            raise OrderError('You can save up to 20 addresses. Delete one first.', 400)
        serializer.save(user=self.request.user)


# --- Catalogue --------------------------------------------------------------

def _catalog_tag(request, *args, **kwargs):
    from hashlib import md5
    return f'"{md5(json.dumps(catalog(), sort_keys=True).encode(), usedforsecurity=False).hexdigest()}"'


@method_decorator([cache_control(public=True, max_age=0, must_revalidate=True), condition(etag_func=_catalog_tag)], name='dispatch')
class Catalog(APIView):
    """Everything the shop front needs in one answer. Browsers re-download it only when it changes."""

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(responses=dict, tags=['Catalogue'])
    def get(self, request):
        return Response(catalog())


class PlaceHere(APIView):
    """The PIN code, city and state around a position, to fill in the address form. The position isn't saved."""

    @extend_schema(request=s.SpotInput, responses=dict, tags=['Account'])
    def post(self, request):
        data = s.SpotInput(data=request.data)
        data.is_valid(raise_exception=True)
        check_limit(f'places:{request.user.pk}', 20, 'You’ve used this many times. Please type your address.')
        count_event(f'places:{request.user.pk}')
        return Response(town_at(**data.validated_data))


class States(APIView):
    """The state names that addresses can use."""

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(responses=dict, tags=['Account'])
    def get(self, request):
        return Response(list(STATES))


class Categories(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(responses=dict, tags=['Catalogue'])
    def get(self, request):
        return Response([category_data(c) for c in Category.objects.filter(is_active=True)])


class SubCategories(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(parameters=[OpenApiParameter('category', str)], responses=dict, tags=['Catalogue'])
    def get(self, request):
        found = visible_subcategories()
        if category := request.query_params.get('category'):
            found = found.filter(category__slug=category)
        return Response([subcategory_data(x) for x in found])


class Products(generics.GenericAPIView):
    """Products, a page at a time."""

    permission_classes = [AllowAny]
    authentication_classes = []
    SORTS = {'price': 'price', '-price': '-price', 'newest': '-created_at'}

    @extend_schema(
        parameters=[OpenApiParameter(n, t) for n, t in [('search', str), ('category', str), ('subcategory', str), ('max_price', int), ('featured', bool), ('sort', str), ('page', int), ('page_size', int)]],
        responses=dict, tags=['Catalogue'],
    )
    def get(self, request):
        q, found = request.query_params, visible_products()
        for word in q.get('search', '')[:100].split():
            found = found.filter(name__icontains=word)
        if q.get('category'):
            found = found.filter(category__slug=q['category'])
        if q.get('subcategory'):
            found = found.filter(subcategory__slug=q['subcategory'])
        if q.get('max_price', '').isdecimal():
            found = found.filter(price__lte=min(int(q['max_price']), 10**9))
        if q.get('featured') == 'true':
            found = found.filter(is_featured=True)
        found = found.order_by(self.SORTS.get(q.get('sort'), '-created_at'), '-id')
        return self.get_paginated_response([product_data(p) for p in self.paginate_queryset(found)])


class ProductDetail(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(operation_id='product_detail', responses=dict, tags=['Catalogue'])
    def get(self, request, slug):
        found = find_product(slug)
        if not found:
            raise Http404
        return Response({**product_data(found), 'description': found.description, 'seo': product_seo(found)})


class ProductSeen(APIView):
    """Counts that someone opened a product. It is saved with their name only when they are logged in and haven't turned that off."""

    permission_classes = [AllowAny]

    @extend_schema(request=s.SeenInput, responses=dict, tags=['Catalogue'])
    def post(self, request, slug):
        data = s.SeenInput(data=request.data)
        data.is_valid(raise_exception=True)
        found = find_product(slug)
        if not found:
            raise Http404
        record_view(found, request.user if request.auth else None, data.validated_data['client'] == 'app')
        return Response({'ok': True})


# --- Blog -------------------------------------------------------------------

class Posts(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(operation_id='posts', responses=dict, tags=['Blog'], parameters=[OpenApiParameter('page', int)])
    def get(self, request):
        pages = Paginator(Post.objects.visible(), POSTS_ON_PAGE)
        number = request.GET.get('page', '1')
        if not number.isdecimal() or not 1 <= int(number) <= pages.num_pages:
            raise Http404
        return Response({'page': int(number), 'pages': pages.num_pages, 'results': [post_data(p) for p in pages.page(int(number))]})


class PostDetail(APIView):
    """An article. An address it had before also works, and `id` is then the current one."""

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(operation_id='post_detail', responses=dict, tags=['Blog'])
    def get(self, request, slug):
        found = find_post(slug)
        if not found:
            raise Http404
        return Response({**post_data(found), 'updatedAt': found.updated_at.isoformat(), 'body': found.body, 'seo': post_seo(found), 'more': [post_data(p) for p in more_posts(found)]})


# --- Cart, orders and payment -----------------------------------------------

class Quote(APIView):
    """Prices a cart: items, coupon, delivery and total."""

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(request=s.QuoteInput, responses=dict, tags=['Orders'])
    def post(self, request):
        data = s.QuoteInput(data=request.data)
        data.is_valid(raise_exception=True)
        return Response(services.price_cart(data.validated_data['lines'], data.validated_data['coupon']).as_dict())


def _my_orders(user):
    return Order.objects.filter(user=user).select_related('return_request', 'invoice').prefetch_related('items__product', 'events')


def _payment_data(order):
    payment = services.start_payment(order)
    return {
        'key': settings.RAZORPAY_KEY_ID, 'order_id': payment.razorpay_order_id, 'amount': payment.amount, 'currency': 'INR',
        'name': 'SkandaMart', 'description': f'Order {order.number}',
        'prefill': {'name': order.user.name or order.name, 'contact': f'+91{order.user.phone}', **({'email': order.user.contact_email} if order.user.contact_email else {})},
        'theme': {'color': '#3B1466'},
    }


class Orders(generics.GenericAPIView):
    queryset = Order.objects.none()

    SHOW = {
        'open': Q(status__in=['awaiting_payment', 'new', 'packed', 'shipped']),
        'delivered': Q(status='delivered'),
        'cancelled': Q(status='cancelled'),
        'returned': Q(return_request__isnull=False),
    }

    @extend_schema(parameters=[OpenApiParameter('show', str, enum=list(SHOW)), OpenApiParameter('search', str), OpenApiParameter('page', int)], responses=dict, tags=['Orders'])
    def get(self, request):
        """The shopper's own orders, newest first. `search` looks in order numbers and product names."""
        found = _my_orders(request.user)
        if show := self.SHOW.get(request.query_params.get('show')):
            found = found.filter(show)
        for word in request.query_params.get('search', '')[:100].split():
            in_items = OrderItem.objects.filter(order=OuterRef('pk'), name__icontains=word)
            found = found.filter(Q(number__icontains=word) | Exists(in_items))
        return self.get_paginated_response([s.order_data(o) for o in self.paginate_queryset(found)])

    @extend_schema(request=s.OrderInput, responses=dict, tags=['Orders'])
    def post(self, request):
        """Places an order. For online payment the answer also holds the options for Razorpay Checkout."""
        data = s.OrderInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        address = Address.objects.filter(user=request.user, pk=v['address']).first()
        if not address:
            raise OrderError('Choose a delivery address.', 400)
        order = services.place_order(request.user, address, v['lines'], v['payment'], v['coupon'], v['total'], services.clean_client_ref(v['clientRef']))
        body = {'id': order.number, 'status': order.status}
        if order.status == Order.Status.AWAITING_PAYMENT:
            body['razorpay'] = _payment_data(order)
        return Response(body, status=201)


class OrderDetail(APIView):
    @extend_schema(operation_id='order_detail', responses=dict, tags=['Orders'])
    def get(self, request, number):
        return Response(s.order_data(get_object_or_404(_my_orders(request.user), number=number)))


class PayOrder(APIView):
    """Starts, or starts again, the payment for an order that is waiting for one."""

    @extend_schema(request=None, responses=dict, tags=['Payments'])
    def post(self, request, number):
        order = get_object_or_404(Order, user=request.user, number=number)
        from .payment_page import payment_link
        return Response({'razorpay': _payment_data(order), 'page': payment_link(request, order)})


class PaymentMethods(APIView):
    """The ways to pay online that the shop's Razorpay account has turned on."""

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(responses=dict, tags=['Payments'])
    def get(self, request):
        return Response(razorpay.payment_methods() if ShopSettings.load().online_enabled else {'methods': [], 'wallets': [], 'banks': 0})


class CancelOrder(APIView):
    """Cancels an order that has not been sent yet. A paid order then waits for its refund."""

    @extend_schema(request=s.CancelInput, responses=dict, tags=['Orders'])
    def post(self, request, number):
        data = s.CancelInput(data=request.data)
        data.is_valid(raise_exception=True)
        services.cancel_by_customer(get_object_or_404(Order, user=request.user, number=number), data.validated_data['reason'])
        return Response({'ok': True})


class ReturnOrder(APIView):
    """Asks to return a delivered order. `returnOptions` of the order says until when, and for which reasons."""

    @extend_schema(request=s.ReturnInput, responses=dict, tags=['Orders'])
    def post(self, request, number):
        data = s.ReturnInput(data=request.data)
        data.is_valid(raise_exception=True)
        services.return_by_customer(get_object_or_404(_my_orders(request.user), number=number), **data.validated_data)
        return Response({'ok': True})


@never_cache
def invoice_page(request, token):
    try:
        pk = signing.loads(token, salt='invoice', max_age=24 * 60 * 60)
    except signing.BadSignature:
        return HttpResponse('This link has expired. Open the invoice again from your order.', status=410, content_type='text/plain; charset=utf-8')
    return render(request, 'panel/print/invoice.html', {'invoices': [get_object_or_404(Invoice.objects.select_related('order__return_request'), pk=pk)]})


class PaymentDone(APIView):
    """Called after Razorpay Checkout succeeds. The signature proves the answer came from Razorpay."""

    @extend_schema(request=s.PaidInput, responses=dict, tags=['Payments'])
    def post(self, request):
        data = s.PaidInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        if not razorpay.is_payment_signed(v['razorpay_order_id'], v['razorpay_payment_id'], v['razorpay_signature']):
            raise OrderError('We couldn’t confirm this payment.', 400)
        order = services.finish_payment(v['razorpay_order_id'], v['razorpay_payment_id'])
        if order.user_id != request.user.pk:
            raise OrderError('We couldn’t confirm this payment.', 400)
        return Response({'id': order.number, 'status': order.status, 'payment': order.payment_status})


# --- Messages from Razorpay and Fast2SMS ------------------------------------

@csrf_exempt
@require_POST
def razorpay_webhook(request):
    if not razorpay.is_webhook_signed(request.body, request.headers.get('X-Razorpay-Signature')):
        return HttpResponseBadRequest('Bad signature')
    try:
        event = json.loads(request.body)
    except ValueError:
        return HttpResponseBadRequest('Bad body')
    name, event_id = event.get('event', ''), request.headers.get('X-Razorpay-Event-Id', '')
    if event_id and WebhookEvent.objects.filter(event_id=event_id).exists():
        return HttpResponse('Already handled')
    parts = event.get('payload', {})
    payment = parts.get('payment', {}).get('entity', {})
    refund = parts.get('refund', {}).get('entity', {})
    try:
        if name in ('payment.captured', 'order.paid', 'payment.authorized') and payment.get('order_id'):
            services.finish_payment(payment['order_id'], payment['id'])
        elif name in ('refund.processed', 'refund.failed'):
            services.refund_updated(refund.get('id'), name == 'refund.processed')
    except OrderError as error:
        if error.status == 502:  # Razorpay will send the event again
            return HttpResponse('Try later', status=503)
        log.warning('Razorpay event %s ignored: %s', name, error)
    if event_id:
        WebhookEvent.objects.get_or_create(event_id=event_id, defaults={'name': name[:60]})
    return HttpResponse('OK')


@csrf_exempt
@require_POST
def whatsapp_webhook(request):
    secret = settings.FAST2SMS_WEBHOOK_SECRET
    if not secret or not constant_time_compare(request.headers.get('Authorization', ''), secret):
        return HttpResponse(status=403)
    try:
        record_update(json.loads(request.body))
    except (ValueError, AttributeError, TypeError):
        log.exception('WhatsApp report could not be read')
    return HttpResponse('OK')


@cache_control(public=True, max_age=3600)
def sitemap(request):
    """Every page that search engines should know, at /sitemap.xml."""
    pages = [(path, None) for path in ('', 'shop', 'about', 'contact', 'help', 'shipping', 'returns', 'terms', 'privacy')]
    pages += [(f'category/{c.slug}', None) for c in Category.objects.filter(is_active=True)]
    pages += [(f'category/{x.category.slug}/{x.slug}', None) for x in visible_subcategories()]
    pages += [(f'product/{p.slug}', p.updated_at) for p in visible_products().only('slug', 'updated_at', 'category', 'subcategory')]
    posts = Post.objects.visible().only('slug', 'updated_at')
    pages += [('blog', None)] * bool(posts) + [(f'blog/{p.slug}', p.updated_at) for p in posts]
    return render(request, 'api/sitemap.xml', {'site': settings.SITE_URL, 'pages': pages}, content_type='application/xml')


def health(request):
    from django.db import connection
    connection.ensure_connection()
    return HttpResponse('OK', content_type='text/plain')
