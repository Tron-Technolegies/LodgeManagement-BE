import pathlib

models_code = """from django.db import models

class RoomCategory(models.Model):
    CATEGORY_CHOICES = (
        ('AC', 'AC'),
        ('NON_AC', 'Non AC'),
    )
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
    room_number = models.CharField(max_length=20, unique=True)
    category = models.ForeignKey(RoomCategory, on_delete=models.CASCADE)
    floor = models.CharField(max_length=50)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='AVAILABLE')

    def __str__(self):
        return self.room_number


class Guest(models.Model):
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

    booking_id = models.CharField(max_length=20, unique=True)
    guest = models.ForeignKey(Guest, on_delete=models.CASCADE)
    room = models.ForeignKey(Room, on_delete=models.CASCADE, null=True, blank=True)
    rooms = models.ManyToManyField(Room, related_name='multi_bookings', blank=True)
    
    check_in = models.DateTimeField(blank=True, null=True)
    expected_check_out = models.DateTimeField(blank=True, null=True)
    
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

    def __str__(self):
        return self.booking_id


class Payment(models.Model):
    PAYMENT_METHODS = (
        ('CASH', 'Cash'),
        ('UPI', 'UPI'),
        ('CARD', 'Card'),
        ('BANK', 'Bank'),
    )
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
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    payment_method = models.CharField(max_length=20, choices=PAYMENT_METHODS, default='CASH')
    purpose = models.TextField()
    authorized_by = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)


class Settings(models.Model):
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
        return "System Settings"


class InventoryItem(models.Model):
    name = models.CharField(max_length=100, unique=True)
    quantity = models.IntegerField(default=0)
    laundry_quantity = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class MaintenanceLog(models.Model):
    room = models.ForeignKey(Room, on_delete=models.CASCADE)
    inventory_item = models.ForeignKey(InventoryItem, on_delete=models.CASCADE)
    quantity_used = models.IntegerField(default=1)
    date = models.DateTimeField(auto_now_add=True)
"""

p = pathlib.Path('d:/Tron-Projects/LodgeManagementSoftware/backend/App/models.py')
p.write_text(models_code, 'utf-8')
