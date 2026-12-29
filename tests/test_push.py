import argparse
import base64
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from opsniper import cli, db, notify

ROOT = Path(__file__).resolve().parent.parent
SUB = {"endpoint": "https://push.example/abc", "keys": {"p256dh": "k", "auth": "a"}, "device": "iPhone"}


def b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def key_pair():
    """(private, public) push keys in the format the app makes."""
    from cryptography.hazmat.primitives import serialization as ser
    from cryptography.hazmat.primitives.asymmetric import ec
    key = ec.generate_private_key(ec.SECP256R1())
    return (b64(key.private_bytes(ser.Encoding.DER, ser.PrivateFormat.PKCS8, ser.NoEncryption())),
            b64(key.public_key().public_bytes(ser.Encoding.X962, ser.PublicFormat.UncompressedPoint)))


class PayloadTests(unittest.TestCase):
    def test_title_body_and_link_from_alert_html(self):
        text = ('<b>Preiskarte · ★★★</b>\n<b>Luffy &amp; Ace</b> · P-001\nPreis 38 €\n\n'
                '<a href="https://www.ebay.de/itm/1?x=1&amp;y=2">Zum Angebot</a>\nDort nach Preis sortieren.')
        payload = notify.push_payload(text)
        self.assertEqual(payload["title"], "Preiskarte · ★★★")
        self.assertEqual(payload["body"], "Luffy & Ace · P-001 · Preis 38 €")
        self.assertEqual(payload["url"], "https://www.ebay.de/itm/1?x=1&y=2")
        self.assertEqual(notify.push_payload("Nur Text")["url"], "./")

    def test_new_buys_as_one_short_message(self):
        entries = [{"title": "Luffy & Ace (P-001)", "price": 38.9}, {"title": "Promo-Set", "price": None}]
        self.assertEqual(notify.push_payload(notify.news_text(entries)),
                         {"title": "2 neue Kaufchancen", "body": "Luffy & Ace (P-001) 38,90 € · Promo-Set", "url": "./"})
        self.assertEqual(notify.push_payload(notify.news_text(entries[:1]))["title"], "Neue Kaufchance")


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
        push = mock.Mock(send_all=mock.Mock(return_value=[False, False]))
        telegram = mock.Mock(send_all=mock.Mock(return_value=[True, False]))
        with mock.patch.object(notify, "channels", return_value=[push, telegram]):
            self.assertEqual(notify.deliver(["a", "b"]), [True, False])
        push.send_all.assert_called_once_with(["a", "b"])  # every channel gets every message
        telegram.send_all.assert_called_once_with(["a", "b"])
        with self.env():
            self.assertEqual(notify.deliver(["x"]), [True])
            self.assertEqual(notify.deliver([]), [])

    def test_single_signals_never_reach_the_phone(self):
        with self.env(WEBPUSH_PRIVATE_KEY="key", WEBPUSH_SUBSCRIPTIONS=json.dumps([SUB])):
            with mock.patch.object(notify.WebPushNotifier, "send") as send:
                self.assertEqual(notify.deliver(["a"] * 4, phone=False), [True] * 4)
            send.assert_not_called()

    def test_many_messages_of_one_run_become_one(self):
        notifier = notify.WebPushNotifier("key", [SUB])
        messages = [f"<b>Cardmarket · Display unter Trend</b>\n<b>Box &amp; {i}</b>\nTrend: 1 €" for i in range(5)]
        with mock.patch.object(notifier, "send", return_value=True) as send:
            self.assertEqual(notifier.send_all(messages[:3]), [True] * 3)
            self.assertEqual(send.call_count, 3)
            send.reset_mock()
            self.assertEqual(notifier.send_all(messages), [True] * 5)
            send.assert_called_once()
        self.assertEqual(notify.push_payload(send.call_args.args[0]),
                         {"title": "5 × Cardmarket · Display unter Trend", "body": "Box & 0 · Box & 1 · Box & 2", "url": "./"})
        self.assertIn("4 neue Meldungen", notify.bundle(messages[:3] + ["<b>Anderes</b>\nText"]))

    def test_missing_package_is_reported_not_raised(self):
        notifier = notify.WebPushNotifier("key", [SUB])
        with mock.patch.dict(sys.modules, {"pywebpush": None}):
            self.assertFalse(notifier.send("Text"))

    @unittest.skipUnless(importlib.util.find_spec("pywebpush"), "pywebpush not installed")
    def test_real_library_signs_and_sends(self):
        """The fake above accepts anything, the real library checks key and sender address."""
        sub = {"endpoint": "https://push.example/abc", "keys": {"p256dh": key_pair()[1], "auth": b64(os.urandom(16))}}
        with self.env(WEBPUSH_PRIVATE_KEY=key_pair()[0], WEBPUSH_SUBSCRIPTIONS=json.dumps([sub])):
            notifier = notify.WebPushNotifier.from_env()
        answer = types.SimpleNamespace(status_code=201, text="", headers={})
        with mock.patch("requests.post", return_value=answer) as post:
            self.assertTrue(notifier.send("<b>Titel</b>\nText"))
        self.assertEqual(post.call_args.args, ("https://push.example/abc",))
        headers = {name.lower(): value for name, value in post.call_args.kwargs["headers"].items()}
        claims = headers["authorization"].split("t=")[1].split(",")[0].split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(claims + "=" * (-len(claims) % 4)))
        self.assertEqual((claims["sub"], claims["aud"]), (notify.PUSH_SUBJECT, "https://push.example"))

    @unittest.skipUnless(importlib.util.find_spec("pywebpush") and shutil.which("node"), "pywebpush or node missing")
    def test_push_address_encrypted_by_the_app_is_readable_with_the_secret_only(self):
        private, public = key_pair()
        entry = {**SUB, "added": "2026-12-29"}
        stored = subprocess.run(["node", str(ROOT / "tests" / "pushseal_check.js")], capture_output=True, text=True,
                                check=True, input=json.dumps({"entry": entry, "key": public})).stdout
        self.assertNotIn("push.example", stored)
        listed = json.dumps([json.loads(stored), SUB])  # entries from before 0.26 stay readable
        with self.env(WEBPUSH_PRIVATE_KEY=private, WEBPUSH_SUBSCRIPTIONS=listed):
            self.assertEqual(notify.WebPushNotifier.from_env().subscriptions, [entry, SUB])
        with self.env(WEBPUSH_PRIVATE_KEY=key_pair()[0], WEBPUSH_SUBSCRIPTIONS=listed):
            self.assertEqual(notify.WebPushNotifier.from_env().subscriptions, [SUB])


class DailyMessageTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        tmp = Path(self.dir.name)
        self.args = argparse.Namespace(config=str(ROOT / "config.toml"), purchases_app=str(tmp / "p.json"),
                                       checks=str(tmp / "c.json"), calendar=str(tmp / "cal.toml"), reports=str(tmp),
                                       displays_db=str(tmp / "displays.sqlite"))
        self.conn = db.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.cards(1, 2)

    def cards(self, *ids):
        must = [{"product_id": i, "kind": "prize", "tier": "must", "title": f"Karte {i}", "price_now_eur": 50.0 - i,
                 "target_eur": 60.0, "status": "buy", "stars": 3, "timing": {"when": "Jetzt", "date": None},
                 "analysis": {"action": "buy", "potential": 50, "change30": 0}} for i in ids]
        (Path(self.dir.name) / "app-daily.json").write_text(json.dumps({"plans": {"must": must, "nice": []}}), "utf-8")

    def send(self, ok=True):
        phone = mock.Mock(send_all=mock.Mock(side_effect=lambda messages: [ok] * len(messages)))
        with mock.patch.object(notify, "channels", return_value=[phone]):
            cli._send_news(self.args, self.conn)
        return [m for call in phone.send_all.call_args_list for m in call.args[0]]

    def test_one_message_with_what_is_new_and_no_repeats(self):
        self.assertEqual(self.send(ok=False)[0].splitlines()[0], "<b>2 neue Kaufchancen</b>")
        self.assertEqual(self.send(), ["<b>2 neue Kaufchancen</b>\nKarte 1 49,00 €\nKarte 2 48,00 €"])  # tried again
        self.assertEqual(self.send(), [])
        self.cards(1, 2, 3)
        self.assertEqual(self.send(), ["<b>Neue Kaufchance</b>\nKarte 3 47,00 €"])

    def test_nothing_is_marked_as_reported_without_a_channel(self):
        with mock.patch.object(notify, "channels", return_value=[]):
            cli._send_news(self.args, self.conn)
        self.assertEqual(len(self.send()), 1)


if __name__ == "__main__":
    unittest.main()
