import base64
import importlib.util
import json
import os
import sys
import types
import unittest
from unittest import mock

from opsniper import notify

SUB = {"endpoint": "https://push.example/abc", "keys": {"p256dh": "k", "auth": "a"}, "device": "iPhone"}


class PayloadTests(unittest.TestCase):
    def test_title_body_and_link_from_alert_html(self):
        text = ('<b>Preiskarte · ★★★</b>\n<b>Luffy &amp; Ace</b> · P-001\nPreis 38 €\n\n'
                '<a href="https://www.ebay.de/itm/1?x=1&amp;y=2">Zum Angebot</a>\nDort nach Preis sortieren.')
        payload = notify.push_payload(text)
        self.assertEqual(payload["title"], "Preiskarte · ★★★")
        self.assertEqual(payload["body"], "Luffy & Ace · P-001 · Preis 38 €")
        self.assertEqual(payload["url"], "https://www.ebay.de/itm/1?x=1&y=2")
        self.assertEqual(notify.push_payload("Nur Text")["url"], "./")


class FakeWebPushException(Exception):
    def __init__(self, status):
        super().__init__(f"status {status}")
        self.response = types.SimpleNamespace(status_code=status)


class NotifierTests(unittest.TestCase):
    def env(self, **values):
        base = {"WEBPUSH_PRIVATE_KEY": "", "WEBPUSH_SUBSCRIPTIONS": "", "TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": ""}
        base.update(values)
        return mock.patch.dict(os.environ, base)

    def test_from_env_needs_key_and_subscriptions(self):
        with self.env(WEBPUSH_PRIVATE_KEY="key", WEBPUSH_SUBSCRIPTIONS=json.dumps([SUB, {"no": "endpoint"}])):
            notifier = notify.WebPushNotifier.from_env()
            self.assertEqual(len(notifier.subscriptions), 1)
        with self.env(WEBPUSH_PRIVATE_KEY="key", WEBPUSH_SUBSCRIPTIONS="kaputt"):
            self.assertIsNone(notify.WebPushNotifier.from_env())
        with self.env(WEBPUSH_SUBSCRIPTIONS=json.dumps([SUB])):
            self.assertIsNone(notify.WebPushNotifier.from_env())

    def test_send_to_every_subscription_and_survive_expired_ones(self):
        calls = []

        def fake_webpush(subscription_info, data, **kwargs):
            calls.append((subscription_info["endpoint"], json.loads(data), kwargs["vapid_claims"]))
            if subscription_info["endpoint"].endswith("old"):
                raise FakeWebPushException(410)

        module = types.SimpleNamespace(webpush=fake_webpush, WebPushException=FakeWebPushException)
        notifier = notify.WebPushNotifier("key", [{"endpoint": "https://push.example/old"}, SUB])
        with mock.patch.dict(sys.modules, {"pywebpush": module}):
            self.assertTrue(notifier.send("<b>Titel</b>\nText"))
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1][1]["title"], "Titel")
        self.assertEqual(calls[1][2], {"sub": notify.PUSH_SUBJECT})

    def test_deliver_uses_push_and_telegram_and_prints_without_both(self):
        push = mock.Mock(send=mock.Mock(return_value=False))
        telegram = mock.Mock(send=mock.Mock(return_value=True))
        with mock.patch.object(notify, "channels", return_value=[push, telegram]):
            self.assertEqual(notify.deliver(["a", "b"]), [True, True])
        self.assertEqual(push.send.call_count, 2)  # every channel gets every message
        self.assertEqual(telegram.send.call_count, 2)
        with self.env():
            self.assertEqual(notify.deliver(["x"]), [True])

    def test_missing_package_is_reported_not_raised(self):
        notifier = notify.WebPushNotifier("key", [SUB])
        with mock.patch.dict(sys.modules, {"pywebpush": None}):
            self.assertFalse(notifier.send("Text"))

    @unittest.skipUnless(importlib.util.find_spec("pywebpush"), "pywebpush not installed")
    def test_real_library_signs_and_sends(self):
        """The fake above accepts anything, the real library checks key and sender address."""
        from cryptography.hazmat.primitives import serialization as ser
        from cryptography.hazmat.primitives.asymmetric import ec

        def b64(raw):
            return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

        private = ec.generate_private_key(ec.SECP256R1()).private_bytes(
            ser.Encoding.DER, ser.PrivateFormat.PKCS8, ser.NoEncryption())
        phone = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
            ser.Encoding.X962, ser.PublicFormat.UncompressedPoint)
        sub = {"endpoint": "https://push.example/abc", "keys": {"p256dh": b64(phone), "auth": b64(os.urandom(16))}}
        with self.env(WEBPUSH_PRIVATE_KEY=b64(private), WEBPUSH_SUBSCRIPTIONS=json.dumps([sub])):
            notifier = notify.WebPushNotifier.from_env()
        answer = types.SimpleNamespace(status_code=201, text="", headers={})
        with mock.patch("requests.post", return_value=answer) as post:
            self.assertTrue(notifier.send("<b>Titel</b>\nText"))
        self.assertEqual(post.call_args.args, ("https://push.example/abc",))
        headers = {name.lower(): value for name, value in post.call_args.kwargs["headers"].items()}
        claims = headers["authorization"].split("t=")[1].split(",")[0].split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(claims + "=" * (-len(claims) % 4)))
        self.assertEqual((claims["sub"], claims["aud"]), (notify.PUSH_SUBJECT, "https://push.example"))


if __name__ == "__main__":
    unittest.main()
