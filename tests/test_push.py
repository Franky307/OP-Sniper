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
        notifier = notify.WebPushNotifier("key", [{"endpoint": "https://push.example/old"}, SUB], "https://x")
        with mock.patch.dict(sys.modules, {"pywebpush": module}):
            self.assertTrue(notifier.send("<b>Titel</b>\nText"))
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1][1]["title"], "Titel")
        self.assertEqual(calls[1][2], {"sub": "https://x"})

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
        notifier = notify.WebPushNotifier("key", [SUB], "https://x")
        with mock.patch.dict(sys.modules, {"pywebpush": None}):
            self.assertFalse(notifier.send("Text"))


if __name__ == "__main__":
    unittest.main()
