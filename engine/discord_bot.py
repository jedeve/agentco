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
from discord import app_commands

from .scenario import Agent, Scenario
from .state import State
from .world import World

log = logging.getLogger("agentco.discord")


class CompanyBot(discord.Client):
    def __init__(self, scenario: Scenario, state: State, llm, guild_id: int, owner_id: int | None):
        intents = discord.Intents.default()
        intents.message_content = True  # privileged: enable it in the developer portal
        super().__init__(intents=intents)
        self.scenario = scenario
        self.guild_id = guild_id
        self.owner_id = owner_id
        self.tree = app_commands.CommandTree(self)
        self.world = World(scenario, state, llm, self._say, send_file=self._send_file, roster_changed=self._on_roster_change)
        self.channels_by_id: dict[str, discord.TextChannel] = {}
        self.chan_key_by_discord_id: dict[int, str] = {}
        self.webhooks: dict[str, discord.Webhook] = {}
        self._chatter_task: asyncio.Task | None = None
        self._register_commands()

    # --- startup ------------------------------------------------------
    async def setup_hook(self):
        guild = discord.Object(id=self.guild_id)
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)

    async def on_ready(self):
        guild = self.get_guild(self.guild_id)
        if guild is None:
            log.error("Bot is not in guild %s. Invite it first.", self.guild_id)
            await self.close()
            return
        await self._ensure_channels(guild)
        if self._chatter_task is None:
            self._chatter_task = asyncio.create_task(self._chatter_loop())
        log.info("%s is open for business in %s", self.scenario.company, guild.name)

    async def _on_roster_change(self):
        """Someone was hired: open their private channel (existing channels are left alone)."""
        guild = self.get_guild(self.guild_id)
        if guild is not None:
            await self._ensure_channels(guild)

    async def _ensure_channels(self, guild: discord.Guild):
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
            self.channels_by_id[ch.id] = dch
            self.chan_key_by_discord_id[dch.id] = ch.id
            hooks = await dch.webhooks()
            hook = next((h for h in hooks if h.user and h.user.id == self.user.id), None)
            self.webhooks[ch.id] = hook or await dch.create_webhook(name=self.scenario.company[:80])
            agent = self.scenario.agent(ch.agent) if ch.agent else None
            if agent and is_new:  # Discord has no channel icons, so open the DM with a profile card
                await self._intro_card(ch.id, agent)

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
        if not self.owner_id:
            log.warning("Channel #%s is private but OWNER_ID is not set, so it is created as a normal channel.", ch.id)
            return discord.utils.MISSING
        try:
            owner = await guild.fetch_member(self.owner_id)
        except discord.NotFound:
            log.warning("OWNER_ID %s is not a member of the server; #%s is created as a normal channel.", self.owner_id, ch.id)
            return discord.utils.MISSING
        allow = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)
        return {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            guild.me: allow,
            owner: allow,
        }

    # --- output -------------------------------------------------------
    def _avatar(self, a: Agent) -> str:
        return a.avatar or f"https://api.dicebear.com/9.x/{self.scenario.settings.avatar_style}/png?seed={quote(a.id)}"

    async def _say(self, channel_id: str, agent: Agent | None, text: str, waited: float = 0.0):
        text = text[:1990]
        dch = self.channels_by_id[channel_id]
        if agent is None:
            await dch.send(text)
            return
        allowed = discord.AllowedMentions(everyone=False, roles=False, users=[discord.Object(id=self.owner_id)] if self.owner_id else False)
        if self.owner_id:  # "@Boss" written by an agent becomes a real ping that notifies you
            text = re.sub(rf"@{re.escape(self.scenario.player_name)}\b", f"<@{self.owner_id}>", text, flags=re.I)
        read, typing = self.world.wait_plan(text, waited)  # time spent generating already counts
        if read:
            await asyncio.sleep(read)  # "reading" the chat first
        if typing:
            async with dch.typing():  # then typing, for as long as a person would take
                await asyncio.sleep(typing)
        await self.webhooks[channel_id].send(
            content=text, username=f"{agent.name} · {agent.role}"[:80], avatar_url=self._avatar(agent),
            allowed_mentions=allowed,
        )

    async def _send_file(self, channel_id: str, agent: Agent, filename: str, data: bytes):
        await self.webhooks[channel_id].send(
            file=discord.File(io.BytesIO(data), filename=filename),
            username=f"{agent.name} · {agent.role}"[:80],
            avatar_url=self._avatar(agent),
            allowed_mentions=discord.AllowedMentions.none(),
        )

    # --- input --------------------------------------------------------
    async def on_message(self, message: discord.Message):
        if message.author.bot or message.webhook_id:
            return
        key = self.chan_key_by_discord_id.get(message.channel.id)
        if key is None:
            return
        if self.owner_id and message.author.id != self.owner_id:
            return
        asyncio.create_task(self._guarded(self.world.on_boss_message(key, message.content)))

    async def _poll(self, interaction: discord.Interaction, key: str, question: str, opts: list[str]):
        try:
            note = await self.world.social.poll(key, question, opts)
            if note != "Poll done.":
                await interaction.followup.send(note, ephemeral=True)
        except Exception:
            log.exception("Poll failed")

    async def _guarded(self, coro):
        try:
            await coro
        except Exception:
            log.exception("Unhandled error in simulation task")

    async def _chatter_loop(self):
        base = self.scenario.settings.chatter_interval_seconds
        while not self.is_closed():
            await asyncio.sleep(base * random.uniform(0.7, 1.3))
            await self._guarded(self.world.chatter_tick())

    # --- slash commands -----------------------------------------------
    def _is_owner(self, interaction: discord.Interaction) -> bool:
        return not self.owner_id or interaction.user.id == self.owner_id

    def _register_commands(self):
        w = self.world

        async def guard(interaction: discord.Interaction) -> bool:
            if self._is_owner(interaction):
                return True
            await interaction.response.send_message("Only the boss can do that.", ephemeral=True)
            return False

        @self.tree.command(name="status", description="Company stats")
        async def status(interaction: discord.Interaction):
            await interaction.response.send_message(w.status_text())

        @self.tree.command(name="pause", description="Freeze the company (stops all API spending)")
        async def pause(interaction: discord.Interaction):
            if await guard(interaction):
                w.set_paused(True)
                await interaction.response.send_message("⏸️ Company paused. Everyone goes quiet.")

        @self.tree.command(name="resume", description="Unfreeze the company")
        async def resume(interaction: discord.Interaction):
            if await guard(interaction):
                w.set_paused(False)
                await interaction.response.send_message("▶️ Back to work, everyone.")

        @self.tree.command(name="storyline", description="Start a new, freshly invented storyline now")
        async def storyline(interaction: discord.Interaction):
            if await guard(interaction):
                await interaction.response.send_message("Something is brewing...", ephemeral=True)
                asyncio.create_task(self._guarded(w.start_storyline()))

        async def person_choices(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
            # live list, so people hired after startup show up and people who left disappear
            cur = current.lower()
            return [
                app_commands.Choice(name=f"{a.name} ({a.role})"[:100], value=a.id)
                for a in self.scenario.agents if cur in a.name.lower() or cur in a.id or cur in a.role.lower()
            ][:25]

        async def proposal_choices(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[int]]:
            return [app_commands.Choice(name=f"#{p['id']} {p['summary']}"[:100], value=p["id"]) for p in w.state.pending_proposals()][:25]

        @self.tree.command(name="memory", description="See what a character remembers")
        @app_commands.describe(agent="Which character")
        @app_commands.autocomplete(agent=person_choices)
        async def memory(interaction: discord.Interaction, agent: str):
            if await guard(interaction):
                if self.scenario.agent(agent) is None:
                    await interaction.response.send_message("I don't know that person.", ephemeral=True)
                    return
                await interaction.response.send_message(w.memory_text(agent), ephemeral=True)

        @self.tree.command(name="team", description="Who works for your supervisors")
        @app_commands.describe(person="A supervisor (leave empty for every team)")
        @app_commands.autocomplete(person=person_choices)
        async def team(interaction: discord.Interaction, person: str | None = None):
            if await guard(interaction):
                who = self.scenario.agent(person) if person else None
                if person and who is None:
                    await interaction.response.send_message("I don't know that person.", ephemeral=True)
                    return
                await interaction.response.send_message(w.teams.overview(who)[:1990], ephemeral=True)

        # --- social layer: relationships, running gags, personal arcs, polls ------------------
        soc = w.social

        @self.tree.command(name="relationships", description="Who gets along with whom (friction and friendships)")
        async def relationships(interaction: discord.Interaction):
            if await guard(interaction):
                await interaction.response.send_message(soc.relations_text(), ephemeral=True)

        @self.tree.command(name="gags", description="The office's running jokes")
        async def gags(interaction: discord.Interaction):
            if await guard(interaction):
                await interaction.response.send_message(soc.gags_text(), ephemeral=True)

        @self.tree.command(name="gag", description="Plant a running joke in the office")
        @app_commands.describe(text="The joke, e.g. 'the coffee machine is haunted'")
        async def gag(interaction: discord.Interaction, text: str):
            if await guard(interaction):
                ok = soc.add_gag(text)
                await interaction.response.send_message("Planted. It may come up now and then." if ok else "That's too short or already a gag.", ephemeral=True)

        @self.tree.command(name="ungag", description="Retire a running joke (see /gags for the numbers)")
        async def ungag(interaction: discord.Interaction, number: int):
            if await guard(interaction):
                gone = soc.remove_gag(number)
                await interaction.response.send_message(f"Retired: {gone}" if gone else "No gag with that number.", ephemeral=True)

        @self.tree.command(name="arcs", description="What people are going through outside work")
        async def arcs(interaction: discord.Interaction):
            if await guard(interaction):
                await interaction.response.send_message(soc.arcs_text(), ephemeral=True)

        @self.tree.command(name="poll", description="Ask the people in this channel to vote, in character")
        @app_commands.describe(question="What to ask", options="2-6 options separated by ; (or commas)")
        async def poll(interaction: discord.Interaction, question: str, options: str):
            if not await guard(interaction):
                return
            key = self.chan_key_by_discord_id.get(interaction.channel_id)
            if key is None:
                await interaction.response.send_message("Use this in one of the company channels.", ephemeral=True)
                return
            opts = soc.parse_options(options)
            await interaction.response.send_message("Calling a vote...", ephemeral=True)
            asyncio.create_task(self._poll(interaction, key, question, opts))

        @self.tree.command(name="arc", description="Start a new personal storyline for someone now")
        @app_commands.describe(person="Who (random if left empty)")
        @app_commands.autocomplete(person=person_choices)
        async def arc(interaction: discord.Interaction, person: str | None = None):
            if await guard(interaction):
                who = self.scenario.agent(person) if person else None
                await interaction.response.send_message("Something is going on in someone's life...", ephemeral=True)
                asyncio.create_task(self._guarded(soc.start_arc(who)))

        # --- calendar: visible meetings, hidden promises -------------------------------------------
        cal = w.cal

        @self.tree.command(name="calendar", description="Meetings and appointments (optionally the promises nobody sees)")
        @app_commands.describe(person="Only this person", hidden="Also show the promises people made to get back to someone")
        @app_commands.autocomplete(person=person_choices)
        async def calendar(interaction: discord.Interaction, person: str | None = None, hidden: bool = False):
            if await guard(interaction):
                await interaction.response.send_message(cal.calendar_text(person, hidden), ephemeral=True)

        @self.tree.command(name="meeting", description="Put a meeting in someone's calendar")
        @app_commands.describe(person="Who", when="e.g. 15:00-16:00, tomorrow 09:30-10:30, in 20 minutes", title="What it is",
                               with_person="Optional second attendee")
        @app_commands.autocomplete(person=person_choices, with_person=person_choices)
        async def meeting(interaction: discord.Interaction, person: str, when: str, title: str, with_person: str | None = None):
            if not await guard(interaction):
                return
            a = self.scenario.agent(person)
            other = self.scenario.agent(with_person) if with_person else None
            if a is None:
                await interaction.response.send_message("I don't know that person.", ephemeral=True)
                return
            entry = cal.add_event(a, None, when, title + (f" @{other.handle}" if other else ""), source="boss")
            await interaction.response.send_message(
                "Scheduled." if entry else "I couldn't read that time (try 15:00-16:00, 'tomorrow 09:30' or 'in 20 minutes'), or it is already booked.",
                ephemeral=True,
            )

        # --- HR: everything consequential becomes a proposal that waits for /approve ------------
        hr = w.hr

        @self.tree.command(name="hr", description="Staff, pay and proposals waiting for your decision")
        async def hr_overview(interaction: discord.Interaction):
            if await guard(interaction):
                await interaction.response.send_message(hr.dashboard_text(), ephemeral=True)

        @self.tree.command(name="hire", description="Ask HR to find a candidate (you approve or decline)")
        @app_commands.describe(role="What kind of person, e.g. 'a data analyst who loves spreadsheets'")
        async def hire(interaction: discord.Interaction, role: str):
            if await guard(interaction):
                await interaction.response.send_message(await hr.cmd_hire(role), ephemeral=True)

        @self.tree.command(name="teamhire", description="Open a vacancy for people on a supervisor's team")
        @app_commands.describe(supervisor="Whose team", count="How many people (1-10)", role="What kind of people")
        @app_commands.autocomplete(supervisor=person_choices)
        async def teamhire(interaction: discord.Interaction, supervisor: str, count: int, role: str):
            if await guard(interaction):
                await interaction.response.send_message(await hr.cmd_teamhire(supervisor, count, role), ephemeral=True)

        @self.tree.command(name="teamcut", description="Propose letting people go from a team (nothing happens until you approve)")
        @app_commands.describe(supervisor="Whose team", who="A number of people, or a team member's name", reason="Why")
        @app_commands.autocomplete(supervisor=person_choices)
        async def teamcut(interaction: discord.Interaction, supervisor: str, who: str, reason: str):
            if await guard(interaction):
                await interaction.response.send_message(await hr.cmd_teamcut(supervisor, who, reason), ephemeral=True)

        @self.tree.command(name="vacancies", description="Open vacancies and how many have applied")
        async def vacancies(interaction: discord.Interaction):
            if await guard(interaction):
                await interaction.response.send_message(hr.vac.text(), ephemeral=True)

        @self.tree.command(name="closevacancy", description="Close a vacancy and turn down its applicants")
        @app_commands.describe(vacancy="Vacancy number")
        async def closevacancy(interaction: discord.Interaction, vacancy: int):
            if await guard(interaction):
                await interaction.response.send_message(hr.vac.close(vacancy), ephemeral=True)

        @self.tree.command(name="fire", description="Propose letting someone go (nothing happens until you approve)")
        @app_commands.describe(person="Who", reason="Why")
        @app_commands.autocomplete(person=person_choices)
        async def fire(interaction: discord.Interaction, person: str, reason: str):
            if await guard(interaction):
                await interaction.response.send_message(await hr.cmd_fire(person, reason), ephemeral=True)

        @self.tree.command(name="review", description="Have HR run a performance review now")
        @app_commands.describe(person="Who")
        @app_commands.autocomplete(person=person_choices)
        async def review(interaction: discord.Interaction, person: str):
            if await guard(interaction):
                await interaction.response.send_message(await hr.cmd_review(person), ephemeral=True)

        @self.tree.command(name="promote", description="Propose a promotion")
        @app_commands.describe(person="Who", new_role="New job title", raise_percent="Raise that comes with it (0-50)")
        @app_commands.autocomplete(person=person_choices)
        async def promote(interaction: discord.Interaction, person: str, new_role: str, raise_percent: int = 0):
            if await guard(interaction):
                await interaction.response.send_message(await hr.cmd_promote(person, new_role, raise_percent), ephemeral=True)

        @self.tree.command(name="raise", description="Propose a pay raise")
        @app_commands.describe(person="Who", percent="Raise in percent (1-50)")
        @app_commands.autocomplete(person=person_choices)
        async def raise_pay(interaction: discord.Interaction, person: str, percent: int):
            if await guard(interaction):
                await interaction.response.send_message(await hr.cmd_raise(person, percent), ephemeral=True)

        async def decide(interaction: discord.Interaction, proposal: int | None, approve: bool):
            if not await guard(interaction):
                return
            pid, err = hr.resolve_pending(proposal)
            await interaction.response.send_message(err if pid is None else hr.decide(pid, approve), ephemeral=True)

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
            if await guard(interaction):
                await interaction.response.send_message("Something's happening...", ephemeral=True)
                asyncio.create_task(self._guarded(w.fire_event()))
