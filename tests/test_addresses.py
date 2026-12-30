"""E-mail addresses: they look real, lead nowhere, and writing to a new one brings somebody outside."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine import addresses  # noqa: E402
from test_contacts import Brain, world  # noqa: E402
from test_mail import inbox, write  # noqa: E402

NEW = "sam.okafor@brightwater.com"


class AddressTests(unittest.TestCase):
    def test_everybody_has_one_and_it_can_be_written_to(self):
        w, _, _ = world()
        w.s.settings.country = "AT"
        host = addresses.domain(w)
        self.assertEqual(host, "stellar-dynamics.at")
        vera = w.mail.email("vera")
        self.assertTrue(vera.endswith("@" + host))
        self.assertEqual(w.mail.address(vera.upper()), "vera")
        self.assertEqual(w.mail.address("all@" + host), "group:all")
        self.assertIsNotNone(w.s.agent(w.mail.address(w.mail.company_email())))

    def test_a_new_address_gets_somebody_behind_it_who_answers(self):
        w, brain, _ = world()
        brain.write = "Happy to talk. Sam"
        ask = brain.__call__
        w.llm.reply = lambda m, s, u: (json.dumps({"name": "Sam Okafor", "org": "Brightwater", "what": "sells water filters", "wants": "a contract"})
                                       if "which is new to them" in u else ask(m, s, u))
        write(w, to=NEW, body="Hello, do you sell filters?")
        [c] = w.contacts.all()
        self.assertEqual((c["name"], c["email"], c["blank"]), ("Sam Okafor", NEW, False))
        self.assertIn("Happy to talk", inbox(w)[0]["body"])
        self.assertEqual(w.mail.view()[0]["email"], NEW)
        write(w, to=NEW, body="And the price?")  # the same person again, nobody new
        self.assertEqual(len(w.contacts.all()), 1)

    def test_nobody_is_made_up_for_a_mail_that_is_refused(self):
        w, _, _ = world()
        for kw in (dict(to=[NEW, "nobody@" + addresses.domain(w)]), dict(to=[NEW, "nonsense"]), dict(to=NEW, body="")):
            with self.assertRaises(ValueError):
                write(w, **{"body": "Hi", **kw})
        with self.assertRaises(ValueError):
            write(world(contacts_enabled=False)[0], to=NEW, body="Hi")


if __name__ == "__main__":
    unittest.main()
