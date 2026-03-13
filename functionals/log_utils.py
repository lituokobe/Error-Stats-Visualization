import logging
import datetime
import os
from functionals.config import LOG_PATH

# Create log folder if it doesn't exist
os.makedirs(LOG_PATH, exist_ok=True)

# Generate a timestamp for the log filename
timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

pea_log_filename = os.path.join(LOG_PATH, f"php_error_analytics_{timestamp}.log")

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(module)s - %(levelname)s: %(message)s',
    handlers=[
        logging.FileHandler(pea_log_filename, encoding='utf-8'),
        logging.StreamHandler()
    ],
    force=True
)
logger_analytics = logging.getLogger(__name__)