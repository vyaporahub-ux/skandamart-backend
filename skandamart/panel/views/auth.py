"""Two-step login: email and password, then a code sent to that email."""
import logging
import threading

from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST

from accounts.codes import CodeError, check_code, check_limit, client_ip, count_event, create_code, forget_code, wait_seconds
from accounts.models import User

from ..forms import CodeForm, ForgotForm, PasswordForm, ResetForm

log = logging.getLogger('skandamart.panel')


def _mail_code(email, code, what):
    send_mail(f'{code} is your SkandaMart {what}', f'Your SkandaMart {what} is {code}.\n\nIt works for 5 minutes. If you didn’t ask for it, someone may know your password. Please change it.', None, [email])


def _send_login_code(request, user):
    code = create_code('admin-login', str(user.pk), client_ip(request))
    try:
        _mail_code(user.email, code, 'login code')
    except OSError as error:
        forget_code('admin-login', str(user.pk))
        log.exception('Login email not sent')
        raise CodeError('We couldn’t send the email. Please try again.', 502) from error


def _page(request, step, form, status=200, **extra):
    return render(request, 'panel/login.html', {'step': step, 'wait': wait_seconds(), 'form': form, 'test_mode': not settings.EMAIL_HOST_NAME, 'notice': request.session.pop('admin-message', ''), **extra}, status=status)


def _next(request):
    url = request.session.pop('admin-next', '')
    return url if url_has_allowed_host_and_scheme(url, {request.get_host()}, request.is_secure()) else 'panel:dashboard'


@never_cache
@sensitive_post_parameters()
def login_page(request):
    if request.user.is_authenticated and request.user.is_staff:
        return redirect('panel:dashboard')
    form = PasswordForm(request.POST or None, initial={'email': request.session.get('admin-email', '')})
    if request.method == 'GET' and request.GET.get('next'):
        request.session['admin-next'] = request.GET['next'][:500]
    if form.is_valid():
        email, ip = form.cleaned_data['email'].lower(), client_ip(request)
        keys = [(f'admin-fail:{email}:{ip}', 8), (f'admin-fail-ip:{ip}', 40)]
        try:
            for key, most in keys:
                check_limit(key, most)
            user = authenticate(request, username=email, password=form.cleaned_data['password'])
            if not user or not user.is_staff:
                for key, _ in keys:
                    count_event(key)
                raise CodeError('That email or password isn’t right.')
            _send_login_code(request, user)
        except CodeError as error:
            form.add_error(None, error.message)
            return _page(request, 'password', form, error.status)
        request.session['admin-pending'], request.session['admin-email'] = user.pk, email
        return redirect('panel:login-code')
    no_owner = settings.DEBUG and not User.objects.filter(is_superuser=True).exists()
    return _page(request, 'password', form, 400 if form.errors else 200, no_owner=no_owner)


@never_cache
def login_code(request):
    user = User.objects.filter(pk=request.session.get('admin-pending'), is_staff=True, is_active=True).first()
    if not user:
        return redirect('panel:login')
    form, message = CodeForm(request.POST or None), ''
    try:
        if 'resend' in request.POST:
            form = CodeForm()
            _send_login_code(request, user)
            message = 'We’ve sent a new code.'
        elif form.is_valid():
            check_code('admin-login', str(user.pk), form.cleaned_data['code'])
            target = _next(request)
            del request.session['admin-pending']
            login(request, user, backend=settings.AUTHENTICATION_BACKENDS[0])  # also makes a new session id
            return redirect(target)
    except CodeError as error:
        form = CodeForm(request.POST)
        form.is_valid()
        form.errors.pop('code', None)
        form.add_error(None, error.message)
    return _page(request, 'code', form, 400 if form.errors else 200, email=user.email, message=message)


def _mail_reset_code(email, code):
    try:
        _mail_code(email, code, 'password code')
    except OSError:
        log.exception('Password email not sent')


def _start_reset(request, email):
    code = create_code('admin-reset', email, client_ip(request))
    # The answer is the same whether or not the email belongs to the team.
    if User.objects.filter(email=email, is_staff=True, is_active=True).exists():
        threading.Thread(target=_mail_reset_code, args=[email, code], daemon=True).start()


@never_cache
def forgot(request):
    form = ForgotForm(request.POST or None, initial={'email': request.session.get('admin-email', '')})
    if form.is_valid():
        email = form.cleaned_data['email'].lower()
        try:
            _start_reset(request, email)
        except CodeError as error:
            form.add_error(None, error.message)
            return _page(request, 'forgot', form, error.status)
        request.session['admin-reset'] = request.session['admin-email'] = email
        return redirect('panel:reset')
    return _page(request, 'forgot', form, 400 if form.errors else 200)


@never_cache
@sensitive_post_parameters()
def reset(request):
    email = request.session.get('admin-reset')
    if not email:
        return redirect('panel:forgot')
    form, message = ResetForm(request.POST or None), ''
    try:
        if 'resend' in request.POST:
            form = ResetForm()
            _start_reset(request, email)
            message = 'If the email belongs to the team, we’ve sent a new code.'
        elif form.is_valid():
            user = User.objects.filter(email=email, is_staff=True, is_active=True).first()
            password = form.cleaned_data['password']
            validate_password(password, user)
            check_code('admin-reset', email, form.cleaned_data['code'])
            if not user:
                raise CodeError('This code has expired. Please ask for a new one.')
            user.set_password(password)  # this also logs out their other sessions
            user.save(update_fields=['password'])
            del request.session['admin-reset']
            request.session['admin-message'] = 'Your password is changed. Log in with the new one.'
            return redirect('panel:login')
    except ValidationError as error:
        form.add_error('password', error)
    except CodeError as error:
        if 'resend' in request.POST:
            form = ResetForm(request.POST)
            form.is_valid()
            form.errors.clear()
        form.add_error(None, error.message)
    return _page(request, 'reset', form, 400 if form.errors else 200, email=email, message=message)


@require_POST
def log_out(request):
    logout(request)
    return redirect('panel:login')
