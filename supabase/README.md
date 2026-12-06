# Supabase

Sentinel Echo needs only a Supabase **Postgres** database with the `vector` extension.
It does not use Supabase Auth, Storage or the REST API: the app keeps its own users and permission checks,
and every query goes through the FastAPI function on Vercel.

1. Create a project. In **Database → Extensions**, enable `vector` (the migration also runs `CREATE EXTENSION IF NOT EXISTS vector`).
2. In **Connect**, copy the **Transaction pooler** URI (port 6543) and set it as `DATABASE_URL` in Vercel.
   The app turns off prepared statements and uses transaction-scoped locks, so the pooler is safe.
3. The schema in [`backend/migrations/001_init.sql`](../backend/migrations/001_init.sql) is applied on the first request.
   To apply it by hand instead, paste it into the SQL editor.
