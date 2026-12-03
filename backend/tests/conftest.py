import os

# The tests must never reach the real Supabase project configured in backend/.env:
# environment variables override the .env file, and empty values select the in-memory store.
os.environ["SUPABASE_URL"] = ""
os.environ["SUPABASE_SECRET_KEY"] = ""
