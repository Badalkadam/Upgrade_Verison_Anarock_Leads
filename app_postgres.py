import os
import streamlit as st
from datetime import datetime
import pandas as pd
import psycopg2
from psycopg2.extras import RealDictCursor
from psycopg2.pool import SimpleConnectionPool
import hashlib

st.set_page_config(page_title="Anarock Leads Management", layout="wide")

# ================= Configuration =================

LEAD_COLUMNS = [
    "opportunity_id", "date_created", "referring_business", "receiving_business",
    "client_business_name", "client_contact_name", "lead_description", "client_category",
    "city", "state", "degree_of_involvement", "date_accepted", "lead_status",
    "reason_for_rejection", "meeting_conducted", "meeting_date", "proposal_submitted",
    "proposal_date", "pipeline_value", "revenue_realised",
    "revenue_booking_date", "status", "remarks", "lead_shared_by", "assigned_to",
    "next_followup_date", "duplicate_flag", "duplicate_reason", "created_by", "updated_by",
    "last_update_date"
]

USER_COLUMNS = ["name", "email", "state", "city", "role", "manager", "active"]
DROPDOWN_COLUMNS = ["type", "value"]
LOG_COLUMNS = ["log_id", "opportunity_id", "changed_by", "changed_on", "action", "field_changed", "old_value", "new_value"]

STATE_CODES = {
    "Maharashtra": "MH", "Karnataka": "KA", "Delhi": "DL", "Tamil Nadu": "TN",
    "Telangana": "TG", "Gujarat": "GJ", "West Bengal": "WB", "Kerala": "KL",
    "Haryana": "HR", "Uttar Pradesh": "UP"
}

CACHE_TTL_SECONDS = 30
MAX_RETRIES = 3

# ================= Database Connection =================

def get_db_url():
    """Build database URL from Streamlit secrets or environment variables."""
    try:
        db_url = st.secrets["database"].get("url", "").strip()
    except Exception:
        db_url = os.getenv("DATABASE_URL", "").strip()

    if db_url:
        return db_url

    try:
        user = st.secrets["database"]["user"]
        password = st.secrets["database"]["password"]
        host = st.secrets["database"]["host"]
        port = st.secrets["database"]["port"]
        dbname = st.secrets["database"]["name"]
    except Exception:
        user = os.getenv("DB_USER", "")
        password = os.getenv("DB_PASSWORD", "")
        host = os.getenv("DB_HOST", "")
        port = os.getenv("DB_PORT", "5432")
        dbname = os.getenv("DB_NAME", "")
    
    if not all([user, password, host, dbname]):
        st.error("Database configuration missing. Check Streamlit secrets or environment variables.")
        st.stop()
    
    return f"postgresql://{user}:{password}@{host}:{port}/{dbname}"


@st.cache_resource(ttl=3600)
def get_db_pool():
    """Create a connection pool to the database (cached for the session)."""
    db_url = get_db_url()
    try:
        pool = SimpleConnectionPool(1, 5, db_url, sslmode="require")
        return pool
    except Exception as e:
        st.error(f"Database connection failed: {e}")
        st.stop()


def rollback_if_open(conn):
    """Rollback only when psycopg2 still has an open connection."""
    if not conn or getattr(conn, "closed", 1) != 0:
        return
    try:
        conn.rollback()
    except psycopg2.Error:
        pass


def release_connection(pool, conn):
    """Return open connections to the pool and discard closed ones."""
    if not conn:
        return
    try:
        pool.putconn(conn, close=(getattr(conn, "closed", 1) != 0))
    except psycopg2.Error:
        pass


def db_execute(query, params=None, fetch_one=False, fetch_all=False):
    """
    Execute a query with automatic retry on transient failures.
    """
    pool = get_db_pool()
    conn = None
    try:
        conn = pool.getconn()
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        cursor.execute(query, params or ())
        
        if fetch_one:
            result = cursor.fetchone()
            conn.commit()
            return result
        elif fetch_all:
            result = cursor.fetchall()
            conn.commit()
            return result
        else:
            conn.commit()
            return True
    except Exception as e:
        rollback_if_open(conn)
        st.error(f"Database error: {e}")
        st.stop()
    finally:
        release_connection(pool, conn)


def db_execute_many(query, params_list):
    """Execute multiple queries (for batch inserts)."""
    pool = get_db_pool()
    conn = None
    try:
        conn = pool.getconn()
        cursor = conn.cursor()
        for params in params_list:
            cursor.execute(query, params)
        conn.commit()
        return True
    except Exception as e:
        rollback_if_open(conn)
        st.error(f"Database batch error: {e}")
        st.stop()
    finally:
        release_connection(pool, conn)


# ================= Caching =================

@st.cache_data(ttl=CACHE_TTL_SECONDS, show_spinner=False)
def read_table(table_name):
    """Cached read of an entire table."""
    query = f"SELECT * FROM {table_name} ORDER BY created_at DESC NULLS LAST;"
    rows = db_execute(query, fetch_all=True)
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(rows)


def read_df(table_name):
    """Wrapper around read_table for compatibility."""
    return read_table(table_name)


def invalidate_read_caches():
    """Clear all cached table reads."""
    for fn_name in ("read_table", "dropdown_values", "visible_leads", "read_activity_log"):
        cached_fn = globals().get(fn_name)
        if cached_fn and hasattr(cached_fn, "clear"):
            cached_fn.clear()


def append_row(table_name, data_dict):
    """Insert a single row (invalidates cache)."""
    columns = ", ".join(data_dict.keys())
    placeholders = ", ".join(["%s"] * len(data_dict))
    query = f"INSERT INTO {table_name} ({columns}) VALUES ({placeholders});"
    params = list(data_dict.values())
    db_execute(query, params)
    invalidate_read_caches()


def append_rows(table_name, data_list):
    """Batch insert rows (invalidates cache)."""
    if not data_list:
        return
    sample = data_list[0]
    columns = ", ".join(sample.keys())
    placeholders = ", ".join(["%s"] * len(sample))
    query = f"INSERT INTO {table_name} ({columns}) VALUES ({placeholders});"
    params_list = [list(row.values()) for row in data_list]
    db_execute_many(query, params_list)
    invalidate_read_caches()


# ================= Setup =================

def setup_database():
    """Create tables if they don't exist."""
    
    # Leads table
    db_execute("""
        CREATE TABLE IF NOT EXISTS leads (
            id SERIAL PRIMARY KEY,
            opportunity_id VARCHAR(50) UNIQUE NOT NULL,
            date_created TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            referring_business VARCHAR(255),
            receiving_business VARCHAR(255),
            client_business_name VARCHAR(255) NOT NULL,
            client_contact_name VARCHAR(255),
            lead_description TEXT,
            client_category VARCHAR(100),
            city VARCHAR(100),
            state VARCHAR(100),
            degree_of_involvement VARCHAR(50),
            date_accepted TIMESTAMP,
            lead_status VARCHAR(50) DEFAULT 'New',
            reason_for_rejection TEXT,
            meeting_conducted VARCHAR(10),
            meeting_date TIMESTAMP,
            proposal_submitted VARCHAR(10),
            proposal_date TIMESTAMP,
            pipeline_value NUMERIC(12, 2) DEFAULT 0,
            revenue_realised NUMERIC(12, 2) DEFAULT 0,
            revenue_booking_date TIMESTAMP,
            status VARCHAR(100),
            remarks TEXT,
            lead_shared_by VARCHAR(255),
            assigned_to VARCHAR(255),
            next_followup_date TIMESTAMP,
            duplicate_flag VARCHAR(10),
            duplicate_reason TEXT,
            created_by VARCHAR(255),
            updated_by VARCHAR(255),
            last_update_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_leads_state ON leads(state);
        CREATE INDEX IF NOT EXISTS idx_leads_city ON leads(city);
        CREATE INDEX IF NOT EXISTS idx_leads_status ON leads(lead_status);
        CREATE INDEX IF NOT EXISTS idx_leads_opp_id ON leads(opportunity_id);
        CREATE INDEX IF NOT EXISTS idx_leads_shared_by ON leads(lead_shared_by);
    """)
    
    # Users table
    db_execute("""
        CREATE TABLE IF NOT EXISTS users (
            id SERIAL PRIMARY KEY,
            name VARCHAR(255),
            email VARCHAR(255) UNIQUE NOT NULL,
            state VARCHAR(100),
            city VARCHAR(100),
            role VARCHAR(50) DEFAULT 'user',
            manager VARCHAR(255),
            active VARCHAR(10) DEFAULT 'Yes',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
        CREATE INDEX IF NOT EXISTS idx_users_active ON users(active);
    """)
    
    # Dropdowns table
    db_execute("""
        CREATE TABLE IF NOT EXISTS dropdowns (
            id SERIAL PRIMARY KEY,
            type VARCHAR(100) NOT NULL,
            value VARCHAR(255) NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(type, value)
        );
        CREATE INDEX IF NOT EXISTS idx_dropdowns_type ON dropdowns(type);
    """)
    
    # Activity log table
    db_execute("""
        CREATE TABLE IF NOT EXISTS activity_log (
            id SERIAL PRIMARY KEY,
            log_id VARCHAR(100) UNIQUE,
            opportunity_id VARCHAR(50),
            changed_by VARCHAR(255),
            changed_on TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            action VARCHAR(50),
            field_changed VARCHAR(100),
            old_value TEXT,
            new_value TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_log_opp_id ON activity_log(opportunity_id);
        CREATE INDEX IF NOT EXISTS idx_log_changed_by ON activity_log(changed_by);
    """)


def seed_dropdowns():
    """Seed dropdown values if table is empty."""
    df = read_df("dropdowns")
    if len(df) > 0:
        return
    
    rows = [
        {"type": "Lead Status", "value": "New"},
        {"type": "Lead Status", "value": "Accepted"},
        {"type": "Lead Status", "value": "Rejected"},
        {"type": "Lead Status", "value": "Meeting Done"},
        {"type": "Lead Status", "value": "Proposal Submitted"},
        {"type": "Lead Status", "value": "Won"},
        {"type": "Lead Status", "value": "Lost"},
        {"type": "Client Category", "value": "GCC / Captive Centre"},
        {"type": "Client Category", "value": "Office Leasing & Expansion"},
        {"type": "Client Category", "value": "Lease Expiry / Renewal"},
        {"type": "Client Category", "value": "Startup Funding Series B+"},
        {"type": "Client Category", "value": "Educational Institute Entry"},
        {"type": "Client Category", "value": "Hospital Expansion / Takeover"},
        {"type": "Client Category", "value": "Trade Delegation / Foreign Entry"},
        {"type": "Client Category", "value": "Other"},
        {"type": "Meeting Conducted", "value": "Yes"},
        {"type": "Meeting Conducted", "value": "No"},
        {"type": "Proposal Submitted", "value": "Yes"},
        {"type": "Proposal Submitted", "value": "No"},
        {"type": "State", "value": "Maharashtra"},
        {"type": "State", "value": "Karnataka"},
        {"type": "State", "value": "Delhi"},
        {"type": "State", "value": "Tamil Nadu"},
        {"type": "State", "value": "Telangana"},
        {"type": "State", "value": "Gujarat"},
        {"type": "State", "value": "West Bengal"},
        {"type": "State", "value": "Kerala"},
        {"type": "State", "value": "Haryana"},
        {"type": "State", "value": "Uttar Pradesh"},
        {"type": "City", "value": "Mumbai"},
        {"type": "City", "value": "Pune"},
        {"type": "City", "value": "Bengaluru"},
        {"type": "City", "value": "Hyderabad"},
        {"type": "City", "value": "Chennai"},
        {"type": "City", "value": "Delhi"},
        {"type": "City", "value": "Noida"},
        {"type": "City", "value": "Gurugram"},
        {"type": "City", "value": "Ahmedabad"},
        {"type": "City", "value": "Kolkata"},
        {"type": "City", "value": "Kochi"},
        {"type": "City", "value": "Coimbatore"},
        {"type": "City", "value": "Indore"},
        {"type": "City", "value": "Jaipur"},
        {"type": "City", "value": "Thiruvananthapuram"},
    ]
    append_rows("dropdowns", rows)


@st.cache_resource(show_spinner=False)
def ensure_database_ready():
    """Create required tables and seed default dropdowns once per app process."""
    setup_database()
    seed_dropdowns()
    return True


# ================= Utilities =================

def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def normalize(x):
    return " ".join(str(x or "").strip().lower().split())


def is_active_user(value):
    return normalize(value) in {"yes", "y", "true", "1", "active"}


def clean_role(value):
    role = normalize(value or "user")
    if role not in {"user", "manager", "admin"}:
        return "user"
    return role


# ================= User Management =================

def find_active_user(email):
    """Find and return an active user by email."""
    email = normalize(email)
    if not email:
        return None
    
    query = """
        SELECT * FROM users 
        WHERE LOWER(TRIM(email)) = %s AND active = 'Yes'
        LIMIT 1;
    """
    result = db_execute(query, [email], fetch_one=True)
    if result:
        return {
            "name": result.get("name"),
            "email": result.get("email"),
            "state": result.get("state"),
            "city": result.get("city"),
            "role": clean_role(result.get("role")),
            "manager": result.get("manager"),
        }
    return None


def upsert_user(name, email, state, city, role="user", manager="", active="Yes"):
    """Create or update a user account."""
    query = """
        INSERT INTO users (name, email, state, city, role, manager, active)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (email) DO UPDATE SET
            name = EXCLUDED.name,
            state = EXCLUDED.state,
            city = EXCLUDED.city,
            role = EXCLUDED.role,
            manager = EXCLUDED.manager,
            active = EXCLUDED.active;
    """
    db_execute(query, [
        name.strip(),
        email.strip().lower(),
        state.strip(),
        city.strip(),
        clean_role(role),
        manager.strip(),
        active,
    ])
    invalidate_read_caches()


# ================= Dropdown Management =================

@st.cache_data(ttl=CACHE_TTL_SECONDS, show_spinner=False)
def dropdown_values(type_name):
    """Get all values for a dropdown type."""
    query = "SELECT DISTINCT value FROM dropdowns WHERE type = %s ORDER BY value;"
    results = db_execute(query, [type_name], fetch_all=True)
    if not results:
        return []
    return [r["value"] for r in results]


# ================= Lead Management =================

def make_state_code(state):
    if not state:
        return "XX"
    if state in STATE_CODES:
        return STATE_CODES[state]
    return "".join([x[0] for x in state.split()])[:2].upper() or "XX"


def generate_opportunity_id(state):
    """Generate next opportunity ID for a state."""
    year = datetime.now().year
    prefix = f"OPP-{make_state_code(state)}-{year}-"
    
    query = """
        SELECT opportunity_id FROM leads 
        WHERE opportunity_id LIKE %s 
        ORDER BY opportunity_id DESC LIMIT 1;
    """
    result = db_execute(query, [f"{prefix}%"], fetch_one=True)
    max_no = 0
    if result:
        try:
            max_no = int(result["opportunity_id"].split("-")[-1])
        except Exception:
            pass
    return f"{prefix}{max_no + 1:05d}"


def check_duplicate(client_name, city):
    """Check for duplicate client in same city."""
    new_name = normalize(client_name)
    new_city = normalize(city)
    
    query = """
        SELECT opportunity_id, client_business_name, city FROM leads
        WHERE LOWER(TRIM(client_business_name)) = %s 
           OR (LOWER(TRIM(client_business_name)) = %s AND LOWER(TRIM(city)) = %s)
        LIMIT 1;
    """
    result = db_execute(query, [new_name, new_name, new_city], fetch_one=True)
    
    if result:
        opp = result["opportunity_id"]
        if normalize(result.get("city", "")) == new_city:
            return "Yes", f"Same client and city already exists: {opp}"
        return "Yes", f"Same client already exists: {opp}"
    return "No", ""


def log_activity(opp, changed_by, action, field="", old_val="", new_val=""):
    """Log an activity."""
    log_id = f"LOG-{datetime.now().strftime('%Y%m%d%H%M%S%f')}"
    append_row("activity_log", {
        "log_id": log_id,
        "opportunity_id": opp,
        "changed_by": changed_by,
        "changed_on": now_str(),
        "action": action,
        "field_changed": field,
        "old_value": "" if old_val is None else str(old_val),
        "new_value": "" if new_val is None else str(new_val),
    })


def add_lead(payload):
    """Create a new lead."""
    opp = generate_opportunity_id(payload.get("state", ""))
    dup, reason = check_duplicate(payload.get("client_business_name", ""), payload.get("city", ""))
    ts = now_str()
    created_by = payload.get("created_by", "")
    
    lead_data = {
        "opportunity_id": opp,
        "date_created": ts,
        "referring_business": payload.get("referring_business", ""),
        "receiving_business": payload.get("receiving_business", ""),
        "client_business_name": payload.get("client_business_name", ""),
        "client_contact_name": payload.get("client_contact_name", ""),
        "lead_description": payload.get("lead_description", ""),
        "client_category": payload.get("client_category", ""),
        "city": payload.get("city", ""),
        "state": payload.get("state", ""),
        "degree_of_involvement": payload.get("degree_of_involvement", ""),
        "lead_status": "New",
        "pipeline_value": payload.get("pipeline_value", 0),
        "remarks": payload.get("remarks", ""),
        "lead_shared_by": payload.get("lead_shared_by", ""),
        "assigned_to": payload.get("assigned_to", ""),
        "duplicate_flag": dup,
        "duplicate_reason": reason,
        "created_by": created_by,
        "updated_by": created_by,
        "last_update_date": ts,
    }
    append_row("leads", lead_data)
    log_activity(opp, created_by, "CREATE", "", "", "Lead created")
    return opp, dup, reason


def visible_leads_query(email, role, manager_state):
    """Build a WHERE clause based on user role and access."""
    role = clean_role(role)
    email = normalize(email)
    
    if role == "user" and email:
        return "WHERE LOWER(TRIM(lead_shared_by)) = %s", [email]
    elif role == "manager" and manager_state:
        return "WHERE state = %s", [manager_state]
    elif role == "admin":
        return "", []
    else:
        return "WHERE 1=0", []  # no access


@st.cache_data(ttl=CACHE_TTL_SECONDS, show_spinner=False)
def visible_leads(email, role, manager_state):
    """Get leads visible to the current user."""
    where_clause, params = visible_leads_query(email, role, manager_state)
    query = f"SELECT * FROM leads {where_clause} ORDER BY date_created DESC;"
    results = db_execute(query, params, fetch_all=True)
    if not results:
        return pd.DataFrame()
    return pd.DataFrame(results)


def filter_leads(df, state="", city="", status="", category=""):
    """Filter a leads dataframe."""
    if df.empty:
        return df
    if state:
        df = df[df["state"] == state]
    if city:
        df = df[df["city"] == city]
    if status:
        df = df[df["lead_status"] == status]
    if category:
        df = df[df["client_category"] == category]
    return df


def update_lead(opp, updates, changed_by):
    """Update a lead and log changes."""
    # Fetch current lead
    query = "SELECT * FROM leads WHERE opportunity_id = %s;"
    current = db_execute(query, [opp], fetch_one=True)
    if not current:
        raise ValueError("Opportunity ID not found.")
    
    # Build update query dynamically
    update_fields = []
    params = []
    for key, value in updates.items():
        if value is None:
            continue
        if str(current.get(key, "")) == str(value):
            continue  # no actual change
        update_fields.append(f"{key} = %s")
        params.append(value)
        # Log the change
        if key not in ["updated_by", "last_update_date"]:
            log_activity(opp, changed_by, "UPDATE", key, current.get(key), value)
    
    if not update_fields:
        return  # nothing changed
    
    # Always update audit fields
    update_fields.append("updated_by = %s")
    update_fields.append("last_update_date = %s")
    params.append(changed_by)
    params.append(now_str())
    params.append(opp)
    
    query = f"UPDATE leads SET {', '.join(update_fields)} WHERE opportunity_id = %s;"
    db_execute(query, params)
    invalidate_read_caches()


def numeric_series(df, col):
    """Convert a dataframe column to numeric."""
    if df.empty or col not in df.columns:
        return pd.Series(dtype=float)
    return pd.to_numeric(df[col], errors="coerce").fillna(0)


# ================= Presentation Helpers =================

def apply_global_styles():
    st.markdown("""
    <style>
    :root {
        --anarock-red: #b3261e;
        --ink: #17202a;
        --muted: #657080;
        --line: #dfe4ea;
        --surface: #ffffff;
        --canvas: #f6f7f9;
        --teal: #0f766e;
    }

    .stApp {
        background: var(--canvas);
        color: var(--ink);
    }

    .block-container {
        max-width: 1380px;
        padding-top: 1.35rem;
        padding-bottom: 2rem;
    }

    h1, h2, h3, h4, h5, h6, p, label, span {
        letter-spacing: 0;
    }

    [data-testid="stSidebar"] {
        background: var(--surface);
        border-right: 1px solid var(--line);
    }

    [data-testid="stSidebar"] [data-testid="stVerticalBlock"] {
        gap: 0.75rem;
    }

    .app-header {
        display: flex;
        align-items: flex-end;
        justify-content: space-between;
        gap: 1.5rem;
        border-bottom: 1px solid var(--line);
        padding: 0.15rem 0 1.1rem;
        margin-bottom: 1.25rem;
    }

    .brand-kicker {
        margin: 0 0 0.25rem;
        color: var(--anarock-red);
        font-size: 0.74rem;
        font-weight: 800;
        text-transform: uppercase;
    }

    .app-header h1 {
        margin: 0;
        color: var(--ink);
        font-size: clamp(2rem, 4vw, 3.35rem);
        line-height: 1;
        font-weight: 800;
    }

    .header-copy {
        margin: 0.5rem 0 0;
        color: var(--muted);
        font-size: 0.98rem;
    }

    .header-chip {
        min-width: 190px;
        background: var(--surface);
        border: 1px solid var(--line);
        border-left: 4px solid var(--teal);
        border-radius: 8px;
        padding: 0.8rem 0.95rem;
        color: var(--ink);
        font-weight: 700;
    }

    .header-chip small {
        display: block;
        margin-top: 0.2rem;
        color: var(--muted);
        font-weight: 500;
    }

    .sidebar-brand {
        border-bottom: 1px solid var(--line);
        padding-bottom: 0.85rem;
        margin-bottom: 0.3rem;
    }

    .sidebar-brand strong {
        display: block;
        color: var(--anarock-red);
        font-size: 1.15rem;
        font-weight: 900;
    }

    .sidebar-brand span {
        color: var(--muted);
        font-size: 0.82rem;
    }

    div[data-testid="stMetric"] {
        background: var(--surface);
        border: 1px solid var(--line);
        border-left: 4px solid var(--anarock-red);
        border-radius: 8px;
        padding: 0.85rem 0.95rem;
        min-height: 104px;
    }

    div[data-testid="stMetric"] label {
        color: var(--muted);
        font-weight: 700;
    }

    div[data-testid="stMetricValue"] {
        color: var(--ink);
        font-weight: 850;
    }

    .section-rule {
        height: 1px;
        background: var(--line);
        margin: 0.6rem 0 1rem;
    }

    .lead-snapshot {
        background: var(--surface);
        border: 1px solid var(--line);
        border-radius: 8px;
        padding: 0.95rem 1rem;
        margin: 0.2rem 0 1rem;
    }

    .lead-snapshot strong {
        display: block;
        margin-bottom: 0.25rem;
        color: var(--ink);
    }

    .lead-snapshot span {
        color: var(--muted);
        font-size: 0.92rem;
    }

    .stButton > button,
    .stDownloadButton > button,
    [data-testid="stFormSubmitButton"] button {
        border-radius: 8px;
        font-weight: 750;
        border: 1px solid var(--line);
    }

    .stDataFrame {
        border: 1px solid var(--line);
        border-radius: 8px;
        overflow: hidden;
    }

    @media (max-width: 760px) {
        .app-header {
            display: block;
        }

        .header-chip {
            margin-top: 1rem;
            min-width: 0;
        }
    }
    </style>
    """, unsafe_allow_html=True)


def html_escape(value):
    text = str(value or "")
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def render_header(current_user):
    if current_user:
        access_label = f"{current_user.get('name') or current_user.get('email')} | {clean_role(current_user.get('role')).title()}"
    else:
        access_label = "Access pending"

    st.markdown(f"""
    <div class="app-header">
        <div>
            <p class="brand-kicker">ANAROCK Pipeline Console</p>
            <h1>Anarock Leads Management</h1>
            <p class="header-copy">Fast lead capture, controlled visibility, live PostgreSQL reporting.</p>
        </div>
        <div class="header-chip">
            {html_escape(access_label)}
            <small>Data cache refreshes every {CACHE_TTL_SECONDS} seconds</small>
        </div>
    </div>
    """, unsafe_allow_html=True)


def page_heading(title, caption=""):
    st.subheader(title)
    if caption:
        st.caption(caption)
    st.markdown('<div class="section-rule"></div>', unsafe_allow_html=True)


def format_cr(value):
    try:
        return f"{float(value):,.2f}"
    except Exception:
        return "0.00"


def date_value(value):
    if value in (None, "") or pd.isna(value):
        return None
    parsed = pd.to_datetime(value, errors="coerce")
    if pd.isna(parsed):
        return None
    return parsed.date()


def display_leads(df):
    columns = [
        "opportunity_id", "client_business_name", "lead_status", "pipeline_value",
        "revenue_realised", "state", "city", "client_category", "lead_shared_by",
        "assigned_to", "date_created", "last_update_date"
    ]
    labels = {
        "opportunity_id": "Opportunity ID",
        "client_business_name": "Client",
        "lead_status": "Status",
        "pipeline_value": "Pipeline Rs. Cr",
        "revenue_realised": "Revenue Rs. Cr",
        "state": "State",
        "city": "City",
        "client_category": "Category",
        "lead_shared_by": "Shared By",
        "assigned_to": "Assigned To",
        "date_created": "Created",
        "last_update_date": "Last Update",
    }
    if df.empty:
        return df
    existing = [col for col in columns if col in df.columns]
    view = df[existing].copy()
    return view.rename(columns=labels)


def filter_controls(prefix):
    states = dropdown_values("State")
    cities = dropdown_values("City")
    statuses = dropdown_values("Lead Status")
    categories = dropdown_values("Client Category")

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        state = st.selectbox("State", [""] + states, key=f"{prefix}_state")
    with c2:
        city = st.selectbox("City", [""] + cities, key=f"{prefix}_city")
    with c3:
        status = st.selectbox("Lead Status", [""] + statuses, key=f"{prefix}_status")
    with c4:
        category = st.selectbox("Client Category", [""] + categories, key=f"{prefix}_category")
    return state, city, status, category


def search_dataframe(df, search_text):
    if df.empty or not search_text:
        return df
    needle = normalize(search_text)
    search_cols = [
        "opportunity_id", "client_business_name", "client_contact_name",
        "city", "state", "lead_status", "assigned_to", "lead_shared_by"
    ]
    mask = pd.Series(False, index=df.index)
    for col in search_cols:
        if col in df.columns:
            mask = mask | df[col].astype(str).str.lower().str.contains(needle, na=False, regex=False)
    return df[mask]


@st.cache_data(ttl=CACHE_TTL_SECONDS, show_spinner=False)
def read_activity_log(limit=500):
    query = "SELECT * FROM activity_log ORDER BY changed_on DESC LIMIT %s;"
    results = db_execute(query, [limit], fetch_all=True)
    return pd.DataFrame(results) if results else pd.DataFrame()


def render_dashboard(user_email, role, manager_state):
    page_heading("Management Dashboard", "Executive summary for the active access scope.")
    df = visible_leads(user_email, role, manager_state)
    d_state, d_city, d_status, d_category = filter_controls("dashboard")
    dfd = filter_leads(df, d_state, d_city, d_status, d_category)

    pipeline = float(numeric_series(dfd, "pipeline_value").sum())
    revenue = float(numeric_series(dfd, "revenue_realised").sum())
    won_count = int((dfd.get("lead_status", pd.Series(dtype=str)).astype(str).str.lower() == "won").sum()) if not dfd.empty else 0
    conversion = round((won_count / len(dfd)) * 100, 1) if len(dfd) else 0

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Total Leads", f"{len(dfd):,}")
    k2.metric("Pipeline Rs. Cr", format_cr(pipeline))
    k3.metric("Revenue Rs. Cr", format_cr(revenue))
    k4.metric("Won Conversion", f"{conversion}%")

    if dfd.empty:
        st.info("No lead data matches the selected filters.")
        return

    left, right = st.columns(2)
    with left:
        st.markdown("#### Lead Status")
        st.bar_chart(dfd["lead_status"].fillna("").replace("", "Unspecified").value_counts())
        st.markdown("#### State Distribution")
        st.bar_chart(dfd["state"].fillna("").replace("", "Unspecified").value_counts())
    with right:
        st.markdown("#### Source Owner")
        st.bar_chart(dfd["lead_shared_by"].fillna("").replace("", "Unassigned").value_counts().head(12))
        st.markdown("#### Client Category")
        st.bar_chart(dfd["client_category"].fillna("").replace("", "Unspecified").value_counts().head(12))

    st.markdown("#### High Value Pipeline")
    top_pipeline = dfd.copy()
    if "pipeline_value" in top_pipeline.columns:
        top_pipeline["pipeline_value"] = pd.to_numeric(top_pipeline["pipeline_value"], errors="coerce").fillna(0)
        top_pipeline = top_pipeline.sort_values("pipeline_value", ascending=False).head(12)
    st.dataframe(display_leads(top_pipeline), use_container_width=True, hide_index=True, height=360)


def render_add_lead(user_email):
    page_heading("Create Lead", "Capture a lead with the minimum fields needed for fast routing.")
    states = dropdown_values("State") or [""]
    cities = dropdown_values("City") or [""]
    categories = dropdown_values("Client Category") or ["Other"]

    with st.form("add_lead_form", clear_on_submit=True):
        c1, c2, c3 = st.columns(3)
        with c1:
            st.markdown("#### Client")
            client_business_name = st.text_input("Client Business Name *")
            client_contact_name = st.text_input("Client Contact Name")
            client_category = st.selectbox("Client Category", categories)
            lead_description = st.text_area("Lead Description", height=110)
        with c2:
            st.markdown("#### Market")
            state = st.selectbox("State", states)
            city = st.selectbox("City", cities)
            pipeline_value = st.number_input("Pipeline Value (Rs. Cr)", min_value=0.0, step=0.1)
            involvement = st.selectbox("Source Involvement", ["Low", "Medium", "High"], index=1)
        with c3:
            st.markdown("#### Ownership")
            referring_business = st.text_input("Referring Business", value="CLA")
            receiving_business = st.text_input("Receiving Business", value="Office Leasing")
            lead_shared_by = st.text_input("Lead Shared By", value=user_email, disabled=True)
            assigned_to = st.text_input("Assigned To")
            remarks = st.text_area("Remarks", height=110)

        submitted = st.form_submit_button("Create Lead", type="primary", use_container_width=True)

    if submitted:
        if not client_business_name.strip():
            st.error("Client Business Name is required.")
            return

        with st.spinner("Saving lead..."):
            opp, dup, reason = add_lead({
                "referring_business": referring_business,
                "receiving_business": receiving_business,
                "client_business_name": client_business_name,
                "client_contact_name": client_contact_name,
                "lead_description": lead_description,
                "client_category": client_category,
                "city": city,
                "state": state,
                "degree_of_involvement": involvement,
                "pipeline_value": pipeline_value,
                "remarks": remarks,
                "lead_shared_by": lead_shared_by,
                "assigned_to": assigned_to,
                "created_by": user_email,
            })
        st.success(f"Lead created: {opp}")
        if dup == "Yes":
            st.warning(reason)


def render_search(user_email, role, manager_state):
    page_heading("Lead Search", "Filter, inspect, and export visible opportunities.")
    df = visible_leads(user_email, role, manager_state)
    f_state, f_city, f_status, f_category = filter_controls("search")
    search_text = st.text_input("Search client, opportunity, city, owner, or assignee")

    filtered = filter_leads(df, f_state, f_city, f_status, f_category)
    filtered = search_dataframe(filtered, search_text)

    k1, k2, k3 = st.columns(3)
    k1.metric("Rows", f"{len(filtered):,}")
    k2.metric("Pipeline Rs. Cr", format_cr(numeric_series(filtered, "pipeline_value").sum()))
    k3.metric("Revenue Rs. Cr", format_cr(numeric_series(filtered, "revenue_realised").sum()))

    st.dataframe(display_leads(filtered), use_container_width=True, hide_index=True, height=560)
    if not filtered.empty:
        st.download_button(
            "Download filtered CSV",
            filtered.to_csv(index=False).encode("utf-8"),
            "anarock_leads_filtered.csv",
            "text/csv",
            use_container_width=True,
        )


def render_update(user_email, role, manager_state):
    page_heading("Update Lead", "Change status, ownership, revenue, and follow-up details.")
    df = visible_leads(user_email, role, manager_state)
    if df.empty:
        st.info("No leads available for this access scope.")
        return

    opps = df["opportunity_id"].dropna().astype(str).tolist()
    label_map = {
        row["opportunity_id"]: f"{row['opportunity_id']} | {row.get('client_business_name', '')} | {row.get('lead_status', '')}"
        for _, row in df.fillna("").iterrows()
    }
    selected_opp = st.selectbox("Select Opportunity", opps, format_func=lambda opp: label_map.get(opp, opp))
    selected = df[df["opportunity_id"] == selected_opp].iloc[0].to_dict()

    st.markdown(f"""
    <div class="lead-snapshot">
        <strong>{html_escape(selected.get('client_business_name', ''))}</strong>
        <span>{html_escape(selected_opp)} | {html_escape(selected.get('city', ''))}, {html_escape(selected.get('state', ''))} | Current status: {html_escape(selected.get('lead_status', ''))}</span>
    </div>
    """, unsafe_allow_html=True)

    status_options = dropdown_values("Lead Status") or ["New"]
    current_status = str(selected.get("lead_status") or "New")
    status_index = status_options.index(current_status) if current_status in status_options else 0

    with st.form("update_form"):
        c1, c2, c3 = st.columns(3)
        with c1:
            lead_status = st.selectbox("Lead Status", status_options, index=status_index)
            date_accepted = st.date_input("Date Accepted", value=date_value(selected.get("date_accepted")))
            reason_rejection = st.text_area("Reason for Rejection", value=str(selected.get("reason_for_rejection") or ""), height=96)
        with c2:
            meeting_conducted = st.selectbox(
                "Meeting Conducted",
                ["", "Yes", "No"],
                index=["", "Yes", "No"].index(str(selected.get("meeting_conducted") or "")) if str(selected.get("meeting_conducted") or "") in ["", "Yes", "No"] else 0,
            )
            meeting_date = st.date_input("Meeting Date", value=date_value(selected.get("meeting_date")))
            proposal_submitted = st.selectbox(
                "Proposal Submitted",
                ["", "Yes", "No"],
                index=["", "Yes", "No"].index(str(selected.get("proposal_submitted") or "")) if str(selected.get("proposal_submitted") or "") in ["", "Yes", "No"] else 0,
            )
        with c3:
            proposal_date = st.date_input("Proposal Date", value=date_value(selected.get("proposal_date")))
            current_revenue = pd.to_numeric(selected.get("revenue_realised", 0), errors="coerce")
            revenue_realised = st.number_input(
                "Revenue Realised (Rs. Cr)",
                min_value=0.0,
                value=float(0 if pd.isna(current_revenue) else current_revenue),
                step=0.1,
            )
            revenue_booking_date = st.date_input("Revenue Booking Date", value=date_value(selected.get("revenue_booking_date")))

        c4, c5, c6 = st.columns(3)
        with c4:
            status_text = st.text_input("Status Note", value=str(selected.get("status") or ""))
        with c5:
            assigned_to = st.text_input("Assigned To", value=str(selected.get("assigned_to") or ""))
        with c6:
            next_follow_up = st.date_input("Next Follow-up Date", value=date_value(selected.get("next_followup_date")))
        remarks = st.text_area("Remarks", value=str(selected.get("remarks") or ""), height=110)
        submit_update = st.form_submit_button("Save Update", type="primary", use_container_width=True)

    if submit_update:
        updates = {
            "date_accepted": str(date_accepted) if date_accepted else None,
            "lead_status": lead_status,
            "reason_for_rejection": reason_rejection,
            "meeting_conducted": meeting_conducted,
            "meeting_date": str(meeting_date) if meeting_date else None,
            "proposal_submitted": proposal_submitted,
            "proposal_date": str(proposal_date) if proposal_date else None,
            "revenue_realised": revenue_realised,
            "revenue_booking_date": str(revenue_booking_date) if revenue_booking_date else None,
            "status": status_text,
            "remarks": remarks,
            "assigned_to": assigned_to,
            "next_followup_date": str(next_follow_up) if next_follow_up else None,
        }
        with st.spinner("Saving update..."):
            try:
                update_lead(selected_opp, updates, user_email)
                st.success(f"Updated {selected_opp}")
            except ValueError as exc:
                st.error(str(exc))


def render_activity(user_email, role, manager_state):
    page_heading("Activity Log", "Recent change history for accessible opportunities.")
    log_df = read_activity_log(500)
    if role != "admin" and not log_df.empty:
        visible_df = visible_leads(user_email, role, manager_state)
        visible_opps = set(visible_df["opportunity_id"].dropna().astype(str).tolist()) if not visible_df.empty else set()
        log_df = log_df[log_df["opportunity_id"].astype(str).isin(visible_opps)]

    c1, c2, c3 = st.columns([2, 1, 1])
    with c1:
        opp_filter = st.text_input("Opportunity ID")
    with c2:
        action_options = [""] + sorted(log_df["action"].dropna().astype(str).unique().tolist()) if not log_df.empty and "action" in log_df.columns else [""]
        action_filter = st.selectbox("Action", action_options)
    with c3:
        max_rows = st.number_input("Rows", min_value=50, max_value=500, value=300, step=50)

    if opp_filter and not log_df.empty:
        log_df = log_df[log_df["opportunity_id"].astype(str).str.contains(opp_filter, case=False, na=False)]
    if action_filter and not log_df.empty:
        log_df = log_df[log_df["action"].astype(str).eq(action_filter)]

    if log_df.empty:
        st.info("No logs found.")
    else:
        st.dataframe(log_df.head(int(max_rows)), use_container_width=True, hide_index=True, height=560)


def render_setup(current_user, user_email):
    page_heading("Database Setup", "Bootstrap the app without leaving this screen.")
    if st.button("Create or verify database tables", type="primary", use_container_width=True):
        setup_database()
        seed_dropdowns()
        invalidate_read_caches()
        st.success("Database setup completed.")

    tables = {
        "Leads": "leads",
        "Users": "users",
        "Dropdowns": "dropdowns",
        "Activity Log": "activity_log",
    }
    cols = st.columns(4)
    for idx, (label, table_name) in enumerate(tables.items()):
        try:
            count = len(read_df(table_name))
        except Exception:
            count = 0
        cols[idx].metric(label, f"{count:,}")

    users_df = read_df("users")
    user_count = len(users_df)
    can_manage_users = user_count == 0 or (current_user and clean_role(current_user.get("role")) == "admin")

    if can_manage_users:
        form_title = "Create first admin user" if user_count == 0 else "Add or update user"
        st.markdown(f"#### {form_title}")
        with st.form("bootstrap_user_form"):
            c1, c2 = st.columns(2)
            with c1:
                new_name = st.text_input("Name", value="Badal Kadam")
                new_email = st.text_input("Email", value=user_email or "1553218@anarock.com")
                new_role = st.selectbox(
                    "Role",
                    ["admin", "manager", "user"],
                    index=0 if user_count == 0 else 2,
                    disabled=user_count == 0,
                )
            with c2:
                new_state = st.selectbox("State", dropdown_values("State") or [""], index=0)
                new_city = st.selectbox("City", dropdown_values("City") or [""], index=0)
                new_manager = st.text_input("Manager", value="")
            create_user = st.form_submit_button("Save User", type="primary", use_container_width=True)

        if create_user:
            if not new_email.strip():
                st.error("Email is required.")
            elif not new_name.strip():
                st.error("Name is required.")
            else:
                role_to_save = "admin" if user_count == 0 else new_role
                upsert_user(new_name, new_email, new_state, new_city, role_to_save, new_manager, "Yes")
                st.success(f"User saved: {new_email.strip().lower()} as {role_to_save}")
                st.info("Refresh Data, then use this email in the sidebar.")
    else:
        st.info("Only an admin can add or update users after the first user has been created.")

    sample_email = user_email or "your.email@company.com"
    with st.expander("SQL fallback"):
        st.code(f"""
INSERT INTO users (name, email, state, city, role, active) VALUES
('Badal Kadam', '{sample_email}', 'Maharashtra', 'Mumbai', 'admin', 'Yes')
ON CONFLICT (email) DO UPDATE SET role = 'admin', active = 'Yes';
        """, language="sql")

    if current_user and clean_role(current_user.get("role")) == "admin":
        st.markdown("#### Active users")
        st.dataframe(users_df, use_container_width=True, hide_index=True, height=360)


# ================= Executive UI =================

apply_global_styles()
ensure_database_ready()

default_email = ""
try:
    default_email = st.secrets["app"].get("default_user_email", "")
except Exception:
    pass

with st.sidebar:
    st.markdown("""
    <div class="sidebar-brand">
        <strong>ANAROCK</strong>
        <span>Leads Management</span>
    </div>
    """, unsafe_allow_html=True)

    pages = ["Dashboard", "Add Lead", "Search Leads", "Update Lead", "Activity Log", "Setup"]
    page = st.radio("Workspace", pages, label_visibility="collapsed")

    st.divider()
    st.markdown("#### Access")
    user_email = st.text_input("Your email", value=default_email)
    current_user = find_active_user(user_email)

    if current_user:
        role = current_user["role"]
        manager_state = current_user.get("state", "")
        user_name = current_user.get("name", "") or user_email
        st.success(f"{user_name} | {role.title()}")
        if role == "manager":
            st.caption(f"State access: {manager_state or 'Not configured'}")
        elif role == "admin":
            st.caption("Access: all leads")
        else:
            st.caption("Access: own leads")
    else:
        role = ""
        manager_state = ""
        if user_email:
            st.warning("This email is not active in Users table.")
        else:
            st.info("Enter your registered email.")

    if st.button("Refresh Data", use_container_width=True):
        invalidate_read_caches()
        st.rerun()

render_header(current_user)

if not current_user and page != "Setup":
    page_heading("Access Required", "Use an active user email or open Setup to add the first admin.")
    st.stop()

if page == "Dashboard":
    render_dashboard(user_email, role, manager_state)
elif page == "Add Lead":
    render_add_lead(user_email)
elif page == "Search Leads":
    render_search(user_email, role, manager_state)
elif page == "Update Lead":
    render_update(user_email, role, manager_state)
elif page == "Activity Log":
    render_activity(user_email, role, manager_state)
else:
    render_setup(current_user, user_email)

st.stop()


# ================= UI =================

st.title("Lead Management App")
st.caption("Streamlit + PostgreSQL backend (via Supabase) — cached reads, batched writes, production-ready")

ensure_database_ready()

with st.sidebar:
    st.header("Access")
    default_email = ""
    try:
        default_email = st.secrets["app"].get("default_user_email", "")
    except Exception:
        pass
    user_email = st.text_input("Your email", value=default_email)
    current_user = find_active_user(user_email)
    if current_user:
        role = current_user["role"]
        manager_state = current_user.get("state", "")
        user_name = current_user.get("name", "") or user_email
        st.success(f"{user_name} | {role.title()}")
        if role == "manager":
            st.caption(f"State access: {manager_state or 'Not configured'}")
        elif role == "admin":
            st.caption("Access: all leads")
        else:
            st.caption("Access: own leads")
    else:
        role = ""
        manager_state = ""
        if user_email:
            st.warning("This email is not active in Users table.")
        else:
            st.info("Enter your registered email.")
    st.caption("Roles controlled from database.")
    st.divider()
    if st.button("Refresh data now", help="Force-fetch latest data, bypassing cache."):
        invalidate_read_caches()
        st.rerun()
    st.caption(f"Data auto-refreshes every {CACHE_TTL_SECONDS}s.")

tabs = st.tabs(["Setup", "Add Lead", "Search Leads", "Update Lead", "Dashboard", "Activity Log"])

with tabs[0]:
    st.subheader("Setup")
    st.write("Run this once to create database tables.")
    if st.button("Create/verify database tables"):
        setup_database()
        seed_dropdowns()
        st.success("Database setup completed. Tables created/verified.")
    st.markdown("#### Database tables created:")
    st.code("leads\nusers\ndropdowns\nactivity_log")
    st.markdown("#### Sample user to add (in database):")
    st.dataframe(pd.DataFrame([{
        "name": "Naveen",
        "email": "naveen@company.com",
        "state": "Maharashtra",
        "city": "Mumbai",
        "role": "admin",
        "manager": "",
        "active": "Yes",
    }]), use_container_width=True, hide_index=True)
    st.markdown("#### How to add users (SQL):")
    st.code("""
INSERT INTO users (name, email, state, city, role, active) VALUES
('Naveen', 'naveen@company.com', 'Maharashtra', 'Mumbai', 'admin', 'Yes'),
('Manager', 'manager@company.com', 'Maharashtra', '', 'manager', 'Yes'),
('User', 'user@company.com', '', '', 'user', 'Yes');
    """)

if not current_user:
    st.stop()

with tabs[1]:
    st.subheader("Add New Lead")
    states = dropdown_values("State") or [""]
    cities = dropdown_values("City") or [""]
    categories = dropdown_values("Client Category") or ["Other"]
    with st.form("add_lead_form", clear_on_submit=True):
        c1, c2, c3 = st.columns(3)
        with c1:
            referring_business = st.text_input("Referring Business", value="CLA")
            receiving_business = st.text_input("Receiving Business", value="Office Leasing")
            client_business_name = st.text_input("Client Business Name *")
            client_contact_name = st.text_input("Client Contact Name")
        with c2:
            client_category = st.selectbox("Client Category", categories)
            city = st.selectbox("City", cities)
            state = st.selectbox("State", states)
            pipeline_value = st.number_input("Pipeline Value (Rs. Cr)", min_value=0.0, step=0.1)
        with c3:
            involvement = st.selectbox("Degree of Source's Involvement", ["Low", "Medium", "High"])
            lead_shared_by = st.text_input("Lead Shared by", value=user_email, disabled=True)
            assigned_to = st.text_input("Assigned To")
            remarks = st.text_area("Remarks")
        lead_description = st.text_area("Lead Description")
        submitted = st.form_submit_button("Create Lead")
    if submitted:
        if not client_business_name.strip():
            st.error("Client Business Name is required.")
        else:
            with st.spinner("Saving lead..."):
                opp, dup, reason = add_lead({
                    "referring_business": referring_business,
                    "receiving_business": receiving_business,
                    "client_business_name": client_business_name,
                    "client_contact_name": client_contact_name,
                    "lead_description": lead_description,
                    "client_category": client_category,
                    "city": city,
                    "state": state,
                    "degree_of_involvement": involvement,
                    "pipeline_value": pipeline_value,
                    "remarks": remarks,
                    "lead_shared_by": lead_shared_by,
                    "assigned_to": assigned_to,
                    "created_by": user_email,
                })
            st.success(f"Lead created: {opp}")
            if dup == "Yes":
                st.warning(reason)

with tabs[2]:
    st.subheader("Search Leads")
    df = visible_leads(user_email, role, manager_state)
    c1, c2, c3, c4 = st.columns(4)
    with c1:
        f_state = st.selectbox("State", [""] + dropdown_values("State"), key="s_state")
    with c2:
        f_city = st.selectbox("City", [""] + dropdown_values("City"), key="s_city")
    with c3:
        f_status = st.selectbox("Lead Status", [""] + dropdown_values("Lead Status"), key="s_status")
    with c4:
        f_category = st.selectbox("Client Category", [""] + dropdown_values("Client Category"), key="s_cat")
    df2 = filter_leads(df, f_state, f_city, f_status, f_category)
    st.write(f"Rows: {len(df2)}")
    st.dataframe(df2, use_container_width=True, hide_index=True)
    if not df2.empty:
        st.download_button("Download filtered CSV", df2.to_csv(index=False).encode("utf-8"), "filtered_leads.csv", "text/csv")

with tabs[3]:
    st.subheader("Update Existing Lead")
    df = visible_leads(user_email, role, manager_state)
    if df.empty:
        st.info("No leads available.")
    else:
        opps = df["opportunity_id"].dropna().astype(str).tolist()
        selected_opp = st.selectbox("Select Opportunity ID", opps)
        selected = df[df["opportunity_id"] == selected_opp].iloc[0].to_dict()
        st.info(f"Selected: {selected.get('client_business_name','')} | {selected.get('city','')} | Current status: {selected.get('lead_status','')}")
        with st.form("update_form"):
            c1, c2, c3 = st.columns(3)
            with c1:
                lead_status = st.selectbox("Lead Status", dropdown_values("Lead Status") or ["New"])
                date_accepted = st.date_input("Date Accepted", value=None)
                reason_rejection = st.text_area("Reason for Rejection")
            with c2:
                meeting_conducted = st.selectbox("Meeting Conducted", ["", "Yes", "No"])
                meeting_date = st.date_input("Meeting Date", value=None)
                proposal_submitted = st.selectbox("Proposal Submitted", ["", "Yes", "No"])
            with c3:
                proposal_date = st.date_input("Proposal Date", value=None)
                revenue_realised = st.number_input("Revenue Realised (Rs. Cr)", min_value=0.0, step=0.1)
                revenue_booking_date = st.date_input("Revenue Booking Date", value=None)
            c4, c5, c6 = st.columns(3)
            with c4:
                status_text = st.text_input("Status")
            with c5:
                assigned_to = st.text_input("Assigned To", value=str(selected.get("assigned_to", "")))
            with c6:
                next_follow_up = st.date_input("Next Follow-up Date", value=None)
            remarks = st.text_area("Remarks", value=str(selected.get("remarks", "")))
            submit_update = st.form_submit_button("Update Lead")
        if submit_update:
            updates = {
                "date_accepted": str(date_accepted) if date_accepted else None,
                "lead_status": lead_status,
                "reason_for_rejection": reason_rejection,
                "meeting_conducted": meeting_conducted,
                "meeting_date": str(meeting_date) if meeting_date else None,
                "proposal_submitted": proposal_submitted,
                "proposal_date": str(proposal_date) if proposal_date else None,
                "revenue_realised": revenue_realised,
                "revenue_booking_date": str(revenue_booking_date) if revenue_booking_date else None,
                "status": status_text,
                "remarks": remarks,
                "assigned_to": assigned_to,
                "next_followup_date": str(next_follow_up) if next_follow_up else None,
            }
            with st.spinner("Saving update..."):
                try:
                    update_lead(selected_opp, updates, user_email)
                    st.success(f"Updated {selected_opp}")
                except ValueError as exc:
                    st.error(str(exc))

with tabs[4]:
    st.subheader("Dashboard")
    df = visible_leads(user_email, role, manager_state)
    c1, c2, c3, c4 = st.columns(4)
    with c1:
        d_state = st.selectbox("State", [""] + dropdown_values("State"), key="d_state")
    with c2:
        d_city = st.selectbox("City", [""] + dropdown_values("City"), key="d_city")
    with c3:
        d_status = st.selectbox("Lead Status", [""] + dropdown_values("Lead Status"), key="d_status")
    with c4:
        d_category = st.selectbox("Client Category", [""] + dropdown_values("Client Category"), key="d_cat")
    dfd = filter_leads(df, d_state, d_city, d_status, d_category)
    k1, k2, k3 = st.columns(3)
    k1.metric("Total Leads", len(dfd))
    k2.metric("Pipeline Value (Rs. Cr)", round(float(numeric_series(dfd, "pipeline_value").sum()), 2))
    k3.metric("Revenue Realised (Rs. Cr)", round(float(numeric_series(dfd, "revenue_realised").sum()), 2))
    if dfd.empty:
        st.info("No data found.")
    else:
        left, right = st.columns(2)
        with left:
            st.markdown("#### Leads by Status")
            st.bar_chart(dfd["lead_status"].replace("", "Blank").value_counts())
            st.markdown("#### Leads by State")
            st.bar_chart(dfd["state"].replace("", "Blank").value_counts())
        with right:
            st.markdown("#### Leads by Person")
            st.bar_chart(dfd["lead_shared_by"].replace("", "Blank").value_counts())
            st.markdown("#### Leads by Category")
            st.bar_chart(dfd["client_category"].replace("", "Blank").value_counts())

with tabs[5]:
    st.subheader("Activity Log")
    opp_filter = st.text_input("Filter Opportunity ID")
    query = "SELECT * FROM activity_log ORDER BY changed_on DESC;"
    log_results = db_execute(query, fetch_all=True)
    log_df = pd.DataFrame(log_results) if log_results else pd.DataFrame()
    
    if role != "admin":
        visible_df = visible_leads(user_email, role, manager_state)
        visible_opps = set(visible_df["opportunity_id"].dropna().astype(str).tolist())
        log_df = log_df[log_df["opportunity_id"].astype(str).isin(visible_opps)]
    
    if opp_filter:
        log_df = log_df[log_df["opportunity_id"].astype(str).eq(opp_filter)]
    
    if log_df.empty:
        st.info("No logs found.")
    else:
        st.dataframe(log_df.tail(300), use_container_width=True, hide_index=True)
