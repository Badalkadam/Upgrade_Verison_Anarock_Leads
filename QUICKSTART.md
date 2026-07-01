# Quick Start: 10 Minutes to Production

This is the **fastest path** to getting your Lead Management App running with 
a real database instead of Google Sheets.

## 5-Minute Setup (Supabase)

### 1. Create free Supabase account (2 min)

Go to **supabase.com** → Sign up → Create new project

Select region closest to you (India if you're in India). Wait for DB to provision.

### 2. Copy database credentials (1 min)

Once provisioned, go to **Settings → Database**

Copy these 5 pieces of information:
```
user: postgres
password: [PASTE FROM "Database password" field]
host: [PASTE FROM "Connection string" field, between :// and :5432]
port: 5432
name: postgres
```

Example connection string:
```
postgresql://postgres:my_password_123@abc123.supabase.co:5432/postgres
```

You'd extract:
- host = `abc123.supabase.co`
- password = `my_password_123`

### 3. Push to GitHub (2 min)

```bash
cd lead_app_v2
git init
git add .
git commit -m "Initial commit"
git branch -M main
git remote add origin https://github.com/YOUR_USERNAME/YOUR_REPO
git push -u origin main
```

## 5-Minute Deployment (Streamlit Cloud)

### 4. Deploy to Streamlit Cloud (2 min)

Go to **share.streamlit.io**

Click "Create app"

- GitHub repo: select your repo
- Branch: `main`
- Main file path: `app_postgres.py`

Click "Deploy"

### 5. Add secrets (2 min)

Once deployed (takes ~30 seconds), click app menu (⋮) → **Settings → Secrets**

Paste this, replacing values with your Supabase credentials:

```toml
[app]
default_user_email = "your.email@company.com"

[database]
user = "postgres"
password = "PASTE_PASSWORD_FROM_SUPABASE"
host = "PASTE_HOST_FROM_SUPABASE"
port = "5432"
name = "postgres"
```

Click "Save" → app reboots automatically

## Verification (1 minute)

Once restarted, click the app link. You should see the Lead Management App homepage.

Go to **Setup** tab → **"Create/verify database tables"** → click the button

You should see ✓ "Database setup completed."

## Add your first user (30 seconds)

In Supabase web dashboard, go to **SQL Editor** (left sidebar)

Paste this and run:

```sql
INSERT INTO users (name, email, state, city, role, active) VALUES
('Your Name', 'your.email@company.com', 'Maharashtra', 'Mumbai', 'admin', 'Yes');
```

Click "Run"

## Log in to the app (30 seconds)

Go back to your Streamlit app

Refresh the page

In the sidebar, enter your email → you should see ✓ with your role

**Done.** You now have a production database.

## Next steps (optional, after 10 min)

1. **Add more users** (in Supabase SQL Editor):
   ```sql
   INSERT INTO users (name, email, state, city, role, active) VALUES
   ('Manager Name', 'manager@company.com', 'Maharashtra', '', 'manager', 'Yes'),
   ('User Name', 'user@company.com', '', '', 'user', 'Yes');
   ```

2. **Test adding a lead** in the "Add Lead" tab

3. **Keep the app warm** (optional, free):
   - Go to uptimerobot.com
   - Add monitor → HTTP(s) → your app URL → every 5 min
   - Prevents cold-starts

4. **Back up your data** (automatic in Supabase, but to be safe):
   - In Supabase, go to Settings → Backups → "Save a backup"

That's it. Your app is live.

---

## If something goes wrong

### "Database connection failed"

→ Check your secrets in Streamlit Cloud Settings
→ Copy-paste from Supabase again, carefully
→ Click "Save" and wait for reboot

### "This email is not active"

→ User not found or `active ≠ 'Yes'`
→ Run SQL: `SELECT * FROM users WHERE email = 'your@email.com';`
→ If not there, add: `INSERT INTO users (...) VALUES (...);`
→ If `active = 'No'`, run: `UPDATE users SET active = 'Yes' WHERE email = '...';`

### App crashes on "Setup"

→ Check Streamlit Cloud logs (App menu → Manage app → Logs)
→ Look for red error text
→ Most common: typo in database credentials
→ Fix in Settings → Secrets and try again

---

## You're done

Your 17 users can now log in from anywhere, any state, and:
- Create leads
- Update leads
- Search leads
- See dashboards
- View activity logs

Everything backed by a real, durable, searchable database.

No Google Sheets rate limits. No API quota errors. Just works.
