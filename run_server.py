import os
import sys
import logging
from pathlib import Path

from waitress import serve
from django.core.management import execute_from_command_line

# 1. Determine base directory
if getattr(sys, 'frozen', False):
    BASE_DIR = Path(sys._MEIPASS)
else:
    BASE_DIR = Path(__file__).resolve().parent

LOG_DIR = BASE_DIR / 'logs'
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOG_PATH = LOG_DIR / 'backend.log'

# 2. Setup logging
logging.basicConfig(
    filename=LOG_PATH,
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)

# 3. Set Django settings module
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'LodgeManagement.settings')


def run():
    logging.info('Starting LMS Backend (PostgreSQL)...')

    # 4. Run migrations
    try:
        execute_from_command_line([sys.argv[0], 'migrate', '--noinput'])
        logging.info('Migrations completed.')
    except Exception as e:
        logging.error(f'Migration error: {e}')

    # 5. Start server
    try:
        from LodgeManagement.wsgi import application
        logging.info('Backend server starting on http://127.0.0.1:8000')
        serve(application, host='127.0.0.1', port=8000)
    except Exception as e:
        logging.error(f'Server error: {e}')


if __name__ == '__main__':
    run()
