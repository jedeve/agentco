"""Typed commands for Matrix ("!hire a data analyst"), in place of Discord's slash commands. Parts are separated by |."""
from __future__ import annotations

import asyncio
import logging
import re

from .scenario import THREAD_SEP, Agent, base_id

log = logging.getLogger("agentco.matrix")
COMMANDS: dict[str, tuple] = {}  # name -> (function, how to use it, what it does)
YES = {"yes", "y", "true", "on", "1"}


class Usage(Exception):
    """What to tell you instead of running the command."""


class Ctx:
    def __init__(self, office, channel: str, args: str):
        self.office, self.w, self.channel, self.args = office, office.world, channel, args
        self.base = base_id(channel)

    async def reply(self, text: str) -> None:
        await self.office.notice(self.channel, str(text))

    def later(self, coro) -> None:
        task = asyncio.create_task(self.office.guarded(coro))
        self.office.bot._tasks.add(task)
        task.add_done_callback(self.office.bot._tasks.discard)

    def parts(self, *keys: str) -> tuple[list[str], dict[str, str]]:
        """"a | b | when: c" -> (["a", "b"], {"when": "c"}). Only the named keys count, so other colons stay text."""
        plain, named = [], {}
        for part in (p.strip() for p in self.args.split("|")):
            m = re.match(r"(\w+)\s*[:=]\s*(.*)", part, re.S)
            if m and m.group(1).lower() in keys:
                named[m.group(1).lower()] = m.group(2).strip()
            elif part:
                plain.append(part)
        return plain, named

    def find(self, name: str) -> Agent | None:
        low = name.strip().lstrip("@").lower()
        people = self.office.scenario.agents
        hit = next((a for a in people if low in (a.id.lower(), a.name.lower())), None)
        first = [a for a in people if a.name.lower().split()[0] == low]
        return hit or (first[0] if len(first) == 1 else None)

    def person(self, name: str) -> Agent:
        if (a := self.find(name)) is None:
            raise Usage("I don't know that person. People here: " + ", ".join(p.name for p in self.office.scenario.agents))
        return a

    def number(self, text: str) -> int:
        m = re.fullmatch(r"#?(\d+)%?", text.strip())
        if not m:
            raise Usage(f"I need a number, not '{text}'.")
        return int(m.group(1))


def command(usage: str, about: str):
    def add(fn):
        COMMANDS[usage.split()[0]] = (fn, usage, about)
        return fn
    return add


async def run_command(office, channel: str, text: str) -> bool:
    """Handle `text` if it is a command. Returns False for ordinary talk."""
    m = re.fullmatch(r"!([a-z]+)(?:\s+(.*))?", text, re.S | re.I)
    if not m:
        return False
    name, ctx = m.group(1).lower(), Ctx(office, channel, (m.group(2) or "").strip())
    if name not in COMMANDS:
        await ctx.reply(f"There is no !{name}. Type !help for the list.")
        return True
    fn, usage, _ = COMMANDS[name]
    try:
        await fn(ctx)
    except (Usage, IndexError) as e:
        await ctx.reply(str(e) if isinstance(e, Usage) else f"Use it like this: !{usage}")
    except Exception:
        log.exception("!%s failed", name)
        await ctx.reply(f"!{name} didn't work (the log says why).")
    return True


@command("help", "This list")
async def help_(c: Ctx):
    await c.reply("\n".join(f"`!{usage}` {about}" for _, usage, about in COMMANDS.values()))


@command("status", "Company stats")
async def status(c: Ctx):
    await c.reply(c.w.status_text())


async def set_paused(c: Ctx, value: bool, text: str):
    offices = c.office.bot.offices if c.args.lower() == "all" else [c.office]
    for o in offices:
        o.world.set_paused(value)
    await c.reply(text + (f" ({', '.join(o.scenario.company for o in offices)})" if len(offices) > 1 else ""))


@command("pause [all]", "Freeze this company (stops all API spending)")
async def pause(c: Ctx):
    await set_paused(c, True, "⏸️ Company paused. Everyone goes quiet.")


@command("resume [all]", "Unfreeze this company")
async def resume(c: Ctx):
    await set_paused(c, False, "▶️ Back to work, everyone.")


def unblocked(c: Ctx) -> None:
    if (why := c.w.blocked()):
        raise Usage(why)


@command("storyline", "Start a new, freshly invented storyline now")
async def storyline(c: Ctx):
    unblocked(c)
    await c.reply("Something is brewing...")
    c.later(c.w.start_storyline())


@command("event", "Trigger a random company event now")
async def event(c: Ctx):
    unblocked(c)
    await c.reply("Something's happening...")
    c.later(c.w.fire_event())


@command("channel name | topic: … | people: a, b | social: yes | remove: c | follow: …", "Create a channel, or change who is in one")
async def channel(c: Ctx):
    plain, named = c.parts("topic", "people", "social", "remove", "follow")
    name = plain[0].lstrip("#")
    social = named["social"].lower() in YES if "social" in named else None
    await c.reply(await c.w.chans.make(name, named.get("topic", " ".join(plain[1:])), named.get("people", ""), social,
                                       named.get("remove", ""), follow=named.get("follow")))


@command("dm name", "Open a private chat with someone you don't have one with yet")
async def dm(c: Ctx):
    await c.reply(await c.w.chans.open_dm(c.person(c.args)))


@command("closechannel name", "Stop using a channel you added, or a private chat you opened (its history stays)")
async def closechannel(c: Ctx):
    await c.reply(c.w.chans.close(c.parts()[0][0].lstrip("#")))


@command("feeds [add <address> | find <topic> | remove <number>]", "News this channel keeps up with")
async def feeds(c: Ctx):
    verb, _, rest = c.args.partition(" ")
    if verb and (verb not in ("add", "find", "remove") or not rest.strip()):
        raise Usage("Use: !feeds, !feeds add <address>, !feeds find <topic> or !feeds remove <number>")
    add, find = (rest.strip() if verb == v else "" for v in ("add", "find"))
    await c.reply(await c.w.feeds.change(c.base, add, c.number(rest) if verb == "remove" else 0, find))


@command("rituals [what | when: weekly friday 16:00 | title: … | vote: yes] [now N] [remove N]", "What happens regularly in the channels")
async def rituals(c: Ctx):
    rit = c.w.rituals
    if (m := re.fullmatch(r"(now|remove)\s+(\S+)", c.args, re.I)):
        number = c.number(m.group(2))
        if m.group(1).lower() == "remove":
            await c.reply(rit.remove(number))
            return
        await c.reply("Here we go...")

        async def now():
            if (note := await rit.run_now(number)) != "Done.":
                await c.reply(note)
        c.later(now())
        return
    plain, named = c.parts("what", "when", "title", "vote")
    what, when = named.get("what", " ".join(plain)), named.get("when", "")
    await c.reply(rit.add(c.base, when, named.get("title", ""), what, named.get("vote", "").lower() in YES) if what or when else rit.text())


@command("remember [name:] text", "Make someone (or everyone) remember something for good")
async def remember(c: Ctx):
    who, sep, rest = c.args.partition(":")
    a = c.find(who) if sep else None
    text = (rest if a else c.args).strip()
    if not text:
        raise Usage("Use it like this: !remember [name:] text")
    await c.reply(c.w.remember(text, a.id if a else "*"))


@command("memory name [all]", "What a character remembers")
async def memory(c: Ctx):
    words = c.args.split()
    everything = len(words) > 1 and words[-1].lower() == "all"
    await c.reply(c.w.memory_text(c.person(" ".join(words[:-1] if everything else words)).id, everything))


@command("pin number", "Pin a memory so it is never dropped, or unpin it")
async def pin(c: Ctx):
    await c.reply(c.w.toggle_pin(c.number(c.args)))


@command("forget number", "Remove a memory")
async def forget(c: Ctx):
    await c.reply(c.w.forget(c.number(c.args)))


@command("tidy", "Check everyone's memories now instead of after work")
async def tidy(c: Ctx):
    await c.reply(c.w.blocked() or await c.w.upkeep.run())


@command("undo number", "Undo a change to someone's memories")
async def undo(c: Ctx):
    await c.reply(c.w.upkeep.undo(c.number(c.args)))


@command("team [name]", "Who works for your supervisors")
async def team(c: Ctx):
    await c.reply(c.w.teams.overview(c.person(c.args) if c.args else None))


@command("relationships", "Who gets along with whom")
async def relationships(c: Ctx):
    await c.reply(c.w.social.relations_text())


@command("gags", "The office's running jokes")
async def gags(c: Ctx):
    await c.reply(c.w.social.gags_text())


@command("gag text", "Plant a running joke")
async def gag(c: Ctx):
    await c.reply("Planted. It may come up now and then." if c.w.social.add_gag(c.args) else "That's too short or already a gag.")


@command("ungag number", "Retire a running joke")
async def ungag(c: Ctx):
    gone = c.w.social.remove_gag(c.number(c.args))
    await c.reply(f"Retired: {gone}" if gone else "No gag with that number.")


@command("arcs", "What people are going through outside work")
async def arcs(c: Ctx):
    await c.reply(c.w.social.arcs_text())


@command("arc [name]", "Start a new personal storyline for someone now")
async def arc(c: Ctx):
    unblocked(c)
    who = c.person(c.args) if c.args else None
    await c.reply("Something is going on in someone's life...")
    c.later(c.w.social.start_arc(who))


@command("poll question | option; option", "Ask the people in this channel to vote")
async def poll(c: Ctx):
    if THREAD_SEP in c.channel:
        raise Usage("Start a vote in the channel itself, not in a thread or a meeting.")
    question, options = c.parts()[0][:2] if "|" in c.args else (None, None)
    if not question or not options:
        raise Usage("Use it like this: !poll question | option; option")
    opts = c.w.social.parse_options(options)
    await c.reply("Calling a vote...")

    async def vote():
        if (note := await c.w.social.poll(c.base, question, opts)) != "Poll done.":
            await c.reply(note)
    c.later(vote())


@command("calendar [name] [hidden]", "Meetings and appointments")
async def calendar(c: Ctx):
    words = c.args.split()
    hidden = bool(words) and words[-1].lower() == "hidden"
    name = " ".join(words[:-1] if hidden else words)
    await c.reply(c.w.cal.calendar_text(c.person(name).id if name else None, hidden))


@command("meeting name | when | title | with: a, b | agenda: x; y | join: no", "Plan a meeting; with you there it gets its own channel when it starts")
async def meeting(c: Ctx):
    plain, named = c.parts("with", "agenda", "join")
    name, when, title = plain[0], plain[1], plain[2]
    a, w = c.person(name), c.w
    others = list(dict.fromkeys(p.id for p in (c.person(n) for n in named.get("with", "").split(",") if n.strip()) if p.id != a.id))[:2]
    join = named.get("join", "yes").lower() in YES
    points = [" ".join(x.split())[:100] for x in named.get("agenda", "").split(";") if x.strip()][:4]
    held = w.meetings.available and (join or others)  # one person without you has nobody to talk to: they are just away
    entry = w.cal.add_event(a, None, when, title, source="boss", others=others or None,
                            live={"kind": "meeting", "boss": join, "agenda": points} if held else None)
    clash = w.cal.clash_text(entry) if entry else ""
    if entry and held:
        w.meetings.soon(entry)
    if not entry:
        raise Usage("I couldn't read that time (try 15:00-16:00, 'tomorrow 09:30' or 'in 20 minutes'), or it is already booked.")
    await c.reply(f"Scheduled: {w.cal.when_text(entry)}." + (" A channel for it opens when it starts, and you will be called in." if held and join else " They hold it without you; you get the notes." if held else "") + (f"\n{clash}" if clash else ""))


@command("policy", "The company policies you agreed on")
async def policy(c: Ctx):
    await c.reply(c.w.policy.text())


@command("hr", "Staff, pay and proposals waiting for your decision")
async def hr(c: Ctx):
    await c.reply(c.w.hr.dashboard_text())


@command("tasks", "What everyone is working on, and what is stuck")
async def tasks(c: Ctx):
    await c.reply(c.w.tasks.text())


@command("hire role", "Ask HR to find a candidate (you approve or decline)")
async def hire(c: Ctx):
    if not c.args:
        raise Usage("Use it like this: !hire a data analyst who loves spreadsheets")
    await c.reply(await c.w.hr.cmd_hire(c.args))


@command("teamhire supervisor | count | role", "Open a vacancy on a supervisor's team")
async def teamhire(c: Ctx):
    plain = c.parts()[0]
    await c.reply(await c.w.hr.cmd_teamhire(c.person(plain[0]).id, c.number(plain[1]), plain[2]))


@command("teamcut supervisor | number or name | reason", "Propose letting people go from a team")
async def teamcut(c: Ctx):
    plain = c.parts()[0]
    await c.reply(await c.w.hr.cmd_teamcut(c.person(plain[0]).id, plain[1], plain[2]))


@command("vacancies", "Open vacancies and how many have applied")
async def vacancies(c: Ctx):
    await c.reply(c.w.hr.vac.text())


@command("closevacancy number", "Close a vacancy and turn down its applicants")
async def closevacancy(c: Ctx):
    await c.reply(c.w.hr.vac.close(c.number(c.args)))


@command("fire name | reason", "Propose letting someone go")
async def fire(c: Ctx):
    plain = c.parts()[0]
    await c.reply(await c.w.hr.cmd_fire(c.person(plain[0]).id, plain[1]))


@command("review name", "Have HR run a performance review now")
async def review(c: Ctx):
    await c.reply(await c.w.hr.cmd_review(c.person(c.args).id))


@command("promote name | new role | raise", "Propose a promotion")
async def promote(c: Ctx):
    plain = c.parts()[0]
    await c.reply(await c.w.hr.cmd_promote(c.person(plain[0]).id, plain[1], c.number(plain[2]) if len(plain) > 2 else 0))


@command("raise name | percent", "Propose a pay raise")
async def raise_pay(c: Ctx):
    plain = c.parts()[0]
    await c.reply(await c.w.hr.cmd_raise(c.person(plain[0]).id, c.number(plain[1])))


@command("move name | new supervisor", "Propose another supervisor for someone ('me' for yourself)")
async def move(c: Ctx):
    plain = c.parts()[0]
    await c.reply(await c.w.hr.cmd_move(c.person(plain[0]).id, plain[1]))


async def decide(c: Ctx, approve: bool):
    pid, err = c.w.hr.resolve_pending(c.number(c.args) if c.args else None)
    await c.reply(err if pid is None else c.w.hr.decide(pid, approve))


@command("approve [number]", "Approve a proposal from HR")
async def approve(c: Ctx):
    await decide(c, True)


@command("decline [number]", "Decline a proposal from HR")
async def decline(c: Ctx):
    await decide(c, False)


# --- the Commands app on the office PC: every command in a group, with an example if you have to type more than its name ---
GROUPS = {
    "The company": ["help", "status", "pause", "resume", "policy"],
    "Work and calendar": ["tasks", "team", "calendar", "meeting", "poll"],
    "HR": ["hr", "approve", "decline", "hire", "teamhire", "vacancies", "closevacancy", "review", "raise", "promote", "move", "fire", "teamcut"],
    "Channels": ["dm", "channel", "closechannel", "feeds", "rituals"],
    "Memories": ["memory", "remember", "pin", "forget", "tidy", "undo"],
    "Stories and office life": ["event", "storyline", "relationships", "gags", "gag", "ungag", "arcs", "arc"],
}
EXAMPLES = {  # {who}: somebody here, {lead}: somebody with people below them
    "pause": "all", "resume": "all", "team": "{lead}", "calendar": "{who}", "meeting": "{who} | tomorrow 14:00-14:30 | Budget | agenda: costs; planning",
    "poll": "Where do we have lunch? | pizza; sushi; soup", "approve": "3", "decline": "3", "hire": "a data analyst who loves spreadsheets",
    "teamhire": "{lead} | 2 | test technician", "closevacancy": "3", "review": "{who}", "raise": "{who} | 5", "promote": "{who} | Senior Adviser | 10", "move": "{who} | {lead}",
    "fire": "{who} | keeps missing deadlines", "teamcut": "{lead} | 1 | not enough work", "dm": "{who}", "channel": "books | topic: what we are reading | people: {who}, {lead} | social: yes",
    "closechannel": "books", "feeds": "find board games", "rituals": "Everyone shares one small win | when: weekly friday 16:00 | title: Small wins",
    "memory": "{who} all", "remember": "{who}: I don't like long reports", "pin": "12", "forget": "12", "undo": "4", "gag": "The coffee machine is haunted", "ungag": "2", "arc": "{who}",
}


def overview(agents: list[Agent]) -> list[dict]:
    """The commands by group, with examples that name people who work here."""
    firsts = [a.name.split()[0] for a in agents]
    call = lambda a: a.name if firsts.count(a.name.split()[0]) > 1 or "." in a.name.split()[0] else a.name.split()[0]  # noqa: E731
    leads = [a for a in agents if any(b.reports_to == a.id for b in agents)] or agents
    lead = leads[0]
    who = next((a for a in agents if a not in leads), next((a for a in agents if a is not lead), lead))
    return [{"group": group, "commands": [
        {"name": n, "usage": f"!{COMMANDS[n][1]}", "about": COMMANDS[n][2], "example": f"!{n} {EXAMPLES[n]}".format(who=call(who), lead=call(lead)) if n in EXAMPLES else ""}
        for n in names]} for group, names in GROUPS.items()]
