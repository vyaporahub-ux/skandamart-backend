from django.conf import settings
from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import redirect, render
from django.utils.html import format_html

from accounts.models import User
from catalog.models import ShopSettings
from orders.models import Coupon, Order
from support.models import AppProblem

from ..access import owner_only, staff_only
from ..forms import CouponForm, SettingsForm, TeamForm
from ..tables import Column
from ..templatetags.panel import BAD, GOOD, WAIT, day, rupees, tag
from .records import Records, records_page


def _discount(c):
    if c.kind == Coupon.Kind.FLAT:
        return f'{rupees(c.value)} off'
    return f'{c.value}% off' + (f', up to {rupees(c.max_discount)}' if c.max_discount else '')


def _coupon_state(c):
    if not c.is_active:
        return tag('Off', 'bg-mist text-grey')
    return tag('Expired', BAD) if c.expired else tag('Used up', BAD) if c.used_up else tag('Working', GOOD)


@staff_only
def coupons(request):
    return records_page(request, Records(
        'Coupons', 'coupon', rows=lambda r: Coupon.objects.all(), form=CouponForm, empty='No coupons yet. Add one for your first offer.', wide=('code', 'is_active'),
        columns=[
            Column('Code', lambda c: c.code), Column('Discount', _discount), Column('Minimum order', lambda c: rupees(c.min_order) if c.min_order else 'None', right=True),
            Column('Used', lambda c: f'{c.used} of {c.limit}' if c.limit else c.used, right=True), Column('Last day', lambda c: day(c.last_day) if c.last_day else 'No end date'), Column('Status', _coupon_state),
        ],
    ))


def _before_delete(request, person):
    if person == request.user:
        return 'You can’t delete yourself. Ask another owner to do it.'
    return ''


@owner_only
def team(request):
    return records_page(request, Records(
        'Team', 'team member', rows=lambda r: User.objects.filter(is_staff=True).order_by('-is_superuser', 'name'), form=TeamForm, empty='', wide=('email', 'is_active'),
        form_args=lambda r: {'editor': r.user}, before_delete=_before_delete,
        intro='Owners can do everything. Managers can’t open Team or Settings. After you add someone, ask them to open the admin login and choose “Forgot password?” to set their own password.',
        columns=[
            Column('Name', lambda p: f'{p.name}{" (you)" if p == request.user else ""}'), Column('Email', lambda p: format_html('<span class="break-all">{}</span>', p.email)), Column('Role', lambda p: p.role),
            Column('Status', lambda p: tag('Blocked', BAD) if not p.is_active else tag('Active', GOOD) if p.has_usable_password() else tag('No password yet', WAIT)),
        ],
    ))


@owner_only
def app_problems(request):
    """What went wrong inside the mobile app, newest first."""
    if request.method == 'POST':
        done = AppProblem.objects.filter(pk=request.POST.get('fixed', '0')) if request.POST.get('fixed', '').isdecimal() else AppProblem.objects.none()
        done.delete()
        messages.success(request, 'Marked as fixed. It comes back if it happens again.')
        return redirect('panel:app-problems')
    return render(request, 'panel/problems.html', {'page': Paginator(AppProblem.objects.all(), 20).get_page(request.GET.get('page'))})


@owner_only
def shop_settings(request):
    form = SettingsForm(request.POST or None, instance=ShopSettings.load())
    if form.is_valid():
        form.save()
        messages.success(request, 'Settings saved')
        return redirect('panel:settings')
    razorpay = bool(settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET)
    whatsapp = settings.WHATSAPP_LIVE and settings.WHATSAPP['TEMPLATES']['login_code']
    return render(request, 'panel/settings.html', {
        'form': form, 'has_sample': Order.objects.filter(is_sample=True).exists(), 'razorpay': razorpay,
        'razorpay_test': settings.RAZORPAY_KEY_ID.startswith('rzp_test_'),
        'services': [
            ('WhatsApp, by Fast2SMS', 'Login codes and order updates', whatsapp, 'Codes are printed in the terminal'),
            ('Firebase', 'Notifications in the mobile app', bool(settings.FIREBASE_CREDENTIALS), 'Notifications are only written to the log'),
            ('Razorpay', 'Online payment and refunds', razorpay, 'Online payment is off'),
            ('Cloudflare R2', 'Product photos', bool(settings.R2_BUCKET), 'Photos are kept on this computer'),
            ('Email', 'Admin login codes', bool(settings.EMAIL_HOST_NAME), 'Codes are printed in the terminal'),
        ],
    }, status=400 if form.errors else 200)
