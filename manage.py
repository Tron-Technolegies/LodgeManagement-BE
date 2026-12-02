# #!/usr/bin/env python
# """Django's command-line utility for administrative tasks."""
# import os
# import sys


# def main():
#     """Run administrative tasks."""
#     os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'LodgeManagement.settings')
#     try:
#         from django.core.management import execute_from_command_line
#     except ImportError as exc:
#         raise ImportError(
#             "Couldn't import Django. Are you sure it's installed and "
#             "available on your PYTHONPATH environment variable? Did you "
#             "forget to activate a virtual environment?"
#         ) from exc
#     execute_from_command_line(sys.argv)


# if __name__ == '__main__':
#     main()



#!/usr/bin/env python
import os
import sys


def main():
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'LodgeManagement.settings')

    try:
        from django.core.management import execute_from_command_line

        if len(sys.argv) > 1 and sys.argv[1] == 'migrate':
            import django
            django.setup()

            from django.db import connection
            from django.db.migrations.recorder import MigrationRecorder

            recorder = MigrationRecorder(connection)
            applied = recorder.applied_migrations()

            print("\n========== DATABASE DIAGNOSTIC ==========")
            print("HOST:", connection.settings_dict['HOST'])
            print("DATABASE:", connection.settings_dict['NAME'])
            print("USER:", connection.settings_dict['USER'])
            print("MIGRATION TABLE EXISTS:", recorder.has_table())
            print(
                "0014 APPLIED:",
                ('App', '0014_booking_is_complimentary_alter_booking_check_in_and_more') in applied
            )
            print(
                "0022 APPLIED:",
                ('App', '0022_laundrycategory_inventoryitem_category_and_more') in applied
            )

            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT current_database(), current_user, current_schema()"
                )
                print("DATABASE IDENTITY:", cursor.fetchone())

            print("=========================================\n")

    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Check your environment."
        ) from exc

    execute_from_command_line(sys.argv)


if __name__ == '__main__':
    main()