from django.core.management.base import BaseCommand

from orders.services import release_unpaid_orders


class Command(BaseCommand):
    help = 'Cancels online orders that were not paid in time and returns their stock. Run it every few minutes.'

    def handle(self, **options):
        self.stdout.write(f'Released {release_unpaid_orders()} orders.')
