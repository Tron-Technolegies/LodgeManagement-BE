# views.py

import json
import re
import uuid

from decimal import Decimal
from datetime import date, datetime, timedelta

from functools import wraps

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.models import User
from django.db.models import Sum, Q, Count
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from .models import *


# =========================================================
# TENANT & AUTH HELPERS
# =========================================================

def _get_trial_remaining_days(tenant):
    if not tenant.trial_ends_at:
        return None
    delta = tenant.trial_ends_at - timezone.now()
    if delta.total_seconds() <= 0:
        return 0
    return max(0, (delta.days + (1 if delta.seconds > 0 else 0)))


def _sync_and_check_tenant_trial(tenant):
    if tenant.trial_status == 'CANCELLED':
        return False, 'Your free trial has been cancelled. Please contact the platform administrator.'
    if tenant.trial_ends_at is not None and timezone.now() >= tenant.trial_ends_at:
        if tenant.trial_status in ('ACTIVE', 'EXTENDED'):
            tenant.trial_status = 'EXPIRED'
            tenant.save(update_fields=['trial_status'])
        return False, 'Your 7-day free trial has expired. Your data is safe — please contact the platform administrator to extend your trial.'
    return True, None


def _serialize_tenant_trial(tenant):
    allowed, msg = _sync_and_check_tenant_trial(tenant)
    return {
        'trial_status': tenant.trial_status,
        'trial_started_at': tenant.trial_started_at.isoformat() if tenant.trial_started_at else None,
        'trial_ends_at': tenant.trial_ends_at.isoformat() if tenant.trial_ends_at else None,
        'remaining_days': _get_trial_remaining_days(tenant),
        'trial_blocked': not allowed,
        'trial_message': msg,
    }


def tenant_required(view_func):
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return json_error('Authentication required', 401)
        tenant_user = TenantUser.objects.select_related('tenant').filter(user=request.user).first()
        if not tenant_user or not tenant_user.tenant.is_active:
            return json_error('No active lodge assigned to this account', 403)
        allowed, trial_msg = _sync_and_check_tenant_trial(tenant_user.tenant)
        if not allowed:
            return JsonResponse({
                'status': False,
                'message': trial_msg,
                'trial_blocked': True,
                'trial_status': tenant_user.tenant.trial_status,
            }, status=403)
        request.tenant = tenant_user.tenant
        return view_func(request, *args, **kwargs)
    return _wrapped


def main_admin_required(view_func):
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return json_error('Authentication required', 401)
        if not request.user.is_superuser:
            return json_error('Platform administrator access required', 403)
        return view_func(request, *args, **kwargs)
    return _wrapped


def get_tenant_settings(tenant):
    settings, _ = Settings.objects.get_or_create(tenant=tenant)
    return settings


# =========================================================
# AUTHENTICATION
# =========================================================

@csrf_exempt
def login_view(request):
    if request.method != 'POST':
        return json_error('Invalid request method', 405)

    data, err = read_json_body(request)
    if err:
        return json_error(err, 400)

    email = str((data or {}).get('email') or '').strip()
    password = str((data or {}).get('password') or '')

    if not email or not password:
        return json_error('Email and password are required', 400)

    matching_users = User.objects.filter(email__iexact=email).order_by('id')
    if not matching_users.exists():
        return json_error('Invalid email or password', 401)

    user = None
    for candidate in matching_users:
        auth_user = authenticate(request, username=candidate.username, password=password)
        if auth_user is not None and auth_user.is_active:
            user = auth_user
            break

    if user is None:
        return json_error('Invalid email or password', 401)

    if user.is_superuser:
        login(request, user)
        return json_success(
            'Login successful',
            {
                'user': {
                    'id': user.id,
                    'email': user.email,
                    'username': user.username,
                    'is_main_admin': True,
                },
                'tenant': None,
                'trial': None,
            },
        )

    tenant_user = TenantUser.objects.select_related('tenant').filter(user=user).first()
    if not tenant_user or not tenant_user.tenant.is_active:
        return json_error('No active lodge assigned to this account', 403)

    login(request, user)
    return json_success(
        'Login successful',
        {
            'user': {
                'id': user.id,
                'email': user.email,
                'username': user.username,
                'is_main_admin': False,
            },
            'tenant': {
                'id': tenant_user.tenant.id,
                'name': tenant_user.tenant.name,
                'slug': tenant_user.tenant.slug,
            },
            'trial': _serialize_tenant_trial(tenant_user.tenant),
        },
    )


@csrf_exempt
def logout_view(request):
    if request.method != 'POST':
        return json_error('Invalid request method', 405)

    logout(request)
    return json_success('Logged out')


def current_user_view(request):
    if request.method != 'GET':
        return json_error('Invalid request method', 405)

    if not request.user.is_authenticated:
        return json_error('Authentication required', 401)

    if request.user.is_superuser:
        return json_success(
            'Authenticated',
            {
                'user': {
                    'id': request.user.id,
                    'email': request.user.email,
                    'username': request.user.username,
                    'is_main_admin': True,
                },
                'tenant': None,
                'trial': None,
            },
        )

    tenant_user = TenantUser.objects.select_related('tenant').filter(user=request.user).first()
    if not tenant_user or not tenant_user.tenant.is_active:
        return json_error('No active lodge assigned to this account', 403)

    return json_success(
        'Authenticated',
        {
            'user': {
                'id': request.user.id,
                'email': request.user.email,
                'username': request.user.username,
                'is_main_admin': False,
            },
            'tenant': {
                'id': tenant_user.tenant.id,
                'name': tenant_user.tenant.name,
                'slug': tenant_user.tenant.slug,
            },
            'trial': _serialize_tenant_trial(tenant_user.tenant),
        },
    )


# =========================================================
# COMPANY SIGNUP
# =========================================================

@csrf_exempt
@transaction.atomic
def signup_view(request):

    if request.method != 'POST':
        return json_error('Invalid request method', 405)

    data, err = read_json_body(request)
    if err:
        return json_error(err, 400)

    company_name = str((data or {}).get('company_name') or '').strip()
    owner_name = str((data or {}).get('owner_name') or '').strip()
    email = str((data or {}).get('email') or '').strip().lower()
    phone = str((data or {}).get('phone') or '').strip()
    password = str((data or {}).get('password') or '')

    # --- Validation ---
    errors = []

    if not company_name:
        errors.append('Company name is required')
    elif len(company_name) > 200:
        errors.append('Company name must be 200 characters or fewer')

    if not owner_name:
        errors.append('Owner name is required')
    elif len(owner_name) > 150:
        errors.append('Owner name must be 150 characters or fewer')

    if not email:
        errors.append('Email is required')
    elif not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email):
        errors.append('Enter a valid email address')
    elif len(email) > 254:
        errors.append('Email must be 254 characters or fewer')

    if not phone:
        errors.append('Phone number is required')
    elif not re.match(r'^\+?[\d\s\-]{7,15}$', phone):
        errors.append('Enter a valid phone number')

    if not password:
        errors.append('Password is required')
    elif len(password) < 8:
        errors.append('Password must be at least 8 characters')
    elif len(password) > 128:
        errors.append('Password must be 128 characters or fewer')
    elif password.isdigit():
        errors.append('Password cannot be entirely numeric')

    if errors:
        return json_error('; '.join(errors), 400)

    # --- Uniqueness checks ---
    if User.objects.filter(email__iexact=email).exists():
        return json_error('An account with this email already exists', 409)

    # --- Generate unique tenant slug from company name ---
    base_slug = slugify(company_name) or 'lodge'
    slug = base_slug
    counter = 1
    while Tenant.objects.filter(slug=slug).exists():
        slug = f'{base_slug}-{counter}'
        counter += 1

    # --- Atomically create Tenant (with 7-day free trial), User, TenantUser ---
    now = timezone.now()
    trial_ends_at = now + timedelta(days=7)

    tenant = Tenant.objects.create(
        name=company_name,
        slug=slug,
        is_active=True,
        owner_phone=phone,
        trial_status='ACTIVE',
        trial_started_at=now,
        trial_ends_at=trial_ends_at,
    )

    # Use email as username (truncated to 150 chars if needed)
    username = email[:150]
    user = User.objects.create_user(
        username=username,
        email=email,
        password=password,
        first_name=owner_name[:150],
    )

    TenantUser.objects.create(
        user=user,
        tenant=tenant,
        is_owner=True,
    )

    TrialHistory.objects.create(
        tenant=tenant,
        action='STARTED',
        days_added=7,
        new_ends_at=trial_ends_at,
        performed_by=user,
    )

    # Pre-create default Settings record for the new tenant
    Settings.objects.get_or_create(
        tenant=tenant,
        defaults={'company_name': company_name},
    )

    # Auto-login the new owner
    login(request, user)

    return json_success(
        'Company registered successfully',
        {
            'user': {
                'id': user.id,
                'email': user.email,
                'username': user.username,
                'first_name': user.first_name,
                'is_main_admin': False,
            },
            'tenant': {
                'id': tenant.id,
                'name': tenant.name,
                'slug': tenant.slug,
            },
            'trial': _serialize_tenant_trial(tenant),
        },
        201,
    )


# =========================================================
# COMMON RESPONSES
# =========================================================

def read_json_body(request):
    """
    Returns (data, error_message). If error_message is not None, data is None.
    """
    raw = request.body
    if not raw:
        return {}, None
    try:
        return json.loads(raw), None
    except Exception:
        return None, "Invalid JSON body"

def json_success(message, data=None, status=200):

    return JsonResponse({
        'status': True,
        'message': message,
        'data': data
    }, status=status)


def json_error(message, status=400):

    return JsonResponse({
        'status': False,
        'message': message
    }, status=status)

def _iter_dates(start_date, end_date):
    cur = start_date
    while cur <= end_date:
        yield cur
        cur = cur + timedelta(days=1)


# =========================================================
# DASHBOARD
# =========================================================

@tenant_required
def dashboard(request):

    data = {

        'total_rooms': Room.objects.filter(tenant=request.tenant).count(),

        'available_rooms': Room.objects.filter(
            tenant=request.tenant,
            status='AVAILABLE'
        ).count(),

        'occupied_rooms': Room.objects.filter(
            tenant=request.tenant,
            status='OCCUPIED'
        ).count(),

        'reserved_rooms': Room.objects.filter(
            tenant=request.tenant,
            status='RESERVED'
        ).count(),

        'maintenance_rooms': Room.objects.filter(
            tenant=request.tenant,
            status='MAINTENANCE'
        ).count(),

        'today_income': Payment.objects.filter(
            tenant=request.tenant,
            created_at__date=timezone.localdate()
        ).aggregate(Sum('amount'))['amount__sum'] or 0,

        'today_bookings': Booking.objects.filter(
            tenant=request.tenant,
            check_in__date=timezone.localdate()
        ).count(),
    }

    return json_success(
        'Dashboard data fetched',
        data
    )


# =========================================================
# ROOM CATEGORY LIST
# =========================================================

@tenant_required
def room_categories(request):

    categories = RoomCategory.objects.filter(tenant=request.tenant)

    data = []

    for category in categories:

        data.append({

            'id': category.id,
            'name': category.name,
            'category_type': category.category_type,
            'capacity': category.capacity,
            'price_per_day': str(
                category.price_per_day
            ),
            'description': category.description
        })

    return json_success(
        'Categories fetched',
        data
    )


# =========================================================
# ADD ROOM CATEGORY
# =========================================================

@csrf_exempt
@tenant_required
def add_room_category(request):

    if request.method != 'POST':

        return json_error(
            'Invalid request method',
            405
        )

    try:

        data = json.loads(request.body)

        name = data.get('name')

        if not name:

            return json_error(
                'Category name required'
            )

        category = RoomCategory.objects.create(

            tenant=request.tenant,

            name=name,

            category_type=data.get(
                'category_type'
            ),

            capacity=data.get(
                'capacity'
            ),

            price_per_day=data.get(
                'price_per_day'
            ),

            description=data.get(
                'description'
            )
        )

        return json_success(
            'Room category added',
            {
                'id': category.id
            },
            201
        )

    except Exception as e:

        return json_error(str(e), 500)


# =========================================================
# EDIT ROOM CATEGORY
# =========================================================

@csrf_exempt
@tenant_required
def edit_room_category(request, id):

    if request.method != 'PUT':

        return json_error(
            'Invalid request method',
            405
        )

    try:

        category = RoomCategory.objects.get(
            id=id,
            tenant=request.tenant
        )

        data = json.loads(request.body)

        category.name = data.get('name')

        category.category_type = data.get(
            'category_type'
        )

        category.capacity = data.get(
            'capacity'
        )

        category.price_per_day = data.get(
            'price_per_day'
        )

        category.description = data.get(
            'description'
        )

        category.save()

        return json_success(
            'Room category updated'
        )

    except RoomCategory.DoesNotExist:

        return json_error(
            'Category not found',
            404
        )

    except Exception as e:

        return json_error(str(e), 500)


# =========================================================
# DELETE ROOM CATEGORY
# =========================================================

@csrf_exempt
@tenant_required
def delete_room_category(request, id):

    if request.method != 'DELETE':

        return json_error(
            'Invalid request method',
            405
        )

    try:

        category = RoomCategory.objects.get(
            id=id,
            tenant=request.tenant
        )

        category.delete()

        return json_success(
            'Room category deleted'
        )

    except RoomCategory.DoesNotExist:

        return json_error(
            'Category not found',
            404
        )


# =========================================================
# ROOM LIST
# =========================================================

@tenant_required
def rooms(request):
    check_in_str = request.GET.get('check_in')
    check_out_str = request.GET.get('check_out')
    
    category_id = request.GET.get('room_type') or request.GET.get('category')

    rooms = Room.objects.filter(tenant=request.tenant).select_related('category')
    if category_id:
        rooms = rooms.filter(category_id=category_id)

    if check_in_str and check_out_str:
        try:
            if 'T' in check_in_str:
                check_in = timezone.make_aware(datetime.fromisoformat(check_in_str.replace('Z', '')))
            else:
                check_in = timezone.make_aware(datetime.strptime(check_in_str, '%Y-%m-%d').replace(hour=14, minute=0, second=0))

            if 'T' in check_out_str:
                check_out = timezone.make_aware(datetime.fromisoformat(check_out_str.replace('Z', '')))
            else:
                check_out = timezone.make_aware(datetime.strptime(check_out_str, '%Y-%m-%d').replace(hour=11, minute=0, second=0))

            overlapping_room_ids = Booking.objects.filter(
                tenant=request.tenant,
                status__in=['PRE_BOOKED', 'CHECKED_IN']
            ).filter(
                Q(check_in__lt=check_out)
                & Q(expected_check_out__gt=check_in)
            ).values_list('rooms__id', flat=True)

            legacy_overlapping = Booking.objects.filter(
                tenant=request.tenant,
                status__in=['PRE_BOOKED', 'CHECKED_IN']
            ).filter(
                Q(check_in__lt=check_out)
                & Q(expected_check_out__gt=check_in)
            ).values_list('room__id', flat=True)

            overlapping_ids = set(list(filter(None, overlapping_room_ids)) + list(filter(None, legacy_overlapping)))
            rooms = rooms.exclude(id__in=overlapping_ids).exclude(status='MAINTENANCE')
        except Exception:
            pass

    data = []

    for room in rooms:
        current_status = room.status

        data.append({
            'id': room.id,
            'room_number': room.room_number,
            'category': {
                'id': room.category_id,
                'name': room.category.name,
                'category_type': room.category.category_type,
                'price_per_day': str(room.category.price_per_day),
                'capacity': room.category.capacity,
            },
            'floor': room.floor,
            'status': current_status
        })

    return json_success(
        'Rooms fetched',
        data
    )


# =========================================================
# ADD ROOM
# =========================================================

@csrf_exempt
@tenant_required
def add_room(request):

    if request.method != 'POST':

        return json_error(
            'Invalid request method',
            405
        )

    try:

        data = json.loads(request.body)

        existing_room = Room.objects.filter(
            tenant=request.tenant,
            room_number=data.get(
                'room_number'
            )
        ).exists()

        if existing_room:

            return json_error(
                'Room already exists'
            )

        if not RoomCategory.objects.filter(tenant=request.tenant).exists():
            return json_error(
                'No room categories found. Please create a room category first.',
                400
            )

        category = RoomCategory.objects.get(
            id=data.get('category'),
            tenant=request.tenant
        )

        room = Room.objects.create(

            tenant=request.tenant,

            room_number=data.get(
                'room_number'
            ),

            category=category,

            floor=data.get('floor'),

            # base_price=data.get(
            #     'base_price'
            # ),

            status=data.get('status')
        )

        return json_success(
            'Room added',    
            {
                'id': room.id
            },
            201
        )

    except RoomCategory.DoesNotExist:

        return json_error(
            'Category not found',
            404
        )

    except Exception as e:

        return json_error(str(e), 500)


# =========================================================
# EDIT ROOM
# =========================================================

@csrf_exempt
@tenant_required
def edit_room(request, id):

    if request.method != 'PUT':

        return json_error(
            'Invalid request method',
            405
        )

    try:

        room = Room.objects.get(id=id, tenant=request.tenant)

        data = json.loads(request.body)

        if not RoomCategory.objects.filter(tenant=request.tenant).exists():
            return json_error(
                'No room categories found. Please create a room category first.',
                400
            )

        category = RoomCategory.objects.get(
            id=data.get('category'),
            tenant=request.tenant
        )

        room.room_number = data.get(
            'room_number'
        )

        room.category = category

        room.floor = data.get('floor')

        # room.base_price = data.get(
        #     'base_price'
        # )

        room.status = data.get('status')

        room.save()

        return json_success(
            'Room updated'
        )

    except (Room.DoesNotExist, RoomCategory.DoesNotExist):

        return json_error(
            'Room not found',
            404
        )

    except Exception as e:

        return json_error(str(e), 500)


# =========================================================
# DELETE ROOM
# =========================================================

@csrf_exempt
@tenant_required
def delete_room(request, id):

    if request.method != 'DELETE':

        return json_error(
            'Invalid request method',
            405
        )

    try:

        room = Room.objects.get(id=id, tenant=request.tenant)

        room.delete()

        return json_success(
            'Room deleted'
        )

    except Room.DoesNotExist:

        return json_error(
            'Room not found',
            404
        )


# =========================================================
# INSTANT BOOKING
# =========================================================

@csrf_exempt
@tenant_required
@transaction.atomic
def instant_booking(request):

    if request.method != 'POST':

        return json_error(
            'Invalid request method',
            405
        )

    try:

        data, err = read_json_body(request)
        if err:
            return json_error(err, 400)

        if not Room.objects.filter(tenant=request.tenant).exists():
            return json_error(
                'No rooms are available. Please create room categories and add rooms before creating a booking.',
                400
            )

        room_ids = data.get('rooms')
        if not room_ids:
            room_ids = [data.get('room')]

        selected_rooms = Room.objects.filter(id__in=room_ids, tenant=request.tenant)
        if not selected_rooms.exists():
            if not Room.objects.filter(tenant=request.tenant, status='AVAILABLE').exists():
                return json_error('No available rooms at the moment.', 400)
            return json_error('No valid rooms selected')

        if selected_rooms.filter(status='MAINTENANCE').exists():
            return json_error(
                'Selected room is currently in maintenance and cannot be booked until housekeeping is completed.',
                400
            )

        if selected_rooms.filter(status='OCCUPIED').exists():
            return json_error('No available rooms at the moment.', 400)

        phone = data.get('phone')

        if len(phone) < 10:

            return json_error(
                'Invalid phone number'
            )

        is_complimentary = bool(data.get('is_complimentary', False))
        
        if is_complimentary:
            advance_payment = Decimal(0)
            deposit_amount = Decimal(0)
            tariff_amount = Decimal(0)
        else:
            advance_payment = Decimal(data.get('advance_payment', 0))
            deposit_amount = Decimal(data.get('deposit_amount', 0))
            tariff_amount = data.get('tariff_amount')

        advance_method = _normalize_payment_method(data.get('advance_payment_method') or data.get('payment_method'))

        if advance_payment < 0 or deposit_amount < 0:

            return json_error(
                'Invalid payment amount'
            )

        payment_date_str = data.get('payment_date')
        if payment_date_str:
            try:
                p_date = datetime.strptime(payment_date_str, '%Y-%m-%d').date()
                check_in = timezone.make_aware(datetime.combine(p_date, datetime.now().replace(hour=12, minute=0, second=0).time()))
            except:
                check_in = timezone.now()
        else:
            check_in = timezone.now()
        expected_check_out = data.get('check_out') or data.get('expected_check_out')

        overlap = Booking.objects.filter(
            tenant=request.tenant,
            status__in=['PRE_BOOKED', 'CHECKED_IN']
        ).filter(
            Q(room__in=selected_rooms) | Q(rooms__in=selected_rooms)
        ).filter(
            Q(check_in__lt=expected_check_out)
            & Q(expected_check_out__gt=check_in)
        ).exists()

        if overlap:
            return json_error('One or more of the selected rooms are already booked for these dates')

        guest = Guest.objects.create(

            tenant=request.tenant,

            full_name=data.get(
                'guest_name'
            ),

            phone_number=phone,

            address=data.get(
                'address'
            ),

            id_proof=data.get('id_proof') or ''
        )

        booking = Booking.objects.create(

            tenant=request.tenant,

            booking_id=str(uuid.uuid4())[:8],

            guest=guest,

            room=selected_rooms.first(),

            check_in=check_in,

            expected_check_out=expected_check_out,

            number_of_guests=data.get(
                'number_of_guests'
            ) or 1,

            tariff_amount=tariff_amount,

            advance_payment=advance_payment,
            is_complimentary=is_complimentary,

            deposit_amount=deposit_amount,

            total_paid=advance_payment,

            status='CHECKED_IN',
            assisted_by=data.get('assisted_by'),
            incharge_staff=data.get('incharge_staff')
        )

        booking.rooms.set(selected_rooms)

        for room in selected_rooms:
            room.status = 'OCCUPIED'
            room.save()

        if advance_payment > 0:

            pmt = Payment.objects.create(
                tenant=request.tenant,
                booking=booking,
                amount=advance_payment,
                payment_method=advance_method,
                note='Advance Payment'
            )
            payment_date_str = data.get('payment_date')
            if payment_date_str:
                try:
                    p_date = datetime.strptime(payment_date_str, '%Y-%m-%d').date()
                    p_dt = timezone.make_aware(datetime.combine(p_date, datetime.now().replace(hour=12, minute=0, second=0).time()))
                    Payment.objects.filter(id=pmt.id, tenant=request.tenant).update(created_at=p_dt)
                except Exception:
                    pass

        return json_success(
            'Booking successful',
            {
                'booking_id': booking.id
            },
            201
        )

    except Exception as e:

        return json_error(str(e), 500)


# =========================================================
# PRE BOOKING
# =========================================================

@csrf_exempt
@tenant_required
@transaction.atomic
def pre_booking(request):

    if request.method != 'POST':

        return json_error(
            'Invalid request method',
            405
        )

    try:

        data, err = read_json_body(request)
        if err:
            return json_error(err, 400)

        if not Room.objects.filter(tenant=request.tenant).exists():
            return json_error(
                'No rooms are available. Please create room categories and add rooms before creating a booking.',
                400
            )

        room_ids = data.get('rooms')
        if not room_ids:
            room_ids = [data.get('room')]

        selected_rooms = Room.objects.filter(id__in=room_ids, tenant=request.tenant)
        if not selected_rooms.exists():
            if not Room.objects.filter(tenant=request.tenant, status='AVAILABLE').exists():
                return json_error('No available rooms at the moment.', 400)
            return json_error('No valid rooms selected')

        if selected_rooms.filter(status='MAINTENANCE').exists():
            return json_error(
                'Selected room is currently in maintenance and cannot be booked until housekeeping is completed.',
                400
            )

        new_checkin = data.get(
            'check_in'
        )

        new_checkout = data.get(
            'check_out'
        )

        is_complimentary = bool(data.get('is_complimentary', False))
        
        if is_complimentary:
            advance_payment = Decimal(0)
            deposit_amount = Decimal(0)
            tariff_amount = Decimal(0)
        else:
            advance_payment = Decimal(data.get('advance_payment', 0))
            deposit_amount = Decimal(data.get('deposit_amount', 0))
            tariff_amount = data.get('tariff_amount')

        advance_method = _normalize_payment_method(data.get('advance_payment_method') or data.get('payment_method'))

        overlap = Booking.objects.filter(
            tenant=request.tenant,
            status__in=['PRE_BOOKED', 'CHECKED_IN']
        ).filter(
            Q(room__in=selected_rooms) | Q(rooms__in=selected_rooms)
        ).filter(
            Q(check_in__lt=new_checkout)
            & Q(expected_check_out__gt=new_checkin)
        ).exists()

        if overlap:
            return json_error('One or more of the selected rooms are already booked for these dates')

        guest = Guest.objects.create(

            tenant=request.tenant,

            full_name=data.get(
                'guest_name'
            ),

            phone_number=data.get(
                'phone'
            ),

            address=data.get(
                'address'
            ),

            id_proof=data.get('id_proof') or ''
        )

        booking = Booking.objects.create(

            tenant=request.tenant,

            booking_id=str(uuid.uuid4())[:8],

            guest=guest,

            room=selected_rooms.first(),

            check_in=new_checkin,

            expected_check_out=new_checkout,

            number_of_guests=data.get(
                'number_of_guests'
            ) or 1,

            tariff_amount=tariff_amount,

            advance_payment=advance_payment,
            is_complimentary=is_complimentary,

            deposit_amount=deposit_amount,

            total_paid=advance_payment,

            status='PRE_BOOKED',
            assisted_by=data.get('assisted_by'),
            incharge_staff=data.get('incharge_staff')
        )

        if advance_payment > 0:

            pmt = Payment.objects.create(
                tenant=request.tenant,
                booking=booking,
                amount=advance_payment,
                payment_method=advance_method,
                note='Advance Payment'
            )
            payment_date_str = data.get('payment_date')
            if payment_date_str:
                try:
                    p_date = datetime.strptime(payment_date_str, '%Y-%m-%d').date()
                    p_dt = timezone.make_aware(datetime.combine(p_date, datetime.now().replace(hour=12, minute=0, second=0).time()))
                    Payment.objects.filter(id=pmt.id, tenant=request.tenant).update(created_at=p_dt)
                except Exception:
                    pass

        booking.rooms.set(selected_rooms)

        for room in selected_rooms:
            room.status = 'RESERVED'
            room.save()

        return json_success(
            'Pre booking successful',
            {
                'booking_id': booking.id
            },
            201
        )

    except Exception as e:

        return json_error(str(e), 500)


# =========================================================
# BOOKINGS LIST (for frontend list/table)
# =========================================================

def _booking_status_front(status):
    s = (status or '').upper()
    if s == 'PRE_BOOKED':
        return 'confirmed'
    if s == 'CHECKED_IN':
        return 'checked_in'
    if s == 'CHECKED_OUT':
        return 'checked_out'
    return (status or 'pending').lower()


def _booking_to_dict(b):
    rooms_list = list(b.rooms.select_related('category').all())
    if not rooms_list and b.room:
        rooms_list = [b.room]
    
    primary_room = rooms_list[0] if rooms_list else b.room
    category = getattr(primary_room, 'category', None) if primary_room else None
    payments_list = list(b.payment_set.all())
    payments_total = sum((p.amount or Decimal('0')) for p in payments_list)
    # Net charges should include any deductions/extra charges added at checkout.
    net_amount = (b.tariff_amount or 0) + (b.deduction_amount or 0)
    amount_paid = payments_total if payments_list else (b.total_paid or 0)
    amount_due = (net_amount or 0) - (amount_paid or 0)
    if amount_due < 0:
        amount_due = 0

    adv_payment = next((p for p in payments_list if p.note == 'Advance Payment'), None)
    if not adv_payment and payments_list:
        adv_payment = payments_list[-1]
    advance_payment_method = adv_payment.payment_method if adv_payment else 'CASH'

    serialized_rooms = []
    for r in rooms_list:
        if r:
            rcat = getattr(r, 'category', None)
            serialized_rooms.append({
                'id': r.id,
                'room_number': r.room_number,
                'status': r.status,
                'room_type': {'id': rcat.id, 'name': rcat.name} if rcat else None,
            })

    return {
        'id': b.id,
        'booking_id': b.booking_id,
        'status': _booking_status_front(b.status),
        'check_in_date': timezone.localtime(b.check_in).date().isoformat() if b.check_in else None,
        'check_out_date': timezone.localtime(b.expected_check_out).date().isoformat() if b.expected_check_out else None,
        'check_in_at': b.check_in.isoformat() if b.check_in else None,
        'expected_check_out_at': b.expected_check_out.isoformat() if b.expected_check_out else None,
        'check_out_at': b.actual_check_out.isoformat() if b.actual_check_out else None,
        'tariff_amount': str(b.tariff_amount or 0),
        'advance_payment': str(b.advance_payment or 0),
        'total_amount': str(net_amount or 0),
        'net_amount': str(net_amount or 0),
        'amount_paid': str(amount_paid or 0),
        'amount_due': str(amount_due or 0),
        'deduction_amount': str(b.deduction_amount or 0),
        'guest': {
            'full_name': getattr(b.guest, 'full_name', ''),
            'phone': getattr(b.guest, 'phone_number', ''),
            'address': getattr(b.guest, 'address', '') or '',
            'id_proof': getattr(b.guest, 'id_proof', '') or '',
        },
        'advance_payment_method': advance_payment_method,
        'room': {
            'id': primary_room.id if primary_room else None,
            'room_number': primary_room.room_number if primary_room else '',
            'room_type': {'id': category.id, 'name': category.name} if category else None,
        },
        'rooms': serialized_rooms,
        'incharge_staff': b.incharge_staff or '',
        'number_of_guests': b.number_of_guests,
    }



@tenant_required
def bookings(request):
    if request.method != 'GET':
        return json_error('Invalid request method', 405)

    qs = Booking.objects.filter(tenant=request.tenant).select_related('guest', 'room', 'room__category').prefetch_related('rooms', 'rooms__category', 'payment_set').order_by('-created_at')

    status_filter = request.GET.get('status')
    search = request.GET.get('search')

    if status_filter:
        sf = status_filter.lower()
        if sf in ['confirmed', 'reserved', 'pre_booked']:
            qs = qs.filter(status='PRE_BOOKED')
        elif sf in ['checked_in', 'in_house']:
            qs = qs.filter(status='CHECKED_IN')
        elif sf in ['checked_out', 'past']:
            qs = qs.filter(status='CHECKED_OUT')

    if search:
        s = search.strip()
        qs = qs.filter(
            Q(guest__full_name__icontains=s)
            | Q(guest__phone_number__icontains=s)
            | Q(room__room_number__icontains=s)
            | Q(room__category__name__icontains=s)
            | Q(rooms__room_number__icontains=s)
            | Q(rooms__category__name__icontains=s)
        ).distinct()

    check_in_from = request.GET.get('check_in_from')
    check_in_to = request.GET.get('check_in_to')
    if check_in_from and check_in_to:
        try:
            from_dt = timezone.make_aware(datetime.strptime(check_in_from, '%Y-%m-%d'))
            to_dt = timezone.make_aware(datetime.strptime(check_in_to, '%Y-%m-%d').replace(hour=23, minute=59, second=59))
            qs = qs.filter(check_in__range=[from_dt, to_dt])
        except Exception:
            pass

    items = list(qs[:500])
    return json_success('Bookings fetched', [_booking_to_dict(b) for b in items])


# =========================================================
# CHECK IN
# =========================================================

@csrf_exempt
@tenant_required
def check_in_guest(request, id):

    if request.method != 'POST':

        return json_error(
            'Invalid request method',
            405
        )

    try:

        booking = Booking.objects.get(id=id, tenant=request.tenant)

        # Prevent repeated checkin
        if booking.status == 'CHECKED_IN':

            return json_error(
                'Guest already checked in'
            )

        # Prevent checkin after checkout
        if booking.status == 'CHECKED_OUT':

            return json_error(
                'Guest already checked out'
            )

        data = json.loads(request.body) if request.body else {}
        target_room_ids = data.get('rooms')

        rooms = list(booking.rooms.all())
        if not rooms and booking.room:
            rooms = [booking.room]

        rooms_to_checkin = []
        if target_room_ids:
            rooms_to_checkin = [r for r in rooms if r.id in target_room_ids]
        else:
            rooms_to_checkin = rooms

        if not rooms_to_checkin:
            return json_error('No valid rooms selected for check-in')

        for r in rooms_to_checkin:
            r.status = 'OCCUPIED'
            r.save()

        # Update booking status: if ANY room is occupied, it's CHECKED_IN
        if booking.status == 'PRE_BOOKED':
            from django.utils import timezone
            booking.status = 'CHECKED_IN'
            booking.check_in = timezone.now()
            booking.save()

        primary_room = rooms[0] if rooms else booking.room

        return json_success(
            'Guest checked in',
            {
                'booking_id': booking.id,
                'booking_status': booking.status,
                'room_number': primary_room.room_number if primary_room else '',
                'room_status': primary_room.status if primary_room else '',
                'guest_name': booking.guest.full_name
            }
        )


    except Booking.DoesNotExist:

        return json_error(
            'Booking not found',
            404
        )


# =========================================================
# CHECK OUT
# =========================================================

@csrf_exempt
@tenant_required
def check_out_guest(request, id):

    if request.method != 'POST':

        return json_error(
            'Invalid request method',
            405
        )

    try:

        booking = Booking.objects.get(id=id, tenant=request.tenant)

        # ============================================
        # PREVENT REPEATED CHECKOUT
        # ============================================

        if booking.status == 'CHECKED_OUT':

            return json_error(
                'Guest already checked out'
            )

        # ============================================
        # PREVENT INVALID CHECKOUT
        # ============================================

        if booking.status == 'PRE_BOOKED':

            return json_error(
                'Guest not checked in yet'
            )

        # ============================================
        # HANDLE DEDUCTION AND DEPOSIT
        # ============================================

        data = json.loads(request.body) if request.body else {}
        deduction_amount = Decimal(data.get('deduction_amount', 0))

        if deduction_amount > 0:
            booking.deduction_amount = deduction_amount

        net_charges = (booking.tariff_amount or Decimal('0')) + deduction_amount
        paid = (booking.total_paid or Decimal('0'))
        
        balance = net_charges - paid

        pending_amount = Decimal('0')
        refund_amount = Decimal('0')

        if balance > 0:
            pending_amount = balance
        elif balance < 0:
            refund_amount = abs(balance)
            # Automatically refund the excess advance
            Payment.objects.create(
                tenant=request.tenant,
                booking=booking,
                amount=-refund_amount,
                payment_method='CASH',
                note='Refunded excess advance'
            )
            booking.total_paid -= refund_amount

        # ============================================
        # UPDATE BOOKING
        # ============================================

        booking.status = 'CHECKED_OUT'
        booking.actual_check_out = timezone.now()
        booking.save()

        # ============================================
        # UPDATE ROOMS
        # ============================================

        rooms = list(booking.rooms.all())
        if not rooms and booking.room:
            rooms = [booking.room]

        for r in rooms:
            r.status = 'MAINTENANCE'
            r.save()

        primary_room = rooms[0] if rooms else booking.room

        # ============================================
        # RESPONSE
        # ============================================

        return json_success(
            'Guest checked out',
            {
                'booking_id': booking.id,
                'booking_status': booking.status,
                'room_number': primary_room.room_number if primary_room else '',
                'room_status': primary_room.status if primary_room else '',
                'guest_name': booking.guest.full_name,
                'checked_out_at': booking.actual_check_out,
                'tariff_amount': str(booking.tariff_amount),
                'deduction_amount': str(booking.deduction_amount),
                'total_paid': str(booking.total_paid),
                'refund_amount': str(refund_amount),
                'pending_amount': str(pending_amount)
            }
        )

    except Booking.DoesNotExist:
        return json_error('Booking not found', 404)

# =========================================================
# CHANGE ROOM
# =========================================================

@csrf_exempt
@tenant_required
@transaction.atomic
def change_room(request, booking_id):

    if request.method != 'POST':
        return json_error('Invalid request method', 405)

    try:
        booking = Booking.objects.get(id=booking_id, tenant=request.tenant)
        data = json.loads(request.body)
        
        room_ids = data.get('rooms')
        if not room_ids:
            room_ids = [data.get('room')]
            
        new_rooms = Room.objects.select_related('category').filter(id__in=room_ids, tenant=request.tenant)
        if not new_rooms.exists():
            return json_error('No valid rooms selected')

        overlap = Booking.objects.filter(
            tenant=request.tenant,
            status__in=['PRE_BOOKED', 'CHECKED_IN']
        ).exclude(
            id=booking.id
        ).filter(
            Q(room__in=new_rooms) | Q(rooms__in=new_rooms)
        ).filter(
            Q(check_in__lt=booking.expected_check_out)
            & Q(expected_check_out__gt=booking.check_in)
        ).exists()

        if overlap:
            return json_error('One or more of the selected new rooms are already booked for these dates')

        old_rooms = list(booking.rooms.select_related('category').all())
        if not old_rooms and booking.room:
            # fallback to fetch category if needed
            old_rooms = [Room.objects.select_related('category').get(id=booking.room.id, tenant=request.tenant)]

        # Calculate tariff change before modifying the room
        if booking.check_in and booking.expected_check_out:
            ci_date = timezone.localtime(booking.check_in).date()
            co_date = timezone.localtime(booking.expected_check_out).date()
            total_nights = max(1, (co_date - ci_date).days)

            old_price = sum(r.category.price_per_day for r in old_rooms if r.category)
            new_price = sum(r.category.price_per_day for r in new_rooms if r.category)

            # Preserve any manual discounts or extra guest charges
            expected_old_total = old_price * total_nights
            manual_adjustment = (booking.tariff_amount or Decimal('0')) - expected_old_total

            if booking.status == 'PRE_BOOKED':
                booking.tariff_amount = (new_price * total_nights) + manual_adjustment
            elif booking.status == 'CHECKED_IN':
                today = timezone.localdate()
                nights_spent = max(0, (today - ci_date).days)
                # Cap nights spent at total_nights just in case
                nights_spent = min(nights_spent, total_nights)
                remaining_nights = total_nights - nights_spent

                booking.tariff_amount = (old_price * nights_spent) + (new_price * remaining_nights) + manual_adjustment

        booking.room = new_rooms.first()
        booking.rooms.set(new_rooms)
        booking.save()

        for r in old_rooms:
            r.status = 'AVAILABLE'
            r.save()

        new_status = 'OCCUPIED' if booking.status == 'CHECKED_IN' else 'RESERVED'
        for r in new_rooms:
            r.status = new_status
            r.save()

        return json_success(
            'Room changed successfully',
            _booking_to_dict(booking)
        )

    except Booking.DoesNotExist:
        return json_error('Booking not found', 404)
    except Exception as e:
        return json_error(str(e), 500)


# =========================================================
# PAYMENT
# =========================================================


@csrf_exempt
@tenant_required
def payment_view(request):

    if request.method == 'GET':

        booking_id = request.GET.get('booking') or request.GET.get('booking_id')
        payments = Payment.objects.filter(tenant=request.tenant).select_related('booking', 'booking__guest').order_by('-created_at')
        if booking_id:
            try:
                payments = payments.filter(booking_id=int(booking_id))
            except Exception:
                return json_error('Invalid booking id', 400)

        data = []

        for payment in payments:

            data.append({

                'id': payment.id,
                'booking': {
                    'id': payment.booking.id,
                    'booking_id': payment.booking.booking_id,
                    'guest_name': payment.booking.guest.full_name
                },
                'amount': str(payment.amount),
                'payment_method': payment.payment_method,
                'note': payment.note,
                'created_at': payment.created_at
            })

        return json_success(
            'Payments fetched',
            data
        )

    if request.method != 'POST':

        return json_error(
            'Invalid request method',
            405
        )

    try:

        data, err = read_json_body(request)
        if err:
            return json_error(err, 400)

        booking = Booking.objects.get(
            id=data.get('booking'),
            tenant=request.tenant
        )

        amount = Decimal(
            data.get('amount')
        )

        if amount <= 0:

            return json_error(
                'Invalid amount'
            )

        custom_date = data.get('date') or data.get('created_at')
        created_at_dt = None
        if custom_date:
            try:
                if 'T' in custom_date:
                    dt_naive = datetime.fromisoformat(custom_date.replace('Z', ''))
                    if timezone.is_naive(dt_naive):
                        created_at_dt = timezone.make_aware(dt_naive)
                    else:
                        created_at_dt = dt_naive
                else:
                    p_date = datetime.strptime(custom_date, '%Y-%m-%d').date()
                    created_at_dt = timezone.make_aware(datetime.combine(p_date, datetime.now().replace(hour=12, minute=0, second=0).time()))
            except Exception:
                pass

        create_kwargs = {
            'tenant': request.tenant,
            'booking': booking,
            'amount': amount,
            'payment_method': _normalize_payment_method(data.get('payment_method')),
            'note': data.get('note')
        }
        pmt = Payment.objects.create(**create_kwargs)
        if created_at_dt:
            Payment.objects.filter(id=pmt.id, tenant=request.tenant).update(created_at=created_at_dt)


        total_paid = Payment.objects.filter(
            tenant=request.tenant,
            booking=booking
        ).aggregate(
            Sum('amount')
        )['amount__sum'] or 0

        booking.total_paid = total_paid

        booking.save()

        return json_success(
            'Payment added'
        )

    except Booking.DoesNotExist:

        return json_error(
            'Booking not found',
            404
        )

    except Exception as e:

        return json_error(str(e), 500)


def _normalize_payment_method(method):
    m = str(method or 'CASH').strip().upper()
    if m in ['CASH', 'UPI', 'CARD', 'BANK']:
        return m
    if m in ['BANK_TRANSFER', 'BANKTRANSFER', 'TRANSFER', 'NEFT', 'RTGS', 'IMPS']:
        return 'BANK'
    return 'CASH'


# =========================================================
# NOTIFICATIONS
# =========================================================

def _serialize_booking_rooms(booking):
    rooms_list = list(booking.rooms.select_related('category').all())
    if not rooms_list and booking.room:
        rooms_list = [booking.room]
    return [
        {
            'id': r.id,
            'room_number': r.room_number,
            'room_type': r.category.name if r.category else '',
        }
        for r in rooms_list
        if r
    ]


@tenant_required
def checkouts_today(request):
    if request.method != 'GET':
        return json_error('Invalid request method', 405)

    try:
        today = timezone.localdate()
        qs = Booking.objects.filter(tenant=request.tenant).select_related('guest', 'room', 'room__category').prefetch_related('rooms', 'rooms__category').filter(
            status='CHECKED_IN',
            expected_check_out__date=today
        ).order_by('expected_check_out')

        data = []
        for b in qs:
            rooms_data = _serialize_booking_rooms(b)
            primary_room = rooms_data[0]['room_number'] if rooms_data else (b.room.room_number if b.room else '')
            data.append({
                'booking_id': b.id,
                'guest_name': getattr(b.guest, 'full_name', ''),
                'guest_phone': getattr(b.guest, 'phone_number', ''),
                'room_number': primary_room,
                'rooms': rooms_data,
                'expected_check_out': b.expected_check_out.isoformat() if b.expected_check_out else None,
            })

        return json_success('Check-outs due today', {'date': today.isoformat(), 'count': len(data), 'items': data})

    except Exception as e:
        return json_error(str(e), 500)


# =========================================================
# WITHDRAWAL
# =========================================================

@csrf_exempt
@tenant_required
def withdrawal_view(request):

    if request.method == 'GET':
        from_date = request.GET.get('from')
        to_date = request.GET.get('to')

        withdrawals = Withdrawal.objects.filter(tenant=request.tenant).order_by('-created_at')
        if from_date and to_date:
            withdrawals = withdrawals.filter(created_at__date__range=[from_date, to_date])
 
        data = []
 
        for withdrawal in withdrawals:
 
            data.append({
 
                'id': withdrawal.id,
                'amount': str(
                    withdrawal.amount
                ),
                'payment_method': withdrawal.payment_method,
                'purpose': withdrawal.purpose,
                'authorized_by': withdrawal.authorized_by,
                'created_at': withdrawal.created_at
            })

        return json_success(
            'Withdrawals fetched',
            data
        )

    if request.method == 'POST':

        try:

            data = json.loads(request.body)

            custom_date = data.get('date') or data.get('created_at')
            created_at_dt = None
            if custom_date:
                try:
                    if 'T' in custom_date:
                        dt_naive = datetime.fromisoformat(custom_date.replace('Z', ''))
                        if timezone.is_naive(dt_naive):
                            created_at_dt = timezone.make_aware(dt_naive)
                        else:
                            created_at_dt = dt_naive
                    else:
                        p_date = datetime.strptime(custom_date, '%Y-%m-%d').date()
                        created_at_dt = timezone.make_aware(datetime.combine(p_date, datetime.now().replace(hour=12, minute=0, second=0).time()))
                except Exception:
                    pass

            create_kwargs = {
                'tenant': request.tenant,
                'amount': data.get('amount'),
                'payment_method': (data.get('payment_method') or 'CASH'),
                'purpose': data.get('purpose'),
                'authorized_by': data.get('staff_name') or 'Admin'
            }
            if created_at_dt:
                create_kwargs['created_at'] = created_at_dt

            withdrawal = Withdrawal.objects.create(**create_kwargs)

            return json_success(
                'Withdrawal added',
                {
                    'id': withdrawal.id
                },
                201
            )

        except Exception as e:

            return json_error(str(e), 500)


# =========================================================
# DAILY INCOME
# =========================================================
from django.utils import timezone
from django.db.models import Sum


@tenant_required
def daily_income(request):

    date_str = request.GET.get('date')

    if date_str:

        try:
            today = datetime.strptime(date_str, '%Y-%m-%d').date()
        except:
            today = timezone.localdate()
    else:
        today = timezone.localdate()

    payments = Payment.objects.filter(
        tenant=request.tenant,
        created_at__date=today
    )

    withdrawals = Withdrawal.objects.filter(
        tenant=request.tenant,
        created_at__date=today
    )

    total_income = payments.aggregate(
        Sum('amount')
    )['amount__sum'] or 0

    total_withdrawals = withdrawals.aggregate(
        Sum('amount')
    )['amount__sum'] or 0

    net_income = (
        total_income
        -
        total_withdrawals
    )

    
    other_incomes = OtherIncome.objects.filter(tenant=request.tenant, created_at__date=today)
    total_other_income = other_incomes.aggregate(Sum('amount'))['amount__sum'] or 0
    total_income += total_other_income
    net_income = total_income - total_withdrawals
    data = {
        'other_income': total_other_income,

        'total_income': total_income,
        'total_withdrawals': total_withdrawals,
        'net_income': net_income,
        'today_bookings': Booking.objects.filter(tenant=request.tenant, check_in__date=today).count(),
        'advance_payments': Payment.objects.filter(tenant=request.tenant, created_at__date=today, note='Advance Payment').aggregate(Sum('amount'))['amount__sum'] or 0
    }

    return json_success(
        'Daily income fetched',
        data
    )

# =========================================================
# BOOKINGS BY DATE
# =========================================================

from datetime import datetime

from django.views.decorators.csrf import csrf_exempt


@csrf_exempt
@tenant_required
def bookings_by_date(request):

    if request.method != 'GET':

        return json_error(
            'Invalid request method',
            405
        )

    try:

        selected_date = request.GET.get(
            'date'
        )

        if not selected_date:

            return json_error(
                'Date is required'
            )

        # ============================================
        # CONVERT TO DATE
        # ============================================

        selected_date = datetime.strptime(
            selected_date,
            '%Y-%m-%d'
        ).date()

        start_dt = timezone.make_aware(datetime.combine(selected_date, datetime.min.time()))
        end_dt = start_dt + timedelta(days=1)

        bookings = Booking.objects.filter(tenant=request.tenant).select_related(
            'guest',
            'room',
            'room__category'
        ).prefetch_related(
            'rooms',
            'rooms__category'
        ).filter(
            Q(check_in__lt=end_dt) & Q(expected_check_out__gt=start_dt)
        )

        # ============================================
        # RESPONSE
        # ============================================

        data = []

        for booking in bookings:

            rooms_list = list(booking.rooms.select_related('category').all())
            if not rooms_list and booking.room:
                rooms_list = [booking.room]

            primary_room = rooms_list[0] if rooms_list else booking.room
            primary_cat = getattr(primary_room, 'category', None) if primary_room else None

            check_in_date = timezone.localtime(booking.check_in).date() if booking.check_in else None
            check_out_date = timezone.localtime(booking.expected_check_out).date() if booking.expected_check_out else None

            data.append({

                'booking_id': booking.id,

                'guest_name': booking.guest.full_name,

                'rooms': [
                    {
                        'id': r.id,
                        'room_number': r.room_number,
                        'room_category': r.category.name if r.category else '',
                        'ac_type': r.category.category_type if r.category else '',
                    }
                    for r in rooms_list
                ],

                'room_number': primary_room.room_number if primary_room else '',
                'room_category': primary_cat.name if primary_cat else '',
                'ac_type': primary_cat.category_type if primary_cat else '',

                'status': booking.status,

                'check_in': booking.check_in,

                'expected_check_out': booking.expected_check_out,

                'number_of_guests': booking.number_of_guests,

                'tariff_amount': str(
                    booking.tariff_amount
                ),

                'total_paid': str(
                    booking.total_paid
                ),

                'assisted_by': booking.assisted_by
            })

        return json_success(

            'Bookings fetched',

            {
                'date': selected_date,
                'total_bookings': len(data),
                'bookings': data
            }
        )

    except Exception as e:

        return json_error(
            str(e),
            500
        )

# =========================================================
# BOOKINGS CALENDAR SUMMARY
# =========================================================

@csrf_exempt
@tenant_required
def bookings_calendar(request):
    if request.method != 'GET':
        return json_error('Invalid request method', 405)

    try:
        from_str = request.GET.get('from')
        to_str = request.GET.get('to')
        if not from_str or not to_str:
            return json_error('from and to are required', 400)

        from_date = datetime.strptime(from_str, '%Y-%m-%d').date()
        to_date = datetime.strptime(to_str, '%Y-%m-%d').date()
        if to_date < from_date:
            return json_error('to must be >= from', 400)

        # Hard cap to avoid accidental huge ranges
        if (to_date - from_date).days > 62:
            return json_error('Range too large (max 62 days)', 400)

        start_dt = timezone.make_aware(datetime.combine(from_date, datetime.min.time()))
        end_dt = timezone.make_aware(datetime.combine(to_date + timedelta(days=1), datetime.min.time()))

        # Overlapping bookings in the range
        qs = Booking.objects.filter(
            tenant=request.tenant
        ).filter(
            Q(check_in__lt=end_dt) & Q(expected_check_out__gt=start_dt)
        ).only('id', 'check_in', 'expected_check_out')

        summary = {
            d.isoformat(): {'checkins': 0, 'checkouts': 0, 'booked': 0}
            for d in _iter_dates(from_date, to_date)
        }

        for b in qs:
            if not b.check_in or not b.expected_check_out:
                continue
            ci = timezone.localtime(b.check_in).date()
            co = timezone.localtime(b.expected_check_out).date()

            if from_date <= ci <= to_date:
                summary[ci.isoformat()]['checkins'] += 1
            if from_date <= co <= to_date:
                summary[co.isoformat()]['checkouts'] += 1

            # Mark as booked for each day the booking overlaps in the requested date window.
            overlap_start = max(from_date, ci)
            overlap_end = min(to_date, co)  # include check-out date for visibility
            for d in _iter_dates(overlap_start, overlap_end):
                summary[d.isoformat()]['booked'] += 1

        return json_success('Calendar summary fetched', {'from': from_date, 'to': to_date, 'days': summary})

    except Exception as e:
        return json_error(str(e), 500)

# =========================================================
# EXTRA REPORTS
# =========================================================

@csrf_exempt
@tenant_required
def room_wise_report(request):
    try:
        from_date = request.GET.get('from')
        to_date = request.GET.get('to')
        
        rooms = Room.objects.filter(tenant=request.tenant)
        data = []
        
        for room in rooms:
            bookings = Booking.objects.filter(tenant=request.tenant, room=room)
            
            if from_date and to_date:
                payments = Payment.objects.filter(tenant=request.tenant, booking__in=bookings, created_at__date__range=[from_date, to_date])
                bookings_in_range = bookings.filter(created_at__date__range=[from_date, to_date])
            else:
                payments = Payment.objects.filter(tenant=request.tenant, booking__in=bookings)
                bookings_in_range = bookings
            
            if not payments.exists() and not bookings_in_range.exists():
                continue
                
            income = payments.aggregate(Sum('amount'))['amount__sum'] or 0
            guests = bookings_in_range.aggregate(Sum('number_of_guests'))['number_of_guests__sum'] or 0
            cat_name = room.category.name if room.category else 'Non AC'
            
            data.append({
                'room': f"Room {room.room_number}",
                'category': cat_name,
                'guests': guests,
                'bookings': bookings_in_range.count(),
                'income': str(income)
            })
            
        return json_success('Room-wise income fetched', data)
    except Exception as e:
        return json_error(str(e))

@csrf_exempt
@tenant_required
def financial_summary_report(request):
    try:
        from_date = request.GET.get('from')
        to_date = request.GET.get('to')
        
        if not from_date or not to_date:
            return json_error("From and To dates are required")
            
        start = datetime.strptime(from_date, '%Y-%m-%d').date()
        end = datetime.strptime(to_date, '%Y-%m-%d').date()
        
        data = []
        curr = start
        while curr <= end:
            day_payments = Payment.objects.filter(tenant=request.tenant, created_at__date=curr)
            income = day_payments.aggregate(Sum('amount'))['amount__sum'] or 0
            day_other_incomes = OtherIncome.objects.filter(tenant=request.tenant, created_at__date=curr)
            other_income_amount = day_other_incomes.aggregate(Sum('amount'))['amount__sum'] or 0
            income += other_income_amount


            by_method = {m: 0 for m in ['CASH', 'UPI', 'CARD', 'BANK']}
            for row in day_payments.values('payment_method').annotate(total=Sum('amount')):
                pm = row.get('payment_method')
                if pm in by_method:
                    by_method[pm] = row.get('total') or 0
            for row in day_other_incomes.values('payment_method').annotate(total=Sum('amount')):
                pm = row.get('payment_method')
                if pm in by_method:
                    by_method[pm] += row.get('total') or 0


            expenses = Withdrawal.objects.filter(tenant=request.tenant, created_at__date=curr).aggregate(Sum('amount'))['amount__sum'] or 0
            
            # 5% inclusive GST formula: Base = Total / 1.05
            # We convert to Decimal or float
            total_collected_f = float(income)
            base_revenue_f = total_collected_f / 1.05
            gst_collected_f = total_collected_f - base_revenue_f
            
            data.append({
                'date': curr.strftime('%d-%m-%Y'),
                'cash': str(by_method['CASH']),
                'upi': str(by_method['UPI']),
                'card': str(by_method['CARD']),
                'bank': str(by_method['BANK']),
                'collected': str(income),
                'other_income': str(other_income_amount),

                'base_revenue': f"{base_revenue_f:.2f}",
                'gst_collected': f"{gst_collected_f:.2f}",
                'withdrawals': str(expenses),
                'net': str(income - expenses)
            })
            curr += timedelta(days=1)
            
        return json_success('Financial summary fetched', data)
    except Exception as e:
        return json_error(str(e))

@csrf_exempt
@tenant_required
def customer_history_report(request):
    try:
        name = request.GET.get('name', '').strip()
        phone = request.GET.get('phone', '').strip()

        guest_qs = Guest.objects.filter(tenant=request.tenant)
        if name:
            guest_qs = guest_qs.filter(full_name__icontains=name)
        if phone:
            guest_qs = guest_qs.filter(phone_number__icontains=phone)

        bookings = Booking.objects.filter(tenant=request.tenant, guest__in=guest_qs).select_related(
            'guest', 'room', 'room__category'
        ).prefetch_related(
            'rooms', 'rooms__category'
        ).order_by('-created_at')

        visit_counts = {
            (row['guest__full_name'], row['guest__phone_number']): row['cnt']
            for row in Booking.objects.filter(tenant=request.tenant).values(
                'guest__full_name', 'guest__phone_number'
            ).annotate(cnt=Count('id'))
        }

        data = []
        for b in bookings:
            rooms_list = list(b.rooms.all())
            if not rooms_list and b.room:
                rooms_list = [b.room]
            rooms_str = ", ".join([r.room_number for r in rooms_list if r])
            categories_str = ", ".join(list(set([r.category.name for r in rooms_list if r and getattr(r, 'category', None)])))

            fmt_d = lambda d: timezone.localtime(d).date().strftime('%d-%m-%Y') if d else '-'
            total_visits = visit_counts.get((b.guest.full_name, b.guest.phone_number), 1)

            data.append({
                'bookingId': f"B-{str(b.id).zfill(4)}",
                'guest': b.guest.full_name,
                'phone': b.guest.phone_number,
                'visits': total_visits,
                'address': b.guest.address or '-',
                'idProof': b.guest.id_proof or '-',
                'room': rooms_str,
                'category': categories_str or '-',
                'peoples': b.number_of_guests or 1,
                'checkIn': fmt_d(b.check_in),
                'checkOut': fmt_d(b.expected_check_out),
                'status': _booking_status_front(b.status).upper(),
            })

        return json_success('Customer history report fetched', data)
    except Exception as e:
        return json_error(str(e))


@csrf_exempt
@tenant_required
@transaction.atomic
def edit_booking(request, booking_id):
    if request.method != 'PUT':
        return json_error('Invalid request method', 405)
    
    try:
        booking = Booking.objects.get(id=booking_id, tenant=request.tenant)
        data = json.loads(request.body)

        guest_name = data.get('guest_name')
        phone = data.get('phone')
        address = data.get('address')
        id_proof = data.get('id_proof')
        room_ids = data.get('rooms')
        check_in = data.get('check_in')
        check_out = data.get('check_out')
        tariff_amount = data.get('tariff_amount')
        advance_payment = data.get('advance_payment')
        deposit_amount = data.get('deposit_amount')
        deduction_amount = data.get('deduction_amount')
        incharge_staff = data.get('incharge_staff')
        number_of_guests = data.get('number_of_guests')
        
        if any(v is not None for v in (guest_name, phone, address, id_proof)):
            guest = booking.guest
            if guest_name:
                guest.full_name = guest_name
            if phone:
                guest.phone_number = phone
            if address is not None:
                guest.address = address
            if id_proof:
                guest.id_proof = id_proof
            guest.save()
        
        if check_in and check_out:
            if 'T' in check_in:
                new_checkin = timezone.make_aware(datetime.fromisoformat(check_in.replace('Z', '')))
            else:
                new_checkin = timezone.make_aware(datetime.strptime(check_in, '%Y-%m-%d').replace(hour=14, minute=0, second=0))

            if 'T' in check_out:
                new_checkout = timezone.make_aware(datetime.fromisoformat(check_out.replace('Z', '')))
            else:
                new_checkout = timezone.make_aware(datetime.strptime(check_out, '%Y-%m-%d').replace(hour=11, minute=0, second=0))
            
            overlap_q = Booking.objects.filter(
                tenant=request.tenant,
                status__in=['PRE_BOOKED', 'CHECKED_IN']
            ).exclude(id=booking.id).filter(
                Q(check_in__lt=new_checkout) & Q(expected_check_out__gt=new_checkin)
            )
            
            check_rooms = room_ids if room_ids else [r.id for r in booking.rooms.all()]
            if not check_rooms and booking.room:
                check_rooms = [booking.room.id]
            
            overlapping_room_ids = overlap_q.values_list('rooms__id', flat=True)
            legacy_overlapping = overlap_q.values_list('room__id', flat=True)
            overlapping_ids = set(list(filter(None, overlapping_room_ids)) + list(filter(None, legacy_overlapping)))
            
            for r_id in check_rooms:
                if r_id in overlapping_ids:
                    return json_error(f'Room is already booked for these dates.', 400)
                    
            booking.check_in = new_checkin
            booking.expected_check_out = new_checkout
            
        if room_ids:
            new_rooms = Room.objects.filter(id__in=room_ids, tenant=request.tenant)
            old_rooms = booking.rooms.all()
            if not old_rooms and booking.room:
                old_rooms = [booking.room]
            
            booking.rooms.set(new_rooms)
            if new_rooms.exists():
                booking.room = new_rooms.first()
            
            if booking.status in ['PRE_BOOKED', 'CHECKED_IN']:
                for r in old_rooms:
                    r.status = 'AVAILABLE'
                    r.save()
                new_status = 'OCCUPIED' if booking.status == 'CHECKED_IN' else 'RESERVED'
                for r in new_rooms:
                    r.status = new_status
                    r.save()

        if tariff_amount is not None:
            booking.tariff_amount = Decimal(str(tariff_amount or 0))
             
        if advance_payment is not None:
            raw_advance_method = data.get('advance_payment_method')
            advance_method = _normalize_payment_method(raw_advance_method) if raw_advance_method else None
            payment_date_str = data.get('payment_date')
            
            old_advance = getattr(booking, 'advance_payment', None) or Decimal('0')
            old_total_paid = getattr(booking, 'total_paid', None) or Decimal('0')
            new_advance = Decimal(str(advance_payment or 0))
            
            booking.advance_payment = new_advance
            booking.total_paid = old_total_paid - old_advance + new_advance
            
            if new_advance != old_advance or advance_method or payment_date_str:
                adv_payment = Payment.objects.filter(tenant=request.tenant, booking=booking, note='Advance Payment').first()
                if not adv_payment and new_advance > 0:
                    adv_payment = Payment.objects.create(
                        tenant=request.tenant,
                        booking=booking,
                        amount=new_advance,
                        payment_method=advance_method or 'CASH',
                        note='Advance Payment'
                    )
                elif adv_payment:
                    if new_advance == 0:
                        adv_payment.delete()
                        adv_payment = None
                    else:
                        adv_payment.amount = new_advance
                        if advance_method:
                            adv_payment.payment_method = advance_method
                        adv_payment.save()
                
                if adv_payment and payment_date_str:
                    try:
                        p_date = datetime.strptime(payment_date_str, '%Y-%m-%d').date()
                        p_dt = timezone.make_aware(datetime.combine(p_date, datetime.now().replace(hour=12, minute=0, second=0).time()))
                        Payment.objects.filter(id=adv_payment.id).update(created_at=p_dt)
                    except Exception:
                        pass
             
        if deposit_amount is not None:
            booking.deposit_amount = Decimal(str(deposit_amount or 0))
 
        if deduction_amount is not None:
            booking.deduction_amount = Decimal(str(deduction_amount or 0))
            
        if incharge_staff is not None:
            booking.incharge_staff = incharge_staff
            
        if number_of_guests is not None:
            booking.number_of_guests = int(number_of_guests)
            
        booking.save()
        
        return json_success('Booking updated', _booking_to_dict(booking))
    except Booking.DoesNotExist:
        return json_error('Booking not found', 404)
    except Exception as e:
        return json_error(str(e), 500)


# =========================================================
# SETTINGS
# =========================================================

@tenant_required
def get_settings(request):
    if request.method != 'GET':
        return json_error('Invalid request method', 405)
    
    settings = get_tenant_settings(request.tenant)
        
    data = {
        'company_name': settings.company_name or '',
        'company_address': settings.company_address or '',
        'gst_number': settings.gst_number or '',
        'logo_base64': settings.logo_base64 or '',
        'is_password_enabled': settings.is_password_enabled,
        'is_delete_password_enabled': getattr(settings, 'is_delete_password_enabled', True),
        'is_admin_password_set': bool(getattr(settings, 'admin_password', None)),
    }
    return json_success('Settings fetched', data)


@csrf_exempt
@tenant_required
def update_settings(request):
    if request.method != 'PUT':
        return json_error('Invalid request method', 405)
        
    try:
        data = json.loads(request.body)
        settings = get_tenant_settings(request.tenant)
            
        settings.company_name = data.get('company_name', settings.company_name)
        settings.company_address = data.get('company_address', settings.company_address)
        settings.gst_number = data.get('gst_number', settings.gst_number)
        
        if 'logo_base64' in data:
            settings.logo_base64 = data.get('logo_base64')
            
        if 'is_password_enabled' in data:
            settings.is_password_enabled = data.get('is_password_enabled')
             
        if 'app_password' in data and data.get('app_password'):
            settings.app_password = data.get('app_password')

        if 'is_delete_password_enabled' in data:
            v = data.get('is_delete_password_enabled')
            if isinstance(v, str):
                settings.is_delete_password_enabled = v.strip().lower() in ['1', 'true', 'yes', 'y', 'on']
            else:
                settings.is_delete_password_enabled = bool(v)

        if 'delete_password' in data and data.get('delete_password'):
            settings.delete_password = data.get('delete_password')

        if 'admin_password' in data and data.get('admin_password'):
            settings.admin_password = data.get('admin_password')
             
        settings.save()
        return json_success('Settings updated')
    except Exception as e:
        return json_error(str(e), 500)


@csrf_exempt
@tenant_required
def delete_booking(request, booking_id):

    if request.method != 'POST':
        return json_error('Invalid request method', 405)

    try:
        data, err = read_json_body(request)
        if err:
            return json_error(err, 400)

        settings = get_tenant_settings(request.tenant)

        if getattr(settings, 'is_delete_password_enabled', True):
            password = str((data or {}).get('password') or '').strip()
            if not getattr(settings, 'delete_password', None):
                return json_error('Delete password is not configured. Set it in Settings.', 400)
            if not password or password != settings.delete_password:
                return json_error('Invalid delete password', 401)

        booking = Booking.objects.get(id=booking_id, tenant=request.tenant)

        # Don't allow deleting in-house bookings for safety.
        if booking.status == 'CHECKED_IN':
            return json_error('Cannot delete a checked-in booking.', 400)

        rooms = list(booking.rooms.all())
        if not rooms and booking.room:
            rooms = [booking.room]

        # If it was a reservation, free up rooms.
        if booking.status == 'PRE_BOOKED':
            for r in rooms:
                r.status = 'AVAILABLE'
                r.save()

        booking.delete()
        return json_success('Booking deleted', {'id': booking_id})

    except Booking.DoesNotExist:
        return json_error('Booking not found', 404)
    except Exception as e:
        return json_error(str(e), 500)



@csrf_exempt
@tenant_required
def verify_password(request):
    if request.method != 'POST':
        return json_error('Invalid request method', 405)

    try:
        data = json.loads(request.body)
        password = data.get('password', '')

        settings = get_tenant_settings(request.tenant)
        if not settings.is_password_enabled:
            return json_success('Password not enabled', {'valid': True})

        if settings.app_password == password:
            return json_success('Password verified', {'valid': True})
        else:
            return json_success('Invalid password', {'valid': False})

    except Exception as e:
        return json_error(str(e), 500)


@csrf_exempt
@tenant_required
def verify_admin_password(request):
    if request.method != 'POST':
        return json_error('Invalid request method', 405)

    try:
        data = json.loads(request.body)
        password = data.get('password', '')

        settings = get_tenant_settings(request.tenant)

        # If no admin password has been set yet, allow access (first-time setup).
        if not settings.admin_password:
            return json_success('Admin password not set', {'valid': True})

        if settings.admin_password == password:
            return json_success('Admin password verified', {'valid': True})
        else:
            return json_success('Invalid admin password', {'valid': False})

    except Exception as e:
        return json_error(str(e), 500)


# =========================================================
# INVENTORY & MAINTENANCE
# =========================================================

@tenant_required
def get_inventory(request):
    if request.method != 'GET':
        return json_error('Invalid request method', 405)
    try:
        items = InventoryItem.objects.filter(tenant=request.tenant).select_related('category').order_by('name')
        data = [
            {
                'id': item.id,
                'name': item.name,
                'category_id': item.category_id,
                'category_name': item.category.name if item.category else '',
                'quantity': item.quantity,
                'laundry_quantity': item.laundry_quantity,
            }
            for item in items
        ]

        # Also fetch rooms in maintenance
        maintenance_rooms = Room.objects.filter(tenant=request.tenant, status='MAINTENANCE').select_related('category')
        rooms_data = [{
            'id': r.id,
            'room_number': r.room_number,
            'category': r.category.name if r.category else ''
        } for r in maintenance_rooms]

        return json_success('Inventory fetched', {
            'inventory': data,
            'maintenance_rooms': rooms_data
        })
    except Exception as e:
        return json_error(str(e), 500)


@csrf_exempt
@tenant_required
def add_inventory(request):
    if request.method != 'POST':
        return json_error('Invalid request method', 405)

    try:
        data, err = read_json_body(request)
        if err:
            return json_error(err, 400)
        name = str((data or {}).get('name') or '').strip()
        quantity = int((data or {}).get('quantity', 0))
        category_id = (data or {}).get('category_id')

        if not name:
            return json_error('Name is required')

        category = None
        if category_id not in (None, ''):
            try:
                category = LaundryCategory.objects.get(id=category_id, tenant=request.tenant)
            except LaundryCategory.DoesNotExist:
                return json_error('Laundry category not found', 404)

        item, created = InventoryItem.objects.get_or_create(
            tenant=request.tenant,
            name=name,
            defaults={'category': category, 'quantity': quantity},
        )
        if not created:
            item.quantity += quantity
            if category is not None:
                item.category = category
            item.save()

        return json_success('Inventory added', {'id': item.id})
    except Exception as e:
        return json_error(str(e), 500)


@csrf_exempt
@tenant_required
def edit_inventory(request, id):
    if request.method not in ('PUT', 'PATCH'):
        return json_error('Invalid request method', 405)

    try:
        item = InventoryItem.objects.get(id=id, tenant=request.tenant)
        data, err = read_json_body(request)
        if err:
            return json_error(err, 400)

        name = str((data or {}).get('name') if 'name' in (data or {}) else item.name).strip()
        if not name:
            return json_error('Item name is required', 400)

        if InventoryItem.objects.filter(tenant=request.tenant, name=name).exclude(id=item.id).exists():
            return json_error('An inventory item with this name already exists', 409)

        if 'category_id' in (data or {}):
            category_id = (data or {}).get('category_id')
            if category_id in (None, ''):
                item.category = None
            else:
                try:
                    item.category = LaundryCategory.objects.get(id=category_id, tenant=request.tenant)
                except LaundryCategory.DoesNotExist:
                    return json_error('Laundry category not found', 404)

        item.name = name
        item.save()
        return json_success('Inventory item updated', {
            'id': item.id,
            'name': item.name,
            'category_id': item.category_id,
            'category_name': item.category.name if item.category else '',
        })
    except InventoryItem.DoesNotExist:
        return json_error('Item not found', 404)
    except Exception as e:
        return json_error(str(e), 500)


# =========================================================
# LAUNDRY CATEGORIES
# =========================================================

@tenant_required
def laundry_categories(request):
    if request.method != 'GET':
        return json_error('Invalid request method', 405)
    categories = LaundryCategory.objects.filter(tenant=request.tenant).order_by('name')
    data = [
        {
            'id': c.id,
            'name': c.name,
            'description': c.description or '',
            'item_count': c.items.count(),
            'created_at': c.created_at.isoformat() if c.created_at else None,
        }
        for c in categories
    ]
    return json_success('Laundry categories fetched', data)


@csrf_exempt
@tenant_required
def add_laundry_category(request):
    if request.method != 'POST':
        return json_error('Invalid request method', 405)

    data, err = read_json_body(request)
    if err:
        return json_error(err, 400)

    name = str((data or {}).get('name') or '').strip()
    description = str((data or {}).get('description') or '').strip()

    if not name:
        return json_error('Category name is required', 400)
    if len(name) > 100:
        return json_error('Category name must be 100 characters or fewer', 400)

    if LaundryCategory.objects.filter(tenant=request.tenant, name__iexact=name).exists():
        return json_error('A laundry category with this name already exists', 409)

    category = LaundryCategory.objects.create(
        tenant=request.tenant,
        name=name,
        description=description or None,
    )
    return json_success('Laundry category created', {
        'id': category.id,
        'name': category.name,
        'description': category.description or '',
    }, 201)


@csrf_exempt
@tenant_required
def edit_laundry_category(request, id):
    if request.method not in ('PUT', 'PATCH'):
        return json_error('Invalid request method', 405)

    try:
        category = LaundryCategory.objects.get(id=id, tenant=request.tenant)
    except LaundryCategory.DoesNotExist:
        return json_error('Laundry category not found', 404)

    data, err = read_json_body(request)
    if err:
        return json_error(err, 400)

    name = str((data or {}).get('name') if 'name' in (data or {}) else category.name).strip()
    if not name:
        return json_error('Category name is required', 400)
    if len(name) > 100:
        return json_error('Category name must be 100 characters or fewer', 400)

    if LaundryCategory.objects.filter(tenant=request.tenant, name__iexact=name).exclude(id=category.id).exists():
        return json_error('A laundry category with this name already exists', 409)

    if 'description' in (data or {}):
        desc = str((data or {}).get('description') or '').strip()
        category.description = desc or None

    category.name = name
    category.save()
    return json_success('Laundry category updated', {
        'id': category.id,
        'name': category.name,
        'description': category.description or '',
    })


@csrf_exempt
@tenant_required
def delete_laundry_category(request, id):
    if request.method != 'DELETE':
        return json_error('Invalid request method', 405)

    try:
        category = LaundryCategory.objects.get(id=id, tenant=request.tenant)
    except LaundryCategory.DoesNotExist:
        return json_error('Laundry category not found', 404)

    if category.items.exists():
        return json_error(
            'Cannot delete this category because inventory items are still assigned to it. Please reassign those items first.',
            400,
        )

    category.delete()
    return json_success('Laundry category deleted')



@csrf_exempt
@tenant_required
def restock_inventory(request):
    if request.method != 'POST':
        return json_error('Invalid request method', 405)
        
    try:
        data, err = read_json_body(request)
        if err:
            return json_error(err, 400)
        item_id = data.get('id')
        quantity = int(data.get('quantity', 0))
        
        item = InventoryItem.objects.get(id=item_id, tenant=request.tenant)
        item.quantity += quantity
        item.save()
        
        return json_success('Inventory restocked')
    except InventoryItem.DoesNotExist:
        return json_error('Item not found', 404)
    except Exception as e:
        return json_error(str(e), 500)


@csrf_exempt
@tenant_required
def reduce_inventory(request):
    if request.method != 'POST':
        return json_error('Invalid request method', 405)

    try:
        data, err = read_json_body(request)
        if err:
            return json_error(err, 400)

        item_id = (data or {}).get('id')
        try:
            quantity = int((data or {}).get('quantity'))
        except (TypeError, ValueError):
            return json_error('Valid positive quantity is required', 400)

        if quantity < 1:
            return json_error('Quantity to reduce must be at least 1', 400)

        item = InventoryItem.objects.get(id=item_id, tenant=request.tenant)
        if quantity > item.quantity:
            return json_error(
                f'Cannot reduce by {quantity}. Only {item.quantity} available in stock.',
                400,
            )

        item.quantity -= quantity
        item.save(update_fields=['quantity'])

        return json_success('Inventory stock reduced', {
            'id': item.id,
            'quantity': item.quantity,
            'laundry_quantity': item.laundry_quantity,
        })
    except InventoryItem.DoesNotExist:
        return json_error('Item not found', 404)
    except Exception as e:
        return json_error(str(e), 500)


@csrf_exempt
@tenant_required
def delete_inventory(request, id):
    if request.method != 'DELETE':
        return json_error('Invalid request method', 405)

    try:
        item = InventoryItem.objects.get(id=id, tenant=request.tenant)

        if item.laundry_quantity > 0:
            return json_error(
                f'Cannot delete "{item.name}" because {item.laundry_quantity} unit(s) are currently in laundry. Please process pending laundry first.',
                400,
            )

        if MaintenanceLog.objects.filter(tenant=request.tenant, inventory_item=item).exists():
            return json_error(
                f'Cannot delete "{item.name}" because it is referenced by historical maintenance logs.',
                400,
            )

        item.delete()
        return json_success('Inventory item deleted')
    except InventoryItem.DoesNotExist:
        return json_error('Item not found', 404)
    except Exception as e:
        return json_error(str(e), 500)


@csrf_exempt
@tenant_required
@transaction.atomic
def complete_maintenance(request):
    if request.method != 'POST':
        return json_error('Invalid request method', 405)
        
    try:
        data, err = read_json_body(request)
        if err:
            return json_error(err, 400)
        room_id = data.get('room_id')
        used_items = data.get('used_items', []) # format: [{'id': 1, 'quantity': 2}]
        
        room = Room.objects.get(id=room_id, tenant=request.tenant)
        if room.status != 'MAINTENANCE':
            return json_error('Room is not in maintenance')
            
        for usage in used_items:
            item = InventoryItem.objects.get(id=usage['id'], tenant=request.tenant)
            replenished = int(usage.get('replenished', 0))
            to_laundry = int(usage.get('to_laundry', 0))
            
            if replenished > 0:
                item.quantity = max(0, item.quantity - replenished)
                MaintenanceLog.objects.create(
                    tenant=request.tenant,
                    room=room,
                    inventory_item=item,
                    quantity_used=replenished
                )
            if to_laundry > 0:
                item.laundry_quantity += to_laundry
                
            if replenished > 0 or to_laundry > 0:
                item.save()
                
        room.status = 'AVAILABLE'
        room.save()
        
        return json_success('Maintenance completed')
    except Room.DoesNotExist:
        return json_error('Room not found', 404)
    except Exception as e:
        return json_error(str(e), 500)


@csrf_exempt
@tenant_required
@transaction.atomic
def process_laundry(request):
    if request.method != 'POST':
        return json_error('Invalid request method', 405)
    try:
        data, err = read_json_body(request)
        if err:
            return json_error(err, 400)
        processed_items = data.get('processed_items', [])
        for proc in processed_items:
            item = InventoryItem.objects.get(id=proc['id'], tenant=request.tenant)
            qty = int(proc.get('quantity', 0))
            if qty > 0:
                qty_to_process = min(qty, item.laundry_quantity)
                item.laundry_quantity -= qty_to_process
                item.quantity += qty_to_process
                item.save()
        return json_success('Laundry processed')
    except Exception as e:
        return json_error(str(e), 500)


@csrf_exempt
@tenant_required
@transaction.atomic
def delete_payment(request, payment_id):
    if request.method != 'DELETE':
        return json_error('Invalid request method', 405)
    
    try:
        payment = Payment.objects.get(id=payment_id, tenant=request.tenant)
        booking = payment.booking
        booking.total_paid -= payment.amount
        
        if payment.note == 'Advance Payment':
            booking.advance_payment -= payment.amount
            if booking.advance_payment < 0:
                booking.advance_payment = 0
                
        booking.save()
        payment.delete()
        
        return json_success('Payment deleted successfully')
    except Payment.DoesNotExist:
        return json_error('Payment not found', 404)
    except Exception as e:
        return json_error(str(e), 500)


@csrf_exempt
@tenant_required
@transaction.atomic
def edit_payment(request, payment_id):
    if request.method != 'PUT':
        return json_error('Invalid request method', 405)
    try:
        data = json.loads(request.body)
        payment = Payment.objects.get(id=payment_id, tenant=request.tenant)
        booking = payment.booking
        
        old_amount = payment.amount
        new_amount = Decimal(str(data.get('amount')))
        
        if new_amount <= 0:
            return json_error('Invalid amount')
            
        booking.total_paid = booking.total_paid - old_amount + new_amount
        if payment.note == 'Advance Payment':
            booking.advance_payment = booking.advance_payment - old_amount + new_amount
            if booking.advance_payment < 0:
                booking.advance_payment = 0
                
        booking.save()
        
        payment.amount = new_amount
        payment.payment_method = _normalize_payment_method(data.get('payment_method'))
        payment.note = data.get('note')
        
        custom_date = data.get('date') or data.get('created_at')
        if custom_date:
            try:
                if 'T' in custom_date:
                    dt_naive = datetime.fromisoformat(custom_date.replace('Z', ''))
                    if timezone.is_naive(dt_naive):
                        payment.created_at = timezone.make_aware(dt_naive)
                    else:
                        payment.created_at = dt_naive
                else:
                    p_date = datetime.strptime(custom_date, '%Y-%m-%d').date()
                    payment.created_at = timezone.make_aware(datetime.combine(p_date, datetime.now().replace(hour=12, minute=0, second=0).time()))
            except Exception:
                pass
                
        payment.save()
        return json_success('Payment updated successfully')
    except Payment.DoesNotExist:
        return json_error('Payment not found', 404)
    except Exception as e:
        return json_error(str(e), 500)


@csrf_exempt
@tenant_required
def delete_withdrawal(request, withdrawal_id):
    if request.method != 'DELETE':
        return json_error('Invalid request method', 405)
    try:
        withdrawal = Withdrawal.objects.get(id=withdrawal_id, tenant=request.tenant)
        withdrawal.delete()
        return json_success('Expense deleted successfully')
    except Withdrawal.DoesNotExist:
        return json_error('Expense not found', 404)
    except Exception as e:
        return json_error(str(e), 500)


@csrf_exempt
@tenant_required
def edit_withdrawal(request, withdrawal_id):
    if request.method != 'PUT':
        return json_error('Invalid request method', 405)
    try:
        data = json.loads(request.body)
        withdrawal = Withdrawal.objects.get(id=withdrawal_id, tenant=request.tenant)
        
        withdrawal.amount = Decimal(str(data.get('amount')))
        withdrawal.payment_method = data.get('payment_method') or 'CASH'
        withdrawal.purpose = data.get('purpose')
        
        if 'staff_name' in data:
            withdrawal.authorized_by = data.get('staff_name') or 'Admin'
        
        custom_date = data.get('date') or data.get('created_at')
        if custom_date:
            try:
                if 'T' in custom_date:
                    dt_naive = datetime.fromisoformat(custom_date.replace('Z', ''))
                    if timezone.is_naive(dt_naive):
                        withdrawal.created_at = timezone.make_aware(dt_naive)
                    else:
                        withdrawal.created_at = dt_naive
                else:
                    p_date = datetime.strptime(custom_date, '%Y-%m-%d').date()
                    withdrawal.created_at = timezone.make_aware(datetime.combine(p_date, datetime.now().replace(hour=12, minute=0, second=0).time()))
            except Exception:
                pass
                
        withdrawal.save()
        return json_success('Expense updated successfully')
    except Withdrawal.DoesNotExist:
        return json_error('Expense not found', 404)
    except Exception as e:
        return json_error(str(e), 500)



# =========================================================
# OTHER INCOME
# =========================================================

@csrf_exempt
@tenant_required
def other_income_view(request):
    if request.method == 'GET':
        date_str = request.GET.get('date')
        if date_str:
            try:
                dt = datetime.strptime(date_str, '%Y-%m-%d').date()
                incomes = OtherIncome.objects.filter(tenant=request.tenant, created_at__date=dt).order_by('-created_at')
            except:
                incomes = OtherIncome.objects.filter(tenant=request.tenant).order_by('-created_at')
        else:
            incomes = OtherIncome.objects.filter(tenant=request.tenant).order_by('-created_at')

        data = []
        for income in incomes:
            data.append({
                'id': income.id,
                'amount': str(income.amount),
                'payment_method': income.payment_method,
                'source': income.source,
                'received_by': income.received_by,
                'created_at': income.created_at
            })
        return json_success('Other incomes fetched', data)

    elif request.method == 'POST':
        try:
            data = json.loads(request.body)
            custom_date = data.get('date') or data.get('created_at')
            created_at_dt = None
            if custom_date:
                try:
                    if 'T' in custom_date:
                        dt_naive = datetime.fromisoformat(custom_date.replace('Z', ''))
                        if timezone.is_naive(dt_naive):
                            created_at_dt = timezone.make_aware(dt_naive)
                        else:
                            created_at_dt = dt_naive
                    else:
                        p_date = datetime.strptime(custom_date, '%Y-%m-%d').date()
                        created_at_dt = timezone.make_aware(datetime.combine(p_date, datetime.now().replace(hour=12, minute=0, second=0).time()))
                except Exception:
                    pass

            create_kwargs = {
                'tenant': request.tenant,
                'amount': data.get('amount'),
                'payment_method': (data.get('payment_method') or 'CASH'),
                'source': data.get('source'),
                'received_by': data.get('received_by') or 'Admin'
            }
            if created_at_dt:
                create_kwargs['created_at'] = created_at_dt

            income = OtherIncome.objects.create(**create_kwargs)

            return json_success('Other income added', {'id': income.id}, 201)
        except Exception as e:
            return json_error(str(e), 500)

@csrf_exempt
@tenant_required
def edit_other_income(request, income_id):
    if request.method == 'PUT':
        try:
            data = json.loads(request.body)
            income = OtherIncome.objects.get(id=income_id, tenant=request.tenant)
            income.amount = Decimal(str(data.get('amount')))
            income.payment_method = data.get('payment_method') or 'CASH'
            income.source = data.get('source')
            if 'received_by' in data:
                income.received_by = data.get('received_by') or 'Admin'
            
            custom_date = data.get('date') or data.get('created_at')
            if custom_date:
                try:
                    if 'T' in custom_date:
                        dt_naive = datetime.fromisoformat(custom_date.replace('Z', ''))
                        if timezone.is_naive(dt_naive):
                            income.created_at = timezone.make_aware(dt_naive)
                        else:
                            income.created_at = dt_naive
                    else:
                        p_date = datetime.strptime(custom_date, '%Y-%m-%d').date()
                        income.created_at = timezone.make_aware(datetime.combine(p_date, datetime.now().replace(hour=12, minute=0, second=0).time()))
                except Exception:
                    pass
            income.save()
            return json_success('Other income updated')
        except OtherIncome.DoesNotExist:
            return json_error('Other income not found', 404)
        except Exception as e:
            return json_error(str(e), 500)
    return json_error('Invalid method', 405)

@csrf_exempt
@tenant_required
def delete_other_income(request, income_id):
    if request.method == 'DELETE':
        try:
            income = OtherIncome.objects.get(id=income_id, tenant=request.tenant)
            income.delete()
            return json_success('Other income deleted')
        except OtherIncome.DoesNotExist:
            return json_error('Other income not found', 404)
        except Exception as e:
            return json_error(str(e), 500)
    return json_error('Invalid method', 405)


# =========================================================
# MAIN ADMIN (PLATFORM ADMINISTRATOR) APIS
# =========================================================

@main_admin_required
def main_admin_overview(request):
    if request.method != 'GET':
        return json_error('Invalid request method', 405)

    now = timezone.now()
    seven_days_ago = now - timedelta(days=7)

    tenants = Tenant.objects.select_related('settings').prefetch_related('users__user', 'trial_history').order_by('-created_at')
    rows = []

    active_count = 0
    expired_count = 0
    cancelled_count = 0
    extended_count = 0
    new_count = 0

    for tenant in tenants:
        _sync_and_check_tenant_trial(tenant)

        if tenant.trial_status in ('ACTIVE', 'EXTENDED'):
            active_count += 1
        if tenant.trial_status == 'EXTENDED':
            extended_count += 1
        elif tenant.trial_status == 'EXPIRED':
            expired_count += 1
        elif tenant.trial_status == 'CANCELLED':
            cancelled_count += 1

        if tenant.created_at and tenant.created_at >= seven_days_ago:
            new_count += 1

        owner_tu = next((tu for tu in tenant.users.all() if tu.is_owner), None)
        if not owner_tu:
            owner_tu = next(iter(tenant.users.all()), None)

        owner_user = owner_tu.user if owner_tu else None
        owner_name = (owner_user.first_name or owner_user.username) if owner_user else ''
        owner_email = owner_user.email if owner_user else ''

        extension_count = sum(1 for h in tenant.trial_history.all() if h.action == 'EXTENDED')
        tenant_settings = getattr(tenant, 'settings', None)

        rows.append({
            'id': tenant.id,
            'company_name': tenant.name,
            'slug': tenant.slug,
            'is_active': tenant.is_active,
            'owner_name': owner_name,
            'owner_email': owner_email,
            'owner_phone': tenant.owner_phone or '',
            'company_address': (tenant_settings.company_address or '') if tenant_settings else '',
            'gst_number': (tenant_settings.gst_number or '') if tenant_settings else '',
            'registered_at': tenant.created_at.isoformat() if tenant.created_at else None,
            'trial_started_at': tenant.trial_started_at.isoformat() if tenant.trial_started_at else None,
            'trial_ends_at': tenant.trial_ends_at.isoformat() if tenant.trial_ends_at else None,
            'remaining_days': _get_trial_remaining_days(tenant),
            'trial_status': tenant.trial_status,
            'trial_cancelled_at': tenant.trial_cancelled_at.isoformat() if tenant.trial_cancelled_at else None,
            'trial_cancellation_reason': tenant.trial_cancellation_reason or '',
            'extension_count': extension_count,
        })

    total_extensions = TrialHistory.objects.filter(action='EXTENDED').count()

    return json_success(
        'Main admin overview fetched',
        {
            'stats': {
                'total_companies': len(rows),
                'active_trials': active_count,
                'expired_trials': expired_count,
                'cancelled_trials': cancelled_count,
                'extended_trials': extended_count,
                'total_extensions': total_extensions,
                'new_companies': new_count,
            },
            'tenants': rows,
        },
    )


@main_admin_required
def main_admin_tenant_history(request, tenant_id):
    if request.method != 'GET':
        return json_error('Invalid request method', 405)

    try:
        tenant = Tenant.objects.get(id=tenant_id)
    except Tenant.DoesNotExist:
        return json_error('Company not found', 404)

    history = TrialHistory.objects.filter(tenant=tenant).select_related('performed_by').order_by('-created_at')
    data = [
        {
            'id': h.id,
            'action': h.action,
            'days_added': h.days_added,
            'previous_ends_at': h.previous_ends_at.isoformat() if h.previous_ends_at else None,
            'new_ends_at': h.new_ends_at.isoformat() if h.new_ends_at else None,
            'performed_by': (h.performed_by.email or h.performed_by.username) if h.performed_by else 'System',
            'reason': h.reason or '',
            'created_at': h.created_at.isoformat() if h.created_at else None,
        }
        for h in history
    ]
    return json_success('Trial history fetched', data)


@csrf_exempt
@main_admin_required
@transaction.atomic
def main_admin_cancel_trial(request, tenant_id):
    if request.method != 'POST':
        return json_error('Invalid request method', 405)

    try:
        tenant = Tenant.objects.get(id=tenant_id)
    except Tenant.DoesNotExist:
        return json_error('Company not found', 404)

    data, err = read_json_body(request)
    if err:
        data = {}

    reason = str((data or {}).get('reason') or '').strip()
    now = timezone.now()
    previous_ends_at = tenant.trial_ends_at

    tenant.trial_status = 'CANCELLED'
    tenant.trial_cancelled_at = now
    tenant.trial_cancellation_reason = reason or None
    tenant.save(update_fields=['trial_status', 'trial_cancelled_at', 'trial_cancellation_reason'])

    TrialHistory.objects.create(
        tenant=tenant,
        action='CANCELLED',
        previous_ends_at=previous_ends_at,
        new_ends_at=previous_ends_at,
        performed_by=request.user,
        reason=reason or None,
    )

    return json_success('Trial cancelled successfully', {
        'id': tenant.id,
        'trial_status': tenant.trial_status,
        'trial_cancelled_at': tenant.trial_cancelled_at.isoformat(),
    })


@csrf_exempt
@main_admin_required
@transaction.atomic
def main_admin_extend_trial(request, tenant_id):
    if request.method != 'POST':
        return json_error('Invalid request method', 405)

    try:
        tenant = Tenant.objects.get(id=tenant_id)
    except Tenant.DoesNotExist:
        return json_error('Company not found', 404)

    data, err = read_json_body(request)
    if err:
        return json_error(err, 400)

    try:
        days = int((data or {}).get('days'))
    except (TypeError, ValueError):
        return json_error('Valid positive number of days is required', 400)

    if days < 1 or days > 3650:
        return json_error('Days must be between 1 and 3650', 400)

    now = timezone.now()
    previous_ends_at = tenant.trial_ends_at

    if tenant.trial_status in ('EXPIRED', 'CANCELLED') or not previous_ends_at or previous_ends_at < now:
        base_date = now
    else:
        base_date = previous_ends_at

    new_ends_at = base_date + timedelta(days=days)

    if not tenant.trial_started_at:
        tenant.trial_started_at = now

    tenant.trial_ends_at = new_ends_at
    tenant.trial_status = 'EXTENDED'
    tenant.trial_cancelled_at = None
    tenant.trial_cancellation_reason = None
    tenant.save(update_fields=[
        'trial_started_at',
        'trial_ends_at',
        'trial_status',
        'trial_cancelled_at',
        'trial_cancellation_reason',
    ])

    TrialHistory.objects.create(
        tenant=tenant,
        action='EXTENDED',
        days_added=days,
        previous_ends_at=previous_ends_at,
        new_ends_at=new_ends_at,
        performed_by=request.user,
    )

    return json_success('Trial extended successfully', {
        'id': tenant.id,
        'trial_status': tenant.trial_status,
        'trial_ends_at': tenant.trial_ends_at.isoformat(),
        'remaining_days': _get_trial_remaining_days(tenant),
    })


@csrf_exempt
@main_admin_required
@transaction.atomic
def main_admin_delete_company(request, tenant_id):
    if request.method not in ('DELETE', 'POST'):
        return json_error('Invalid request method', 405)

    try:
        tenant = Tenant.objects.get(id=tenant_id)
    except Tenant.DoesNotExist:
        return json_error('Company not found', 404)

    company_name = tenant.name

    # Collect user IDs linked to this tenant before cascading delete
    candidate_user_ids = list(
        TenantUser.objects.filter(tenant=tenant).values_list('user_id', flat=True)
    )

    # Clear M2M room links on this tenant's bookings before cascade
    for booking in Booking.objects.filter(tenant=tenant):
        booking.rooms.clear()

    # Delete the tenant (cascades to TenantUser, TrialHistory, RoomCategory, Room,
    # Guest, Booking, Payment, Withdrawal, Settings, InventoryItem, MaintenanceLog, OtherIncome)
    tenant.delete()

    # Delete owner/staff User accounts only if they are not superusers and not linked to another tenant
    deleted_users = 0
    for uid in candidate_user_ids:
        if uid == request.user.id:
            continue
        if TenantUser.objects.filter(user_id=uid).exists():
            continue
        count, _ = User.objects.filter(id=uid, is_superuser=False).delete()
        deleted_users += count

    return json_success(
        f'Company "{company_name}" permanently deleted',
        {
            'deleted_tenant_id': tenant_id,
            'company_name': company_name,
            'deleted_users': deleted_users,
        },
    )
