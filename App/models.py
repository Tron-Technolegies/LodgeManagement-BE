from django.db import models
from django.utils import timezone
from django.contrib.auth.models import User


class Tenant(models.Model):
    TRIAL_STATUS_CHOICES = (
        ('ACTIVE', 'Trial Active'),
        ('EXPIRED', 'Trial Expired'),
        ('CANCELLED', 'Trial Cancelled'),
        ('EXTENDED', 'Trial Extended'),
    )

    name = models.CharField(max_length=200)
    slug = models.SlugField(max_length=100, unique=True)
    is_active = models.BooleanField(default=True)
    owner_phone = models.CharField(max_length=30, blank=True, null=True)
    trial_status = models.CharField(max_length=20, choices=TRIAL_STATUS_CHOICES, default='ACTIVE')
    trial_started_at = models.DateTimeField(blank=True, null=True)
    trial_ends_at = models.DateTimeField(blank=True, null=True)
    trial_cancelled_at = models.DateTimeField(blank=True, null=True)
    trial_cancellation_reason = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class TrialHistory(models.Model):
    ACTION_CHOICES = (
        ('STARTED', 'Trial Started'),
        ('EXTENDED', 'Trial Extended'),
        ('CANCELLED', 'Trial Cancelled'),
    )

    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name='trial_history')
    action = models.CharField(max_length=20, choices=ACTION_CHOICES)
    days_added = models.IntegerField(blank=True, null=True)
    previous_ends_at = models.DateTimeField(blank=True, null=True)
    new_ends_at = models.DateTimeField(blank=True, null=True)
    performed_by = models.ForeignKey(User, on_delete=models.SET_NULL, blank=True, null=True)
    reason = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.tenant.name} - {self.action}"


class TenantUser(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='tenant_user')
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name='users')
    is_owner = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user.email or self.user.username} ({self.tenant.name})"


class RoomCategory(models.Model):
    CATEGORY_CHOICES = (
        ('AC', 'AC'),
        ('NON_AC', 'Non AC'),
    )
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE)
    name = models.CharField(max_length=100)
    category_type = models.CharField(max_length=20, choices=CATEGORY_CHOICES)
    capacity = models.IntegerField()
    price_per_day = models.DecimalField(max_digits=10, decimal_places=2)
    description = models.TextField(blank=True, null=True)

    def __str__(self):
        return self.name


class Room(models.Model):
    STATUS_CHOICES = (
        ('AVAILABLE', 'Available'),
        ('OCCUPIED', 'Occupied'),
        ('RESERVED', 'Reserved'),
        ('MAINTENANCE', 'Maintenance'),
    )
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE)
    room_number = models.CharField(max_length=20)
    category = models.ForeignKey(RoomCategory, on_delete=models.CASCADE)
    floor = models.CharField(max_length=50)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='AVAILABLE')

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'room_number'], name='unique_room_number_per_tenant')
        ]

    def __str__(self):
        return self.room_number


class Guest(models.Model):
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE)
    full_name = models.CharField(max_length=200)
    phone_number = models.CharField(max_length=20)
    address = models.TextField(blank=True, null=True)
    id_proof = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.full_name


class Booking(models.Model):
    STATUS_CHOICES = (
        ('PRE_BOOKED', 'Pre Booked'),
        ('CHECKED_IN', 'Checked In'),
        ('CHECKED_OUT', 'Checked Out'),
        ('CANCELLED', 'Cancelled'),
    )

    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE)
    booking_id = models.CharField(max_length=20)
    guest = models.ForeignKey(Guest, on_delete=models.CASCADE)
    room = models.ForeignKey(Room, on_delete=models.CASCADE, null=True, blank=True)
    rooms = models.ManyToManyField(Room, related_name='multi_bookings', blank=True)
    
    check_in = models.DateTimeField(blank=True, null=True)
    expected_check_out = models.DateTimeField(blank=True, null=True)
    actual_check_out = models.DateTimeField(blank=True, null=True)
    
    number_of_guests = models.IntegerField(default=1)
    
    tariff_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    advance_payment = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    total_paid = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    deposit_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    deduction_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='PRE_BOOKED')
    assisted_by = models.CharField(max_length=100, blank=True, null=True)
    incharge_staff = models.CharField(max_length=100, blank=True, null=True)
    
    is_complimentary = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'booking_id'], name='unique_booking_id_per_tenant')
        ]

    def __str__(self):
        return self.booking_id


class Payment(models.Model):
    PAYMENT_METHODS = (
        ('CASH', 'Cash'),
        ('UPI', 'UPI'),
        ('CARD', 'Card'),
        ('BANK', 'Bank'),
    )
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE)
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    payment_method = models.CharField(max_length=20, choices=PAYMENT_METHODS)
    note = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)


class Withdrawal(models.Model):
    PAYMENT_METHODS = (
        ('CASH', 'Cash'),
        ('UPI', 'UPI'),
        ('CARD', 'Card'),
        ('BANK', 'Bank'),
    )
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    payment_method = models.CharField(max_length=20, choices=PAYMENT_METHODS, default='CASH')
    purpose = models.TextField()
    authorized_by = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)


class Settings(models.Model):
    tenant = models.OneToOneField(Tenant, on_delete=models.CASCADE, related_name='settings')
    company_name = models.CharField(max_length=200, blank=True, null=True)
    company_address = models.TextField(blank=True, null=True)
    gst_number = models.CharField(max_length=50, blank=True, null=True)
    logo_base64 = models.TextField(blank=True, null=True)
    
    app_password = models.CharField(max_length=100, blank=True, null=True)
    is_password_enabled = models.BooleanField(default=False)

    delete_password = models.CharField(max_length=100, blank=True, null=True)
    is_delete_password_enabled = models.BooleanField(default=True)

    admin_password = models.CharField(max_length=100, blank=True, null=True)

    def __str__(self):
        return f"System Settings ({self.tenant.name})" if self.tenant else "System Settings"


class LaundryCategory(models.Model):
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE)
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'name'], name='unique_laundry_category_per_tenant')
        ]

    def __str__(self):
        return self.name


class InventoryItem(models.Model):
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE)
    category = models.ForeignKey(
        LaundryCategory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='items',
    )
    name = models.CharField(max_length=100)
    quantity = models.IntegerField(default=0)
    laundry_quantity = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'name'], name='unique_inventory_name_per_tenant')
        ]

    def __str__(self):
        return self.name


class MaintenanceLog(models.Model):
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE)
    room = models.ForeignKey(Room, on_delete=models.CASCADE)
    inventory_item = models.ForeignKey(InventoryItem, on_delete=models.CASCADE)
    quantity_used = models.IntegerField(default=1)
    date = models.DateTimeField(auto_now_add=True)

class OtherIncome(models.Model):
    PAYMENT_METHODS = (
        ('CASH', 'Cash'),
        ('UPI', 'UPI'),
        ('CARD', 'Card'),
        ('BANK', 'Bank'),
    )
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    payment_method = models.CharField(max_length=20, choices=PAYMENT_METHODS, default='CASH')
    source = models.TextField()
    received_by = models.CharField(max_length=100)
    created_at = models.DateTimeField(default=timezone.now)

