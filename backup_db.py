"""
backup_db.py — Database backup, verification, and restore utility for ChimneyCare.

Creates timestamped JSON backups of all Supabase public tables in `backups/`,
verifies integrity, and optionally uploads to Google Cloud Storage or Google Drive
when configured via environment variables.
"""

import argparse
import json
import logging
import os
from datetime import datetime, timezone

from dotenv import load_dotenv
from supabase_client import get_admin_client

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("chimneycare.backup")

BACKUP_TABLES = [
    "profiles",
    "technicians",
    "amc_plans",
    "services",
    "repair_parts",
    "repair_jobs",
    "chimney_products",
    "orders",
    "promo_codes",
]


def create_backup(output_dir: str = "backups") -> str:
    """Export all Supabase tables into a timestamped JSON file and verify it."""
    sb = get_admin_client()
    os.makedirs(output_dir, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    filepath = os.path.join(output_dir, f"chimneycare_backup_{ts}.json")

    payload = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "tables": {},
        "counts": {},
    }

    for table in BACKUP_TABLES:
        try:
            res = sb.table(table).select("*").execute()
            rows = res.data or []
            payload["tables"][table] = rows
            payload["counts"][table] = len(rows)
            logger.info("Exported %-18s: %d rows", table, len(rows))
        except Exception as exc:
            logger.error("Failed exporting table %s: %s", table, exc)
            raise

    with open(filepath, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False)

    verify_backup(filepath)
    return filepath


def verify_backup(filepath: str) -> dict:
    """Verify backup file exists, is valid JSON, and contains all expected tables."""
    if not os.path.isfile(filepath):
        raise FileNotFoundError(f"Backup file not found: {filepath}")

    with open(filepath, "r", encoding="utf-8") as fh:
        data = json.load(fh)

    if "tables" not in data or "counts" not in data:
        raise ValueError("Invalid backup structure: missing 'tables' or 'counts'.")

    for table in BACKUP_TABLES:
        if table not in data["tables"]:
            raise ValueError(f"Backup missing table: {table}")
        actual = len(data["tables"][table])
        expected = data["counts"].get(table)
        if actual != expected:
            raise ValueError(f"Row count mismatch for {table}: {actual} != {expected}")

    size_bytes = os.path.getsize(filepath)
    logger.info("Verified backup %s (%d bytes, all %d tables valid).", filepath, size_bytes, len(BACKUP_TABLES))
    return data


def restore_backup(filepath: str, apply: bool = False) -> None:
    """
    Restore tables from a verified backup file.
    By default runs in dry-run mode; pass apply=True to upsert rows into Supabase.
    """
    data = verify_backup(filepath)
    sb = get_admin_client()

    # Restore in dependency order
    for table in BACKUP_TABLES:
        rows = data["tables"].get(table, [])
        if not rows:
            logger.info("Restore %-18s: 0 rows (skipped)", table)
            continue
        if not apply:
            logger.info("[DRY-RUN] Would upsert %d rows into %s", len(rows), table)
        else:
            sb.table(table).upsert(rows).execute()
            logger.info("Restored %-18s: %d rows upserted", table, len(rows))


def upload_to_google_if_configured(filepath: str) -> bool:
    """
    Upload backup to Google Cloud Storage or Google Drive if credentials are configured.
    Returns True if uploaded, False if Google integration is not configured.
    """
    creds_path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
    gcs_bucket = os.environ.get("GCS_BUCKET", "").strip()
    gdrive_folder = os.environ.get("GOOGLE_DRIVE_FOLDER_ID", "").strip()

    if not creds_path or not (gcs_bucket or gdrive_folder):
        logger.warning(
            "Google backup not configured (missing GOOGLE_APPLICATION_CREDENTIALS and GCS_BUCKET or GOOGLE_DRIVE_FOLDER_ID). "
            "Backup saved locally only: %s",
            filepath,
        )
        return False

    if not os.path.isfile(creds_path):
        logger.error("GOOGLE_APPLICATION_CREDENTIALS file does not exist.")
        return False

    if gcs_bucket:
        try:
            from google.cloud import storage  # type: ignore

            client = storage.Client()
            bucket = client.bucket(gcs_bucket)
            blob_name = f"chimneycare-backups/{os.path.basename(filepath)}"
            blob = bucket.blob(blob_name)
            blob.upload_from_filename(filepath)
            logger.info("Uploaded backup to GCS bucket '%s' as '%s'.", gcs_bucket, blob_name)
            return True
        except Exception as exc:
            logger.error("GCS upload failed: %s", exc)
            return False

    if gdrive_folder:
        try:
            from google.oauth2 import service_account  # type: ignore
            from googleapiclient.discovery import build  # type: ignore
            from googleapiclient.http import MediaFileUpload  # type: ignore

            scopes = ["https://www.googleapis.com/auth/drive.file"]
            creds = service_account.Credentials.from_service_account_file(creds_path, scopes=scopes)
            service = build("drive", "v3", credentials=creds)
            metadata = {"name": os.path.basename(filepath), "parents": [gdrive_folder]}
            media = MediaFileUpload(filepath, mimetype="application/json")
            created = service.files().create(body=metadata, media_body=media, fields="id").execute()
            logger.info("Uploaded backup to Google Drive (file id: %s).", created.get("id"))
            return True
        except Exception as exc:
            logger.error("Google Drive upload failed: %s", exc)
            return False

    return False


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="ChimneyCare database backup & restore tool")
    parser.add_argument("--verify", help="Verify an existing backup JSON file")
    parser.add_argument("--restore", help="Restore from a backup JSON file (dry-run unless --apply)")
    parser.add_argument("--apply", action="store_true", help="Actually apply restore upserts")
    parser.add_argument("--upload-google", action="store_true", help="Attempt upload to Google if configured")
    args = parser.parse_args()

    if args.verify:
        verify_backup(args.verify)
    elif args.restore:
        restore_backup(args.restore, apply=args.apply)
    else:
        path = create_backup()
        if args.upload_google:
            upload_to_google_if_configured(path)
