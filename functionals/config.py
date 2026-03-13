"""Configuration settings for the analytics system"""
import os
from pathlib import Path

# Base directory for all source_data files
BASE_DIR = Path(__file__).resolve().parent.parent

# File paths
STAGING_DIR = BASE_DIR / 'staging_data'

def get_staging_paths(log_file: Path) -> dict[str, Path]:
    full_name = log_file.name

    # Sanitize for filesystem safety (Windows/Linux compatible)
    safe_name = (
        full_name
        .replace(' ', '_')
        .replace(':', '_')
        .replace('\\', '_')
        .replace('/', '_')
        .replace('|', '_')
        .replace('?', '_')
        .replace('*', '_')
        .replace('"', '_')
        .replace('<', '_')
        .replace('>', '_')
    )

    return {
        'patterns': STAGING_DIR / f"{safe_name}_patterns.json",
        'aggregates': STAGING_DIR / f"{safe_name}_daily_aggregates.csv",
        'state': STAGING_DIR / f"{safe_name}_state.json"
    }

# Default files
PATTERNS_FILE = STAGING_DIR / 'patterns.json'
AGGREGATES_FILE = STAGING_DIR / 'daily_aggregates.csv'
STATE_FILE = STAGING_DIR / 'state.json'

LOG_PATH = BASE_DIR / 'project_logs'
POLL_INTERVAL_SECONDS = 1800
DAYS_THRESHOLD = 65