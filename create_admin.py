import os, secrets, string
from dotenv import load_dotenv
from supabase_client import get_admin_client

load_dotenv()

def create_or_update_admin(email=None, password=None, name="ChimneyCare Admin"):
    sb = get_admin_client()
    admin_email = email or os.environ.get("ADMIN_EMAIL", "admin.chimneycare@gmail.com")
    admin_password = password or os.environ.get("ADMIN_PASSWORD") or "".join(secrets.choice(string.ascii_letters + string.digits + "!@#$%^&*()") for _ in range(20))
    print(f"Configuring admin user: {admin_email}...")
    try:
        user = next((u for u in sb.auth.admin.list_users() if getattr(u, "email", None) == admin_email), None)
        if not user:
            uid = sb.auth.admin.create_user({"email": admin_email, "password": admin_password, "email_confirm": True, "user_metadata": {"name": name, "role": "admin"}}).user.id
            print(f"  + Created admin user: {admin_email}")
        else:
            uid = user.id
            sb.auth.admin.update_user_by_id(uid, {"password": admin_password, "email_confirm": True})
            print("  + Updated admin password.")

        prof = sb.table("profiles").select("id").eq("id", uid).execute()
        data = {"id": uid, "role": "admin", "name": name, "email": admin_email, "phone": "+918734002200", "whatsapp_number": "+918734002200", "address": "Corporate HQ, Ahmedabad"}
        if not prof.data:
            sb.table("profiles").insert(data).execute()
        else:
            sb.table("profiles").update({"role": "admin", "name": name}).eq("id", uid).execute()
        print("[OK] Admin account ready.")
    except Exception as e:
        print(f"Error configuring admin: {e}")

if __name__ == "__main__":
    create_or_update_admin()
