from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('hospiportal', '0015_merge_20261122_1855'),
    ]

    operations = [
        migrations.AddField(
            model_name='roomallotmentmember',
            name='is_manual',
            field=models.BooleanField(default=False, verbose_name='Manually Allotted'),
        ),
    ]
