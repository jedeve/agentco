"""Discord front-end. One bot account; every agent speaks through a channel
webhook with its own name and avatar, so it looks like a whole office."""
from __future__ import annotations

import asyncio
import io
import logging
import random
import re
from urllib.parse import quote

import discord
from aiohttp import ClientError
from discord import app_commands

from .scenario import THREAD_SEP, Agent, Scenario, base_id
from .papers import MAX_FILES
from .reading import MAX_FILE
from .state import State
from .world import World

log = logging.getLogger("agentco.discord")
PICTURES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
MAX_PICTURE = 3_500_000  # bytes; what Claude accepts
MEETING_CHECK = 10  # seconds between two looks at which meetings should start


def split_message(text: str, limit: int = 1900) -> list[str]:
    """Discord refuses messages over 2000 characters: cut at line breaks (or mid-line if one line is too long)."""
    out, cur = [], ""
    for line in text.split("\n"):
        while len(line) > limit:
            if cur:
                out.append(cur)
                cur = ""
            out.append(line[:limit])
            line = line[limit:]
        if cur and len(cur) + 1 + len(line) > limit:
            out.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    return out + [cur] if cur.strip() else out or ["(nothing)"]


async def send_long(interaction: discord.Interaction, text: str, ephemeral: bool = True) -> None:
    first, *rest = split_message(text)
    await interaction.response.send_message(first, ephemeral=ephemeral)
    for part in rest:
        await interaction.followup.send(part, ephemeral=ephemeral)


class Office:
    """One company in Discord: its category, its channels, its people and its background chatter."""

    def __init__(self, bot: "CompanyBot", scenario: Scenario, state: State, llm):
        self.bot = bot
        self.scenario = scenario
        self.world = World(scenario, state, llm, self._say, send_file=self._send_file, roster_changed=self._on_roster_change,
                           put_reaction=self._react, start_thread=self._start_thread)
        self.world.show_typing = self._show_typing
        self._react_warned = False
        self.channels_by_id: dict[str, discord.TextChannel] = {}
        self.chan_key_by_discord_id: dict[int, str] = {}
        self.webhooks: dict[str, discord.Webhook] = {}
        self._chatter_task: asyncio.Task | None = None
        self._meeting_task: asyncio.Task | None = None
        self._ensure_lock = asyncio.Lock()
        self.gone = False  # deleted

    async def open(self, guild: discord.Guild) -> None:
        await self._ensure_channels(guild)
        if self._chatter_task is None:
            self._chatter_task = asyncio.create_task(self.chatter_loop())
            self._meeting_task = asyncio.create_task(self.meeting_loop())
        log.info("%s is open for business in %s", self.scenario.company, guild.name)

    def stop(self) -> None:
        for task in (self._chatter_task, self._meeting_task):
            if task:
                task.cancel()
        self._chatter_task = self._meeting_task = None

    async def clear_out(self) -> str:
        """The company is deleted: its channels go, and its category if nothing else is in it. Returns what is left."""
        guild, name = self.bot.get_guild(self.bot.guild_id), self.scenario.company
        if guild is None:
            return "Its channels are still in Discord; delete them there."
        async with self._ensure_lock:
            category = discord.utils.get(guild.categories, name=name)
            inside = list(category.channels) if category else []
            names = {ch.id for ch in self.scenario.channels}
            ours = {d.id: d for d in [*self.channels_by_id.values(), *(d for d in inside if d.name in names)]}
            left = sum(d.id not in ours for d in inside)
            try:
                for d in ours.values():
                    left += not await self._delete(d)
                if category and not left:
                    left += not await self._delete(category)
            except (OSError, asyncio.TimeoutError, ClientError) as e:
                log.warning("Could not reach Discord to delete the channels of %s: %s", name, e)
                left = left or 1
        return f"Something is still in Discord under '{name}'; delete it there if you don't want it." if left else ""

    @staticmethod
    async def _delete(channel) -> bool:
        try:
            await channel.delete()
        except discord.NotFound:
            pass
        except discord.HTTPException as e:
            log.warning("Could not delete #%s: %s", channel.name, e)
            return False
        return True

    async def _on_roster_change(self):
        """Someone was hired or a channel was added: open it (existing channels are left alone)."""
        guild = self.bot.get_guild(self.bot.guild_id)
        if guild is not None:
            await self._ensure_channels(guild)

    async def _ensure_channels(self, guild: discord.Guild):
        async with self._ensure_lock:  # two at once would create the same channel twice
            if not self.gone:
                await self._ensure_channels_locked(guild)

    async def _ensure_channels_locked(self, guild: discord.Guild):
        cat_name = self.scenario.company
        category = discord.utils.get(guild.categories, name=cat_name) or await guild.create_category(cat_name)
        if len(self.scenario.channels) > 50:
            log.warning("Discord allows 50 channels per category; this company has %d. Set dm_channels: false or trim.", len(self.scenario.channels))
        for ch in self.scenario.channels:
            dch = discord.utils.get(category.text_channels, name=ch.id)
            is_new = dch is None
            if dch is None:
                dch = await guild.create_text_channel(
                    ch.id, category=category, topic=ch.topic or None, overwrites=await self._private_overwrites(guild, ch)
                )
            elif ch.private and self.bot.owner_id:
                await self._make_private(guild, ch, dch)
            elif ch.added and (dch.topic or "") != ch.topic:
                await dch.edit(topic=ch.topic)
            self.channels_by_id[ch.id] = dch
            self.chan_key_by_discord_id[dch.id] = ch.id
            hooks = await dch.webhooks()
            hook = next((h for h in hooks if h.user and h.user.id == self.bot.user.id), None)
            self.webhooks[ch.id] = hook or await dch.create_webhook(name=self.scenario.company[:80])
            agent = self.scenario.agent(ch.agent) if ch.agent else None
            if agent and is_new:  # Discord has no channel icons, so open the DM with a profile card
                await self._intro_card(ch.id, agent)

    async def _make_private(self, guild: discord.Guild, ch, dch: discord.TextChannel):
        """A private channel created before OWNER_ID was set is visible to everyone: close it now."""
        if dch.overwrites_for(guild.default_role).view_channel is False:
            return
        overwrites = await self._private_overwrites(guild, ch)
        if overwrites is discord.utils.MISSING:
            return
        try:
            await dch.edit(overwrites=overwrites)
            log.info("#%s was visible to everyone and is now private.", ch.id)
        except discord.Forbidden:
            log.error(
                "#%s should be private but EVERYONE CAN READ IT, and the bot may not change that. Give the bot the 'Manage Roles' "
                "permission and restart, or delete the channel in Discord and restart (it is created again, private).", ch.id,
            )

    async def _intro_card(self, channel_id: str, a: Agent):
        embed = discord.Embed(title=a.name, description=f"**{a.role}**\nPrivate one-to-one chat. Only you can see this.")
        embed.set_thumbnail(url=self._avatar(a))
        await self.webhooks[channel_id].send(
            embed=embed, username=f"{a.name} · {a.role}"[:80], avatar_url=self._avatar(a),
        )

    async def _private_overwrites(self, guild: discord.Guild, ch):
        """A private back-channel is visible only to you and the bot."""
        if not ch.private:
            return discord.utils.MISSING
        if not self.bot.owner_id:
            log.warning("Channel #%s is private but OWNER_ID is not set, so it is created as a normal channel.", ch.id)
            return discord.utils.MISSING
        try:
            owner = await guild.fetch_member(self.bot.owner_id)
        except discord.NotFound:
            log.warning("OWNER_ID %s is not a member of the server; #%s is created as a normal channel.", self.bot.owner_id, ch.id)
            return discord.utils.MISSING
        allow = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)
        return {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            guild.me: allow,
            owner: allow,
        }

    # --- output -------------------------------------------------------
    def _place(self, channel_id: str):
        """(where the bot itself types and posts, extra arguments for the webhook). A thread uses its channel's webhook."""
        base = base_id(channel_id)
        if base == channel_id:
            return self.channels_by_id[base], {}
        tid = int(channel_id.split(THREAD_SEP, 1)[1])
        return self.bot.get_partial_messageable(tid), {"thread": discord.Object(id=tid)}

    def _avatar(self, a: Agent) -> str:
        return a.avatar or f"https://api.dicebear.com/9.x/{self.scenario.settings.avatar_style}/png?seed={quote(a.id)}"

    async def _show_typing(self, channel_id: str, agent: Agent, on: bool) -> None:
        if on:  # Discord stops showing it when the message arrives, or after 10 s
            await self._place(channel_id)[0].typing()

    async def _say(self, channel_id: str, agent: Agent | None, text: str, waited: float = 0.0) -> int | None:
        text = text[:1990]
        dch, where = self._place(channel_id)
        if agent is None:
            await dch.send(text)
            return None
        allowed = discord.AllowedMentions(everyone=False, roles=False, users=[discord.Object(id=self.bot.owner_id)] if self.bot.owner_id else False)
        if self.bot.owner_id:  # "@Boss" written by an agent becomes a real ping that notifies you
            text = re.sub(rf"@{re.escape(self.scenario.player_name)}\b", f"<@{self.bot.owner_id}>", text, flags=re.I)
        read, typing = self.world.wait_plan(text, waited)  # time spent generating already counts
        if read:
            await asyncio.sleep(read)  # "reading" the chat first
        if typing:
            try:
                await dch.typing()  # then typing, for as long as a person would take (Discord shows it for 10 s)
            except discord.HTTPException:
                log.debug("Could not show typing in %s", channel_id)
            await asyncio.sleep(typing)
        sent = await self.webhooks[base_id(channel_id)].send(
            content=text, username=f"{agent.name} · {agent.role}"[:80], avatar_url=self._avatar(agent),
            allowed_mentions=allowed, wait=True, **where,
        )
        return getattr(sent, "id", None)

    async def _react(self, channel_id: str, ref: int, emoji: str) -> bool:
        try:
            await self._place(channel_id)[0].get_partial_message(ref).add_reaction(emoji)
            return True
        except discord.Forbidden:
            if not self._react_warned:
                self._react_warned = True
                log.warning("The bot may not react with emoji: give it the 'Add Reactions' permission (or set reactions_enabled: false).")
        except discord.HTTPException as e:  # not an emoji Discord knows, or the message is gone
            log.info("Could not react with %s: %s", emoji, e)
        return False

    async def _start_thread(self, channel_id: str, title: str) -> int | None:
        """A meeting starts: open a thread for it."""
        try:
            return (await self.channels_by_id[channel_id].create_thread(name=title[:100], type=discord.ChannelType.public_thread)).id
        except (KeyError, discord.HTTPException) as e:
            log.warning("Could not open a thread in #%s: %s", channel_id, e)
            return None

    async def _send_file(self, channel_id: str, agent: Agent, filename: str, data: bytes):
        _, where = self._place(channel_id)
        await self.webhooks[base_id(channel_id)].send(
            file=discord.File(io.BytesIO(data), filename=filename),
            username=f"{agent.name} · {agent.role}"[:80],
            avatar_url=self._avatar(agent),
            allowed_mentions=discord.AllowedMentions.none(), **where,
        )

    # --- input --------------------------------------------------------
    async def _from_boss(self, message: discord.Message, key: str, thread: discord.Thread | None):
        to, quote = None, ""
        if thread:
            parent, key = self.channels_by_id[key], f"{key}{THREAD_SEP}{thread.id}"
            starter = None
            if self.world.state.last_message_ts(key) is None:  # new: find the message it was opened on (it has the thread's id)
                starter = await self._fetch(parent, thread.id)
            self.world.open_thread(key, thread.name, self._quote(starter) if starter else "")
            to = self._speaker(starter)
        if message.type is discord.MessageType.reply and message.reference and message.reference.message_id:
            ref = message.reference.resolved
            if not isinstance(ref, discord.Message):
                ref = await self._fetch(message.channel, message.reference.message_id)
            if ref:
                to, quote = self._speaker(ref) or to, f"replying to {self._quote(ref)}"
        extra = {"images": pics} if (pics := await self._pictures(message)) else {}
        extra |= {"files": files} if (files := await self._files(message)) else {}
        await self.world.on_boss_message(key, message.content, to=to, quote=quote, ref=message.id, **extra)

    @staticmethod
    async def _pictures(message: discord.Message) -> list[tuple[str, bytes]]:
        out = []
        for f in getattr(message, "attachments", None) or []:
            kind = (f.content_type or "").split(";")[0]
            if kind not in PICTURES or len(out) == 3:
                continue
            if f.size > MAX_PICTURE:
                log.info("The picture %s is too big to look at (%d bytes)", f.filename, f.size)
                continue
            try:
                out.append((kind, await f.read()))
            except discord.HTTPException:
                log.warning("Could not download %s", f.filename)
        return out

    @staticmethod
    async def _files(message: discord.Message) -> list[tuple[str, bytes | None]]:
        """Everything you attached that isn't a picture. None: too big, or it could not be downloaded."""
        out = []
        for f in getattr(message, "attachments", None) or []:
            if (f.content_type or "").split(";")[0] in PICTURES:
                continue
            data = None
            if len(out) < MAX_FILES and f.size <= MAX_FILE:
                try:
                    data = await f.read()
                except discord.HTTPException:
                    log.warning("Could not download %s", f.filename)
            out.append((f.filename, data))
        return out

    @staticmethod
    async def _fetch(channel, message_id: int) -> discord.Message | None:
        try:
            return await channel.fetch_message(message_id)
        except discord.HTTPException:  # deleted, or a thread that was not opened on a message
            return None

    def _speaker(self, m: discord.Message | None) -> str | None:
        """Which character wrote this message? They all post through webhooks as "Name · Role" (the role may have changed since)."""
        if m is None or not m.webhook_id:
            return None
        name = m.author.name.split(" · ")[0]
        return next((p.id for p in [*self.scenario.agents, *self.world.teams.all_staff()] if p.name == name), None) or self.world.meetings.guest_id(name)

    def _quote(self, m: discord.Message) -> str:
        who = m.author.name.split(" · ")[0] if m.webhook_id else "the office" if m.author.bot else "your own message"
        text = " ".join([*m.content.split(), *(f.filename for f in getattr(m, "attachments", None) or [])])
        return f'{who}: "{text[:200]}{"..." if len(text) > 200 else ""}"' if text else who

    async def _poll(self, interaction: discord.Interaction, key: str, question: str, opts: list[str]):
        try:
            note = await self.world.social.poll(key, question, opts)
            if note != "Poll done.":
                await interaction.followup.send(note, ephemeral=True)
        except Exception:
            log.exception("Poll failed")

    async def _ritual_now(self, interaction: discord.Interaction, number: int):
        note = await self.world.rituals.run_now(number)
        if note != "Done.":
            await interaction.followup.send(note, ephemeral=True)

    async def _guarded(self, coro):
        try:
            await coro
        except Exception:
            if not self.gone:  # a deleted company has no database any more
                log.exception("Unhandled error in %s", self.scenario.company)

    async def chatter_loop(self):
        while not self.bot.is_closed():
            # Companies share the daily budget, so with more of them each one goes about its day at a slower pace.
            base = self.scenario.settings.chatter_interval_seconds * len(self.bot.offices)
            await asyncio.sleep(base * random.uniform(0.7, 1.3))
            await self._guarded(self.world.chatter_tick())

    async def meeting_loop(self):
        while not self.bot.is_closed():
            await asyncio.sleep(MEETING_CHECK)
            try:
                self.world.meetings.on_time()
            except Exception:
                log.exception("Could not start a meeting in %s", self.scenario.company)


class CompanyBot(discord.Client):
    """The bot account: one login that runs one or more companies. The channel you are in decides which company you talk to."""

    def __init__(self, companies: list[tuple[Scenario, State]], llm, guild_id: int, owner_id: int | None):
        intents = discord.Intents.default()
        intents.message_content = True  # privileged: enable it in the developer portal
        super().__init__(intents=intents)
        self.guild_id = guild_id
        self.owner_id = owner_id
        self.llm = llm
        self.tree = app_commands.CommandTree(self)
        self.offices = [Office(self, scenario, state, llm) for scenario, state in companies]
        worlds = [o.world for o in self.offices]
        for w in worlds:
            w.sharing = worlds  # one daily budget for all of them
        self.pc = None  # the office PC (engine/web.py), if it is switched on
        self._register_commands()

    # --- startup ------------------------------------------------------
    async def setup_hook(self):
        guild = discord.Object(id=self.guild_id)
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)
        if self.pc:
            await self.pc.start()

    async def close(self):
        if self.pc:
            await self.pc.stop()
        await super().close()

    async def on_ready(self):
        guild = self.get_guild(self.guild_id)
        if guild is None:
            log.error("Bot is not in guild %s. Invite it first.", self.guild_id)
            await self.close()
            return
        if not self.owner_id:
            log.warning("OWNER_ID is not set: ANYONE in this server can command the company, and private channels are visible to everyone.")
        for office in self.offices:
            try:
                await office.open(guild)
            except Exception:  # one company that can't open must not keep the others closed
                log.exception("Could not open %s", office.scenario.company)

    async def add(self, scenario: Scenario, state: State) -> None:
        """A company started from the office PC, while the others are running."""
        office = Office(self, scenario, state, self.llm)
        office.world.sharing = self.offices[0].world.sharing  # one list for all of them
        office.world.sharing.append(office.world)
        office.world.mail.open = self.pc is not None
        self.offices.append(office)
        if (guild := self.get_guild(self.guild_id)) is None:
            raise RuntimeError("the bot is not in your Discord server")
        await office.open(guild)

    async def remove(self, office: Office) -> str:
        """A company deleted from the office PC, while the others keep running. Returns what is left of it in the chat."""
        self.offices.remove(office)
        office.world.sharing.remove(office.world)
        office.gone = True
        office.stop()
        await office.world.stop()
        return await office.clear_out()

    # --- which company? -------------------------------------------------
    def office_at(self, channel_id: int | None) -> Office | None:
        return next((o for o in self.offices if channel_id in o.chan_key_by_discord_id), None)

    def office_for(self, interaction: discord.Interaction) -> Office | None:
        """The company whose channel (or thread, or category) a command was typed in. With one company it works anywhere."""
        ch = getattr(interaction, "channel", None)
        office = self.office_at(interaction.channel_id) or self.office_at(getattr(ch, "parent_id", None))
        if office is None and (category := getattr(ch, "category_id", None)):
            office = next((o for o in self.offices if any(d.category_id == category for d in o.channels_by_id.values())), None)
        return office or (self.offices[0] if len(self.offices) == 1 else None)

    # --- input --------------------------------------------------------
    async def on_message(self, message: discord.Message):
        if message.author.bot or message.webhook_id:
            return
        if message.type not in (discord.MessageType.default, discord.MessageType.reply):
            return  # "started a thread", "pinned a message"...
        thread = message.channel if isinstance(message.channel, discord.Thread) else None
        cid = thread.parent_id if thread else message.channel.id
        office = self.office_at(cid)
        if office is None:
            return
        if self.owner_id and message.author.id != self.owner_id:
            return
        asyncio.create_task(office._guarded(office._from_boss(message, office.chan_key_by_discord_id[cid], thread)))

    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent):
        if payload.user_id == getattr(self.user, "id", None) or (self.owner_id and payload.user_id != self.owner_id):
            return
        emoji = str(payload.emoji) if payload.emoji.is_unicode_emoji() else f":{payload.emoji.name}:"
        any(o.world.reactions.from_boss(payload.message_id, emoji) for o in self.offices)

    # --- slash commands -----------------------------------------------
    def _is_owner(self, interaction: discord.Interaction) -> bool:
        return not self.owner_id or interaction.user.id == self.owner_id

    def _register_commands(self):
        async def here(interaction: discord.Interaction) -> Office | None:
            if (office := self.office_for(interaction)) is None:
                names = ", ".join(o.scenario.company for o in self.offices)
                await interaction.response.send_message(f"Which company? Use this in a channel of one of them: {names}.", ephemeral=True)
            return office

        async def guard(interaction: discord.Interaction) -> Office | None:
            """The company this command is for, or None (and an explanation was sent)."""
            if self._is_owner(interaction):
                return await here(interaction)
            await interaction.response.send_message("Only the boss can do that.", ephemeral=True)
            return None

        @self.tree.command(name="status", description="Company stats")
        async def status(interaction: discord.Interaction):
            if (o := await here(interaction)):
                await send_long(interaction, o.world.status_text(), ephemeral=False)

        async def set_paused(interaction: discord.Interaction, value: bool, everywhere: bool, text: str):
            if everywhere and self._is_owner(interaction):
                for office in self.offices:
                    office.world.set_paused(value)
                await interaction.response.send_message(f"{text} ({', '.join(o.scenario.company for o in self.offices)})")
            elif (o := await guard(interaction)):
                o.world.set_paused(value)
                await interaction.response.send_message(text)

        @self.tree.command(name="pause", description="Freeze this company (it stops all API spending)")
        @app_commands.describe(everywhere="All your companies, not just this one")
        async def pause(interaction: discord.Interaction, everywhere: bool = False):
            await set_paused(interaction, True, everywhere, "⏸️ Company paused. Everyone goes quiet.")

        @self.tree.command(name="resume", description="Unfreeze this company")
        @app_commands.describe(everywhere="All your companies, not just this one")
        async def resume(interaction: discord.Interaction, everywhere: bool = False):
            await set_paused(interaction, False, everywhere, "▶️ Back to work, everyone.")

        @self.tree.command(name="storyline", description="Start a new, freshly invented storyline now")
        async def storyline(interaction: discord.Interaction):
            if (o := await guard(interaction)):
                if (why := o.world.blocked()):
                    await interaction.response.send_message(why, ephemeral=True)
                    return
                await interaction.response.send_message("Something is brewing...", ephemeral=True)
                asyncio.create_task(o._guarded(o.world.start_storyline()))

        async def person_choices(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
            # live list, so people hired after startup show up and people who left disappear
            if (o := self.office_for(interaction)) is None:
                return []
            cur = current.lower()
            return [
                app_commands.Choice(name=f"{a.name} ({a.role})"[:100], value=a.id)
                for a in o.scenario.agents if cur in a.name.lower() or cur in a.id or cur in a.role.lower()
            ][:25]

        async def proposal_choices(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[int]]:
            if (o := self.office_for(interaction)) is None:
                return []
            return [app_commands.Choice(name=f"#{p['id']} {p['summary']}"[:100], value=p["id"]) for p in o.world.state.pending_proposals()][:25]

        @self.tree.command(name="channel", description="Create a channel for the company, or change who is in one")
        @app_commands.describe(name="Channel name (an existing one is changed)", topic="What it is for (needed for a new one)",
                               people="Who joins: names separated by commas, or all (default for a new one)",
                               social="Only for fun and off-topic talk?", remove="Who leaves: names separated by commas",
                               follow="News to keep up with, e.g. 'new and upcoming games' (empty: whatever fits the topic; or none)")
        async def channel(interaction: discord.Interaction, name: str, topic: str = "", people: str = "", social: bool | None = None, remove: str = "",
                          follow: str | None = None):
            if (o := await guard(interaction)):
                await interaction.response.defer(ephemeral=True)  # creating it can take Discord a few seconds
                await interaction.followup.send((await o.world.chans.make(name, topic, people, social, remove, follow=follow))[:1990], ephemeral=True)

        @self.tree.command(name="feeds", description="See or change the news this channel keeps up with")
        @app_commands.describe(add="A website or feed address to follow", find="Look for sources about this, e.g. 'indie games'",
                               remove="Number of the source to stop following")
        async def feeds(interaction: discord.Interaction, add: str = "", find: str = "", remove: int = 0):
            if (o := await guard(interaction)):
                parent = getattr(getattr(interaction, "channel", None), "parent_id", None)
                cid = o.chan_key_by_discord_id.get(interaction.channel_id) or o.chan_key_by_discord_id.get(parent, "")
                await interaction.response.defer(ephemeral=True)  # looking around on the web takes a while
                await interaction.followup.send((await o.world.feeds.change(cid, add, remove, find))[:1990], ephemeral=True, suppress_embeds=True)

        @self.tree.command(name="rituals", description="What happens regularly in the channels: see, add, stop or try one")
        @app_commands.describe(what="Something new for this channel, e.g. 'ask what everyone is playing this weekend'",
                               when="Like 'weekly friday 16:00' or 'monthly monday 12:00' (the first Monday)", title="A short name for it",
                               vote="Let people choose between a few options?", remove="Number of the one to stop", now="Number of the one to do right now")
        async def rituals(interaction: discord.Interaction, what: str = "", when: str = "", title: str = "", vote: bool = False, remove: int = 0, now: int = 0):
            if (o := await guard(interaction)) is None:
                return
            rit = o.world.rituals
            if now:
                await interaction.response.send_message("Here we go...", ephemeral=True)
                asyncio.create_task(o._guarded(o._ritual_now(interaction, now)))
                return
            parent = getattr(getattr(interaction, "channel", None), "parent_id", None)
            cid = o.chan_key_by_discord_id.get(interaction.channel_id) or o.chan_key_by_discord_id.get(parent, "")
            await send_long(interaction, rit.remove(remove) if remove else rit.add(cid, when, title, what, vote) if what or when else rit.text())

        @self.tree.command(name="dm", description="Open a private chat with someone you don't have one with yet")
        @app_commands.autocomplete(person=person_choices)
        async def dm(interaction: discord.Interaction, person: str):
            if (o := await guard(interaction)):
                await interaction.response.defer(ephemeral=True)
                a = o.world.hr.find(person)
                await interaction.followup.send(await o.world.chans.open_dm(a) if a else "I don't know that person.", ephemeral=True)

        @self.tree.command(name="closechannel", description="Stop using a channel you added or a private chat you opened (its history stays)")
        async def closechannel(interaction: discord.Interaction, name: str):
            if (o := await guard(interaction)):
                await interaction.response.send_message(o.world.chans.close(name), ephemeral=True)

        @self.tree.command(name="remember", description="Make someone (or everyone) remember something for good")
        @app_commands.describe(text="What to remember", person="Who (leave empty for the whole company)")
        @app_commands.autocomplete(person=person_choices)
        async def remember(interaction: discord.Interaction, text: str, person: str | None = None):
            if (o := await guard(interaction)):
                await interaction.response.send_message(o.world.remember(text, person or "*"), ephemeral=True)

        @self.tree.command(name="pin", description="Pin a memory so it is never dropped, or unpin it")
        @app_commands.describe(number="The number shown by /memory")
        async def pin(interaction: discord.Interaction, number: int):
            if (o := await guard(interaction)):
                await interaction.response.send_message(o.world.toggle_pin(number), ephemeral=True)

        @self.tree.command(name="forget", description="Remove a memory")
        @app_commands.describe(number="The number shown by /memory")
        async def forget(interaction: discord.Interaction, number: int):
            if (o := await guard(interaction)):
                await interaction.response.send_message(o.world.forget(number), ephemeral=True)

        @self.tree.command(name="memory", description="See what a character remembers")
        @app_commands.describe(agent="Which character", everything="Also what is stored but not in mind right now")
        @app_commands.autocomplete(agent=person_choices)
        async def memory(interaction: discord.Interaction, agent: str, everything: bool = False):
            if (o := await guard(interaction)):
                if o.scenario.agent(agent) is None:
                    await interaction.response.send_message("I don't know that person.", ephemeral=True)
                    return
                await send_long(interaction, o.world.memory_text(agent, everything))

        @self.tree.command(name="tidy", description="Check everyone's memories now instead of after work")
        async def tidy(interaction: discord.Interaction):
            if (o := await guard(interaction)):
                await interaction.response.defer(ephemeral=True)
                await interaction.followup.send(o.world.blocked() or await o.world.upkeep.run(), ephemeral=True)

        @self.tree.command(name="undo", description="Undo a change to someone's memories")
        @app_commands.describe(number="The number shown in the Debug window, under Memories")
        async def undo(interaction: discord.Interaction, number: int):
            if (o := await guard(interaction)):
                await interaction.response.send_message(o.world.upkeep.undo(number), ephemeral=True)

        @self.tree.command(name="team", description="Who works for your supervisors")
        @app_commands.describe(person="A supervisor (leave empty for every team)")
        @app_commands.autocomplete(person=person_choices)
        async def team(interaction: discord.Interaction, person: str | None = None):
            if (o := await guard(interaction)):
                who = o.scenario.agent(person) if person else None
                if person and who is None:
                    await interaction.response.send_message("I don't know that person.", ephemeral=True)
                    return
                await send_long(interaction, o.world.teams.overview(who))

        # --- social layer: relationships, running gags, personal arcs, polls ------------------
        @self.tree.command(name="relationships", description="Who gets along with whom (friction and friendships)")
        async def relationships(interaction: discord.Interaction):
            if (o := await guard(interaction)):
                await send_long(interaction, o.world.social.relations_text())

        @self.tree.command(name="gags", description="The office's running jokes")
        async def gags(interaction: discord.Interaction):
            if (o := await guard(interaction)):
                await send_long(interaction, o.world.social.gags_text())

        @self.tree.command(name="gag", description="Plant a running joke in the office")
        @app_commands.describe(text="The joke, e.g. 'the coffee machine is haunted'")
        async def gag(interaction: discord.Interaction, text: str):
            if (o := await guard(interaction)):
                ok = o.world.social.add_gag(text)
                await interaction.response.send_message("Planted. It may come up now and then." if ok else "That's too short or already a gag.", ephemeral=True)

        @self.tree.command(name="ungag", description="Retire a running joke (see /gags for the numbers)")
        async def ungag(interaction: discord.Interaction, number: int):
            if (o := await guard(interaction)):
                gone = o.world.social.remove_gag(number)
                await interaction.response.send_message(f"Retired: {gone}" if gone else "No gag with that number.", ephemeral=True)

        @self.tree.command(name="arcs", description="What people are going through outside work")
        async def arcs(interaction: discord.Interaction):
            if (o := await guard(interaction)):
                await send_long(interaction, o.world.social.arcs_text())

        @self.tree.command(name="poll", description="Ask the people in this channel to vote, in character")
        @app_commands.describe(question="What to ask", options="2-6 options separated by ; (or commas)")
        async def poll(interaction: discord.Interaction, question: str, options: str):
            if (o := await guard(interaction)) is None:
                return
            key = o.chan_key_by_discord_id.get(interaction.channel_id)
            if key is None:
                await interaction.response.send_message("Use this in one of the company channels.", ephemeral=True)
                return
            opts = o.world.social.parse_options(options)
            await interaction.response.send_message("Calling a vote...", ephemeral=True)
            asyncio.create_task(o._poll(interaction, key, question, opts))

        @self.tree.command(name="arc", description="Start a new personal storyline for someone now")
        @app_commands.describe(person="Who (random if left empty)")
        @app_commands.autocomplete(person=person_choices)
        async def arc(interaction: discord.Interaction, person: str | None = None):
            if (o := await guard(interaction)):
                if (why := o.world.blocked()):
                    await interaction.response.send_message(why, ephemeral=True)
                    return
                who = o.scenario.agent(person) if person else None
                await interaction.response.send_message("Something is going on in someone's life...", ephemeral=True)
                asyncio.create_task(o._guarded(o.world.social.start_arc(who)))

        # --- calendar: visible meetings, hidden promises -------------------------------------------
        @self.tree.command(name="calendar", description="Meetings and appointments (optionally the promises nobody sees)")
        @app_commands.describe(person="Only this person", hidden="Also show the promises people made to get back to someone")
        @app_commands.autocomplete(person=person_choices)
        async def calendar(interaction: discord.Interaction, person: str | None = None, hidden: bool = False):
            if (o := await guard(interaction)):
                await send_long(interaction, o.world.cal.calendar_text(person, hidden))

        @self.tree.command(name="meeting", description="Plan a meeting; it is held in a thread, with you or without you")
        @app_commands.describe(person="Who leads it", when="e.g. now, 15:00-16:00, tomorrow 09:30-10:30, in 20 minutes", title="What it is about",
                               with_person="Second attendee", and_person="Third attendee", agenda="Points to discuss, separated by ;",
                               join="Are you there yourself? (default: yes)")
        @app_commands.autocomplete(person=person_choices, with_person=person_choices, and_person=person_choices)
        async def meeting(interaction: discord.Interaction, person: str, when: str, title: str, with_person: str | None = None,
                          and_person: str | None = None, agenda: str = "", join: bool = True):
            if (o := await guard(interaction)) is None:
                return
            a = o.scenario.agent(person)
            if a is None:
                await interaction.response.send_message("I don't know that person.", ephemeral=True)
                return
            w = o.world
            others = list(dict.fromkeys(i for i in (with_person, and_person) if i and i != a.id and o.scenario.agent(i)))
            points = [" ".join(x.split())[:100] for x in agenda.split(";") if x.strip()][:4]
            held = w.meetings.available and (join or others)  # one person without you has nobody to talk to: they are just away
            entry = w.cal.add_event(a, None, when, title, source="boss", others=others or None,
                                    live={"kind": "meeting", "boss": join, "agenda": points} if held else None)
            clash = w.cal.clash_text(entry) if entry else ""
            if entry and held:
                w.meetings.soon(entry)
            await interaction.response.send_message(
                f"Scheduled: {w.cal.when_text(entry)}." + (" A thread opens when it starts, and you will be called in." if held and join else " They hold it without you; you get the notes." if held else "") + (f"\n{clash}" if clash else "") if entry else "I couldn't read that time (try 15:00-16:00, 'tomorrow 09:30' or 'in 20 minutes'), or it is already booked.",
                ephemeral=True,
            )

        # --- HR: everything consequential becomes a proposal that waits for /approve ------------
        @self.tree.command(name="hr", description="Staff, pay and proposals waiting for your decision")
        async def hr_overview(interaction: discord.Interaction):
            if (o := await guard(interaction)):
                await send_long(interaction, o.world.hr.dashboard_text())

        @self.tree.command(name="tasks", description="What everyone is working on, and what is stuck")
        async def tasks(interaction: discord.Interaction):
            if (o := await guard(interaction)):
                await send_long(interaction, o.world.tasks.text())

        @self.tree.command(name="hire", description="Ask HR to find a candidate (you approve or decline)")
        @app_commands.describe(role="What kind of person, e.g. 'a data analyst who loves spreadsheets'")
        async def hire(interaction: discord.Interaction, role: str):
            if (o := await guard(interaction)):
                await interaction.response.send_message(await o.world.hr.cmd_hire(role), ephemeral=True)

        @self.tree.command(name="teamhire", description="Open a vacancy for people on a supervisor's team")
        @app_commands.describe(supervisor="Whose team", count="How many people (1-10)", role="What kind of people")
        @app_commands.autocomplete(supervisor=person_choices)
        async def teamhire(interaction: discord.Interaction, supervisor: str, count: int, role: str):
            if (o := await guard(interaction)):
                await interaction.response.send_message(await o.world.hr.cmd_teamhire(supervisor, count, role), ephemeral=True)

        @self.tree.command(name="teamcut", description="Propose letting people go from a team (nothing happens until you approve)")
        @app_commands.describe(supervisor="Whose team", who="A number of people, or a team member's name", reason="Why")
        @app_commands.autocomplete(supervisor=person_choices)
        async def teamcut(interaction: discord.Interaction, supervisor: str, who: str, reason: str):
            if (o := await guard(interaction)):
                await interaction.response.send_message(await o.world.hr.cmd_teamcut(supervisor, who, reason), ephemeral=True)

        @self.tree.command(name="vacancies", description="Open vacancies and how many have applied")
        async def vacancies(interaction: discord.Interaction):
            if (o := await guard(interaction)):
                await send_long(interaction, o.world.hr.vac.text())

        @self.tree.command(name="closevacancy", description="Close a vacancy and turn down its applicants")
        @app_commands.describe(vacancy="Vacancy number")
        async def closevacancy(interaction: discord.Interaction, vacancy: int):
            if (o := await guard(interaction)):
                await interaction.response.send_message(o.world.hr.vac.close(vacancy), ephemeral=True)

        @self.tree.command(name="fire", description="Propose letting someone go (nothing happens until you approve)")
        @app_commands.describe(person="Who", reason="Why")
        @app_commands.autocomplete(person=person_choices)
        async def fire(interaction: discord.Interaction, person: str, reason: str):
            if (o := await guard(interaction)):
                await interaction.response.send_message(await o.world.hr.cmd_fire(person, reason), ephemeral=True)

        @self.tree.command(name="review", description="Have HR run a performance review now")
        @app_commands.describe(person="Who")
        @app_commands.autocomplete(person=person_choices)
        async def review(interaction: discord.Interaction, person: str):
            if (o := await guard(interaction)):
                await interaction.response.send_message(await o.world.hr.cmd_review(person), ephemeral=True)

        @self.tree.command(name="promote", description="Propose a promotion")
        @app_commands.describe(person="Who", new_role="New job title", raise_percent="Raise that comes with it (0-50)")
        @app_commands.autocomplete(person=person_choices)
        async def promote(interaction: discord.Interaction, person: str, new_role: str, raise_percent: int = 0):
            if (o := await guard(interaction)):
                await interaction.response.send_message(await o.world.hr.cmd_promote(person, new_role, raise_percent), ephemeral=True)

        @self.tree.command(name="raise", description="Propose a pay raise")
        @app_commands.describe(person="Who", percent="Raise in percent (1-50)")
        @app_commands.autocomplete(person=person_choices)
        async def raise_pay(interaction: discord.Interaction, person: str, percent: int):
            if (o := await guard(interaction)):
                await interaction.response.send_message(await o.world.hr.cmd_raise(person, percent), ephemeral=True)

        @self.tree.command(name="move", description="Propose another supervisor for someone")
        @app_commands.describe(person="Who", supervisor="Who they will report to ('me' for yourself)")
        @app_commands.autocomplete(person=person_choices, supervisor=person_choices)
        async def move(interaction: discord.Interaction, person: str, supervisor: str):
            if (o := await guard(interaction)):
                await interaction.response.send_message(await o.world.hr.cmd_move(person, supervisor), ephemeral=True)

        async def decide(interaction: discord.Interaction, proposal: int | None, approve: bool):
            if (o := await guard(interaction)) is None:
                return
            pid, err = o.world.hr.resolve_pending(proposal)
            await send_long(interaction, err if pid is None else o.world.hr.decide(pid, approve))

        @self.tree.command(name="approve", description="Approve a proposal from HR")
        @app_commands.describe(proposal="Which one (optional if only one is waiting)")
        @app_commands.autocomplete(proposal=proposal_choices)
        async def approve(interaction: discord.Interaction, proposal: int | None = None):
            await decide(interaction, proposal, True)

        @self.tree.command(name="decline", description="Decline a proposal from HR")
        @app_commands.describe(proposal="Which one (optional if only one is waiting)")
        @app_commands.autocomplete(proposal=proposal_choices)
        async def decline(interaction: discord.Interaction, proposal: int | None = None):
            await decide(interaction, proposal, False)

        @self.tree.command(name="event", description="Trigger a random company event now")
        async def event(interaction: discord.Interaction):
            if (o := await guard(interaction)):
                if (why := o.world.blocked()):
                    await interaction.response.send_message(why, ephemeral=True)
                    return
                await interaction.response.send_message("Something's happening...", ephemeral=True)
                asyncio.create_task(o._guarded(o.world.fire_event()))
