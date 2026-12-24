from django.conf import settings
from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from orders import services
from orders.delivery import WAITING, add_areas, area_of, in_india, read_place
from orders.models import Order

from ..access import staff_only


def _ago(moment):
    days = (timezone.localdate() - timezone.localtime(moment).date()).days
    return 'today' if days <= 0 else 'yesterday' if days == 1 else f'{days} days ago'


@staff_only
def deliveries(request):
    """Every order that still has to be delivered, on a map and in the order to visit them."""
    if request.method == 'POST':
        found = get_object_or_404(Order, number=request.POST.get('number', ''))
        try:
            services.change_status(found.pk, 'delivered', request.user.name)
            messages.success(request, f'Order {found.number} delivered')
        except services.OrderError as error:
            messages.error(request, error.message)
        return redirect('panel:deliveries')
    services.release_unpaid_orders()
    rows = add_areas(list(Order.objects.filter(status__in=WAITING, is_sample=False).prefetch_related('items').order_by('created_at')))
    for o in rows:
        o.ago = _ago(o.created_at)
        o.collect = o.total if o.payment_method == Order.Method.COD and o.payment_status == Order.PaymentStatus.PENDING else 0
        o.pieces = sum(i.qty for i in o.items.all())
    return render(request, 'panel/deliveries.html', {'title': 'Deliveries', 'orders': rows, 'exact': sum(bool(o.spot) for o in rows), 'tiles': settings.MAP_TILES_URL, 'statuses': [(s.value, s.label) for s in WAITING]})


@staff_only
@require_POST
def pin_area(request):
    """The page asks for PIN codes it doesn't know yet, one at a time, because the free service is slow on purpose."""
    pincode = request.POST.get('pincode', '')
    place = area_of(pincode) if Order.objects.filter(pincode=pincode).exists() else None
    return JsonResponse({'place': place})


@staff_only
@require_POST
def set_place(request, number):
    """Saves where an order really has to go. The place the customer shared stays as it was."""
    found = get_object_or_404(Order, number=number)
    if 'clear' in request.POST:
        place, message = (None, None), 'Back to the customer’s own location' if found.latitude is not None else 'Place removed'
    else:
        try:
            place = float(request.POST['latitude']), float(request.POST['longitude'])
            place = place if in_india(*place) else None
        except (KeyError, ValueError):
            place = read_place(request.POST.get('text'))
        if not place:
            messages.error(request, 'We couldn’t find a place in India in that. Paste two numbers, such as 17.3685, 78.5412, or tap the map.')
            return redirect('panel:order', number)
        message = 'Delivery place saved'
    Order.objects.filter(pk=found.pk).update(shop_latitude=place[0], shop_longitude=place[1])
    messages.success(request, message)
    return redirect('panel:order', number)
