import json
import threading
import unittest
import urllib.error
import urllib.request

from server import WaitlistHTTPServer, WaitlistHandler


class FakeAdmin:
    def command(self, name):
        if name != "ping":
            raise AssertionError("Unexpected database command")


class FakeClient:
    admin = FakeAdmin()


class FakeWaitlist:
    def __init__(self):
        self.saved = []

    def update_one(self, selector, update, upsert=False):
        self.saved.append((selector, update, upsert))


class FakeContact:
    def __init__(self):
        self.saved = []

    def insert_one(self, fields):
        self.saved.append(fields)


class FormAPITests(unittest.TestCase):
    def setUp(self):
        self.waitlist = FakeWaitlist()
        self.contact = FakeContact()
        self.httpd = WaitlistHTTPServer(
            ("127.0.0.1", 0),
            WaitlistHandler,
            FakeClient(),
            self.waitlist,
            self.contact,
        )
        self.thread = threading.Thread(target=self.httpd.serve_forever)
        self.thread.start()
        self.base_url = "http://127.0.0.1:{}".format(self.httpd.server_address[1])

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join()

    def post_json(self, path, payload):
        request = urllib.request.Request(
            self.base_url + path,
            json.dumps(payload).encode("utf-8"),
            {"Content-Type": "application/json"},
        )
        try:
            response = urllib.request.urlopen(request)
        except urllib.error.HTTPError as error:
            response = error
        return response.code, json.loads(response.read())

    def test_waitlist_saves_all_fields_and_normalizes_email(self):
        payload = {
            "name": "Test Creator",
            "email": "TEST@example.com",
            "role": "Content Creator",
            "platform": "YouTube",
            "interest": "Creator Intelligence",
        }

        status, response = self.post_json("/api/waitlist", payload)

        self.assertEqual(status, 200)
        self.assertEqual(response, {"ok": True})
        selector, update, upsert = self.waitlist.saved[0]
        self.assertEqual(selector["email"], "test@example.com")
        self.assertEqual(update["$setOnInsert"]["interest"], "Creator Intelligence")
        self.assertTrue(upsert)

    def test_waitlist_rejects_unknown_options(self):
        payload = {
            "name": "Test Creator",
            "email": "test@example.com",
            "role": "Unknown",
            "platform": "YouTube",
            "interest": "Creator Intelligence",
        }

        status, response = self.post_json("/api/waitlist", payload)

        self.assertEqual(status, 400)
        self.assertEqual(response["error"], "Please choose a valid option")
        self.assertEqual(self.waitlist.saved, [])

    def test_contact_message_is_saved_and_short_messages_are_rejected(self):
        payload = {
            "name": "Test Creator",
            "email": "test@example.com",
            "subject": "Hello",
            "message": "A message with enough detail.",
        }

        status, response = self.post_json("/api/contact", payload)

        self.assertEqual(status, 200)
        self.assertEqual(response, {"ok": True})
        self.assertEqual(self.contact.saved[0]["message"], payload["message"])

        status, response = self.post_json(
            "/api/contact", dict(payload, message="Too short")
        )
        self.assertEqual(status, 400)
        self.assertEqual(
            response["error"], "Please write at least 10 characters in your message"
        )
        self.assertEqual(len(self.contact.saved), 1)


if __name__ == "__main__":
    unittest.main()
