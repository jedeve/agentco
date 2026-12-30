"""The Matrix layer, with a stand-in for the server (no connection is made)."""
import asyncio
import json
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import ANY, AsyncMock, patch
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.matrix_api import Matrix, MatrixError  # noqa: E402
from engine.matrix_bot import MatrixBot, formatted  # noqa: E402
from engine.scenario import load_scenario  # noqa: E402
from engine.state import State  # noqa: E402
from test_world import FakeLLM, run  # noqa: E402

KEYS = {"as_token": "a", "hs_token": "h", "registration": "r", "boss_password": "p", "server_name": "test"}
BOSS = "@boss:test"
NOVA = "@ac_space_company.nova:test"


class FakeServer(Matrix):
    """Rooms, members, profiles and what was sent, in memory."""

    def __init__(self):
        super().__init__("http://nowhere", KEYS)
        self.members, self.aliases, self.profiles, self.state, self.sent, self.events = {}, {}, {}, {}, [], {}

    async def register(self, localpart):
        self.profiles.setdefault(self.uid(localpart), {"avatar_url": "mxc://test/x"})

    async def alias(self, alias):
        return self.aliases.get(alias)

    async def upload(self, sender, filename, data, mime):
        return "mxc://test/file"

    async def send(self, room, sender, content, kind="m.room.message"):
        assert sender in self.members[room], f"{sender} is not in {room}"
        self.sent.append((room, sender, content, kind))
        return f"$e{len(self.sent)}"

    async def request(self, method, path, body=None, as_user=None, **kw):
        parts = [unquote(p) for p in path.split("/")][4:]
        if parts[0] == "createRoom":
            room = f"!{len(self.members)}:test"
            self.members[room] = {as_user}
            if "room_alias_name" in body:
                self.aliases[f"#{body['room_alias_name']}:test"] = room
            return {"room_id": room}
        if parts[0] == "directory":
            if method == "PUT":
                assert parts[2] not in self.aliases and as_user in self.members[body["room_id"]]
                self.aliases[parts[2]] = body["room_id"]
            else:
                del self.aliases[parts[2]]
            return {}
        if parts[0] == "profile":
            if method == "PUT":
                self.profiles[parts[1]].update(body)
            return self.profiles[parts[1]]
        if parts[0] == "join":
            self.members[parts[1]].add(as_user)
        elif parts[0] == "rooms":
            room, what = parts[1], parts[2]
            if what == "joined_members":
                return {"joined": {u: {} for u in self.members[room]}}
            if what == "aliases":
                return {"aliases": [a for a, r in self.aliases.items() if r == room]}
            if parts[2:] == ["state"]:
                return [{"type": k.split("/")[0], "state_key": k.partition("/")[2], "content": v} for (r, k), v in ((k, v) for k, v in self.state.items() if k != "direct") if r == room]
            if what == "leave":
                self.members[room].discard(as_user)
            elif what == "event":
                return self.events[parts[3]]
            elif what == "state":
                key = (room, "/".join(parts[3:]))
                if method == "PUT":
                    self.state[key] = body
                elif key not in self.state:
                    raise MatrixError(404, {"errcode": "M_NOT_FOUND"})
                return self.state[key]
        elif parts[0] == "user":
            if method == "GET" and "direct" not in self.state:
                raise MatrixError(404, {"errcode": "M_NOT_FOUND"})
            if method == "PUT":
                self.state["direct"] = body
            return self.state["direct"]
        return {}


def bot(keys=("space_company",), opened=True):
    async def build():
        mx = FakeServer()
        b = MatrixBot([(load_scenario(ROOT / "scenarios" / k), State()) for k in keys], FakeLLM(), mx)
        for o in b.offices:
            o.world.wait_plan = lambda *a: (0, 0)
            o.chatter_loop = AsyncMock()
            o.status_loop = AsyncMock()
            o.meeting_loop = AsyncMock()
            if opened:
                await o.open()
        b._ready.set()
        return b
    return run(build())


def event(office, channel, body, **content):
    return {"type": "m.room.message", "sender": BOSS, "room_id": office.rooms[channel], "event_id": "$boss",
            "origin_server_ts": time.time() * 1000, "content": {"msgtype": "m.text", "body": body, **content}}


def deliver(b, *events):
    async def go():
        for e in events:
            b.on_event(e)
        while b._tasks:
            await asyncio.gather(*list(b._tasks))
    run(go())


def said(b):
    return [c["body"] for _, _, c, kind in b.mx.sent if kind == "m.room.message" and c.get("msgtype") == "m.notice"]


class RoomTests(unittest.TestCase):
    def test_every_channel_is_a_room_with_its_people(self):
        b = bot()
        o = b.offices[0]
        self.assertEqual(list(o.rooms), [ch.id for ch in o.scenario.channels])
        boardroom = b.mx.members[o.rooms["boardroom"]]
        self.assertLessEqual({BOSS, NOVA, "@agentco:test"}, boardroom)
        self.assertEqual(b.mx.members[o.rooms["dm-nova"]], {BOSS, NOVA})
        self.assertEqual(b.mx.profiles[NOVA]["displayname"], "Dr. Nova Reyes · CTO")
        self.assertEqual(b.mx.state["direct"][NOVA], [o.rooms["dm-nova"]])

    def test_a_private_chat_you_start_yourself(self):
        b = bot()
        o = b.offices[0]
        w, juno = o.world, "@ac_space_company.juno:test"
        w.chans._forget(o.scenario.channel("dm-juno"))  # as with someone hired later
        run(o._ensure_rooms())
        old = b.mx.aliases["#ac_space_company.dm-juno:test"]
        w.on_boss_message = AsyncMock()

        def member(room, who, what, **content):
            return {"type": "m.room.member", "sender": BOSS, "room_id": room, "state_key": who, "content": {"membership": what, **content}}

        def hello(room):
            return {"type": "m.room.message", "sender": BOSS, "room_id": room, "event_id": "$x", "origin_server_ts": time.time() * 1000,
                    "content": {"msgtype": "m.text", "body": "hello"}}
        b.mx.members["!new:test"] = {BOSS}
        deliver(b, member("!group:test", juno, "invite"), member("!new:test", juno, "invite", is_direct=True), hello("!new:test"))
        self.assertEqual(o.rooms["dm-juno"], "!new:test")
        self.assertEqual(b.mx.members["!new:test"], {BOSS, juno})
        self.assertEqual(w.on_boss_message.await_args.args[:2], ("dm-juno", "hello"))
        self.assertNotIn(old, o.keys_by_room)
        self.assertIn("juno", w.chans._dms())

        deliver(b, member("!new:test", BOSS, "leave"), member(o.rooms["dm-nova"], BOSS, "leave"))
        self.assertNotIn("dm-juno", o.rooms)
        self.assertIn("dm-nova", o.rooms)  # theirs always stays
        deliver(b, event(o, "dm-nova", "!dm Juno"))
        self.assertEqual(o.rooms["dm-juno"], "!new:test")
        self.assertIn("is open", said(b)[-1])

    def test_opening_again_makes_nothing_new(self):
        b = bot()
        rooms, sent = dict(b.mx.members), len(b.mx.sent)
        b.offices[0].rooms.clear()
        run(b.offices[0]._ensure_rooms())
        self.assertEqual((list(b.mx.members), len(b.mx.sent)), (list(rooms), sent))

    def test_companies_keep_to_themselves(self):
        b = bot(keys=("space_company", "pirate_radio"))
        space, pirates = b.offices
        self.assertFalse(set(space.rooms.values()) & set(pirates.rooms.values()))
        self.assertNotEqual(space.space, pirates.space)

    def test_who_leaves_the_company_leaves_the_rooms(self):
        b = bot()
        o = b.offices[0]
        o.scenario.agents.remove(o.scenario.agent("nova"))
        run(o.sync_if_changed())
        self.assertNotIn(NOVA, b.mx.members[o.rooms["boardroom"]])

    def test_team_members_are_taken_out_of_the_boardroom(self):
        b = bot()
        o = b.offices[0]
        o.world.teams._save_named(o.scenario.agent("nova"), [{"id": "nova-sam", "name": "Sam Field", "role": "Technician", "personality": "x"}])
        o.world.s.settings.teams_enabled = True
        sam = "@ac_space_company.nova-sam:test"
        for room in ("boardroom", "engineering"):
            b.mx.members[o.rooms[room]].add(sam)
        run(o._ensure_rooms())
        self.assertNotIn(sam, b.mx.members[o.rooms["boardroom"]])
        self.assertIn(sam, b.mx.members[o.rooms["engineering"]])

    def test_others_come_in_when_they_first_speak(self):
        b = bot()
        o = b.offices[0]
        guest = o.scenario.agent("nova").__class__(id="robin", name="Robin Vale", role="Applicant", personality="")
        with patch("engine.matrix_bot.asyncio.sleep", AsyncMock()) as sleep:
            run(o._say("dm-dana", guest, "hello"))
            self.assertGreaterEqual(sleep.await_args_list[0].args[0], 8)  # nobody walks in typing
            sleep.reset_mock()
            run(o._say("dm-dana", guest, "hello again"))
            sleep.assert_not_awaited()
        self.assertIn("@ac_space_company.robin:test", b.mx.members[o.rooms["dm-dana"]])

    def test_typing_is_shown_for_who_is_in_the_room(self):
        b = bot()
        o = b.offices[0]
        nova, room = o.scenario.agent("nova"), o.rooms["boardroom"]
        guest = nova.__class__(id="robin", name="Robin Vale", role="Applicant", personality="")
        with patch.object(o, "_typing", AsyncMock()) as typing:
            async def f():
                for a in (nova, guest):  # the guest still has to walk in
                    async with o.world.typing("boardroom", a):
                        pass
            run(f())
        self.assertEqual([c.args for c in typing.await_args_list], [(room, NOVA, True), (room, NOVA, False)])

    def test_team_members_are_there_before_they_speak(self):
        b = bot()
        o = b.offices[0]
        o.world.s.settings.teams_enabled = True
        o.world.teams._save_named(o.scenario.agent("nova"), [{"id": "nova-sam", "name": "Sam Field", "role": "Technician", "personality": "x"}])
        run(o.sync_if_changed())
        sam = "@ac_space_company.nova-sam:test"
        self.assertIn(sam, b.mx.members[o.rooms["engineering"]])
        self.assertNotIn(sam, b.mx.members[o.rooms["boardroom"]])
        self.assertNotIn(sam, b.mx.members[o.rooms["dm-nova"]])
        self.assertEqual(b.mx.sent, [])


class MeetingRoomTests(unittest.TestCase):
    def setUp(self):
        self.b = bot()
        self.o = self.b.offices[0]
        self.w = self.o.world
        self.now = [self.w.now()]
        self.w.now = lambda: self.now[0]

    def open(self, title="engine review", boss=True):
        self.w.meetings._save([{"id": "m1", "event": "1", "title": title, "people": ["nova", "vera"], "guest": None, "boss": boss, "ch": "boardroom",
                                "agenda": ["Launch date"], "thread": None, "status": "active"}])
        room = run(self.o._start_thread("boardroom", title))
        key = f"boardroom~{room}"
        self.w.meetings._set("m1", thread=key)
        return room, key

    def listed(self, room):
        return self.b.mx.state[(self.o.space, f"m.space.child/{room}")]

    def test_a_room_with_only_the_people_who_attend(self):
        room, key = self.open()
        self.assertNotIn(room, self.o.rooms.values())
        self.assertEqual(self.b.mx.members[room], {BOSS, NOVA, "@ac_space_company.vera:test", "@agentco:test"})
        self.assertTrue(self.listed(room))
        self.assertEqual([a.id for a in self.w.s.members(key)], [a.id for a in self.w.s.agents if a.id in ("nova", "vera")])
        self.assertIn("engine review", self.w.s.channel(key).label)
        run(self.o._say(key, self.w.s.agent("nova"), "Let's start"))
        self.assertEqual(self.b.mx.sent[-1][0], room)
        self.assertNotIn("m.relates_to", self.b.mx.sent[-1][2])

    def test_what_you_write_there_belongs_to_the_meeting(self):
        room, key = self.open()
        self.w.on_boss_message = AsyncMock()
        for extra in ({}, {"m.relates_to": {"rel_type": "m.thread", "event_id": "$n", "is_falling_back": True}}):
            deliver(self.b, {**event(self.o, "boardroom", "hello", **extra), "room_id": room})
            self.assertEqual(self.w.on_boss_message.await_args.args, (key, "hello"))

    def test_it_is_known_after_a_restart(self):
        room, key = self.open()
        for d in (self.o.keys_by_room, self.w.s.threads, self.w.s.attending, self.o.members):
            d.clear()
        run(self.o._restore_meeting_rooms())
        self.assertEqual((self.o.keys_by_room[room], self.w.s.threads[key]), (key, "engine review"))
        self.assertIn(NOVA, self.o.members[room])

    def test_it_goes_away_a_day_after_the_last_message(self):
        room, key = self.open()
        self.now[0] += 30 * 3600
        run(self.o._close_meeting_rooms())
        self.assertIn(room, self.o.keys_by_room)  # still going on
        self.w.meetings._set("m1", status="done")
        self.w.state.add_message(key, "boss", "You", "boss", "one more thing", False, ts=self.now[0])
        self.now[0] += 23 * 3600
        run(self.o._close_meeting_rooms())
        self.assertIn(room, self.o.keys_by_room)
        self.now[0] += 2 * 3600
        run(self.o._close_meeting_rooms())
        self.assertEqual((self.b.mx.members[room], self.listed(room), self.o._meeting_rooms()), (set(), {}, {}))
        self.assertNotIn(room, self.o.keys_by_room)

    def test_a_server_that_refuses_gives_no_room(self):
        self.b.mx.request = AsyncMock(side_effect=MatrixError(500, {"errcode": "M_UNKNOWN"}))
        self.w.meetings._save([])
        self.assertIsNone(run(self.o._start_thread("boardroom", "x")))


class OutputTests(unittest.TestCase):
    def test_threads_mentions_and_files(self):
        b = bot()
        o = b.offices[0]
        nova = o.scenario.agent("nova")
        run(o._say("boardroom~$root", nova, f"@{o.scenario.player_name} look"))
        content = b.mx.sent[-1][2]
        self.assertEqual(content["m.relates_to"]["event_id"], "$root")
        self.assertEqual(content["m.mentions"], {"user_ids": [BOSS]})
        run(o._send_file("boardroom", nova, "plan.xlsx", b"x"))
        self.assertEqual((b.mx.sent[-1][2]["msgtype"], b.mx.sent[-1][2]["url"]), ("m.file", "mxc://test/file"))

    def test_markdown(self):
        self.assertIsNone(formatted("1 < 2"))
        self.assertEqual(formatted("**a** <b>\n`c`"), "<strong>a</strong> &lt;b&gt;<br><code>c</code>")

    def test_everyone_reacts_as_themselves(self):
        b = bot()
        o = b.offices[0]
        w = o.world
        w.sleep = AsyncMock()
        ch = w.s.channel("boardroom")
        w.reactions.posted(ch, "$m", w.state.add_message(ch.id, "vera", "Vera", "COO", "done", True), "vera")
        for who in ("nova", "marcus"):
            self.assertTrue(run(w.reactions.add(w.s.agent(who), w.reactions.refs["$m"], "🎉")))
        self.assertEqual([s for _, s, _, kind in b.mx.sent if kind == "m.reaction"], [NOVA, "@ac_space_company.marcus:test"])


class InputTests(unittest.TestCase):
    def setUp(self):
        self.b = bot()
        self.o = self.b.offices[0]
        self.o.world.on_boss_message = AsyncMock()
        self.heard = self.o.world.on_boss_message

    def test_you_talk(self):
        deliver(self.b, event(self.o, "boardroom", "morning"))
        self.heard.assert_awaited_once_with("boardroom", "morning", to=None, quote="", ref="$boss")

    def test_you_post_a_file(self):
        ask = self.b.mx.request

        async def request(method, path, body=None, as_user=None, **kw):
            return b"hello" if "/media/download/test/abc" in path else await ask(method, path, body, as_user, **kw)
        self.b.mx.request = request
        deliver(self.b, event(self.o, "boardroom", "plan.txt", msgtype="m.file", url="mxc://test/abc", info={"size": 5}))
        self.heard.assert_awaited_with("boardroom", "", to=None, quote="", ref="$boss", files=[("plan.txt", b"hello")])
        deliver(self.b, event(self.o, "boardroom", "Is this right?", msgtype="m.file", filename="big.pdf", url="mxc://test/abc", info={"size": 10**9}))
        self.heard.assert_awaited_with("boardroom", "Is this right?", to=None, quote="", ref="$boss", files=[("big.pdf", None)])

    def test_others_edits_and_old_messages_are_ignored(self):
        other = {**event(self.o, "boardroom", "hi"), "sender": NOVA}
        old = {**event(self.o, "boardroom", "hi"), "origin_server_ts": 0}
        edit = event(self.o, "boardroom", "* hi", **{"m.relates_to": {"rel_type": "m.replace", "event_id": "$x"}})
        deliver(self.b, other, old, edit)
        self.heard.assert_not_awaited()

    def test_reply(self):
        self.b.mx.events["$n"] = {"sender": NOVA, "content": {"body": "We are late"}}
        deliver(self.b, event(self.o, "boardroom", "> <x> We are late\n\nwhy?", **{"m.relates_to": {"m.in_reply_to": {"event_id": "$n"}}}))
        self.heard.assert_awaited_once_with("boardroom", "why?", to="nova", quote='replying to Dr. Nova Reyes: "We are late"', ref=ANY)

    def test_thread(self):
        self.b.mx.events["$n"] = {"sender": NOVA, "content": {"body": "We are late"}}
        deliver(self.b, event(self.o, "boardroom", "why?", **{"m.relates_to": {"rel_type": "m.thread", "event_id": "$n", "is_falling_back": True,
                                                                              "m.in_reply_to": {"event_id": "$n"}}}))
        self.heard.assert_awaited_once_with("boardroom~$n", "why?", to="nova", quote="", ref=ANY)
        self.assertIn("We are late", self.o.world.state.recent("boardroom~$n", 1)[0]["text"])

    def test_your_reaction(self):
        w = self.o.world
        w.reactions.posted(w.s.channel("boardroom"), "$m", w.state.add_message("boardroom", "nova", "Nova", "CTO", "done", True), "nova")
        deliver(self.b, {"type": "m.reaction", "sender": BOSS, "content": {"m.relates_to": {"event_id": "$m", "key": "👍"}}})
        self.assertIn("👍", w.state.recent("boardroom", 1)[0]["text"])

    def test_commands_are_not_talk(self):
        deliver(self.b, event(self.o, "boardroom", "!remember Nova: likes tea"), event(self.o, "boardroom", "!aprove"),
                event(self.o, "boardroom", "!raise nova | lots"), event(self.o, "boardroom", "!promote"))
        self.heard.assert_not_awaited()
        self.assertIn("likes tea", self.o.world.memory_text("nova"))
        answers = " / ".join(said(self.b))
        for part in ("no !aprove", "I need a number", "Use it like this: !promote"):
            self.assertIn(part, answers)

    def test_move_somebody_to_another_supervisor(self):
        deliver(self.b, event(self.o, "boardroom", "!move teo | me"), event(self.o, "boardroom", "!move teo"))
        self.assertIn("reports to you instead of Dr. Nova Reyes", self.o.world.state.pending_proposals()[0]["summary"])
        self.assertIn("Use it like this: !move", " / ".join(said(self.b)))

    def test_an_exclamation_is_talk(self):
        deliver(self.b, event(self.o, "boardroom", "!!! great news"))
        self.heard.assert_awaited_once()

    def test_taking_someone_out_of_a_channel(self):
        deliver(self.b, event(self.o, "boardroom", "!channel games | topic: new releases | people: nova, vera"))
        room = self.o.rooms["games"]
        self.assertIn(NOVA, self.b.mx.members[room])
        deliver(self.b, event(self.o, "boardroom", "!channel games | remove: nova"))
        self.assertNotIn(NOVA, self.b.mx.members[room])
        deliver(self.b, event(self.o, "boardroom", "!closechannel games"))
        self.assertNotIn("games", self.o.rooms)


class StatusTests(unittest.TestCase):
    def setUp(self):
        self.b = bot()
        self.office = self.b.offices[0]
        self.world, self.mx = self.office.world, self.b.mx
        self.world.phase = lambda: "work"
        self.calls = []
        real = self.mx.request

        async def record(method, path, body=None, as_user=None, **kw):
            if as_user == NOVA and ("presence" in path or "msc4426" in path):
                self.calls.append((method, path.split("/")[-1], body))
            return await real(method, path, body, as_user=as_user, **kw)
        self.mx.request = record

    def test_work_hours_meetings_and_the_evening(self):
        self.assertEqual(self.office._status(NOVA), ("online", "", ""))
        self.world.cal.in_meeting = lambda aid: {"title": "secret"}
        self.assertEqual(self.office._status(NOVA), ("away", "🗓️", "In a meeting"))
        self.world.cal.in_meeting = lambda aid: None
        self.world.phase = lambda: "evening"
        self.assertEqual(self.office._status(NOVA), ("away", "", ""))
        self.office.spoke[NOVA] = self.world.now()  # just answered you
        self.assertEqual(self.office._status(NOVA), ("online", "", ""))

    def test_sick_and_owing_an_answer(self):
        self.world.answering_later["nova"] += 1
        self.assertEqual(self.office._status(NOVA)[0], "away")
        self.world.state.put("absent:nova", json.dumps({"reason": "sick", "since": 0, "until": time.time() + 999}))
        self.assertEqual(self.office._status(NOVA), ("offline", "🤒", "Off sick"))

    def test_presence_is_repeated_but_the_text_only_sent_when_it_changes(self):
        run(self.office.show_status(NOVA))
        run(self.office.show_status(NOVA))
        self.assertEqual([c[:2] for c in self.calls], [("PUT", "status"), ("DELETE", "org.matrix.msc4426.status"), ("PUT", "status")])
        self.calls.clear()
        self.world.cal.in_meeting = lambda aid: {"title": "x"}
        run(self.office.show_status(NOVA))
        self.assertEqual(self.calls[1][2], {"org.matrix.msc4426.status": {"emoji": "🗓️", "text": "In a meeting"}})
        self.calls.clear()
        run(self.office.clear_statuses())
        self.assertEqual([c[:2] for c in self.calls], [("PUT", "status"), ("DELETE", "org.matrix.msc4426.status")])


class ServerSideTests(unittest.TestCase):
    def test_only_the_server_may_deliver_and_only_once(self):
        from aiohttp.test_utils import TestClient, TestServer

        async def go():
            mx, got = Matrix("http://nowhere", KEYS), []
            mx.on_event = got.append
            async with TestClient(TestServer(mx.app())) as c:
                body = json.dumps({"events": [{"n": 1}]})
                bad = await c.put("/_matrix/app/v1/transactions/1", data=body, headers={"Authorization": "Bearer wrong"})
                for _ in range(2):
                    ok = await c.put("/_matrix/app/v1/transactions/1", data=body, headers={"Authorization": "Bearer h"})
            return bad.status, ok.status, got
        self.assertEqual(run(go()), (403, 200, [{"n": 1}]))


if __name__ == "__main__":
    unittest.main()
