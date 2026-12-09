"""
Gunicorn configuration for EDL Network Management Portal on Ubuntu Server.
"""

import multiprocessing
import os
from pathlib import Path

chdir = os.environ.get('GUNICORN_CHDIR', str(Path(__file__).resolve().parents[2] / 'backend'))
bind = os.environ.get('GUNICORN_BIND', 'unix:/run/edl-portal/edl-portal.sock')
workers = int(os.environ.get('GUNICORN_WORKERS', str(max(2, min(8, multiprocessing.cpu_count() * 2 + 1)))))
worker_class = 'sync'
timeout = int(os.environ.get('GUNICORN_TIMEOUT', '60'))
graceful_timeout = 30
keepalive = 5
max_requests = 1000
max_requests_jitter = 100

# Send Gunicorn logs to systemd journald
accesslog = '-'
errorlog = '-'
loglevel = os.environ.get('GUNICORN_LOG_LEVEL', 'info')
capture_output = True
