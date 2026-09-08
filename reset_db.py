import os
from dotenv import load_dotenv
from supabase_client import get_admin_client
from seed_data import seed
from create_admin import create_or_update_admin

load_dotenv()

def reset_database():
    sb = get_admin_client()
    print("Resetting Database...\n")
    dummy_uuid = "00000000-0000-0000-0000-000000000000"
    for table in ["services", "repair_jobs", "orders"]:
        try:
            sb.table(table).delete().neq("id", dummy_uuid).execute()
            print(f"  + Cleared {table}.")
        except Exception as e:
            print(f"  * Note on {table}: {e}")

    try:
        admin_email = os.environ.get("ADMIN_EMAIL", "admin.chimneycare@gmail.com")
        for u in sb.auth.admin.list_users():
            if getattr(u, "email", None) != admin_email:
                try:
                    sb.table("profiles").delete().eq("id", u.id).execute()
                    sb.auth.admin.delete_user(u.id)
                    print(f"  + Removed test user: {u.email}")
                except Exception as ex:
                    print(f"  * Error deleting {u.email}: {ex}")
    except Exception as e:
        print(f"  * Auth cleanup note: {e}")

    try:
        sb.table("promo_codes").update({"current_uses": 0}).neq("id", dummy_uuid).execute()
        print("  + Reset promo counters.")
    except Exception as e:
        print(f"  * Promo reset note: {e}")

    print("\nSeeding catalog data & admin...")
    seed()
    create_or_update_admin()
    print("\nDatabase reset complete!")

if __name__ == "__main__":
    reset_database()
