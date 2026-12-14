"""Entrypoint gunicorn (Cloud Run service `flood-dashboard`, deploy/setup_dashboard.sh).

Dijalankan dari src/:  gunicorn dashboard.wsgi:server
Pakai satu worker tanpa --preload: thread pembaca BigQuery dimulai di proses yang melayani
(thread yang dibuat sebelum fork tidak ikut ke worker), dan cache snapshot ada di memori worker itu.
"""

from logging_setup import configure_logging

from .app import RANGES, STEP_HOURS, app
from .data import start_refresher

configure_logging()
start_refresher({max(hours // STEP_HOURS, 1) for _, hours in RANGES.values()})

server = app.server
