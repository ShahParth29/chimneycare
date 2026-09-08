import os
from flask import session
from supabase import create_client, Client
from supabase.client import ClientOptions
from supabase_auth import SyncSupportedStorage
from dotenv import load_dotenv

load_dotenv()
SUPABASE_URL = os.environ.get("SUPABASE_URL", "")
SUPABASE_ANON_KEY = os.environ.get("SUPABASE_ANON_KEY", "")
SUPABASE_SERVICE_ROLE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")

class FlaskSessionStorage(SyncSupportedStorage):
    def get_item(self, key: str):
        try: return session.get(key)
        except Exception: return None

    def set_item(self, key: str, value: str):
        try: session[key] = value
        except Exception: pass

    def remove_item(self, key: str):
        try: session.pop(key, None)
        except Exception: pass

def get_supabase_client() -> Client:
    return create_client(SUPABASE_URL, SUPABASE_ANON_KEY, options=ClientOptions(storage=FlaskSessionStorage()))

def get_admin_client() -> Client:
    return create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)
