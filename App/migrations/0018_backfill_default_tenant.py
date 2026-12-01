from django.db import migrations


def backfill_default_tenant(apps, schema_editor):
    Tenant = apps.get_model('App', 'Tenant')
    Settings = apps.get_model('App', 'Settings')
    RoomCategory = apps.get_model('App', 'RoomCategory')
    Room = apps.get_model('App', 'Room')
    Guest = apps.get_model('App', 'Guest')
    Booking = apps.get_model('App', 'Booking')
    Payment = apps.get_model('App', 'Payment')
    Withdrawal = apps.get_model('App', 'Withdrawal')
    InventoryItem = apps.get_model('App', 'InventoryItem')
    MaintenanceLog = apps.get_model('App', 'MaintenanceLog')
    OtherIncome = apps.get_model('App', 'OtherIncome')

    models_to_backfill = [
        RoomCategory,
        Room,
        Guest,
        Booking,
        Payment,
        Withdrawal,
        Settings,
        InventoryItem,
        MaintenanceLog,
        OtherIncome,
    ]

    has_existing_data = any(
        model.objects.filter(tenant__isnull=True).exists()
        for model in models_to_backfill
    )
    if not has_existing_data:
        return

    existing_settings = Settings.objects.filter(tenant__isnull=True).first()
    tenant_name = (existing_settings.company_name or '').strip() if existing_settings else ''
    if not tenant_name:
        tenant_name = 'Default Lodge'

    tenant, _ = Tenant.objects.get_or_create(
        slug='default-lodge',
        defaults={'name': tenant_name, 'is_active': True},
    )

    for model in models_to_backfill:
        model.objects.filter(tenant__isnull=True).update(tenant=tenant)


class Migration(migrations.Migration):

    dependencies = [
        ('App', '0017_add_tenant_models_and_fields'),
    ]

    operations = [
        migrations.RunPython(backfill_default_tenant, migrations.RunPython.noop),
    ]
