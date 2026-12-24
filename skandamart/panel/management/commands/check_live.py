"""Says what still has to be done before customers can use the shop."""
from urllib.parse import urlsplit

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from catalog.models import Product, ShopSettings


class Command(BaseCommand):
    help = 'Checks that this server is ready for customers, and says how to fix what isn’t. It never shows a secret.'

    def handle(self, **options):
        shop, site = ShopSettings.load(), urlsplit(settings.SITE_URL)
        executor = MigrationExecutor(connection)
        missing = [name for name, value in (
            ('business name', shop.legal_name), ('address', shop.business_address), ('PIN code', shop.business_pincode), ('customer care number', shop.business_phone),
            ('customer care email', shop.business_email), ('customer care hours', shop.support_hours), ('city for disputes', shop.court_city),
            ('grievance officer', shop.officer_name), ('grievance officer’s email', shop.officer_email),
        ) if not value]
        must = [
            (not settings.DEBUG, 'DEBUG is off', 'Set DEBUG=False in .env. Until then, error pages show your code and login attempts have no limit.'),
            (settings.RATE_LIMITS or settings.DEBUG, 'Login attempts are limited once DEBUG is off', 'Remove RATE_LIMITS=False from .env.'),
            (len(settings.SECRET_KEY) >= 40 and 'insecure' not in settings.SECRET_KEY, 'SECRET_KEY is long enough', 'Make a new one: python -c "import secrets; print(secrets.token_urlsafe(50))"'),
            (bool(settings.ALLOWED_HOSTS) and '*' not in settings.ALLOWED_HOSTS, 'ALLOWED_HOSTS names your domain', 'Set ALLOWED_HOSTS=api.skandamart.store in .env.'),
            (site.scheme == 'https', 'SITE_URL is your live website', 'Set SITE_URL=https://skandamart.store in .env.'),
            (settings.WHATSAPP_LIVE and bool(settings.WHATSAPP['TEMPLATES']['login_code']), 'WhatsApp sends login codes', 'Fill in FAST2SMS_API_KEY, WHATSAPP_PHONE_NUMBER_ID and WHATSAPP_TEMPLATE_OTP.'),
            (bool(settings.EMAIL_HOST_NAME), 'Email sends admin login codes', 'Fill in the EMAIL values.'),
            (shop.cod_enabled or shop.online_enabled, 'A way to pay is turned on', 'Turn one on in the admin panel, under Settings.'),
            (not shop.online_enabled or settings.RAZORPAY_KEY_ID.startswith('rzp_live_'), 'Online payment uses live keys', 'Your Razorpay keys are test keys or missing, so no real money moves. Put the live ones in .env.'),
            (not shop.online_enabled or bool(settings.RAZORPAY_WEBHOOK_SECRET), 'Razorpay can confirm payments', 'Add the webhook in Razorpay and its secret as RAZORPAY_WEBHOOK_SECRET. Without it, an order stays unpaid when a customer closes the page too early.'),
            (Product.objects.filter(is_active=True, stock__gt=0).exists(), 'Products are on sale', 'Add products in the admin panel.'),
            (not missing, 'Business details are filled in', f'Add these in the admin panel, under Settings: {", ".join(missing)}.'),
            (not executor.migration_plan(executor.loader.graph.leaf_nodes()), 'The database is up to date', 'Run: python manage.py migrate'),
        ]
        good = [
            (not settings.REVIEW_PHONE, 'The test login for reviewers is off', 'The test login for reviewers is on. After Google Play and Razorpay have approved the shop, remove REVIEW_PHONE and REVIEW_CODE from .env.'),
            (settings.TRUST_PROXY, 'TRUST_PROXY is on', 'If nginx or Cloudflare stands in front of Django, set TRUST_PROXY=True. Otherwise all visitors share one login limit, and pages may redirect forever once DEBUG is off.'),
            (bool(settings.R2_BUCKET), 'Pictures are kept in Cloudflare R2', 'Fill in the R2 values, or back up the media folder.'),
            (bool(settings.FIREBASE_CREDENTIALS), 'App notifications are sent', 'Set FIREBASE_CREDENTIALS, then run: python manage.py check_firebase'),
            (connection.vendor != 'sqlite', 'The database is MySQL or PostgreSQL', 'SQLite is only for your own computer.'),
            (bool(settings.REDIS_URL), 'Redis is connected', 'Set REDIS_URL if you run more than one chat process. One is enough to start.'),
        ]
        failed = 0
        for title, rows in (('Must be done', must), ('Good to have', good)):
            self.stdout.write(f'\n{title}')
            for ok, name, fix in rows:
                failed += not ok and rows is must
                self.stdout.write(f'  {self.style.SUCCESS("OK  ") if ok else self.style.ERROR("TO DO") if rows is must else self.style.WARNING("LATER")} {name if ok else fix}')
        self.stdout.write(self.style.SUCCESS('\nReady for customers.') if not failed else self.style.ERROR(f'\nNot ready yet: {failed} to do.'))
