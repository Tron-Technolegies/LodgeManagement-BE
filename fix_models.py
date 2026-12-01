import pathlib
import re

p = pathlib.Path('d:/Tron-Projects/LodgeManagementSoftware/backend/App/models.py')
text = p.read_text('utf-8')

# The broken part looks exactly like:
broken = """    status = models.CharField(

class Payment(models.Model):"""

fixed = """    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='PRE_BOOKED'
    )
    assisted_by = models.CharField(max_length=100,blank=True,null=True)
    incharge_staff = models.CharField(max_length=100,blank=True,null=True)
    rooms = models.ManyToManyField(
        Room,
        related_name='multi_bookings',
        blank=True
    )
    is_complimentary = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.booking_id


class Payment(models.Model):"""

text = text.replace(broken, fixed)
p.write_text(text, 'utf-8')
