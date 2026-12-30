"""Scenario loading. A scenario is a folder containing scenario.yaml that fully
describes a company: setting, channels, agents, hierarchy and stats. Events and storylines are invented by the model as it runs.
Nothing else in the engine knows anything about space (or pirates)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path

import yaml

PLAYER = "player"
STAFF_SHARE = 0.3  # how often someone on a team starts something by themselves, compared with the others
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
SKILLS = ("website", "design", "presentation", "program", "data", "research", "writing", "translation")  # see engine/skills.py


class ScenarioError(ValueError):
    pass


@dataclass
class Agent:
    id: str
    name: str
    role: str
    personality: str
    reports_to: str = PLAYER
    channels: list[str] = field(default_factory=list)
    avatar: str | None = None
    voice: str = ""  # always-on writing style (mild, so it never gets tiring)
    quirks: list[str] = field(default_factory=list)  # rare flourishes, used occasionally with a cooldown
    busy_chance: float | None = None  # chance they stall before answering the boss; None = global setting
    salary: float = 0.0  # per year, in the unit of the payroll stat; 0 = unpaid/unknown
    hr: bool = False  # this person runs HR: hiring, reviews, raises, wellbeing (see engine/hr.py)
    days_off: bool = False  # this person looks after everybody's days off; nobody marked: HR, else see engine/leave.py
    team_size: int = 0  # people on this person's team below them (see engine/teams.py); 0 = no team
    team_salary: float = 0.0  # yearly pay of one team member (everyone on the team costs this); 0 = 55% of this person's salary
    team_about: str = ""  # optional: what the team does, to help the model invent fitting people
    skills: list[str] | None = None  # what they can really make (SKILLS); None = follows from their role and personality (engine/skills.py)
    staff: bool = False  # someone on a supervisor's team (engine/teams.py): a full employee, but speaks up less by themselves
    rank: int = 1  # 1 = reports directly to the player; computed on load

    @property
    def handle(self) -> str:
        """Short name other characters use with @ (a quoted nickname wins)."""
        m = re.search(r'"([^"]+)"', self.name)
        if m:
            return m.group(1)
        toks = [t for t in self.name.split() if not t.endswith(".")] or [self.name]
        if len(toks) > 1 and toks[0].isupper() and len(toks[0]) <= 3:
            return toks[1]
        return toks[0]

    def aliases(self) -> list[str]:
        """Lowercase strings that count as 'mentioning' this agent."""
        out = {self.id.lower(), self.role.lower()}
        if self.hr:
            out.add("hr")
        for tok in self.name.split():
            if len(tok) >= 3 and not tok.endswith("."):
                out.add(tok.strip('"\'').lower())
        return sorted(out)


@dataclass
class Channel:
    id: str
    topic: str = ""
    weight: float = 1.0  # how often background chatter happens here
    private: bool = False  # back-channel: only you see it; agents whisper to you there
    social: bool = False  # for off-topic talk: work stays out of here (set in the yaml, or recognised by id/topic)
    managers_only: bool = False  # the people on a team stay out (set in the yaml, or recognised by id/topic)
    added: bool = False  # made while the company runs (engine/channels.py), not in the yaml
    agent: str | None = None  # set for a one-to-one DM channel with that agent
    thread: str = ""  # set for a Discord thread the boss opened: its title

    @property
    def label(self) -> str:
        """How prompts name this place."""
        if in_background(self.id):
            return f"{self.thread} (a meeting without the boss)"
        if self.id.partition(THREAD_SEP)[2].startswith("!"):  # a Matrix room of its own
            return f"{self.thread} (a channel just for this meeting)"
        return f"{base_id(self.id)} (in the thread \"{self.thread}\")" if self.thread else self.id


THREAD_SEP = "~"  # a thread is a channel with id "<channel>~<thread id>"; it has its own history and its parent's members
# A meeting on Matrix has a room of its own: "<channel>~!<room id>". Only the people in the meeting are in it (Scenario.attending).


BACKGROUND = "background-"  # "<channel>~background-<meeting id>": a meeting you are not in. It is kept, but nothing of it is ever posted.


def base_id(cid: str) -> str:
    return cid.split(THREAD_SEP, 1)[0]


def in_background(cid: str) -> bool:
    return cid.partition(THREAD_SEP)[2].startswith(BACKGROUND)


SOCIAL_IDS = {"off-topic", "offtopic", "random", "social", "lounge", "banter", "canteen", "fun"}
SOCIAL_TOPIC_RE = re.compile(r"off-?topic|chit-?chat|small talk|banter|office life", re.I)


def looks_social(cid: str, topic: str) -> bool:
    return cid in SOCIAL_IDS or bool(SOCIAL_TOPIC_RE.search(topic))


LEADERSHIP_IDS = {"board", "leadership", "management", "managers", "executive", "executives", "exec"}
LEADERSHIP_TOPIC_RE = re.compile(r"executive team|leadership team|management team|board meeting", re.I)


def looks_managers_only(cid: str, topic: str) -> bool:
    return cid in LEADERSHIP_IDS or bool(LEADERSHIP_TOPIC_RE.search(topic))


@dataclass
class Settings:
    chatter_interval_seconds: float = 90
    max_history: int = 15
    max_agent_streak: int = 6  # agent msgs in a channel with no boss message before it goes quiet
    daily_message_cap: int = 300
    daily_call_cap: int = 0  # model calls per day, including ones that never become a message; 0 = 4 x daily_message_cap
    event_chance: float = 0.08
    reply_delay: tuple[float, float] = (0.5, 2.0)  # "reading" pause before the typing indicator starts
    typing_cps: float = 8.0  # simulated typing speed, characters per second
    max_typing_seconds: float = 10.0
    # people are not instantly available: someone who was not just in the conversation may take a while to notice
    human_latency: bool = True
    latency_scale: float = 1.0  # 0.5 = twice as quick, 2 = twice as slow
    max_briefing_chars: int = 1500  # limit for reports you explicitly ask for (Discord max is 2000)
    max_chars: int = 350  # replies longer than this are trimmed to the last full sentence that fits
    max_tokens: int = 250
    main_model: str = "claude-sonnet-5-5"  # replies to the boss
    chatter_model: str = "claude-haiku-5-5"  # background agent-to-agent chatter
    avatar_style: str = "personas"  # dicebear style used when an agent has no avatar
    # voice and quirks
    quirk_chance: float = 0.12  # chance a message carries a quirk (never on tiny messages)
    quirk_cooldown: int = 4  # an agent's messages that must pass between two quirks
    # agents talking to each other
    group_max_answers: int = 3  # colleagues asked when you address the whole team (each may pass)
    pick_who_answers: bool = True  # you name nobody in a work channel: a quick call decides who it is for; false = the most senior person answers
    group_chime_chance: float = 0.15  # chance a colleague chimes in on an ordinary, unaddressed message
    followup_chance: float = 0.7  # an @mentioned colleague answers
    max_chain: int = 2  # max colleague-to-colleague replies in a row
    worn_topic_messages: int = 12  # talked about in this many messages in a day: people no longer bring it up by themselves (0 = off)
    chatter_cooling: bool = True  # unprompted chatter mostly continues live conversations
    cold_chatter_chance: float = 0.1  # relative chance to start talking in a channel that has been silent for hours
    quiet_gap_minutes: tuple[float, float] = (15.0, 120.0)  # work hours: the longest silence, picked at random in between; also when you are away. (0, 0) = off
    pass_backoff_minutes: tuple[float, float] = (8.0, 25.0)  # after two people in a row had nothing to say in a channel
    # colleagues talking to each other in private, out of your sight (engine/private.py)
    private_talks_enabled: bool = True  # needs memory_enabled: what they remember of it is all that comes out
    private_talk_chance: float = 0.12  # per scheduler tick, during work hours, once the gap has passed
    private_talk_gap_minutes: float = 20
    max_private_talks_per_day: int = 15  # one cheap model call each
    # not always instantly available
    busy_chance: float = 0.10
    callback_delay_seconds: tuple[float, float] = (90.0, 300.0)
    # memory
    memory_enabled: bool = True
    memory_recent: int = 5  # recent memories shown to an agent...
    memory_important: int = 4  # ...plus this many of the most important older ones
    memory_checks_per_day: int = 1  # a stronger model puts outdated and double memories right (engine/upkeep.py): 1 = after work, 2 = also halfway the day, 0 = never
    check_model: str = "claude-opus-5-5"  # for that check
    # time of day
    time_of_day: bool = True
    timezone: str = ""  # IANA name; empty = the TZ environment variable, else UTC
    work_hours: tuple[float, float] = (9.0, 18.0)
    # agents reaching out to you
    ping_chance: float = 0.05  # per scheduler tick, during work hours
    whisper_chance: float = 0.03  # per tick, needs a channel with private: true
    ping_gap_minutes: float = 90
    # storylines
    storyline_chance: float = 0.05  # per scheduler tick, during work hours
    max_active_storylines: int = 1
    # projects (engine/projects.py): thought up as the company goes, or asked for by you
    projects_enabled: bool = True
    project_chance: float = 0.03  # per scheduler tick, during work hours, once the gap has passed
    project_gap_hours: float = 20  # between two projects they start by themselves
    max_projects: int = 2  # running at the same time before they start another one; you can ask for more
    project_decide_hours: float = 24  # how long they wait for your decision before they choose themselves
    # the real world
    country: str = ""  # ISO code (NL, US, GB...). Empty: COUNTRY in .env, else derived from the timezone
    holidays_enabled: bool = True  # every company follows public holidays; set false for one that never closes
    dm_channels: bool = True  # the people in the yaml have a private one-to-one channel (#dm-<id>) with you; with others you open one yourself
    backchannel: bool = True  # without DMs: one private channel where people whisper to you (with DMs they do that in their own)
    sick_chance: float = 0.03  # per person per work day
    max_absent: int = 1  # sick at the same time
    # days off (engine/leave.py)
    pto_enabled: bool = True  # people take vacation days: their supervisor and whoever looks after days off decide, you for the people who report to you
    pto_days: int = 25  # work days per person per calendar year
    pto_chance: float = 0.02  # per person per work day: they feel like some days off (one or two cheap model calls per request)
    news_defaults: bool = True  # also use the general feeds from NEWS_FEEDS in .env (or the built-in ones)
    news_feeds: list = field(default_factory=list)  # extra public RSS/Atom URLs for this company
    news_chance: float = 0.04  # per scheduler tick, during work hours
    news_gap_minutes: float = 120
    # what channels keep up with (engine/feeds.py)
    channel_news: bool = True  # a new channel gets news sources that fit its subject, and people get a taste in it
    channel_news_chance: float = 0.15  # per scheduler tick, once the gap has passed: someone shares something new there
    channel_news_gap_minutes: float = 180  # per channel
    news_search: bool = True  # fall back on Google News search (personal, non-commercial use) when no site with a feed is found
    rituals_enabled: bool = True  # things a channel does every week or month (engine/rituals.py)
    reactions_enabled: bool = True  # emoji on messages (engine/reactions.py)
    # links and pictures
    links_enabled: bool = True  # people can share links and pictures, and look at the ones you post
    share_chance: float = 0.12  # chance an unprompted message may come with a link or picture (0 = only when you ask)
    max_shares_per_day: int = 6  # unprompted ones; shared headlines are not counted
    # HR (only when an agent has `hr: true`)
    payroll_stat: str = ""  # stat that salaries are paid from, once a month ("" = salaries are not charged)
    morale_stat: str = "morale"  # stat that perks, firings and time off nudge, if it exists
    hr_chance: float = 0.06  # per scheduler tick, during work hours (HR acts on their own)
    hr_gap_minutes: float = 180  # minimum time between two things HR starts on their own
    review_interval_days: float = 14  # each person gets a performance review this often
    raise_interval_days: float = 60  # after this long without a raise, a person may ask about pay
    max_staff: int = 15  # hiring stops here (people on a team count toward max_team_size instead)
    max_pending: int = 4  # open proposals waiting for your decision; HR stops suggesting beyond this
    severance_months: float = 1.0  # paid out of the payroll stat when someone is let go
    # social layer: relationships, running gags, personal arcs (engine/social.py)
    social_enabled: bool = True  # master switch for the digest (relationships + gags) and personal arcs
    social_gap_minutes: float = 45  # minimum time between two reads of the chat for relationships and gags
    social_min_messages: int = 8  # new public messages needed before the chat is read again
    gag_chance: float = 0.08  # chance a message carries a running gag (never on tiny messages)
    gag_cooldown: int = 6  # messages that must pass between two gags
    max_gags: int = 6
    arc_chance: float = 0.04  # per scheduler tick, during work hours
    max_active_arcs: int = 2
    # teams: the people below your supervisors (engine/teams.py)
    teams_enabled: bool = True  # managers with `team_size` get a team that talks with them
    team_agents: bool = True  # everyone on a team is a full employee with a DM, mail, memory and calendar; false: `team_named` lighter ones and headcount
    team_named: int = 3  # how many people per team get a name and personality (the rest are headcount)
    team_chance: float = 0.12  # per scheduler tick, during work hours: a manager and their people have a short exchange
    team_gap_minutes: float = 25  # minimum time between two such exchanges
    team_max_lines: int = 5  # messages in one exchange
    staff_chime_chance: float = 0.5  # a manager names someone on their team: chance that person answers
    staff_manager_chance: float = 0.5  # you talk to someone's team member: chance their manager steps in afterwards
    # calendar (engine/agenda.py): visible meetings and invisible promises
    calendar_enabled: bool = True
    promise_keep_chance: float = 0.8  # chance a promise ("I'll get back to you before 4") is delivered in time; a miss rolls to the next work day
    max_promise_carry: int = 2  # how many times a missed promise is rescheduled before they give up and apologise
    max_pending_promises: int = 3  # open promises per person
    appointment_results: bool = True  # a visit, test or call that is only on the calendar gets a result when it is over, which those who were there know (one call to the main model each)
    everyday_enabled: bool = True  # ordinary work on everybody's calendar: stand-ups, one-on-ones, reviews, supplier calls (engine/everyday.py)
    everyday_results: bool = True  # an everyday meeting gets a short outcome when it is over (at most one call an hour to the main model, for all of them together)
    everyday_each: float = 5  # such entries per person per week, on top of the standing meetings (one call to the main model per 10 people per week; 0 = only standing meetings, no calls)
    meeting_recap_chance: float = 0.35  # chance someone says something about a meeting when it ends
    # meetings that are really held, in a channel of their own (Matrix) or a thread (Discord) (engine/meetings.py)
    meetings_enabled: bool = True
    meeting_chance: float = 0.02  # per scheduler tick, during work hours: someone feels something needs a meeting and calls one
    meeting_gap_minutes: float = 150  # minimum time between two such moments
    meeting_invite_chance: float = 0.4  # chance they want you there too
    interview_after_hours: float = 2  # a shortlist you haven't decided on: HR starts arranging interviews after this long
    meeting_play_chance: float = 0.3  # chance a meeting mentioned in passing ("design review at 3 with Vera") is held too
    max_own_meetings: int = 2  # meetings they start themselves, at most this many per day
    meeting_max_messages: int = 12  # planned messages in one meeting; answers to you come on top
    meeting_wait_minutes: float = 5  # how long they wait for you before starting without you
    meeting_room_hours: float = 24  # Matrix: a meeting's channel disappears this long after the last message in it; 0 = keep them all
    max_team_size: int = 40  # headcount limit per team
    supervisors_decide: bool = True  # supervisors hire, let go and give raises on their own team without asking you (engine/lead.py; needs team_agents and HR)
    supervisor_look_hours: float = 24  # about how often a supervisor looks at their team and does what is needed (one call to the main model each time)
    # tasks: what you ask a supervisor is divided among their people (engine/tasks.py)
    tasks_enabled: bool = True
    task_update_hours: float = 3  # work hours between two updates of one supervisor's running work (one cheap model call each)
    task_talk_chance: float = 0.3  # chance that somebody mentions a noteworthy update in a channel
    max_tasks: int = 12  # orders running at the same time, their own included
    # vacancies: every hire starts as a vacancy that applicants answer over the next days (engine/vacancies.py)
    vacancy_days: float = 2.0  # how long applications stay open
    vacancy_applicants: int = 3  # applicants HR collects before presenting a shortlist
    max_vacancies: int = 3  # open at the same time
    # offers: after your yes someone still has to accept and start (engine/offers.py)
    offer_answer_hours: float = 4  # they answer within this time (in work hours)
    offer_start_days: int = 3  # their first day is at most this many work days after they accept, never the same day
    # files
    sheets_enabled: bool = True  # agents can share Excel files when you ask for one
    docs_enabled: bool = True  # agents can share Word documents (memos, reports, plans) when you ask, or when they feel like it
    doc_offer_chance: float = 0.05  # chance an unprompted message offers to attach a document (0 = only when you ask)
    doc_gap_minutes: float = 180  # minimum time between two documents nobody asked for
    max_docs_per_day: int = 3  # unprompted documents per day
    # real work: whatever you would ask Claude for, made in the workshop (engine/works.py; needs WORKSHOP_URL, which docker-compose.yml sets)
    works_enabled: bool = True
    max_works_per_day: int = 6  # jobs per day, all companies together; one job is a whole Claude Code session, so it uses far more than a chat message
    work_minutes: float = 30  # a job that takes longer is handed over as far as it got
    work_model: str = ""  # empty = the main model
    work_time: float = 1.0  # how long it takes them: 1 = a poster an hour and a half, a website three hours; 0.5 = half of that, 0 = right away
    # the shared drive: colleagues change files on their own when something makes them out of date (engine/papers.py; only while the office PC is on)
    max_file_edits_per_day: int = 6  # one call to the main model each; 0 = files only change when you ask
    file_edit_gap_minutes: float = 45  # minimum time between two of those
    # the mailbox on the office PC (engine/mail.py, engine/web.py)
    mail_enabled: bool = True  # people write you a mail on their own now and then (only while the office PC is on)
    mail_chance: float = 0.05  # per scheduler tick, during work hours, once the gap has passed
    mail_gap_minutes: float = 120
    max_mails_per_day: int = 4  # ones they start themselves; answers to you are not counted
    # people outside the company: customers, suppliers, reporters, whoever turns up (engine/contacts.py; only while the office PC is on)
    contacts_enabled: bool = True
    max_contacts: int = 6  # people who are actively dealing with you; the others are in the background
    contact_gap_days: float = 4  # about how often somebody new turns up; sooner with a good name, later with a bad one
    contact_chance: float = 0.2  # per scheduler tick, during work hours, once that time has passed
    contact_mails_per_day: int = 2  # mails they start themselves, all together; answers to you are not counted


@dataclass
class Scenario:
    key: str  # folder name, also used for the database file name
    company: str
    tagline: str
    setting: str
    player_name: str
    player_title: str
    settings: Settings
    channels: list[Channel]
    agents: list[Agent]
    stats: dict[str, float]
    stat_limits: dict[str, tuple[float, float]]
    threads: dict[str, str] = field(default_factory=dict)  # thread id -> title, for threads seen since the start
    attending: dict[str, list[str]] = field(default_factory=dict)  # meeting room -> who is in it, where that differs from the parent channel
    language: str = ""  # what everyone writes in; empty = English
    player_last_name: str = ""  # optional; only used where a full name belongs, such as documents
    domain: str = ""  # of the e-mail addresses; empty = made from the company name and the country

    @property
    def player_full_name(self) -> str:
        return f"{self.player_name} {self.player_last_name}".strip()

    def channel(self, cid: str) -> Channel | None:
        """Threads are not in `channels` (so nobody starts background talk there), but can be looked up like any channel."""
        ch = next((c for c in self.channels if c.id == base_id(cid)), None)
        if ch is None or THREAD_SEP not in cid:
            return ch
        return replace(ch, id=cid, thread=self.threads.get(cid, "a side conversation"))

    def agent(self, aid: str) -> Agent | None:
        return next((a for a in self.agents if a.id == aid), None)

    def members(self, cid: str) -> list[Agent]:
        if (here := self.attending.get(cid)) is not None:
            return [a for a in self.agents if a.id in here]
        return [a for a in self.agents if base_id(cid) in a.channels]

    def reports_of(self, aid: str) -> list[Agent]:
        return [a for a in self.agents if a.reports_to == aid]


def compute_ranks(agents: list[Agent]) -> None:
    """rank = depth in the chain of command (1 = reports to the player), with a cycle guard."""
    by_id = {a.id: a for a in agents}
    for a in agents:
        depth, cur, seen = 1, a, {a.id}
        while cur.reports_to != PLAYER:
            cur = by_id[cur.reports_to]
            if cur.id in seen:
                raise ScenarioError(f"reporting cycle involving '{a.id}'")
            seen.add(cur.id)
            depth += 1
        a.rank = depth


def add_dm_channel(channels: list[Channel], a: Agent) -> Channel:
    """Give an agent a private one-to-one channel with the player."""
    cid = f"dm-{a.id}"
    if cid in {c.id for c in channels}:
        raise ScenarioError(f"channel id '{cid}' clashes with the DM channel of agent {a.id}")
    ch = Channel(cid, f"Private one-to-one chat with {a.name}, {a.role}.", 0.0, True, agent=a.id)
    channels.append(ch)
    a.channels.append(cid)
    return ch


def _skills(given, aid: str) -> list[str]:
    out = [str(x).strip().lower() for x in given or []] if isinstance(given, (list, type(None))) else ["?"]
    if set(out) - set(SKILLS):
        raise ScenarioError(f"agent {aid}: skills is a list with any of: {', '.join(SKILLS)}")
    return out


def _req(d: dict, key: str, where: str):
    if key not in d or d[key] in (None, ""):
        raise ScenarioError(f"{where}: missing required field '{key}'")
    return d[key]


def load_scenario(path: str | Path) -> Scenario:
    path = Path(path)
    file = path / "scenario.yaml" if path.is_dir() else path
    if not file.exists():
        raise ScenarioError(f"No scenario.yaml at {file}")
    raw = yaml.safe_load(file.read_text(encoding="utf-8")) or {}
    key = file.parent.name

    player = raw.get("player") or {}
    s_raw = dict(raw.get("settings") or {})
    defaults = Settings()
    for k, v in list(s_raw.items()):
        if isinstance(getattr(defaults, k, None), tuple):
            s_raw[k] = tuple(float(x) for x in v)
    models = raw.get("models") or {}
    if "main" in models:
        s_raw["main_model"] = models["main"]
    if "chatter" in models:
        s_raw["chatter_model"] = models["chatter"]
    if "check" in models:
        s_raw["check_model"] = models["check"]
    unknown = set(s_raw) - set(Settings.__dataclass_fields__)
    if unknown:
        raise ScenarioError(f"settings: unknown keys {sorted(unknown)}")
    settings = Settings(**s_raw)

    channels = []
    for c in raw.get("channels") or []:
        cid = str(_req(c, "id", "channel"))
        if not ID_RE.match(cid):
            raise ScenarioError(f"channel id '{cid}' must be lowercase letters/digits/-/_")
        topic, private = str(c.get("topic") or ""), bool(c.get("private", False))
        social = bool(c["social"]) if c.get("social") is not None else not private and looks_social(cid, topic)
        closed = bool(c["managers_only"]) if c.get("managers_only") is not None else not private and looks_managers_only(cid, topic)
        channels.append(Channel(cid, topic, float(c.get("weight", 1.0)), private, social, closed))
    if not channels:
        raise ScenarioError("scenario needs at least one channel")
    if len({c.id for c in channels}) != len(channels):
        raise ScenarioError("duplicate channel ids")

    agents = []
    for a in raw.get("agents") or []:
        aid = str(_req(a, "id", "agent"))
        if not ID_RE.match(aid) or aid == PLAYER:
            raise ScenarioError(f"agent id '{aid}' is invalid or reserved")
        agents.append(
            Agent(
                id=aid,
                name=_req(a, "name", f"agent {aid}"),
                role=_req(a, "role", f"agent {aid}"),
                personality=str(_req(a, "personality", f"agent {aid}")).strip(),
                reports_to=str(a.get("reports_to", PLAYER)),
                channels=list(a.get("channels") or []),
                avatar=a.get("avatar"),
                voice=str(a.get("voice", "")).strip(),
                quirks=[str(q) for q in (a.get("quirks") or [])],
                busy_chance=float(a["busy_chance"]) if a.get("busy_chance") is not None else None,
                salary=float(a.get("salary", 0) or 0),
                hr=bool(a.get("hr", False)),
                days_off=bool(a.get("days_off", False)),
                team_size=max(0, int(a.get("team_size", 0) or 0)),
                team_salary=max(0.0, float(a.get("team_salary", 0) or 0)),
                team_about=str(a.get("team_about", "") or "").strip(),
                skills=_skills(a["skills"], aid) if "skills" in a else None,
            )
        )
    if not agents:
        raise ScenarioError("scenario needs at least one agent")
    ids = {a.id for a in agents}
    if len(ids) != len(agents):
        raise ScenarioError("duplicate agent ids")

    if settings.backchannel and not settings.dm_channels and not any(c.private for c in channels) and "backchannel" not in {c.id for c in channels}:
        channels.append(Channel("backchannel", "Private. Only you can see this. People tell you things they won't say in front of the team.", 0.0, True))
        for a in agents:
            a.channels.append("backchannel")
    if settings.dm_channels:
        for a in agents:
            add_dm_channel(channels, a)
    chan_ids = {c.id for c in channels}
    for a in agents:
        if a.reports_to != PLAYER and a.reports_to not in ids:
            raise ScenarioError(f"agent {a.id}: reports_to '{a.reports_to}' is not an agent")
        for ch in a.channels:
            if ch not in chan_ids:
                raise ScenarioError(f"agent {a.id}: unknown channel '{ch}'")
    compute_ranks(agents)
    if settings.payroll_stat and settings.payroll_stat not in (raw.get("stats") or {}):
        raise ScenarioError(f"settings.payroll_stat '{settings.payroll_stat}' is not one of the stats")

    stats = {str(k): float(v) for k, v in (raw.get("stats") or {}).items()}
    limits = {str(k): (float(v[0]), float(v[1])) for k, v in (raw.get("stat_limits") or {}).items()}

    domain = str(raw.get("domain") or "").strip().lower()
    if domain and not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,24}", domain):
        raise ScenarioError("domain: use a name such as mycompany.com")

    return Scenario(
        key=key,
        company=str(_req(raw, "company", "scenario")),
        tagline=str(raw.get("tagline", "")),
        setting=str(_req(raw, "setting", "scenario")).strip(),
        player_name=str(player.get("name", "Boss")),
        player_title=str(player.get("title", "Founder & CEO")),
        domain=domain,
        language=" ".join(str(raw.get("language") or "").split())[:40],
        player_last_name=str(player.get("last_name") or "").strip(),
        settings=settings,
        channels=channels,
        agents=agents,
        stats=stats,
        stat_limits=limits,
    )


def load_companies(folder: Path, names: str) -> list[Scenario]:
    """`names`: folder names separated by commas (SCENARIO in .env)."""
    keys = list(dict.fromkeys(k for k in (n.strip() for n in names.split(",")) if k))
    if not keys:
        raise ScenarioError("no company given; set SCENARIO in .env")
    out = []
    for key in keys:
        try:
            out.append(load_scenario(folder / key))
        except ScenarioError as e:
            raise ScenarioError(f"{key}: {e}") from e
    seen: dict[str, str] = {}
    for s in out:  # the Discord category is found by the company's name
        if (other := seen.setdefault(s.company.strip().lower(), s.key)) != s.key:
            raise ScenarioError(f"{other} and {s.key} have the same company name '{s.company}'; give one of them another name")
    return out
