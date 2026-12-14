"""Persist forecast pipeline output back to BigQuery."""

from google.cloud import bigquery

from bq import log_table_size

from .config import FORECAST_TABLE


def save_forecast(client, forecast_df):
    schema = [
        bigquery.SchemaField("model", "STRING", mode="REQUIRED"),
        bigquery.SchemaField("station", "STRING", mode="REQUIRED"),
        bigquery.SchemaField("horizon", "INTEGER", mode="REQUIRED"),
        bigquery.SchemaField("as_of", "TIMESTAMP", mode="REQUIRED"),
        bigquery.SchemaField("forecast_time", "TIMESTAMP", mode="REQUIRED"),
        bigquery.SchemaField("predicted_value_cm", "FLOAT", mode="REQUIRED"),
        bigquery.SchemaField("generated_at", "TIMESTAMP", mode="REQUIRED"),
        # batas interval kuantil (cm); NULL untuk Prophet dan bobot MSE lama
        bigquery.SchemaField("predicted_lower_cm", "FLOAT", mode="NULLABLE"),
        bigquery.SchemaField("predicted_upper_cm", "FLOAT", mode="NULLABLE"),
    ]
    # ALLOW_FIELD_ADDITION: tabel lama belum punya dua kolom interval.
    job_config = bigquery.LoadJobConfig(
        schema=schema, write_disposition="WRITE_APPEND",
        schema_update_options=[bigquery.SchemaUpdateOption.ALLOW_FIELD_ADDITION],
    )
    job = client.load_table_from_dataframe(forecast_df, FORECAST_TABLE, job_config=job_config)
    job.result()
    log_table_size(client, FORECAST_TABLE)
