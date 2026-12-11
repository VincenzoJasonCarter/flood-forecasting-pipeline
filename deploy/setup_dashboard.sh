#!/usr/bin/env bash
# Deploy dashboard (src/dashboard) sebagai Cloud Run service `flood-dashboard` di asia-southeast2,
# satu project dengan job `flood-hourly` (deploy/setup_cloud_run.sh). Dashboard hanya membaca
# BigQuery (forecast_output, station_features, rainfall, model_selection, metadata).
#
# Prasyarat: `gcloud auth login`, Artifact Registry `flood` sudah ada (setup_cloud_run.sh).
# Dijalankan dari root repo (Git Bash):  bash deploy/setup_dashboard.sh
# Aman dijalankan ulang, dan itu juga cara deploy ulang setelah kode dashboard berubah.
#
# Akses: default PRIVAT (hanya akun dengan roles/run.invoker, mis. owner project). Buka lewat
#   gcloud run services proxy flood-dashboard --region asia-southeast2 --project thesis-506605 --port 8050
# lalu http://localhost:8050. PUBLIC=true membuka URL untuk siapa saja: status Siaga dan saran
# evakuasi dari model riset bisa disangka peringatan resmi BPBD, jadi pikirkan dulu.
#
# Biaya: MIN_INSTANCES=0 (default) = tanpa biaya saat tidak dibuka, tapi pembukaan pertama setelah
# sepi menunggu start + query BigQuery pertama (puluhan detik). MIN_INSTANCES=1 menghilangkan itu
# dengan biaya satu instance idle terus-menerus.
set -euo pipefail

PROJECT=${PROJECT:-thesis-506605}
REGION=${REGION:-asia-southeast2}
PUBLIC=${PUBLIC:-false}
MIN_INSTANCES=${MIN_INSTANCES:-0}
MAX_INSTANCES=${MAX_INSTANCES:-1}   # naikkan kalau publik: saat banjir pengunjung datang bersamaan
REPO=flood
IMAGE=$REGION-docker.pkg.dev/$PROJECT/$REPO/dashboard:latest
SERVICE=flood-dashboard
SA_NAME=flood-dashboard
SA=$SA_NAME@$PROJECT.iam.gserviceaccount.com

gc() { gcloud --project "$PROJECT" --quiet "$@"; }

echo "== APIs"
gc services enable run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com \
    bigquery.googleapis.com

echo "== Artifact Registry"
gc artifacts repositories describe "$REPO" --location "$REGION" >/dev/null 2>&1 ||
    gc artifacts repositories create "$REPO" --location "$REGION" --repository-format docker

echo "== Build image (Cloud Build, deploy/dashboard.Dockerfile)"
gc builds submit --region "$REGION" --config deploy/dashboard.cloudbuild.yaml \
    --substitutions "_IMAGE=$IMAGE" .

echo "== Service account (hanya baca BigQuery)"
gc iam service-accounts describe "$SA" >/dev/null 2>&1 ||
    gc iam service-accounts create "$SA_NAME" --display-name "Flood dashboard (read-only)"
for role in roles/bigquery.dataViewer roles/bigquery.jobUser; do
    gc projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$SA" --role "$role" \
        --condition None >/dev/null
done

echo "== Cloud Run service $SERVICE"
# MAX_INSTANCES: tiap instance punya pembaca BigQuery latar belakang dan cache sendiri, jadi tiap
# instance tambahan = query BigQuery tambahan. 1 cukup untuk privat; untuk publik 3-5 supaya lonjakan
# pengunjung saat banjir tidak antre di satu instance. CPU di-throttle di luar request (billing
# per request): thread pembaca latar belakang nyaris tanpa CPU dan pembacaannya sering gagal
# (SSL EOF ke BigQuery), jadi kalau snapshot sudah lewat 2x refresh_seconds, callback halaman
# membaca BigQuery sendiri selama request (dashboard/data.py, _too_old).
if [ "$PUBLIC" = "true" ]; then auth=--allow-unauthenticated; else auth=--no-allow-unauthenticated; fi
gc run deploy "$SERVICE" --region "$REGION" --image "$IMAGE" --service-account "$SA" \
    --set-env-vars "GCP_PROJECT=$PROJECT,TZ=Asia/Jakarta" \
    --cpu 1 --memory 1Gi --concurrency 20 --cpu-boost \
    --min-instances "$MIN_INSTANCES" --max-instances "$MAX_INSTANCES" \
    "$auth"

if [ "$PUBLIC" != "true" ]; then
    # deploy ulang dengan PUBLIC=false setelah pernah publik: pastikan binding allUsers hilang
    gc run services remove-iam-policy-binding "$SERVICE" --region "$REGION" \
        --member allUsers --role roles/run.invoker >/dev/null 2>&1 || true
fi

URL=$(gc run services describe "$SERVICE" --region "$REGION" --format 'value(status.url)')
echo "Selesai: $URL"
if [ "$PUBLIC" = "true" ]; then
    echo "URL ini publik."
else
    echo "Privat. Buka lewat:  gcloud run services proxy $SERVICE --region $REGION --project $PROJECT --port 8050"
    echo "lalu http://localhost:8050"
fi
