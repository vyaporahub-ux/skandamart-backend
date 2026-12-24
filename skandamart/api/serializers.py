from django.core import signing
from django.urls import reverse
from rest_framework import serializers

from accounts.models import Address, User
from accounts.states import find_state
from notifications.inbox import unread
from orders.models import Order
from orders.services import MAX_QTY, can_cancel, return_choices


class PhoneInput(serializers.Serializer):
    phone = serializers.CharField(max_length=20)


class VerifyInput(PhoneInput):
    code = serializers.CharField(max_length=6)
    client = serializers.ChoiceField(['web', 'app'], default='web')


class MeSerializer(serializers.ModelSerializer):
    name = serializers.CharField(min_length=2, max_length=80, error_messages={'blank': 'Enter your name.', 'min_length': 'Enter your name.', 'required': 'Enter your name.'})

    class Meta:
        model = User
        fields = ['phone', 'name', 'email', 'keepViews', 'unread']
        read_only_fields = ['phone']

    email = serializers.EmailField(source='contact_email', read_only=True)
    keepViews = serializers.BooleanField(source='keep_views', required=False)  # whether products they look at are saved with their name
    unread = serializers.SerializerMethodField()  # notifications they haven't seen

    def get_unread(self, user) -> int:
        return unread(user)

    def update(self, user, values):
        user = super().update(user, values)
        if not user.keep_views:
            user.product_views.all().delete()
        return user


class EmailInput(serializers.Serializer):
    email = serializers.EmailField(error_messages={'required': 'Enter your email address.', 'blank': 'Enter your email address.', 'invalid': 'Enter a valid email address.'})

    def validate_email(self, value):
        return value.lower()


class EmailCodeInput(EmailInput):
    code = serializers.CharField(max_length=6)


class CancelInput(serializers.Serializer):
    reason = serializers.CharField(max_length=120, allow_blank=True, default='')


class ReturnInput(serializers.Serializer):
    reason = serializers.CharField(max_length=60, error_messages={'required': 'Choose a reason.', 'blank': 'Choose a reason.'})
    note = serializers.CharField(max_length=230, allow_blank=True, default='')


class AddressSerializer(serializers.ModelSerializer):
    isDefault = serializers.BooleanField(source='is_default', default=False)
    latitude = serializers.FloatField(min_value=-90, max_value=90, allow_null=True, default=None)
    longitude = serializers.FloatField(min_value=-180, max_value=180, allow_null=True, default=None)

    class Meta:
        model = Address
        fields = ['id', 'label', 'name', 'phone', 'line1', 'landmark', 'city', 'state', 'pincode', 'latitude', 'longitude', 'isDefault']
        extra_kwargs = {
            'name': {'min_length': 2, 'error_messages': {'blank': 'Enter the name for this delivery.', 'min_length': 'Enter the name for this delivery.'}},
            'line1': {'min_length': 5, 'error_messages': {'blank': 'Enter your house number and street.', 'min_length': 'Enter your house number and street.'}},
            'city': {'min_length': 2, 'error_messages': {'blank': 'Enter your city or town.', 'min_length': 'Enter your city or town.'}},
            'state': {'min_length': 2, 'error_messages': {'blank': 'Enter your state.', 'min_length': 'Enter your state.'}},
        }

    def validate_state(self, value):
        # Invoices need the official name, because GST depends on the state.
        if not (state := find_state(value)):
            raise serializers.ValidationError('Enter the full name of a state, such as Karnataka.')
        return state

    def validate(self, data):
        # Phones report many decimals. Six is about 10 cm, and is what we store.
        for name in ('latitude', 'longitude'):
            if data.get(name) is not None:
                data[name] = round(data[name], 6)
        latitude = data.get('latitude', getattr(self.instance, 'latitude', None))
        longitude = data.get('longitude', getattr(self.instance, 'longitude', None))
        if (latitude is None) != (longitude is None):
            raise serializers.ValidationError({'latitude': 'Send both latitude and longitude, or neither.'})
        return data


class LineInput(serializers.Serializer):
    id = serializers.SlugField(max_length=70)
    size = serializers.CharField(max_length=12, allow_null=True, allow_blank=True, default='')
    qty = serializers.IntegerField(min_value=1, max_value=MAX_QTY)


class QuoteInput(serializers.Serializer):
    lines = LineInput(many=True, allow_empty=False, max_length=50, error_messages={'empty': 'Your cart is empty.'})
    coupon = serializers.CharField(max_length=20, allow_blank=True, default='')


class OrderInput(QuoteInput):
    address = serializers.IntegerField()
    total = serializers.IntegerField(min_value=0)
    payment = serializers.ChoiceField(Order.Method.choices)
    clientRef = serializers.CharField(max_length=64, allow_blank=True, default='')


class CodeInput(serializers.Serializer):
    code = serializers.CharField(max_length=6, error_messages={'required': 'Enter the 6-digit code.', 'blank': 'Enter the 6-digit code.'})


class ProblemInput(serializers.Serializer):
    message = serializers.CharField(max_length=1000)
    stack = serializers.CharField(max_length=20000, required=False, allow_blank=True)
    screen = serializers.CharField(max_length=300, required=False, allow_blank=True)
    version = serializers.CharField(max_length=20, required=False, allow_blank=True)
    system = serializers.CharField(max_length=40, required=False, allow_blank=True)


class SpotInput(serializers.Serializer):
    latitude = serializers.FloatField(min_value=-90, max_value=90)
    longitude = serializers.FloatField(min_value=-180, max_value=180)


class SeenInput(serializers.Serializer):
    client = serializers.ChoiceField(['web', 'app'], default='web')


class DeviceInput(serializers.Serializer):
    token = serializers.RegexField(r'^[\w:.-]{20,500}\Z')


class PaidInput(serializers.Serializer):
    razorpay_order_id = serializers.CharField(max_length=40)
    razorpay_payment_id = serializers.CharField(max_length=40)
    razorpay_signature = serializers.CharField(max_length=200)


def invoice_link(invoice):
    """A private link that works for a day, so the app and new browser tabs need no login."""
    return reverse('invoice', args=[signing.dumps(invoice.pk, salt='invoice')])


def order_data(order):
    back, invoice = getattr(order, 'return_request', None), getattr(order, 'invoice', None)
    return {
        'id': order.number, 'createdAt': order.created_at.isoformat(), 'status': order.status,
        'items': [{'productId': i.product_slug, 'name': i.name, 'size': i.size or None, 'price': i.price, 'qty': i.qty} for i in order.items.all()],
        'subtotal': order.subtotal, 'discount': order.discount, 'coupon': order.coupon_code or None, 'delivery': order.delivery, 'total': order.total,
        'address': {
            'name': order.name, 'phone': order.phone, 'line1': order.line1, 'landmark': order.landmark, 'city': order.city, 'state': order.state, 'pincode': order.pincode,
            'latitude': float(order.latitude) if order.latitude is not None else None, 'longitude': float(order.longitude) if order.longitude is not None else None,
        },
        'payment': {'method': order.payment_method, 'name': order.get_payment_method_display(), 'status': order.payment_status},
        'courier': order.courier, 'tracking': order.tracking,
        # The time each step happened, without staff names.
        'history': [{'status': e.status, 'at': e.at.isoformat()} for e in order.events.all()],
        'returnStatus': back.status if back else None,
        'canCancel': can_cancel(order), 'returnOptions': return_choices(order),
        'invoice': {'number': invoice.number, 'url': invoice_link(invoice)} if invoice else None,
    }
