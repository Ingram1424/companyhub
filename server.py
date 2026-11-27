#!/usr/bin/env python3
"""
Production & Development Server for Multi-Company Hub (Coolify & Railway Ready)
Supports PostgreSQL via DATABASE_URL with seamless local JSON fallback.
"""

import http.server
import socketserver
import os
import sys
import json
import urllib.parse
from datetime import datetime

PORT = int(os.environ.get("PORT", sys.argv[1] if len(sys.argv) > 1 else 8000))

# Persistent directory: support Railway volumes (/data) or custom DATA_DIR
REPO_DIR = os.path.dirname(os.path.abspath(__file__))
if os.path.isdir("/data"):
    DATA_DIR = "/data"
elif os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") and os.path.isdir(os.environ["RAILWAY_VOLUME_MOUNT_PATH"]):
    DATA_DIR = os.environ["RAILWAY_VOLUME_MOUNT_PATH"]
elif os.environ.get("DATA_DIR") and os.path.isdir(os.environ.get("DATA_DIR")):
    DATA_DIR = os.environ.get("DATA_DIR")
else:
    DATA_DIR = REPO_DIR

DATA_FILE = os.path.join(DATA_DIR, "app_data.json")
BUNDLE_FILE = os.path.join(REPO_DIR, "app_data.json")

# Database configuration
DATABASE_URL = os.environ.get("DATABASE_URL")
HAS_PSYCOPG2 = False
try:
    import psycopg2
    from psycopg2.extras import Json, RealDictCursor
    HAS_PSYCOPG2 = True
except ImportError:
    HAS_PSYCOPG2 = False

DB_STATUS = {
    "engine": "local_json",
    "connected": False,
    "url_configured": bool(DATABASE_URL),
    "last_synced": None,
    "error": None
}

def get_db_connection():
    if not DATABASE_URL or not HAS_PSYCOPG2:
        return None
    try:
        # Support postgresql:// and postgres:// scheme
        url = DATABASE_URL
        if url.startswith("postgres://"):
            url = url.replace("postgres://", "postgresql://", 1)
        conn = psycopg2.connect(url, connect_timeout=5)
        return conn
    except Exception as e:
        DB_STATUS["error"] = str(e)
        return None

def init_postgres():
    global DB_STATUS
    if not DATABASE_URL:
        DB_STATUS["engine"] = "local_json"
        DB_STATUS["connected"] = False
        return False

    if not HAS_PSYCOPG2:
        DB_STATUS["error"] = "psycopg2 not installed"
        print("⚠️ DATABASE_URL detected but psycopg2 is not installed. Using local JSON fallback.")
        return False

    conn = get_db_connection()
    if not conn:
        print(f"⚠️ Could not connect to PostgreSQL: {DB_STATUS.get('error')}. Using local JSON fallback.")
        return False

    try:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS hub_store (
                    key VARCHAR(64) PRIMARY KEY,
                    data JSONB NOT NULL,
                    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
                );
            """)
            conn.commit()

            # Seed initial data if table is empty
            cur.execute("SELECT COUNT(*) FROM hub_store WHERE key = 'app_data'")
            count = cur.fetchone()[0]
            if count == 0:
                initial_data = load_local_data()
                if initial_data:
                    cur.execute(
                        "INSERT INTO hub_store (key, data, updated_at) VALUES ('app_data', %s, NOW())",
                        (Json(initial_data),)
                    )
                    conn.commit()
                    print("✅ Seeded initial data into Coolify PostgreSQL (hub_store)")

        conn.close()
        DB_STATUS["engine"] = "coolify_postgresql"
        DB_STATUS["connected"] = True
        DB_STATUS["last_synced"] = datetime.now().isoformat()
        DB_STATUS["error"] = None
        print("🐘 Successfully connected to Coolify PostgreSQL!")
        return True
    except Exception as e:
        DB_STATUS["error"] = str(e)
        print(f"❌ PostgreSQL init error: {e}")
        try:
            conn.close()
        except:
            pass
        return False

def load_local_data():
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                d = json.load(f)
                if d and (d.get("companies") or d.get("users")):
                    return d
        except Exception as e:
            print("Error reading DATA_FILE:", e)

    if os.path.exists(BUNDLE_FILE):
        try:
            with open(BUNDLE_FILE, "r", encoding="utf-8") as f:
                d = json.load(f)
                return d
        except Exception as e:
            print("Error reading BUNDLE_FILE:", e)

    return None

def save_local_data(data):
    saved = False
    try:
        os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        saved = True
    except Exception as e:
        print("Error saving to DATA_FILE:", e)

    if BUNDLE_FILE != DATA_FILE and os.path.exists(os.path.dirname(BUNDLE_FILE)):
        try:
            with open(BUNDLE_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    return saved

def load_data():
    # 1. Try PostgreSQL if configured
    if DB_STATUS["connected"] or DATABASE_URL:
        conn = get_db_connection()
        if conn:
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT data, updated_at FROM hub_store WHERE key = 'app_data'")
                    row = cur.fetchone()
                    if row and row[0]:
                        DB_STATUS["connected"] = True
                        DB_STATUS["engine"] = "coolify_postgresql"
                        DB_STATUS["last_synced"] = row[1].isoformat() if row[1] else datetime.now().isoformat()
                        conn.close()
                        return row[0]
                conn.close()
            except Exception as e:
                print("Error querying PostgreSQL, falling back to local:", e)
                try:
                    conn.close()
                except:
                    pass

    # 2. Fall back to local JSON file
    return load_local_data()

def save_data(data):
    # Always keep local file updated as backup
    save_local_data(data)

    # Save to PostgreSQL
    if DATABASE_URL and HAS_PSYCOPG2:
        conn = get_db_connection()
        if conn:
            try:
                with conn.cursor() as cur:
                    cur.execute("""
                        INSERT INTO hub_store (key, data, updated_at)
                        VALUES ('app_data', %s, NOW())
                        ON CONFLICT (key) DO UPDATE
                        SET data = EXCLUDED.data, updated_at = NOW();
                    """, (Json(data),))
                    conn.commit()
                conn.close()
                DB_STATUS["connected"] = True
                DB_STATUS["engine"] = "coolify_postgresql"
                DB_STATUS["last_synced"] = datetime.now().isoformat()
                return True
            except Exception as e:
                print("Error saving to PostgreSQL:", e)
                DB_STATUS["error"] = str(e)
                try:
                    conn.close()
                except:
                    pass
    return True

class CustomHTTPRequestHandler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate')
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(200)
        self.end_headers()

    def do_GET(self):
        if self.path == "/api/data":
            data = load_data()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(json.dumps(data or {}).encode("utf-8"))
            return
        elif self.path == "/api/db-status":
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            status_info = {
                "engine": DB_STATUS["engine"],
                "connected": DB_STATUS["connected"],
                "url_configured": DB_STATUS["url_configured"],
                "last_synced": DB_STATUS["last_synced"],
                "error": DB_STATUS["error"]
            }
            self.wfile.write(json.dumps(status_info).encode("utf-8"))
            return
        elif self.path == "/api/health":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}')
            return
        super().do_GET()

    def do_POST(self):
        if self.path == "/api/save":
            content_length = int(self.headers.get('Content-Length', 0))
            post_data = self.rfile.read(content_length)
            try:
                payload = json.loads(post_data.decode("utf-8"))
                success = save_data(payload)
                self.send_response(200 if success else 500)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": success,
                    "engine": DB_STATUS["engine"],
                    "connected": DB_STATUS["connected"]
                }).encode("utf-8"))
            except Exception as e:
                self.send_response(400)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
            return
        super().do_POST()

if __name__ == "__main__":
    current_dir = os.path.dirname(os.path.abspath(__file__))
    os.chdir(current_dir)

    # Initialize Postgres DB if configured
    init_postgres()

    # Initialize local data file from bundled data if active DATA_FILE does not exist
    if not os.path.exists(DATA_FILE):
        existing = load_data()
        if existing:
            save_local_data(existing)

    handler = CustomHTTPRequestHandler
    with socketserver.TCPServer(("0.0.0.0", PORT), handler) as httpd:
        print("=" * 60)
        print("🚀 Multi-Company Hub Server (Coolify & Railway Ready)")
        print(f"📡 Server running at: http://0.0.0.0:{PORT}")
        print(f"🗄️ Database Engine: {DB_STATUS['engine']} (Connected: {DB_STATUS['connected']})")
        print("=" * 60)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nServer stopped.")
