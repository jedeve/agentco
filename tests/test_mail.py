"""The boss's mailbox: what lands in it, and people answering."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.mail import Mail  # noqa: E402
from test_docs import DOC, llm as doc_llm  # noqa: E402
from test_world import make, run  # noqa: E402

EXTERNAL = {"kind": "invoice", "sender": {"name": "Halden Cryogenics"}, "subject": "Invoice 118", "salutation": "Dear customer,", "body": ["Please pay."],
            "closing": "Regards,", "signatory": "A. Halden", "items": [{"description": "Oxygen", "quantity": 2, "unit_price": 10}], "filename": "invoice-118"}


def inbox(w):
    return [m for m in w.state.mails(50) if m["direction"] == "in"]


def write(w, **kw):
    async def go():
        mid = w.mail.write(**kw)
        await w.drain()
        return mid
    return run(go())


class WriteTests(unittest.TestCase):
    def test_person_answers_in_the_same_conversation(self):
        w, said, llm = make(reply="Subject: Re: Pad\n\nHi Boss,\n\nDone on Friday.\n\nVera")
        mid = write(w, to="vera", subject="Pad", body="When is the pad ready?")
        [answer] = inbox(w)
        self.assertEqual((answer["person"], answer["subject"], answer["thread"]), ("vera", "Re: Pad", mid))
        self.assertEqual(answer["body"], "Hi Boss,\n\nDone on Friday.\n\nVera")
        self.assertIsNone(w.state.mail(mid)["due"])
        self.assertIn("When is the pad ready?", llm.calls[0][2])
        self.assertIn("E-MAIL", llm.calls[0][1])
        self.assertNotIn("Discord channel", llm.calls[0][1])
        self.assertEqual(said, [])  # nothing about it in the chat
        write(w, reply_to=answer["id"], body="And the tower?")
        self.assertIn("Done on Friday.", llm.calls[1][2])  # they see what was said before
        self.assertEqual([m["subject"] for m in inbox(w)], ["Re: Pad", "Re: Pad"])

    def test_wrong_mails_are_refused(self):
        w, _, llm = make()
        for kw in (dict(to="vera", body=" "), dict(to="ghost", body="hi"), dict(body="hi"), dict(reply_to=99, body="hi"), dict(to="vera", body="x" * 6000)):
            with self.assertRaises(ValueError):
                write(w, **kw)
        self.assertEqual((w.state.mails(9), llm.calls), ([], []))

    def test_paused_company_answers_after_it_wakes_up(self):
        w, _, llm = make()
        w.set_paused(True)
        write(w, to="vera", body="Hello?")
        self.assertEqual((inbox(w), llm.calls), ([], []))
        w.set_paused(False)

        async def tick():
            w.mail.step()
            w.mail.step()  # twice: still one answer
            await w.drain()
        run(tick())
        self.assertEqual(len(inbox(w)), 1)

    def test_someone_who_is_out_answers_later(self):
        w, _, llm = make()
        back = w.now() + 86400
        w.state.put("absent:vera", json.dumps({"until": back, "reason": "sick"}))
        mid = write(w, to="vera", body="Hello?")
        self.assertEqual((w.state.mail(mid)["due"], llm.calls), (back, []))
        self.assertEqual(w.mail.view()[0]["back"], "Wednesday")

    def test_a_failed_answer_is_tried_again_but_not_forever(self):
        def broken(*_):
            raise RuntimeError("offline")
        w, _, _ = make(reply=broken)
        mid = write(w, to="vera", body="Hello?")
        self.assertEqual(w.state.mail(mid)["due"], w.now() + 600)
        w.clock[0] += 3 * 86400
        run(w.mail.answer(mid))
        self.assertIsNone(w.state.mail(mid)["due"])

    def test_someone_who_left(self):
        w, _, llm = make()
        vera = w.s.agent("vera")
        mid = w.mail.deliver(vera, "Bye", "It was fun.")
        w.s.agents.remove(vera)
        self.assertFalse(w.mail.view()[0]["answerable"])
        write(w, reply_to=mid, body="Good luck!")
        self.assertIn("no longer works here", inbox(w)[0]["body"])
        self.assertEqual(llm.calls, [])
        with self.assertRaises(ValueError):  # the mail server doesn't read mail
            write(w, reply_to=inbox(w)[0]["id"], body="What?")

    def ask_by_mail(self, answer, doc=json.dumps(DOC)):
        w, said, _ = make(reply=lambda model, system, user: doc if "write documents" in system else answer)
        write(w, to="vera", body="Send me the readiness memo please")
        return w, said

    def test_a_file_asked_by_mail_is_on_the_answer_and_not_in_the_chat(self):
        w, said = self.ask_by_mail("Attached. [[DOC: readiness memo]]")
        [m] = inbox(w)
        self.assertEqual((m["body"], m["file_name"]), ("Attached.", "launch-readiness.docx"))
        self.assertTrue(w.state.mail_file(m["id"])[1].startswith(b"PK"))
        self.assertEqual((w.files, said), ([], []))

    def test_a_file_asked_by_mail_for_the_chat_or_both(self):
        w, _ = self.ask_by_mail("Will do. [[DOC: memo]] [[VIA: chat]]")
        self.assertEqual((inbox(w)[0]["file_name"], inbox(w)[0]["body"], len(w.files)), (None, "Will do.", 1))
        w, _ = self.ask_by_mail("Will do. [[DOC: memo]] [[VIA: both]]")
        self.assertEqual((inbox(w)[0]["file_name"], len(w.files)), ("launch-readiness.docx", 1))

    def test_a_file_that_fails_is_admitted(self):
        w, said = self.ask_by_mail("Attached. [[DOC: memo]]", doc="garbage")
        self.assertIn("didn't come out right", inbox(w)[0]["body"])
        self.assertEqual((inbox(w)[0]["file_name"], w.files, said), (None, [], []))


class ArrivalTests(unittest.TestCase):
    def ask_in_chat(self, marker, pc=True):
        w, said, llm = make(reply=doc_llm(marker=marker))
        w.mail.open = pc

        async def go():
            await w.on_boss_message("mission-control", "@vera can you send me the launch readiness memo?")
            await w.drain()
        run(go())
        self.assertTrue(all("[[" not in t for _, _, t in said))
        return len(w.files), [m["file_name"] for m in inbox(w)], llm

    def test_a_file_asked_in_the_chat_goes_to_one_place(self):
        self.assertEqual(self.ask_in_chat("[[DOC: memo]]")[:2], (1, []))
        self.assertEqual(self.ask_in_chat("[[DOC: memo]] [[VIA: mail]]")[:2], (0, ["launch-readiness.docx"]))
        self.assertEqual(self.ask_in_chat("[[DOC: memo]] [[VIA: both]]")[:2], (1, ["launch-readiness.docx"]))
        self.assertEqual(self.ask_in_chat("[[DOC: memo]] [[VIA: pigeon]]")[:2], (1, []))
        files, mails, llm = self.ask_in_chat("[[DOC: memo]] [[VIA: mail]]", pc=False)  # nobody could read the mail
        self.assertEqual((files, mails), (1, []))
        self.assertNotIn("VIA", llm.calls[0][2])

    def test_a_letter_from_outside_can_be_answered(self):
        def reply(model, system, user):
            return json.dumps(EXTERNAL) if "arrive from outside" in system else "Dear Boss, noted."
        w, _, llm = make(reply=reply)
        ch = w.s.channel("finance")
        run(w._share_doc(w.s.agent("marcus"), ch, "the invoice", True, "external", "mail"))
        self.assertEqual(w.files, [])
        [m] = inbox(w)
        self.assertEqual((m["person"], m["name"], m["role"], m["subject"]), ("", "Halden Cryogenics", "Invoice", "Invoice 118"))
        self.assertEqual(m["body"], "Dear customer,\n\nPlease pay.\n\nRegards,\nA. Halden")
        write(w, reply_to=m["id"], body="We paid already.")
        self.assertEqual((inbox(w)[0]["name"], inbox(w)[0]["body"]), ("Halden Cryogenics", "Dear Boss, noted."))
        self.assertIn("You are Halden Cryogenics", llm.calls[-1][1])

    def test_hr_proposal_arrives_once_with_a_decision(self):
        w, _, _ = make(reply="Teo earned this.")

        async def go():
            await w.hr.cmd_raise("teo", 5)
            await w.drain()
            w.clock[0] += 3600
            w.mail.step()
            await w.drain()
        run(go())
        [m] = w.mail.view()
        self.assertEqual((m["person"], m["body"]), ("dana", "Teo earned this."))
        [ask] = m["asks"]
        self.assertEqual(ask["status"], "pending")

        async def decide():
            w.hr.decide(ask["id"], True)
            await w.drain()
        run(decide())
        self.assertEqual(w.mail.view()[-1]["asks"][0]["status"], "approved")
        self.assertAlmostEqual(w.s.agent("teo").salary, 115500)

    def test_proposals_from_before_the_mailbox_get_a_mail(self):
        w, _, _ = make()
        w.state.add_proposal(w.now() - 86400, "raise", "teo", json.dumps({"agent_id": "teo", "pct": 5}), "Raise Teo by 5%")
        w.mail.step()
        w.mail.step()
        self.assertEqual([m["subject"] for m in inbox(w)], ["Raise Teo by 5%"])


class SeveralPeopleTests(unittest.TestCase):
    def test_to_two_people_the_second_may_stay_quiet(self):
        def reply(model, system, user):
            return "PASS" if "someone has already answered" in user else "On it."
        w, _, llm = make(reply=reply)
        mid = write(w, to=["vera", "teo"], body="Who checks the pad?")
        [m] = inbox(w)
        self.assertEqual(m["person"], "vera")
        self.assertEqual(json.loads(m["cc_ids"]), ["teo"])  # reply to all
        self.assertEqual(len(llm.calls), 2)
        self.assertIn("To: Vera Okonkwo, Teo Lindqvist", llm.calls[0][2])
        row = w.state.mail(mid)
        self.assertEqual((row["due"], row["pending"]), (None, "[]"))

    def test_a_group_is_answered_by_a_few(self):
        w, _, llm = make(group_max_answers=2)
        write(w, to="group:all", body="Any news?")
        self.assertEqual((len(llm.calls), len(inbox(w))), (2, 2))
        self.assertIn("all@", llm.calls[0][2])

    def test_cc_only_answers_when_named(self):
        w, _, _ = make()
        write(w, to="vera", cc=["teo"], body="Please plan the test.")
        self.assertEqual([m["person"] for m in inbox(w)], ["vera"])
        w, _, _ = make()
        write(w, to="vera", cc=["teo"], body="Please plan the test with Teo.")
        self.assertEqual({m["person"] for m in inbox(w)}, {"vera", "teo"})

    def test_someone_out_does_not_hold_up_the_others(self):
        w, _, _ = make()
        back = w.now() + 86400
        w.state.put("absent:vera", json.dumps({"until": back, "reason": "sick"}))
        mid = write(w, to=["vera", "teo"], body="Hello?")
        self.assertEqual([m["person"] for m in inbox(w)], ["teo"])
        self.assertEqual((w.state.mail(mid)["due"], w.state.mail(mid)["pending"]), (back, '["vera"]'))

    def test_people_only_read_what_they_were_on(self):
        w, _, llm = make(reply="Noted.")
        write(w, to="vera", body="Secret about pay.")
        write(w, reply_to=inbox(w)[0]["id"], to="teo", body="Can you help?")
        self.assertNotIn("Secret about pay", llm.calls[-1][2])

    def test_a_colleague_added_to_a_reply_to_someone_outside(self):
        w, _, _ = make()
        mid = w.mail.deliver(None, "Invoice", "Please pay.", name="Halden")
        sent = write(w, reply_to=mid, to=["", "marcus"], body="Marcus will look.")
        self.assertEqual(json.loads(w.state.mail(sent)["to_ids"]), ["", "marcus"])
        self.assertEqual({m["name"] for m in inbox(w)[:2]}, {"Halden", "Marcus Hale"})

    def test_staff_can_mail_several(self):
        w, _, _ = make(reply='{"subject": "Valve", "body": "It sticks.", "to": ["teo"], "cc": ["finance@", "ghost"]}', mail_chance=1.0)
        w.mail.open = True
        self.assertTrue(run(w.mail.idea()))
        [m] = w.mail.view()
        self.assertEqual([x["id"] for x in m["to"]][0], "player")
        self.assertEqual([x["id"] for x in m["cc"] if x["id"].startswith("group")], ["group:finance"])


class DecideByMailTests(unittest.TestCase):
    def proposal(self, answer, **settings):
        w, said, llm = make(reply=lambda model, system, user: answer if "THE MAILS SO FAR" in user else "Teo earned this.", **settings)

        async def go():
            await w.hr.cmd_raise("teo", 5)
            await w.drain()
        run(go())
        [m] = inbox(w)
        return w, llm, m, json.loads(m["proposals"])[0]

    def test_yes_by_mail(self):
        for dm in (True, False):
            w, llm, m, pid = self.proposal("Done, I'll tell Teo. [[HR: approve | 1]]", dm_channels=dm)
            write(w, reply_to=m["id"], body="Yes, go ahead.")
            self.assertEqual(w.state.proposal(pid)["status"], "approved")
            self.assertEqual(inbox(w)[0]["body"], "Done, I'll tell Teo.")

    def test_a_question_decides_nothing(self):
        w, _, m, pid = self.proposal("It is within the band.")
        write(w, reply_to=m["id"], body="Is that a lot?")
        self.assertEqual(w.state.proposal(pid)["status"], "pending")

    def test_only_hr_can_decide(self):
        w, _, _, pid = self.proposal("Sure. [[HR: approve | 1]]")
        write(w, to="vera", body="Yes, go ahead.")
        self.assertEqual(w.state.proposal(pid)["status"], "pending")


class IdeaTests(unittest.TestCase):
    def make(self, reply, **kw):
        w, said, llm = make(reply=reply, **{"mail_chance": 1.0, **kw})
        w.mail.open = True
        return w, llm

    def test_somebody_mails_on_their_own_within_limits(self):
        w, llm = self.make('{"subject": "Valve", "body": "Hi Boss,\n\nThe valve sticks."}', max_mails_per_day=2)
        self.assertTrue(run(w.mail.idea()))
        self.assertEqual((inbox(w)[0]["subject"], inbox(w)[0]["body"]), ("Valve", "Hi Boss,\n\nThe valve sticks."))
        self.assertFalse(run(w.mail.idea()))  # too soon
        w.clock[0] += 3 * 3600
        self.assertTrue(run(w.mail.idea()))
        self.assertNotEqual(inbox(w)[0]["person"], inbox(w)[1]["person"])  # not someone whose mail is still unread
        w.clock[0] += 3 * 3600
        self.assertFalse(run(w.mail.idea()))  # enough for today
        self.assertEqual(len(llm.calls), 2)

    def test_nothing_to_say_or_nobody_reading(self):
        for reply in ("{}", "PASS", '{"subject": "x"}'):
            w, _ = self.make(reply)
            self.assertFalse(run(w.mail.idea()))
            self.assertEqual(inbox(w), [])
        for off in ("open", "setting"):
            w, llm = self.make('{"subject": "a", "body": "b"}', mail_enabled=off != "setting")
            w.mail.open = off != "open"
            self.assertFalse(run(w.mail.idea()))
            self.assertEqual(llm.calls, [])

    def test_json(self):
        self.assertEqual(Mail._json("no"), {})
        self.assertEqual(Mail._json('ok {"a": 1} done'), {"a": 1})


if __name__ == "__main__":
    unittest.main()
