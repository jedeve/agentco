"""Characters quote the boss's message when the chat has moved on since."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.matrix_bot import message  # noqa: E402
from test_hr import go  # noqa: E402
from test_matrix_bot import bot  # noqa: E402
from test_world import make, run  # noqa: E402


def quoting(can_quote=True, **settings):
    """A world whose chat gives every message an id; w.quotes: (who, what they quoted)."""
    w, said, llm = make(followup_chance=0.0, group_chime_chance=0.0, **settings)
    w.can_quote, w.quotes = can_quote, []

    async def say(ch, agent, text, waited=0.0, quote=None):
        said.append((ch, agent.id if agent else None, text))
        w.quotes.append((agent.id if agent else None, quote))
        return f"$s{len(said)}"

    w._say = say
    return w, said, llm


class QuoteTests(unittest.TestCase):
    def late(self, between, **kw):
        """You ask Vera something, she is away, and `between` happens before she answers."""
        w, _, llm = quoting(busy_chance=0.0, **kw)
        w.attention_delay = lambda *a: 100.0

        async def sleep(seconds):
            if seconds == 100.0:
                between(w)
        w.sleep = sleep
        go(w, w.on_boss_message("boardroom", "@vera how is the budget?", ref="$q"))
        return w, llm.calls[0][2]

    def test_a_late_answer_quotes_the_question_when_others_spoke(self):
        w, prompt = self.late(lambda w: w.state.add_message("boardroom", "marcus", "Marcus", "CFO", "Lunch?", True, ts=w.now()))
        self.assertEqual(w.quotes, [("vera", "$q")])
        self.assertIn('WHICH MESSAGE', prompt)
        self.assertIn('"@vera how is the budget?"', prompt)

    def test_no_quote_right_under_the_question(self):
        def own(w):
            w.state.add_message("boardroom", "vera", "Vera", "COO", "Give me a minute", True, ts=w.now())
            w.state.add_message("boardroom", "system", "x", "system", "Something happened", False, ts=w.now())
            w.state.add_message("engineering", "nova", "Nova", "CTO", "Elsewhere", True, ts=w.now())
        w, prompt = self.late(own)
        self.assertEqual(w.quotes, [("vera", None)])
        self.assertNotIn("WHICH MESSAGE", prompt)

    def test_no_quote_after_a_restart_or_where_the_chat_cant(self):
        def restart(w):
            w.state.add_message("boardroom", "marcus", "Marcus", "CFO", "Lunch?", True, ts=w.now())
            w.reactions.refs.clear()
        self.assertEqual(self.late(restart)[0].quotes, [("vera", None)])
        w, prompt = self.late(lambda w: w.state.add_message("boardroom", "marcus", "Marcus", "CFO", "Lunch?", True, ts=w.now()), can_quote=False)
        self.assertEqual(w.quotes, [("vera", None)])
        self.assertNotIn("WHICH MESSAGE", prompt)

    def test_a_callback_quotes_too(self):
        w, _, _ = quoting(busy_chance=1.0, callback_delay_seconds=[777, 777])

        async def sleep(seconds):
            if seconds == 777:
                w.state.add_message("boardroom", "player", "Boss", "boss", "And another thing", False, ts=w.now())
        w.sleep = sleep
        go(w, w.on_boss_message("boardroom", "@vera how is the budget?", ref="$q"))
        self.assertEqual(w.quotes, [("vera", None), ("vera", "$q")])  # "give me a minute", then the answer

    def test_a_promise_remembers_what_it_answers(self):
        w, _, llm = quoting(calendar_enabled=True, busy_chance=0.0, promise_keep_chance=1.0)
        llm.reply = "Will do. [[PROMISE: 15:00 | the budget overview]]"
        go(w, w.on_boss_message("boardroom", "@vera can I have the budget?", ref="$q"))
        [p] = w.cal.promises("vera")
        w.state.add_message("boardroom", "marcus", "Marcus", "CFO", "Lunch?", True, ts=w.now())
        llm.reply = "Here it is: all fine."
        w.clock[0] = int(p["deliver_at"]) + 1
        w.quotes.clear()
        go(w, w.cal._promise_step(p))
        self.assertEqual(w.quotes, [("vera", "$q")])
        self.assertEqual(w.cal._carry(p, w.s.agent("vera"), w.now())["answers"], p["answers"])


class MatrixTests(unittest.TestCase):
    def test_how_a_quote_is_sent(self):
        self.assertNotIn("m.relates_to", message("hi"))
        self.assertEqual(message("hi", quote="$q")["m.relates_to"], {"m.in_reply_to": {"event_id": "$q"}})
        in_thread = message("hi", thread="$root", quote="$q")["m.relates_to"]
        self.assertEqual((in_thread["event_id"], in_thread["m.in_reply_to"], in_thread["is_falling_back"]), ("$root", {"event_id": "$q"}, False))
        self.assertTrue(message("hi", thread="$root")["m.relates_to"]["is_falling_back"])

    def test_the_office_sends_it(self):
        b = bot()
        o = b.offices[0]
        self.assertTrue(o.world.can_quote)
        run(o.world.say("boardroom", o.scenario.agent("nova"), "yes", quote="$q"))
        self.assertEqual(b.mx.sent[-1][2]["m.relates_to"], {"m.in_reply_to": {"event_id": "$q"}})


if __name__ == "__main__":
    unittest.main()
