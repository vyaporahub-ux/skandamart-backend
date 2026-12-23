from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [('notifications', '0001_initial')]
    operations = [migrations.RenameField('whatsappmessage', 'meta_id', 'provider_id')]
