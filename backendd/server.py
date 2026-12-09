import json
import os
import re
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv
from pymongo import MongoClient
from pymongo.errors import DuplicateKeyError, PyMongoError


BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

MONGODB_URI = os.environ.get("MONGODB_URI")
INDEX_PATH = BASE_DIR / "index.html"
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
WAITLIST_OPTIONS = {
    "role": {
        "Content Creator",
        "Video Editor",
        "Creative Professional",
        "Agency / Organisation",
        "Other",
    },
    "platform": {"YouTube", "Instagram", "TikTok", "Multiple Platforms", "Other"},
    "interest": {
        "AI Video Creation",
        "Intelligent Video Editing",
        "Creator Intelligence",
        "All of the Above",
    },
}


def connect_to_database():
    if not MONGODB_URI:
        raise RuntimeError(
            "MONGODB_URI is missing. Set it in backendd/.env or Render environment variables."
        )

    client = MongoClient(MONGODB_URI, serverSelectionTimeoutMS=5000)
    client.admin.command("ping")
    database = client["pluto"]
    waitlist = database["waitlist"]
    waitlist.create_index("email", unique=True)
    return client, waitlist, database["contact"]


class WaitlistHTTPServer(ThreadingHTTPServer):
    def __init__(self, address, handler, client, waitlist, contact):
        super().__init__(address, handler)
        self.client = client
        self.waitlist = waitlist
        self.contact = contact


class WaitlistHandler(BaseHTTPRequestHandler):
    def _send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/":
            body = INDEX_PATH.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/health":
            try:
                self.server.client.admin.command("ping")
            except PyMongoError:
                self._send_json(503, {"error": "Database unavailable"})
                return
            self._send_json(200, {"ok": True})
            return
        self._send_json(404, {"error": "Not found"})

    def _read_json(self, max_length):
        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(400, {"error": "Invalid request"})
            return None

        if content_length <= 0 or content_length > max_length:
            self._send_json(400, {"error": "Invalid r"
            "equest"})
            return None

        try:
            payload = json.loads(self.rfile.read(content_length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._send_json(400, {"error": "Invalid JSON"})
            return None
        if not isinstance(payload, dict):
            self._send_json(400, {"error": "Invalid request"})
            return None
        return payload

    def _validated_fields(self, payload, limits):
        fields = {}
        for field, limit in limits.items():
            value = payload.get(field)
            if not isinstance(value, str):
                self._send_json(400, {"error": "Please complete all required fields"})
                return None
            value = value.strip()
            if not value or len(value) > limit:
                self._send_json(400, {"error": "Please check the form fields and try again"})
                return None
            fields[field] = value

        email = fields["email"].lower()
        if not EMAIL_PATTERN.fullmatch(email):
            self._send_json(400, {"error": "Please enter a valid email address"})
            return None
        fields["email"] = email
        return fields

    def do_POST(self):
        path = urlsplit(self.path).path
        if path not in ("/api/waitlist", "/api/contact"):
            self._send_json(404, {"error": "Not found"})
            return

        payload = self._read_json(4096 if path == "/api/waitlist" else 24576)
        if payload is None:
            return

        if path == "/api/waitlist":
            fields = self._validated_fields(
                payload,
                {
                    "name": 120,
                    "email": 254,
                    "role": 80,
                    "platform": 80,
                    "interest": 80,
                },
            )
            if fields is None:
                return
            for field, options in WAITLIST_OPTIONS.items():
                if fields[field] not in options:
                    self._send_json(400, {"error": "Please choose a valid option"})
                    return

            fields["created_at"] = datetime.now(timezone.utc)
            collection = self.server.waitlist
            update = {"$setOnInsert": fields}
            selector = {"email": fields["email"]}
        else:
            fields = self._validated_fields(
                payload,
                {"name": 120, "email": 254, "subject": 160, "message": 5000},
            )
            if fields is None:
                return
            if len(fields["message"]) < 10:
                self._send_json(
                    400, {"error": "Please write at least 10 characters in your message"}
                )
                return
            fields["created_at"] = datetime.now(timezone.utc)
            collection = self.server.contact
            update = None
            selector = None

        try:
            if path == "/api/waitlist":
                collection.update_one(selector, update, upsert=True)
            else:
                collection.insert_one(fields)
        except DuplicateKeyError:
            pass
        except PyMongoError:
            self.log_error("Could not save form submission")
            self._send_json(
                500, {"error": "Could not save your submission. Please try again."}
            )
            return

        self._send_json(200, {"ok": True})


if __name__ == "__main__":
    mongo_client, waitlist_collection, contact_collection = connect_to_database()
    port = int(os.environ.get("PORT", "8000"))
    server = WaitlistHTTPServer(
        ("0.0.0.0", port),
        WaitlistHandler,
        mongo_client,
        waitlist_collection,
        contact_collection,
    )
    print("Waitlist service listening on port {}".format(port))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nWaitlist backend stopped")
    finally:
        server.server_close()
        mongo_client.close()
