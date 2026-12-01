import re
import pathlib

p = pathlib.Path('d:/Tron-Projects/LodgeManagementSoftware/backend/App/views.py')
text = p.read_text('utf-8')

# 1. Add is_complimentary to instant_booking
instant_booking_old = """
        advance_payment = Decimal(
            data.get('advance_payment', 0)
        )
        advance_method = _normalize_payment_method(data.get('advance_payment_method') or data.get('payment_method'))

        deposit_amount = Decimal(
            data.get('deposit_amount', 0)
        )
"""
instant_booking_new = """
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
"""
text = text.replace(instant_booking_old, instant_booking_new)

instant_booking_create_old = """
            number_of_guests=data.get(
                'number_of_guests'
            ) or 1,

            tariff_amount=data.get(
                'tariff_amount'
            ),

            advance_payment=advance_payment,
"""
instant_booking_create_new = """
            number_of_guests=data.get(
                'number_of_guests'
            ) or 1,

            tariff_amount=tariff_amount,

            advance_payment=advance_payment,
            is_complimentary=is_complimentary,
"""
text = text.replace(instant_booking_create_old, instant_booking_create_new)

# 2. Add is_complimentary to pre_booking
pre_booking_old = """
        advance_payment = Decimal(
            data.get('advance_payment', 0)
        )
        advance_method = _normalize_payment_method(data.get('advance_payment_method') or data.get('payment_method'))

        deposit_amount = Decimal(
            data.get('deposit_amount', 0)
        )
"""
pre_booking_new = """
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
"""
text = text.replace(pre_booking_old, pre_booking_new)

pre_booking_create_old = """
            number_of_guests=data.get(
                'number_of_guests'
            ) or 1,

            tariff_amount=data.get(
                'tariff_amount'
            ),

            advance_payment=advance_payment,
"""
pre_booking_create_new = """
            number_of_guests=data.get(
                'number_of_guests'
            ) or 1,

            tariff_amount=tariff_amount,

            advance_payment=advance_payment,
            is_complimentary=is_complimentary,
"""
text = text.replace(pre_booking_create_old, pre_booking_create_new)


# 3. Add GST to financial_summary_report
# Let's find financial_summary_report and update it
fin_sum_old = """
            expenses = Withdrawal.objects.filter(created_at__date=curr).aggregate(Sum('amount'))['amount__sum'] or 0
            data.append({
                'date': curr.strftime('%d-%m-%Y'),
                'cash': str(by_method['CASH']),
                'upi': str(by_method['UPI']),
                'card': str(by_method['CARD']),
                'bank': str(by_method['BANK']),
                'collected': str(income),
                'withdrawals': str(expenses),
                'net': str(income - expenses)
            })
            curr += timedelta(days=1)
"""
fin_sum_new = """
            expenses = Withdrawal.objects.filter(created_at__date=curr).aggregate(Sum('amount'))['amount__sum'] or 0
            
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
                'base_revenue': f"{base_revenue_f:.2f}",
                'gst_collected': f"{gst_collected_f:.2f}",
                'withdrawals': str(expenses),
                'net': str(income - expenses)
            })
            curr += timedelta(days=1)
"""
text = text.replace(fin_sum_old, fin_sum_new)


# Also in `_booking_to_dict` we want to output is_complimentary
booking_to_dict_old = """    return {
        'id': b.id,
        'booking_id': b.booking_id,
        'guest': {
"""
booking_to_dict_new = """    return {
        'id': b.id,
        'booking_id': b.booking_id,
        'is_complimentary': getattr(b, 'is_complimentary', False),
        'guest': {
"""
text = text.replace(booking_to_dict_old, booking_to_dict_new)


p.write_text(text, 'utf-8')
print("Replaced!")
