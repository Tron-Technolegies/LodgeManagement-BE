
# urls.py

from django.urls import path
from . import views

urlpatterns = [

    path('auth/login/',views.login_view,name='login'),
    path('auth/logout/',views.logout_view,name='logout'),
    path('auth/me/',views.current_user_view,name='current_user'),
    path('auth/signup/',views.signup_view,name='signup'),

    path('main-admin/overview/', views.main_admin_overview, name='main_admin_overview'),
    path('main-admin/tenants/<int:tenant_id>/history/', views.main_admin_tenant_history, name='main_admin_tenant_history'),
    path('main-admin/tenants/<int:tenant_id>/cancel-trial/', views.main_admin_cancel_trial, name='main_admin_cancel_trial'),
    path('main-admin/tenants/<int:tenant_id>/extend-trial/', views.main_admin_extend_trial, name='main_admin_extend_trial'),
    path('main-admin/tenants/<int:tenant_id>/delete/', views.main_admin_delete_company, name='main_admin_delete_company'),

    path('dashboard/',views.dashboard,name='dashboard'),
    path('room-categories/',views.room_categories,name='room_categories'),
    path('add-room-category/',views.add_room_category,name='add_room_category'),
    path('edit-room-category/<int:id>/',views.edit_room_category,name='edit_room_category'),
    path('delete-room-category/<int:id>/',views.delete_room_category,name='delete_room_category'),
    path('rooms/',views.rooms,name='rooms'),
    path('add-room/',views.add_room,name='add_room'),
    path('edit-room/<int:id>/',views.edit_room,name='edit_room'),
    path('delete-room/<int:id>/',views.delete_room,name='delete_room'),
    path('instant-booking/',views.instant_booking,name='instant_booking'),
    path('pre-booking/',views.pre_booking,name='pre_booking'),
    path('bookings/',views.bookings,name='bookings'),
    path('check-in/<int:id>/',views.check_in_guest,name='check_in_guest'),
    path('check-out/<int:id>/',views.check_out_guest,name='check_out_guest'),
    path('change-room/<int:booking_id>/',views.change_room,name='change_room'),
    path('edit-booking/<int:booking_id>/',views.edit_booking,name='edit_booking'),
    path('delete-booking/<int:booking_id>/',views.delete_booking,name='delete_booking'),
    path('payment/',views.payment_view,name='payment'),
    path('delete-payment/<int:payment_id>/',views.delete_payment,name='delete_payment'),
    path('edit-payment/<int:payment_id>/',views.edit_payment,name='edit_payment'),
    path('delete-withdrawal/<int:withdrawal_id>/',views.delete_withdrawal,name='delete_withdrawal'),
    path('edit-withdrawal/<int:withdrawal_id>/',views.edit_withdrawal,name='edit_withdrawal'),

    path('withdrawal/',views.withdrawal_view,name='withdrawal'),
    path('other-income/',views.other_income_view,name='other_income'),
    path('edit-other-income/<int:income_id>/',views.edit_other_income,name='edit_other_income'),
    path('delete-other-income/<int:income_id>/',views.delete_other_income,name='delete_other_income'),

    path('daily-income/',views.daily_income,name='daily_income'),
    path('bookings-by-date/',views.bookings_by_date,name='bookings_by_date'),
    path('bookings-calendar/',views.bookings_calendar,name='bookings_calendar'),
    path('report-room-wise/',views.room_wise_report,name='room_wise_report'),
    path('report-financial-summary/',views.financial_summary_report,name='financial_summary_report'),
    path('report-customer-history/',views.customer_history_report,name='customer_history_report'),
    path('settings/',views.get_settings,name='get_settings'),
    path('update-settings/',views.update_settings,name='update_settings'),
    path('verify-password/',views.verify_password,name='verify_password'),
    path('verify-admin-password/',views.verify_admin_password,name='verify_admin_password'),

    path('checkouts-today/',views.checkouts_today,name='checkouts_today'),
    
    path('inventory/',views.get_inventory,name='get_inventory'),
    path('add-inventory/',views.add_inventory,name='add_inventory'),
    path('edit-inventory/<int:id>/',views.edit_inventory,name='edit_inventory'),
    path('restock-inventory/',views.restock_inventory,name='restock_inventory'),
    path('reduce-inventory/',views.reduce_inventory,name='reduce_inventory'),
    path('delete-inventory/<int:id>/',views.delete_inventory,name='delete_inventory'),
    path('laundry-categories/',views.laundry_categories,name='laundry_categories'),
    path('add-laundry-category/',views.add_laundry_category,name='add_laundry_category'),
    path('edit-laundry-category/<int:id>/',views.edit_laundry_category,name='edit_laundry_category'),
    path('delete-laundry-category/<int:id>/',views.delete_laundry_category,name='delete_laundry_category'),
    path('complete-maintenance/',views.complete_maintenance,name='complete_maintenance'),
    path('process-laundry/',views.process_laundry,name='process_laundry'),
]
