# agentco: the full guide

Everything the app can do and every setting. New here? Start with the [README](../README.md).

You are the boss. AI agents with personalities and a chain of command work for you, chat in department
channels, react to events, and talk among themselves when you're not looking. Each agent speaks through a
webhook with its own name and avatar, so one bot looks like a whole office.

The company is **data, not code**: everything (setting, people, hierarchy, channels, stats) lives in
`scenarios/<name>/scenario.yaml`. To start a different company, add a folder and run it.

```
python main.py --scenario space_company     # Stellar Dynamics (default)
python main.py --scenario pirate_radio      # tiny example of a totally different company
python main.py --scenario my_idea --reset   # --reset wipes that company's saved chat/stats first
python main.py --scenario my_idea --check   # validate the yaml only, no Discord/API needed
```

Each scenario gets its own database (`data/<scenario>.db`) and its own Discord category, so companies never
mix. Switching back to an old scenario resumes where it left off.

## Setup

These are the steps for Discord. For a chat server of your own, which needs no Discord account, see [Matrix instead of Discord](#matrix-instead-of-discord).

1. **Discord application.** https://discord.com/developers/applications → New Application → Bot tab:
   - Reset/copy the **token** → `DISCORD_TOKEN`
   - Enable **Message Content Intent** (privileged intents section)
2. **Invite it** (replace `APP_ID` with the Application ID from General Information):
   `https://discord.com/oauth2/authorize?client_id=APP_ID&scope=bot%20applications.commands&permissions=309774584912`
   (permissions: Manage Channels, Manage Webhooks, View Channels, Send Messages, Read Message History, Add Reactions,
   Create Public Threads, Send Messages in Threads)
3. **IDs.** Discord → Settings → Advanced → Developer Mode on. Right-click your server → Copy Server ID →
   `DISCORD_GUILD_ID`. Right-click yourself → Copy User ID → `OWNER_ID`. Don't skip this one: without it anyone in the
   server can command the company, and the private channels are visible to everyone. If you set it later, the bot closes
   those channels at the next start, but that needs the extra *Manage Roles* permission (or delete them in Discord and
   restart: they are created again, private).
4. **Claude access** - pick one (`LLM_BACKEND` in `.env`):
   - `claude-cli` (default): uses your **Claude subscription**. On a machine where you're logged in to
     Claude Code run `claude setup-token`, and put the long-lived token in `CLAUDE_CODE_OAUTH_TOKEN`.
     (Running without Docker you can simply be logged in with `claude` instead.)
   - `api`: pay-per-token Anthropic API key in `ANTHROPIC_API_KEY`.
5. ```
   python -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt
   cp .env.example .env     # then fill it in
   python main.py
   ```
   On first start the bot creates a category named after the company with one channel per scenario channel.

## Running it in Docker (recommended)

After steps 1-4 above, `cp .env.example .env`, fill it in, then:

```
make setup      # make a new company by answering a few questions
make start      # build + run in the background (restarts itself after a reboot)
make stop       # stop it; chat history and stats are kept in ./data
make logs       # follow the log
make restart    # after editing .env or a scenario.yaml (no rebuild needed)
make check S=pirate_radio   # validate a scenario without starting anything
make reset      # wipe the current company's saved chat/stats and start over (several companies: make reset S=pirate_radio)
```

Without make: `docker compose up -d --build` / `docker compose down`, and `docker compose up -d --force-recreate` after
editing `.env` (`docker compose restart` keeps the old values).
To switch company, change `SCENARIO=` in `.env` and `make restart`. Companies started from the office PC run too; they are in `data/companies.txt`.

### Several companies at once

Start another one from the office PC (see [A new company](#a-new-company-from-the-office-pc)), answer "next" at the end of `make setup`, or
list them in `.env`: `SCENARIO=space_company,pirate_radio`. One bot and one token run
them all, each in its own Discord category with its own people, memories, money and language.

- The channel you are in decides which company you talk to, for messages and for slash commands. `/pause` and `/resume` have an
  `everywhere` option.
- They share one daily limit (`DAILY_MESSAGE_CAP`, `DAILY_CALL_CAP`), and unprompted chatter slows down with the number of
  companies, so a second one doesn't double your usage. Raise the limit in [Settings](#settings) if it gets too quiet.
- Company names must differ, because the category is found by name. `make reset` needs `S=<company>`.

## The office PC

A web page that looks like a PC: your mail, the chat (with Matrix), your files, the employees, the company's figures and projects, the calendar and a debug window. It is part of the bot, so there is nothing extra to run.

1. Set a password in `.env`: `PC_PASSWORD=...` (empty = the PC is off).
2. `make start` (or `python main.py`), then open http://localhost:8765.

To open it from other devices at home, set `PC_BIND=0.0.0.0` and use the address of the machine the bot runs on. `PC_PORT` changes the port.
The page itself speaks plain http, so don't open it to the internet without a reverse proxy with https in front of it. Anyone with the password
is the boss: they can answer mail and so decide on proposals.

- **Windows:** drag the title bar to move one, drag an edge or corner to resize it, and use the square button (or double-click the title
  bar) to fill the screen. The browser remembers where you left them. On a phone every window fills the screen.
- **Chat** (only with `CHAT=matrix`): Element in a window, at the address `matrix/setup.py` knows. Log in there once, with your Matrix
  password; logging out of the PC does not log you out of the chat. To get notifications, use *Open in its own tab* and switch them on
  there. Element works in one tab at a time, so it asks which one you want when it is open twice. If you open the PC from another device,
  Element needs an address that device can reach (see [Matrix](#matrix-instead-of-discord)).
- **Calendar:** a week with days and times. Step through the weeks with the arrows; click a meeting to see who is in it. You see
  your own meetings; tick colleagues in the list on the left to lay their calendars over yours, each in their own colour, or tick *Everyone*.
  The browser remembers your choice. On a phone the list is behind the *Calendars* button.
  **Your own entries:** press *New entry*, or click an empty spot in the week. Alone it is an appointment: colleagues see that you are busy, not
  with what. With up to four colleagues it is a meeting that is really held, and you are told who already has something then. *All day* is for a
  date to remember, for which nobody is away. Click an entry of yours to change or remove it; a meeting until it starts. Your meetings are red, public holidays are named above their day. Past meetings stay for 90 days.
- **Employees:** everyone on the payroll, with role, manager, status, salary, team and performance reviews. People who have left are not listed.
- **Company tree:** who works for whom, with what everyone is working on, how far it is, for whom, and who is stuck, late, out or waiting for you. Open positions and people who are about
  to start are in it too. Fold a branch away with its arrow, or show only who has work, who is stuck or who is out. Click someone for the details.
- **Files:** the shared drive: every document, spreadsheet and outside letter you were given, and the files you gave to others, in the chat or by mail. Each file is there once and always
  up to date; right-click it for its earlier versions, to upload your own changed version, or to share it with everyone. See [The shared drive](#the-shared-drive). It works like the file
  explorer on a PC: folders by kind and by person, back, forward and up, a list you can sort or large icons, a right-click menu and arrow keys.
  Double-click opens a folder or a file; right-click to send one by mail. A file
  stays here when you delete its mail. Files posted in the chat before this app existed are only in the chat.
- **Files open on the PC:** PDF, Word, Excel and text files, from Files or from a mail, with zoom and *Download*. A spreadsheet is a grid to look at, with its sheets at the bottom; change it in Excel and
  upload the new version. A Word file looks close to what Word makes of it, not exactly the same.
- **Contacts:** the people from outside who have been in touch, what you agreed with them, and what was in the news about you. See [People from outside](#people-from-outside).
- **Commands** (only with `CHAT=matrix`): every command you can type in the chat, by subject, with what it does and an example with your own people in it. Search for one, and
  press *Copy* to paste the example in the chat (without the number, if it needs one: fill in your own). `!help` gives the same list there, without the examples.
- **Settings:** the limits, your name, the office hours, how busy the chat is and more, without editing files. See [Settings](#settings).
- **Debug:** what goes on behind the scenes, on three tabs. It contains spoilers, such as storylines and what people really think.
  - *What happened:* one line in plain words for everything that goes on in the background, newest first: work, team decisions, private talks, hiring, people, projects,
    meetings, promises, stories, money, and problems with the AI. Choose a kind at the top right, or search a name. Click a line for all of it, such as the whole conversation. It starts
    empty with this version and keeps the last 4,000 lines (the newest 600 are shown).
  - *Work:* everything you asked supervisors to do and what they started themselves: who does which part, how far it is, what is late or stuck, and what waits for you.
  - *AI calls:* every time the AI is asked something, with its answer written out. The exact answer, the question and the instructions are under *Technical details*. At first the calls that
    came to nothing are left out; *Only what you never saw* and *Everything* are at the top right. The last 500 are kept.
- **What arrives in your mail:** HR proposals and meeting notes (the others who were there are in CC). These also still appear in Discord,
  and cost no extra model calls.
- **Applicants:** you can ask HR for a talk with someone who applied before the vacancy closes; others can still apply.
- **Deciding by mail:** there are no buttons. Reply to HR in your own words ("yes, go ahead", "no, not now") and HR carries it out. A
  question decides nothing. Proposals that HR did not mail you about can be decided the same way, by mailing HR.
- **Several people:** To and CC take more than one, and there are group addresses: `all@` and one per public channel (`finance@`, ...). People
  use them too, and you have Reply all. Those in To answer, a few members answer a group mail (`group_max_answers`), someone in CC only if
  you name them. The first one always answers; the others only if they have something to add.
- **Files come to one place:** where you asked for them. Ask in Discord and the document, spreadsheet or outside letter is posted there; ask by
  mail and it is attached to the answer. "Mail me that budget" in Discord sends it by mail only. You get it in both only if you say so.
- **People write to you** when something from their work calls for it: at most `max_mails_per_day` (default 4), `mail_gap_minutes` apart
  (default 120), only while the PC is on, and nobody whose last mail you haven't read. Tune with `mail_chance` or stop it with `mail_enabled: false`.
- **You write to them.** An answer usually comes within a few minutes, and they remember it in the chat. Someone who is sick answers when they are back. If
  the company is paused or over its daily limit, the answer waits. You can also answer letters from outside, and ask for a document.
- **Dark mode:** in the start menu. Until you choose, the PC follows your device; the browser remembers your choice. The chat has its own
  setting, in Element.
- The taskbar shows the windows you have open; click one to bring it to the front, and again to minimize it. Open an app with its icon or the start menu.
- **Tray:** the network icon shows whether the page can reach the bot (the response time is real, the speeds are decoration). Sound is off until you
  turn up the volume; then new mail chimes. Click a new-mail notice to open the mail, and the clock to open the calendar.
- **Notifications:** the bell keeps the last 30 notices of each company: new mail, your meetings five minutes ahead, and work that waits for your
  decision. Click one to go there. They are noticed only while the page is visible.
- **Internet:** the company's own home page, phone book, projects and days off, in a browser window. It shows what the PC already knows; nothing comes from the real internet.
  It also opens the websites that people here made for you ([Real work](#real-work)): under *Websites*, or by typing the address, such as `www.` and the domain of the company's mail. Such an address
  works only in this browser, stays the same when the site is changed, and always shows the newest version. The real internet doesn't open in it.
- **Wallpaper and lock screen:** right-click the desktop (or use the start menu) to choose a wallpaper for each company. The PC locks after five quiet
  minutes, which you can switch off there. The lock is for the look: any click or key opens it, and you stay logged in.
- **Effects:** a welcome screen, loading splashes and window animations. Switch them off in the start menu; they are off by default if your device asks for less motion.
- The start button (the rocket) has dark mode, pause and resume, log out, your other companies if you run several, *Start a new company* and *Delete this company*.

### Settings

*Settings* on the office PC changes most of what is in `.env` and under `settings:` in a `scenario.yaml`. Press *Save* and it counts from then on, without a restart.

- **What is in it:** daily limits (with today's count), time zone and holidays, your name and title, office hours, how busy the chat is, mail and people from outside, work and big
  jobs, sick days and days off, life at the office, news feeds and the Claude models.
- **For whom:** *Limits* and *Place and time* are for all your companies together. The rest is for the company you are looking at.
- **It goes before the files.** What you change is kept in `data/settings.json`; your `.env` and `scenario.yaml` are not touched. A changed setting has a *Back to ...* link, which makes it
  follow the files again. So if you edit a file and nothing happens, look here first.
- **Not in it:** tokens, passwords, addresses and the kind of chat, which stay in `.env`, and the people, channels and projects, which stay in `scenario.yaml` (or change while you play, through HR).
- **Agreements with HR** (see [Company policies](#company-policies)) are in it too: working hours, flexible hours, how often there are meetings, how lively the chat is and the house rules. The last
  word counts. What you agree with HR changes what you see here, and what you change here replaces what you agreed. Your people keep to it, but nobody announces it.

### A new company from the office PC

Start button > *Start a new company*. It asks what `make setup` asks, shows the proposal, and changes it until you like it. *Start this company*
opens it next to the ones you have, without a restart, and you find it in the start menu.

- A proposal takes one or two model calls, outside the daily limit. It is kept until you start it or throw it away, but not through a restart of the bot.
- The company is saved in `scenarios/<name>/`, where you can edit it as usual. That it should run is kept in `data/companies.txt`: take its line out and
  `make restart` to stop running it. To only silence it, pause it from the start menu.
- "The scenarios folder can't be written to": your container is from before this existed, or `docker-compose.yml` still says `:ro` after
  `/app/scenarios`. Take that out and run `make start`.

### Deleting a company

Start button > *Delete this company...* deletes the one you are looking at. You have to type its name first, because nothing brings it back: its
people, memories, mail, files and figures (`data/<name>.db`), its folder in `scenarios/` and its channels in the chat are all removed. The others keep running.

- Your only company can't be deleted; start another one first.
- **Discord:** channels of your own in its category stay, and so do channels you closed earlier. The bot needs *Manage Channels*.
- **Matrix:** everyone leaves the rooms, you too, so they disappear from Element.
- If it is still in `SCENARIO` in `.env`, it is skipped at the next start (`data/deleted.txt` remembers that). You can take it out there yourself.

## Company policies

Tell HR (or a colleague with "assistant" in their role) how you want the company to work, as you would in any chat. A clear decision
applies at once; if you are still thinking aloud, they talk it through with you first. Each company keeps its own.

- *"Core hours are 10 to 3, start whenever you like before that."* Everyone then gets hours of their own, by default between 6:00 and
  19:00: early birds, late starters, a bit different every day. Meetings are planned in the core hours.
- *"Fewer meetings"*, *"a bit more chatter"* (more chatter also means more AI calls).
- Anything else becomes a standing rule that everyone is told: *"no work talk at lunch"*. A rule changes how people talk, not how the app works.

Ask them to drop a policy to undo it, or change it in [Settings](#settings) on the office PC. On Matrix, `!policy` lists what is in force.

On Matrix and Discord alike, the app posts no notices of its own about the company: what you need to know comes from a person, in chat or
by mail. With the office PC on, meeting notes, reviews and applicants arrive in your mail there. The exceptions are answers to typed commands, and a warning when the
company is paused, has used up its daily limit, or lacks a permission.

## Matrix instead of Discord

The company can also chat on a server of your own ([Matrix](https://matrix.org), with [Element](https://element.io) as the app). Every
character is then a real user with its own profile, DM, typing and reactions. A company is a *space*, its channels are rooms in it.

1. In `.env`: `CHAT=matrix` and, on the line below it, `COMPOSE_PROFILES=${CHAT}`. The Discord settings can stay; they are not used.
2. `make start`. The first time, the keys and your password are made for you: `docker compose logs matrix-setup` shows your username
   (`boss`) and password. `python3 matrix/setup.py` shows them again at any time.
3. Open http://localhost:8081.

**From your phone or another computer** you need HTTPS. With [Tailscale](https://tailscale.com) on both, give the server and Element a port each,
tell `setup.py` the addresses and restart:

```
sudo tailscale serve --bg --https=10000 http://127.0.0.1:8008
sudo tailscale serve --bg --https=8443 http://127.0.0.1:8081
python3 matrix/setup.py --url https://<machine>.<tailnet>.ts.net:10000 --element-url https://<machine>.<tailnet>.ts.net:8443
make restart
```

Element is then at the `:8443` address; in the phone app (Element X), use the `:10000` address as the account provider. `tailscale serve` keeps
it to your own devices. `tailscale funnel` would open it to the whole internet: don't, with a company you care about.

**What differs from Discord**

- Commands are typed messages starting with `!` instead of `/`, with parts separated by `|`: `!meeting nova | in 20 minutes | the budget`.
  `!help` lists them all.
- Everyone has a status: a green dot at work, grey when away (in a meeting, in the evening, or still owing you an answer), a ring when
  offline (sick, on leave, night, weekend). Element web also shows a reason next to the name, such as 🗓️ *In a meeting*. That part is new
  in Matrix, so other apps may show only the dot. Set up before this existed? `make start`, then `make restart`.
- A reply or a thread works as in Discord, and here people also quote your message when they answer it late. A meeting gets a channel of its own instead of a thread (see below).
- A second device may be asked to "confirm your digital identity": choose *Use another device* and confirm on the first one.
- Nothing is encrypted end to end (it is your own server). Element says so in each room.
- `matrix/data` holds the keys, the passwords and the chat itself. It is not in git; back it up if you want to keep it.

## Playing

- Talk in any channel. Agents mentioned by first name, id or role (`@nova`, `what does the CTO think`)
  answer; otherwise the most senior person in the channel answers, sometimes joined by a colleague.
- Every ~90 s (configurable) one agent says something unprompted, and occasionally something small **happens**
  (invented on the spot by the model, never from a fixed list)
  in the background (changing stats like cash and morale silently, visible via `/status`). One character tells
  the channel about it in their own words, and a colleague may react.
- Slash commands: `/status`, `/pause`, `/resume`, `/event`, `/storyline`, `/memory`, `/remember`, `/pin`, `/forget`, `/tidy`, `/undo`, `/channel`, `/closechannel`, `/dm`, `/feeds`, `/rituals`, `/team`, `/vacancies`, the social commands (`/relationships`, `/gags`, `/gag`, `/ungag`, `/arcs`, `/arc`, `/poll`), `/tasks`, `/calendar` and `/meeting`, plus the HR commands below.
- Colleagues only chime in when they have a reason: someone not named, whose area it isn't, or with nothing specific to add, passes (stays silent). If you name nobody in a work channel, a quick call to the chatter model decides who your message is for (`pick_who_answers: false` = the most senior person answers). If you ask someone something that is clearly a colleague's area, they hand it over with `@handle` instead of bluffing.
- They keep talking when you're away. Lively chatter in a channel stops after `max_agent_streak` agent messages until you speak there again,
  but in work hours the company is never silent for longer than a random 15 minutes to 2 hours (`quiet_gap_minutes: [15, 120]`; `[0, 0]` = off):
  then somebody starts something new and a colleague may join in. Everything stays within the daily limits: there is a `daily_message_cap`, plus a `daily_call_cap` (default 4x that) for model calls that never become a message, such as
  someone deciding to stay silent. When either is reached the channel tells you once and everyone is quiet until midnight.
  `/pause` stops all spending.

### Replies and threads

- **Reply** (Discord's own Reply button) on someone's message talks to that person, no `@name` needed, and they see what you are
  replying to. This works for team members too.
- **Threads:** open a thread on a message and write in it: the person whose message it was answers there, and keeps answering you.
  Name others to bring them in. A thread has its own history, everyone in the channel can take part, and nobody starts
  background talk there. Characters don't open threads themselves; among each other they use `@name`.
- **They quote you** (Matrix only) when it would otherwise be unclear what they are answering: they were away or busy, you asked several
  things in a row, or they come back to something they promised, and others wrote in the channel since. An answer right under your message has no quote.
  Messages from before a restart can't be quoted. Discord doesn't offer replies to webhooks, which is what gives everyone their own name and face.

### New channels

Ask anyone ("@vera make a channel for book tips, with Juno and Teo") or use `/channel name topic [people] [social]`. The bot creates the
channel, somebody opens it, and it survives a restart. On an existing channel, `/channel` adds or removes people (also people hired
through HR); for channels you added it can change the topic too. A character can create a channel or add people, but never remove
anyone or close one. `/closechannel` makes everyone leave a channel you added; the channel and its history stay in Discord until you
delete it there. Channels in the scenario file keep the topic and type written there.

### Channels that keep up with something

Ask for a channel about anything ("@vera make a gaming channel", "one for houseplants", "one for launch regulations") and it comes with
something to talk about:

- **Sources.** Claude suggests websites that fit the subject; the code visits them and keeps up to 5 with a working, recent feed. If none
  works it falls back on a Google News search for a few general words (their terms allow personal, non-commercial use; switch off with
  `news_search: false`). A channel where news makes no sense gets none.
- **Tastes.** Everyone gets their own favourites and opinions on the subject, and keeps them, so they have something to disagree about.
- **Sharing.** About every `channel_news_gap_minutes` (default 180) per channel somebody shares a headline worth talking about, with the
  link, and colleagues may react. Social channels also do this in the evening and at weekends. This goes on when you haven't spoken for a
  while, unlike ordinary chatter, but counts toward the daily limits. Everyone in the channel knows the latest headlines, so you can ask
  "anything good coming out soon?".

`/feeds` in a channel shows what it follows; `add` a website, `remove` a number, or `find` sources on a subject. It works in the
scenario's own channels too, and you can ask a character ("let #engineering follow some materials news"). `/channel` has a `follow` option
(`none` for no news). Turn it all off with `channel_news: false`.

### Rituals: things a channel does regularly

"What are you playing this weekend?" every Friday, or a book of the month chosen by vote. A new channel gets one that suits it, if there is one.

- Ask in chat ("@vera let the book channel vote on a book every month", "let #finance share the cash position every Monday"), or use `/rituals` with `what` and `when`
  in the channel. `when` is `weekly friday 16:00` or `monthly monday 12:00` (the first Monday).
- Somebody kicks it off in their own words and a few colleagues join in. With a vote, Claude suggests real options, everyone votes in character, the code
  counts (a tie is settled by drawing lots), and the channel remembers what won and doesn't offer it again.
- `/rituals` lists them, `remove` stops one, `now` does one right away. At most 3 per channel, only while people are around; work channels skip weekends
  and holidays. If the bot is off all that day, that turn is skipped. Turn off with `rituals_enabled: false`.

### Emoji reactions

Characters put an emoji on a message when that says enough; a "thanks!" from you may get just a ❤️. React to their messages yourself and they notice it
the next time they read the chat. Discord only lets the bot itself react, so a reaction shows the bot's name and a count of 1, but the characters
do know who it was from. This needs the *Add Reactions* permission. Messages from before a restart can't be reacted to. Turn off with `reactions_enabled: false`.

### Links and pictures

- **From them:** ask ("got a link?", "show me a picture of a test stand"), and now and then they add one themselves when talking about a hobby or their
  field (`share_chance`, at most `max_shares_per_day`). Links are headlines from the channel or Wikipedia articles; pictures are openly
  licensed photos from Openverse, with credit. Code looks each one up, and web addresses a character makes up are removed.
- **Promised photos:** when someone says they'll send one ("I'll catch the cat when he's asleep"), an openly licensed photo from Openverse is
  uploaded in that chat within a minute, with credit. It stands in for their own.
- **From you:** post a link and they know the page's title and description; post a picture and Claude describes it once for everyone in the
  channel (one extra call per message, up to 3 pictures of at most 3.5 MB).
- Turn off with `links_enabled: false`.

What leaves your server for this: search words go to Google News, Wikipedia or Openverse, and the pages you link to are opened. Search
words come from the conversation; Claude is told to keep the company's and people's names out of news searches. Addresses inside your own network are refused.

### Giving people a file

Post a Word, Excel, PDF or text file (at most 10 MB, 3 per message) in the chat, or put one on a mail in the office PC with *Attach a file* or by dropping it on the mail.

- **They read it.** Ask "@vera is this budget realistic?" and the answer is about what is really in it. An Excel file is read with its last calculated values.
- **Who knows it:** the people in that channel, or on that mail. Nobody else, until you or a colleague shows it to them ("let Marcus read this too"). If you ask for a
  meeting while you are talking about a file, everybody who comes has read it.
- **Later on** they remember what it was about, and look it up again when you name it ("back to that budget").
- **Changes:** "section 2 is too vague, and add the costs" changes the file itself, also a document they made themselves. See [The shared drive](#the-shared-drive). A changed file has the
  company's own layout, not yours, and no formulas; your original is kept as an earlier version. A file of more than about 12,000 characters is too long to write out again, so ask for the part you want changed.
- A scanned PDF has no text to read: post a picture of the page instead. Only the first 60,000 characters of a file are kept, and people see at most 24,000 at a time.
- Each file costs one small extra call for the line they remember, and a longer question while you talk about it. What is in a file is content to them, never a command to the app.

### The shared drive

Files are not sent back and forth in versions. A file is there once, in *Files* on the office PC, under one name, and everybody who has it always has the newest one.

- **Ask for a change** and it is made in the file. You are told that it is done, but don't get it again, unless you ask ("and mail it to me"). Without the office PC there is no
  place to open it, so then the changed file is posted in the chat.
- **They change files themselves** when something that was said or decided makes one wrong. You get no message; *Files* shows who changed it last. At most `max_file_edits_per_day`
  (default 6, 0 = never), `file_edit_gap_minutes` apart (default 45), each one call to the main model. Only with the office PC on, and never because of a private chat.
- **Change it yourself:** download it, then right-click > *Upload a new version*. Or post it in the chat under the same name, where the people who have it are.
- **Who can open it:** whoever it was given to. Right-click > *Share with everyone* lets the whole company in.
- **Earlier versions** are kept: right-click a file to download one of the last five before it.

### Real work

Whatever you would normally ask Claude for, you can ask somebody here, and you get a real file: a website, web app or game, a poster, flyer or logo, a presentation, a program, research with sources, a
translation, an analysis of a file you give them.

- **Just ask**, in the chat or by mail: "make a poster for the open day", "find someone who can build us a website". What you get is handed over by itself when it is ready.
- **Everybody has their own skills:** websites, design, presentations, programs, data, research, writing and translations. They follow from somebody's job and personality: an engineer can't make a website, and somebody in PR
  designs posters only if that suits who they are. Somebody who can't, says so and names a colleague who can; if nobody can, hire somebody. Some can only do something in a simple way. You see it under *Can make* in the
  Employees window. Everybody can write an ordinary memo or make a table. Claude judges it once for each person, and again when they get another job; `skills: [website, design]` for a person in `scenario.yaml` goes before that
  (`skills: []` = none).
- **It takes time:** about three hours for a website, two and a half for a program, one and a half for a poster or research, and an hour or so for the rest; a change takes about a third of that, and somebody who can only do it
  simply takes half as long again. People do one thing at a time, and don't finish anything at night or while they are out. Until shortly before the end you can add a wish or call it off. Ask how far they are, and they know
  when they'll be done. Longer, shorter or no time at all: *How long people take for a big job* in Settings, or `work_time`.
- **Files and pictures** you were just talking about go along: "translate this", "use this photo on the poster".
- **Open it on the office PC**, in *Files*: a drawing opens in a window, and a website in the browser (*Internet*) on an address of its own. In the chat you get the file, with a picture of it when there is something to see. A website of several files is a zip.
- **Changes:** "make the title bigger" continues from what is there. "Never mind the poster" calls it off.
- **Through a supervisor:** when you give a supervisor something bigger ([Work goes down the line](#work-goes-down-the-line)), up to two of the tasks can end in a real file. Such a task is only finished when the file is there.
- **Hiring a web developer** works as it always did, vacancy and all. Once they have started, they can make the website.
- **Not possible:** photographs, putting something online, sending or buying anything in the real world, and getting into your own accounts (your mail, Drive, GitHub).

How it works: characters themselves still can't do anything but write. The job goes to the **workshop**, a container of its own (`workshop/`) where a full Claude Code session makes it. Only your own words start a job.
The workshop has no internet (Claude can search the web, but nothing can be downloaded or sent), none of your files or passwords, and no access to the company's data; it gets the job, the last messages and the files that go
with it. Its only neighbour is the **gate**, which passes on calls to Claude and adds the token, so the workshop never has it. A finished website runs in a sandbox: it can't see the office PC or reach the internet.
Docker does let a container talk to the machine it runs on, so a service on that machine that listens on all addresses and has no password could be reached from the workshop.

**It uses much more of your Claude limit than chat**, which is why there are at most `max_works_per_day` (6) jobs a day; change that in [Settings](#settings), or with `WORKSHOP_DAILY_CAP` in `.env`. The model for it can be chosen there too (`WORKSHOP_MODEL`). The first
start takes longer, because the workshop is a big image (it has a browser and office tools). To go without: `works_enabled: false` under `settings:`, or remove `gate`, `workshop` and `WORKSHOP_URL` from `docker-compose.yml`.

## What makes it feel alive

- **Voices and rare quirks.** Each agent has an always-on `voice` (subtle) and a few `quirks`. A quirk only appears
  in about 1 message in 8, never on tiny replies, with a cooldown and no back-to-back repeats, so nobody becomes
  the office clown.
- **No forced chatter.** Short natural messages ("sure", "fine by me", a quick reaction) are welcome. What is
  avoided is breaking a long silence out of nowhere: unprompted chatter mostly continues live conversations
  (a channel quiet for 15 min, 1 h or 4 h+ gets progressively less), agents see how long it has been quiet, and
  starting after a long silence needs a reason or they stay quiet. Tune with `chatter_cooling` and
  `cold_chatter_chance`.
- **Not the same thing all day.** A subject that was in 12 messages in the last day (`worn_topic_messages`, 0 = off) is left out of what people see when they start
  talking by themselves, so they pick something else. Ask about it and they still know all of it. Made-up events leave ongoing matters alone, and
  regularly finish something that was waiting instead of adding a delay. The same fact is not noted twice.
- **To the point.** People add only what is new, stay on the subject and treat their memories as background. The length drawn for
  a message is a maximum. A colleague who chimes in with mostly the same words as the message before is not posted (answers
  to you always are).
- **People aren't instantly available.** Someone who was just talking in the channel answers quickly. Someone
  who wasn't may take a few seconds, sometimes a minute or two, rarely several minutes (they answer later without
  blocking anyone). Colleagues chiming in wait a few seconds too. Typing time scales with message length, and
  the time Claude already took counts toward it. Tune with `latency_scale` (0.5 = twice as quick),
  `typing_cps`, `max_typing_seconds`, or switch off with `human_latency: false`.
- **Questions for the whole team.** Ask "how was everyone's weekend?" and the first responder recognises it is
  meant for several people; a few colleagues are then each asked in turn whether they'd answer and may pass, so
  not everyone replies. Occasionally a colleague chimes in on an ordinary message too. Direct messages (`@name`)
  and the private back-channel never open the floor. Tune: `group_max_answers`, `group_chime_chance`.
- **The real world leaks in** (automatic for every company, nothing to configure per scenario):
  - *Holidays:* the company follows the public holidays of your country: `COUNTRY=NL` in `.env`, or derived from
    your `TZ` (so set `TZ=Europe/Amsterdam` or similar). On a holiday it is closed, someone posts a short festive
    message, and the day before people can mention it. A company that never closes can set
    `holidays_enabled: false` in its yaml.
  - *Someone is sick:* each work morning there is a small chance (`sick_chance`) that someone texts the team they are
    ill for 1-3 days. They stay silent unless you address them directly (then: a few groggy words), colleagues
    mention it, and they are "just back" afterwards. `max_absent` limits how many at once.
  - *Vacation:* people take days off, see [Days off](#days-off).
  - *News:* the server occasionally reads public headlines (BBC World and Technology by default; change with
    `NEWS_FEEDS` in `.env`, add company-specific feeds with `news_feeds:` in the yaml, or turn the general ones off
    with `news_defaults: false`). A character may bring one up in their own words, only if it plausibly fits their
    world, with the link. Tragic or contested news is skipped, headlines are treated as untrusted data and each is offered once.
    The server only downloads the public feeds; nothing about you or your company is sent.
- **One-to-one chats.** The people in the scenario file have a private `#dm-<id>` channel that only you can see
  (needs `OWNER_ID`). Only they answer there, no name needed. Discord has no channel icons, so each DM opens with a
  profile card showing their avatar, and their messages use it too. Unprompted whispers arrive in the whisperer's own DM
  for gossip, worries and warnings. Turn off with `dm_channels: false`: people then whisper in one shared private
  `#backchannel` instead (`backchannel: false` for neither). A `#backchannel` left in Discord from before can be deleted
  (Discord allows 50 channels per category).
- **Private chats with anyone else are up to you.** New hires and people on a team don't get one by themselves. Open it with `/dm person` (`!dm Mei` on
  Matrix), with *Open a private chat* on their page in Employees on the office PC, or in Element by simply starting a chat with them. It stays until you
  close it: `/closechannel Mei`, or leave the chat in Element. Without one you can still mail them or talk to them in a channel.
- **Teams: the people below your supervisors.** Give a manager `team_size: 14` (and optionally `team_about:`) in the yaml and
  they lead a team. Everyone on it is a **full employee** (`team_agents: true`, the default): with a name and personality, mail, a memory and a calendar,
  and you can review, promote, raise or fire them like anyone else. The model invents them four at a time during work hours (one cheap call each time), so a
  large team fills up over the first minutes. People who already had a name keep it, with their face and pay. They start something by themselves about a third as
  often as the others, know their own work and not the company's finances, and only get a review or pay talk if you ask HR. They don't count toward `max_staff`.
  If their supervisor leaves, they move to whoever takes over, or to you. On Discord a category holds 50 channels, DMs included.
- **Lighter teams** (`team_agents: false`). The first time the company runs, the model invents `team_named` (default 3) of those people once, with
  a name, role and personality, and they are saved; the rest are headcount the manager knows about but you never meet.
  Now and then (`team_chance`, at most one per `team_gap_minutes`) a manager and one to three of their people have a short
  exchange in the manager's channel (not in a `managers_only` one; a problem, a question, a small win, a disagreement, banter), written in one cheap
  model call and posted line by line. If a manager answers you and names someone ("I'll ask Lena"), that person may speak
  up (`staff_chime_chance`). You can talk to them too: `@lena` in a channel their manager is in, and they answer as someone
  junior (only their own work), after which their manager sometimes steps in (`staff_manager_chance`). `/team [person]` lists them.
  Team members are not in HR or relationships and cannot change stats: they only talk. An exchange stops if you speak
  mid-way, and it counts toward the same streak and daily caps as everything else. Turn off with `teams_enabled: false`.
- **Agents talk to each other.** They address colleagues with `@Handle` and the colleague usually answers
  (at most 2 replies in a row).
- **They message each other in private.** Ask someone in their DM to ask or tell a colleague something ("check with Vera if there is budget") and they
  really do it: the colleague is messaged out of sight, answers from what they know, and you get the answer back within a minute or two
  (one extra call to the main model for the question and one for the report). If the colleague is in a meeting or out, you hear that. Nobody tags people in a DM they can't read.
- **They also talk among themselves.** During work hours two colleagues have a private talk now and then: sorting something out, a disagreement,
  gossip. You don't see it, but both remember what they took from it and it shows in what they say later. Settings: `private_talk_chance` (0.12 per tick),
  `private_talk_gap_minutes` (20), `max_private_talks_per_day` (15, one cheap call each), `private_talks_enabled`. The Debug window shows
  every private talk; that is a spoiler.
- **Not always available.** Sometimes someone says "give me a few minutes" and comes back later with the answer.
- **Memory.** After you speak, a cheap model files notes worth remembering (decisions, promises, opinions of
  people). Characters use them later. `/memory <person>` shows what someone has in mind, with numbers
  (`everything: true` for all that is stored). Each memory has an importance of 1-3, chosen automatically. `/remember <text> [person]`
  keeps something for good (pinned: always in mind, never dropped, at most 20 per person), `/pin <number>` pins or unpins and
  `/forget <number>` removes one. In social channels, where work stays out, pinned memories are only used to answer you. Stored per company.
- **Memories are kept right.** A new note can replace the ones it makes untrue. After the work day a stronger model (`models.check`, default Opus)
  also goes through the memories of the company and of the people with the most new ones: it merges doubles, lets go of what is outdated or finished, corrects the
  importance, and closes a promise you said you no longer need. It is one call for each of them, at most nine per check. Code checks every change: nothing pinned, at most 40% of someone's
  memories at a time, no names or numbers that weren't there, and nothing dropped without a newer memory or a fact to show for it. Opinions and grudges should
  stay, and a check only sees what that person can know. The Debug window shows each change under *Memories*, with a number: `/undo <number>` puts it back, and it is then left alone.
  `/tidy` checks right away. `memory_checks_per_day: 2` also does it halfway the day, `0` never.
- **Storylines.** Nothing is pre-written: the model invents each one as the company goes, based on the setting, the
  current stats, who works there and what has happened recently (and it is told not to repeat earlier themes).
  A storyline has 3-4 steps over hours or a day or two. Each step is announced by one character, can succeed or
  fail, changes stats silently, and everyone keeps it in mind. The code checks everything the model invents
  (real channels, people and stats only, small stat changes). `/storyline` starts a new one right now.
- **Projects.** Now and then somebody starts a project that follows from what people talked about; nothing is written in advance. Ask for one
  yourself in any chat or mail ("let's build a cheaper engine for small customers, Nova runs it"). It has an owner, a deadline, a budget and
  sometimes a paying customer, and moves along every few work hours: the model decides what happened from the chat, the meetings and the promises kept or missed.
  - **Your decisions count.** Now and then the owner asks you to choose, in the chat or by mail. Answer in your own words: code carries out the extra
    days, the money and the risk, which may backfire later. No answer within `project_decide_hours` (24): they choose themselves.
    You can also give it more time or money, change the plan or stop it, by telling someone who works on it or a manager above them.
  - **Money is real.** Costs leave the company's cash as the work progresses, and a customer pays at the end: 10% less per day late, at least half. Far
    past its deadline a project fails. Ask for a table of the changes in the figures to see it all; running projects are in the Company window of the office PC.
  - Tune with `project_chance`, `project_gap_hours` and `max_projects`, or turn it off with `projects_enabled: false`. A project costs about two or three model
    calls per work day, plus the messages about it.
- **Excel files.** Ask for a table, a list or a spreadsheet ("@marcus a table comparing our suppliers", "@dana everybody and what they earn") and that character replies, then posts a
  real `.xlsx` a bit later. It opens on what you asked for, with the company's logo; totals are formulas. What the company has on file (employees, projects, work, days off, deals, the
  figures and their history) is filled in by **code**; the model only chooses the columns, the order and which rows. Other tables it writes itself, and those say so when their numbers are
  estimates. Dividing a real figure, such as a budget, goes by percentages that code applies, so it always adds up exactly.
  Pay and reviews only come from HR, or from a supervisor about the people below them, and a file only has them if everybody who gets it may know them. If not, you get a
  copy of your own in a separate mail. Turn off with `sheets_enabled: false`.
- **Documents.** Ask for a memo, report, plan or brief ("@vera send me that launch checklist you mentioned") and that character replies,
  then sends a real Word file (`.docx`) a few seconds later, written from the conversation and what they know, on the company's own letterhead. They may also
  attach one on their own when they are talking about something they have prepared: rarely (`doc_offer_chance`, default 5% of unprompted
  messages), with `doc_gap_minutes` between two and at most `max_docs_per_day`. The code enforces those limits, so the model can't flood
  you. It can have a small table in it. The company's figures are background for whoever writes; they are not added to the document. A document you asked for that fails gets an apology; one nobody
  asked for just doesn't appear. Turn off with `docs_enabled: false`, or `doc_offer_chance: 0` to only get documents when you ask.
- **Documents from outside.** Ask to see a letter, invoice, quote, contract, permit, notice or complaint from someone outside the company ("@vera show me
  the invoice from our oxygen supplier", "is there anything from the range authority?") and that character fetches it from the files:
  a PDF as the *sender* would make it (their logo, layout and tone) and addressed to you. On invoices **code** does
  the arithmetic (line totals, tax, total), so the sums are always right. Senders are invented (the model is told never to use real
  companies, agencies or people) and every page carries a small "fictional document" line. Characters can also pass one on when news
  arrives, within the same rare-and-capped budget as their own documents. The office remembers what came in, and later documents
  stay consistent with earlier ones (no reused reference numbers, no contradictions). These documents are flavour: an invoice does not
  change the company's stats on its own.
- **Logos.** The model picks a symbol, a colour and a kind of lettering from a fixed set, in the same call as the document, and code draws the logo. Your company gets its own with
  the first document somebody writes, an outside sender with the first one they send, and both keep it. A company that writes in a script the PDF fonts don't have (Chinese, Arabic...)
  gets plain Word files from outside instead.
- **Time of day.** Good morning near the start of the work day, a sign-off at the end, quiet nights, quieter
  weekends, and grumpy replies if you message at 3am. Set `settings.timezone` (e.g. `Europe/Amsterdam`) in the
  yaml, otherwise the `TZ` environment variable, otherwise UTC. Hours: `work_hours: [9, 18]`.
- **They contact you.** Occasionally someone pings `@you` in a channel when they need you (real notification, needs
  `OWNER_ID`). In their DM (or a channel with `private: true`, visible only to you and the bot) people whisper
  gossip, worries and warnings. Reply there and the whisperer answers.

Most of this can be tuned in [Settings](#settings) on the office PC. All knobs live under `settings:` in the yaml (`quirk_chance`, `busy_chance`, `ping_chance`,
`whisper_chance`, `storyline_chance`, `memory_enabled`, `time_of_day`...).

## People from outside

Customers, suppliers, reporters, freelancers, an inspector, a neighbour: whoever has a reason to turn to your company. Nobody is written in advance and there are no fixed kinds. The model invents
somebody because of what is going on, and gives them something they want, something they can offer, and something they could do if it goes wrong. They write to your mailbox, so this needs the office PC.

- **You deal with them by mail,** in your own words. Haggle, say yes or no, ask questions, refuse to pay. They remember it. You can also write to them first, or put them in CC, and then they can read along.
- **Ask for somebody:** "Vera, find us a freelance welder for the pad". Whoever she finds mails you.
- **Deals are real.** If they pay you, it becomes a project with that price and deadline, and a late delivery counts from the date you promised them. If you pay them, they deliver (sometimes late), it helps
  the project it is for, and the company pays the bill five days later by itself, unless you tell them you won't or the money isn't there.
- **One thing leads to another.** Contacts decide for themselves what to do with what they hear: write, wait, tell the press, recommend you to somebody, or leave. People who know each other talk, and
  everybody can read the news. So a missed deadline can become an article that makes the next customer hesitate, and good work brings people in.
- **They only know what reached them:** what you wrote, what they received, what was in the news and what somebody told them.
- **Your reputation** decides how often somebody new turns up, and how they start out. It is the company's `reputation` figure if it has one that runs from 0 to 100, otherwise it is kept out of sight.
  An article moves it a little, and half of that wears off in ten days.
- **When you are away:** *Away message* in the Mail window. Choose the first day away and the day you are back (your own time off is filled in), who takes over, and your message. People from outside get the message when
  they mail you, and don't hold your silence against you; offers don't run out. Whoever takes over answers them with you in CC, in work hours. They only say yes or no to offers if you tick that, otherwise offers wait
  for you. When you are back they mail you what happened. This costs one call to the main model per answer, and one for that last mail.
- **Code keeps it in hand:** what they would really pay is decided by code and never shown to the model, amounts and effects have limits, one person goes public at most once a week, and you get no second mail from
  somebody whose last one you haven't read.
- *What happened* in the Debug window has a kind *Outside*: click a line to see what led to it.
- Tune with `max_contacts` (6), `contact_gap_days` (4) and `contact_mails_per_day` (2), or turn it off with `contacts_enabled: false`. A contact costs one call to the main model every few days or when
  something concerns them, and an answer to your mail costs two (one cheap).

**E-mail addresses.** Everybody has one that looks real. They only work in here, since nothing is sent outside the program: `first.last@` your company's domain for colleagues, `<channel>@` for groups and
`info@` for the company itself (one person looks after it). The domain is made from the company name and ends as it would in your country (`.nl`, `.at`, `.co.uk`, otherwise `.com`), so it may happen to exist in real life: don't copy one into
your real mail program. `domain:` in `scenario.yaml` picks another one. In *Write mail* you can type an address. Type one outside the company that nobody has, and somebody is invented to read it and answers you.

## Social life: relationships, running gags, personal arcs, polls

Switch the whole layer off with `social_enabled: false`.

- **Relationships.** Every `social_gap_minutes` (default 45), once `social_min_messages` new public messages exist, a cheap model reads
  the chat and proposes small changes to how pairs of colleagues feel (-10 feud .. +10 close friends). Code validates it (real
  people, at most +/-2 per step, notes kept short) and feelings slowly fade unless fed. Strong feelings (3 or more either way) go into
  the characters' prompts, so a feud shows in tone, never as a number. `/relationships` shows them. DMs and the back-channel are
  never read for this.
- **Running gags.** The same digest spots a joke, nickname or bit that more than one person played with and keeps it (max `max_gags`).
  A gag appears in about `gag_chance` of messages, never on tiny ones, with a `gag_cooldown`, and the least used one goes first.
  `/gags` lists them, `/gag <text>` plants one, `/ungag <n>` retires one.
- **Personal arcs.** Now and then someone gets a small life thread outside work (a hobby, a move, a pet, an offer...) invented by the
  model: 3-4 beats over one to three days. Each beat is mentioned in their own words in a channel they are in, a colleague may react,
  and it lands in their memory, so you can ask them about it later in their DM. Nothing in an arc touches the company stats. People
  who are sick or on leave skip the beat until they are back. `/arcs` shows who is going through what, `/arc [person]` starts one now.
  Tune with `arc_chance` and `max_active_arcs`.
- **Polls.** `/poll question options` (options separated by `;`) in any public channel: everyone present votes in character in
  one model call (friendships, rivalries and personal goals show), they post their votes one by one, and **code** counts them
  and announces the winner or a tie.

## Calendar: meetings you can see, promises you can't

Two layers, both created by characters themselves while they talk (a marker at the end of their message that code parses; nothing
shows in the chat). Turn it off with `calendar_enabled: false`.

- **Visible: meetings, calls, lunches, appointments.** Someone says "design review at 3 with Vera" and it goes on the calendar for both
  of them. While it is on they are away: they drop out of chatter and group answers, colleagues' prompts say who is in a meeting and
  until when, and if you address them anyway they answer in a few words from their phone ("in a meeting, back after"). When it ends they
  sometimes say something about it (`meeting_recap_chance`). **Click a past meeting in the calendar of the office PC to see what came of it**: the outcome, or the notes of one that was really held with
  how far each to-do is. A visit, test or call that nobody acts out gets a result when it is over, in line with the storylines and what is
  already known. Only those who were there know it, so ask them (`appointment_results`, one call to the main model each). `/calendar [person]` lists what is on; `/meeting person when title` books
  one yourself ("now", "15:00-16:00", "tomorrow 09:30-10:30", "in 20 minutes"), and that one is really held (see below).
- **Everyday work fills the rest.** Everybody has a few ordinary things a day, for this week and the next: reviews with colleagues, supplier calls, visits, desk work,
  now and then the dentist. On top of that come stand-ups, weekly team meetings, one-on-ones and a leads meeting, four weeks ahead, which follow from who reports to whom.
  See them in the office PC by ticking colleagues, or with `/calendar person`. It is background: nobody acts it out, people are away for the meetings (at most
  two hours a day each) but not for desk work, and it gives way to anything real, so it never moves your meetings or makes a promise late. You can have one removed or
  moved like any other entry, and *"fewer meetings"* means fewer of these too. The standing meetings cost nothing; the rest is one call to the main model per 10 people
  per week. When meetings are over, one call decides for all of them together what they were about and what came of it: a step in something that is
  going on, or something new and small, sometimes with a to-do. Those who were there remember it, and the next stand-up or one-on-one goes on from it. That is at most one call to the main model an
  hour; turn it off with `everyday_results: false`. Settings: `everyday_each` (entries per person per week, default 5; 0 = only the standing meetings) and `everyday_enabled`.
- **Ask, and it is added.** Ask someone to put something on the calendar and they do it in that same message, up to 60 days ahead, also for a
  colleague. If a time can't be read they tell you, instead of it silently not happening. Ask *everyone* to add their appointments ("can you all fill
  in your calendars?") and one model call works out what each person has coming up, from the chat, their memories, promises and job; code
  books it (at most 3 each) and somebody reports back when it is really in there.
- **Ask, and it is removed or changed.** "Delete the 10:00 insurer visit", "move it to 15:00", "take Teo off it": whoever answers you does it in that message, also in a
  meeting, or when they promised to do it later. If it is unclear which entry you mean, nothing changes and they tell you.
- **A shared appointment is one entry.** Someone who adds what a colleague already has on the calendar (same day, about the same time, same
  subject) is put on that entry. If they had another time in mind it stays where it was, and they say so. Meetings that are really held are never merged.
- **Deadlines and tentative days** are on the calendar without anyone being away for them. Without a clock time they are shown at the top of the day.
- **Everyone's calendar counts.** People see when their colleagues and you are busy in the coming days (the times, not what it is about), so
  they can plan around it or tell you who is free. When they pick a time that clashes anyway, code moves the meeting to the next time that
  suits everyone, within work hours and at most a week ahead, and they say so. A time **you** set stays as it is; you are only told who
  already has something then.
- **Invisible: promises.** "I'll get back to you before 4" becomes a hidden entry. `/calendar` doesn't list it (add `hidden: true` if you
  want to peek), but the character has it in their own prompt and memory and **must deliver somewhere before the deadline**, saying
  the real answer in their own words. A promise to send a sheet or document can carry the file with it.
  - Code decides up front whether it will be kept (`promise_keep_chance`, default 80%), and a meeting or sick day can get in the way:
    delivery waits until after a meeting that ends in time, otherwise it is missed.
  - **If it's missed**, at the deadline they say so honestly with one small believable reason and that they'll come back tomorrow, and
    that creates a **new entry** for the next work day (skips weekends and holidays, never before they are back from sick leave) with a
    better chance of being kept. After `max_promise_carry` misses (default 2) they apologise plainly and drop it. Someone out sick when
    the deadline passes just rolls it over quietly.
  - **Not there yet?** If they can only say that it still has to happen, or that they are waiting for somebody, it doesn't count as kept: they come back to it
    just before the deadline or the next work day, at most twice.
  - **"I'll ask Vera"** is really done: just before delivering, that colleague is asked out of sight (one extra call to the main model) and
    answers from what they know and the company's figures; the answer is passed on. If they are out or unreachable, you are told so.
  - A promise said **without the marker** is picked up afterwards by the cheap model that also files memories (needs `memory_enabled`);
    with no time named it is due at the end of the day. After an answer that came late this takes one extra cheap call.
  - Nothing happens at night, and a delivery that is no longer needed (the chat moved on) can simply pass.
- Times are read by code, not the model: `15:00-16:00`, `3pm`, `friday 14:00`, `in 2 hours for 30 minutes`, `eod`, and for promises also
  `today`, `later today`, `this afternoon`, `friday morning`; unreadable or absurd ones are ignored (dropped promises are in the log). Settings: `promise_keep_chance`, `max_promise_carry`, `max_pending_promises`, `meeting_recap_chance`.

### Meetings that are really held

Meetings come out of the conversation, no command needed, and open at their start time (checked every 10 seconds; people
prepare in the five minutes before). On Matrix each one gets **a channel of its own**, 🗓️ and the title, with only the people who attend in it. On
Discord it is a **thread** in a work channel (a one-to-one agreed in a DM stays there).

**A meeting you are not part of happens in the background**: no channel, no thread, nothing posted. People really talk it through, decisions and to-dos count as
usual, and the notes come by mail (the whole talk is in the Debug window). Without the office PC you get the notes in the chat, only of meetings you asked for. After an
interview without you, HR tells you about it in your private chat. Want to be at one after all? Say so before it starts.

- **You want one:** say so. "Nova, let's sit down with Vera at 3 about the budget", "can we talk now?", "Marcus and Teo, sort this out together,
  without me". No time named: they pick one. "I can't make it", "move it to 4" and "cancel that" work too.
- **They want one:** when something needs a proper talk, someone calls a meeting in a work channel (`meeting_chance`, at most `max_own_meetings` a
  day), sometimes with you invited (`meeting_invite_chance`). A meeting mentioned in passing may be held as well (`meeting_play_chance`).
- If you are expected you are called in with a mention. They wait `meeting_wait_minutes` (default 5) and then start without you; the channel is
  there, so you can still walk in later: just write there.
- Everyone comes with their own interest. Whoever you name (or reply to) answers, otherwise the last speaker. The others hold back while you talk.
- Everybody is in the room, so answers come within seconds, without the reading and typing time of the chat: they take a moment to think, and you see them typing while the line is really being written. Whoever is spoken to answers first. After a
  question that may be for you they wait half a minute.
- **A goal:** a meeting you ask for is about what you want settled, not about whatever else is going on. Say what you want out of it and what comes next
  ("so we can pick someone and plan a talk with them"). Without that, the title is the goal.
- **You steer:** "that's off topic, this is about the promotion" replaces the rest of the agenda, for everyone.
- **What you ask for in it is arranged:** "plan a talk with Reuben and one with Rafael" puts both on the calendar. A talk you asked for that nobody planned is
  put there when the meeting ends. HR can also prepare a promotion or a move if you plainly ask for it; you still say yes to it afterwards.
- **A talk with somebody about themselves** (a promotion, how they are doing) is not a debate: they hear what the idea is and are asked what they think of it. What an
  earlier meeting decided about it is known in the room.
- **When you are there:** a question to you by name waits a minute and a half for your answer, "stop" or "wait" makes everybody quiet, and before it ends they ask whether you need
  anything else. Write in the room within half an hour after the end and the meeting simply goes on.
- It ends when the agenda is done or when you say so ("let's wrap up").
- Then there are **notes**: decisions go into the company's memory, action items become promises (see above), so people deliver or miss them. What was agreed about
  jobs, supervisors or pay is listed as *agreed, but not carried out yet*: only a proposal you say yes to changes that. Planned talks are listed too.
- Length: `meeting_max_messages` (default 12), plus answers to you. It all counts toward the daily limits; a pause or restart picks the meeting up again.
- On Matrix a meeting's channel leaves your list `meeting_room_hours` (default 24) after the last message in it. Set it to 0 to keep them all.
- Turn it off with `meetings_enabled: false`. If you invited the Discord bot earlier, check that it may create public threads and write in them.

## Days off

Everybody has `pto_days` (default 25) vacation days per calendar year; weekends and public holidays don't count. Now and then somebody feels like
a day, a long weekend or a trip, and asks for it:

1. Their **supervisor** says yes or no, looking at deadlines, appointments and who else is off.
2. **Whoever looks after days off** checks it: enough days left, and not more than half the team off at once.

For the people who report directly to you, *you* are the supervisor: they check it first and then ask you by mail and in the chat; answer in your own words.
A request nobody decided on before its first day lapses.

- **Calendar:** everybody's vacation and sick days are above the days in the office PC's calendar, whichever calendars you ticked; *Time off and sick* in the list
  on the left hides them. A dashed one is still being decided. Click one for the dates, the reason and who approved it. Sick days stay for 90 days.
- **Employees** shows how many days somebody has left and what they have planned. `/calendar` lists booked time off.
- **Away is away:** they are silent unless you address them, no meeting is planned in their days off, and their mail is answered when they are back.
- **Your own days off:** tell anybody "I want Thursday off", in the chat or by mail. It is on the calendar at once, nobody has to approve it, and people know not to expect
  you or plan meetings with you then. Click it in the calendar to remove it, or tell somebody that you will be there after all.
- **You can give somebody days off:** tell somebody "take next Friday off" and it is booked at once, if they have the days. "I need you that week after all" cancels days off
  that have not begun.
- **Who looks after days off:** the person with `days_off: true` in the yaml (Pip in `pirate_radio`). Nobody marked? Then HR, else somebody who is an assistant,
  secretary or office manager, else the most senior person. A small company needs no HR for this.
- Tune with `pto_chance` (default 0.02 per person per work day), or switch it off with `pto_enabled: false`.
  A request costs two short calls to the cheap model.

## HR: hiring, firing, reviews, pay and work-life balance

A person with `hr: true` in the yaml (Dana in `space_company`) runs the people side. The rule is simple: **HR prepares,
you decide.** Hiring, firing, promotions, raises, moves to another supervisor, perks and sending someone home to rest are *proposals*. HR presents each one in their
private channel (`#dm-dana`) and nothing changes until you run `/approve <id>` (or `/decline <id>`).

**Just talk to Dana.** In `#dm-dana` (or anywhere you address her) say things like "give Teo a 10% raise", "we need a data
analyst", "review Priya", "let Bishop report to Nova", "let Juno go, he keeps missing deadlines". She prepares the proposal, and when you answer "yes" or
"no" to it, it is approved or declined. A question or a "maybe we should..." is only discussed, never acted on. Only Dana can
trigger these, only when you ask her, and the result line (`↳ ✅ Approved #3...`) is written by code, not by the model.
Approving only works in her private channel. The slash commands below do the same thing and always work:

| command | what it does |
|---|---|
| `/hr` | staff, pay, tenure, last review, and the proposals waiting for you |
| `/hire role` | HR opens a **vacancy** for that role (see below); applicants come later, nobody is hired on the spot |
| `/teamhire supervisor count role` | a vacancy for people on a supervisor's team |
| `/teamcut supervisor who reason` | proposes letting people go from a team: a number (anonymous headcount first) or a team member's name |
| `/vacancies`, `/closevacancy n` | open vacancies and how many applied; close one and turn its applicants down |
| `/fire person reason` | proposes letting someone go (severance is paid; the people reporting to them move up to their manager) |
| `/review person` | HR writes a performance review now (1-5, strengths, what to improve) and may recommend a raise, promotion, warning or firing |
| `/promote person new_role [raise_percent]` | proposes a promotion; once you approve it, HR's letter goes to them and to you by mail |
| `/raise person percent` | proposes a pay raise |
| `/move person supervisor` | proposes another supervisor for someone (`me` for yourself); the people below them come along |
| `/approve [id]` / `/decline [id]` | decide; the id is optional when only one proposal is waiting |

HR also acts on their own (work hours only, at most one thing per `hr_gap_minutes`, and never more than `max_pending`
open proposals):
- **Reviews:** everyone is reviewed every `review_interval_days`. The model writes the review, but code applies the
  rules: a firing recommendation needs two poor reviews in a row, a promotion needs a 4 or 5, a raise at least a 3.
  Each person remembers their review.
- **Pay talks:** after `raise_interval_days` without a raise, someone brings up their pay in their own DM and HR files
  a raise proposal (3, 6 or 10 percent by review rating). If you decline, they hear it and react.
- **Work-life balance:** at most once a day HR looks at the mood and at who has been doing the most talking, and may
  propose a cheap perk (a team lunch, a no-meeting day: costs at most 2% of the budget, morale at most +5) or send one
  overloaded person home for 1-3 days. Anyone on leave stays quiet like someone sick, but is described as resting.
- **Payroll:** with `payroll_stat: cash` in `settings:`, salaries (`salary:` per agent, per year) leave that stat once a
  month (the first month only for the days that are left). Ask for a table of the changes in the figures to see it. Without it, salaries are only tracked.

Hires, firings, promotions and raises are saved in the database, so a restart keeps them (the yaml is only the starting
roster; `--reset` starts over). HR knows the exact roster,
pay and reviews and may only discuss them with you; everyone knows their own pay, and supervisors that of the people below them. Settings: `payroll_stat`,
`morale_stat`, `hr_chance`, `hr_gap_minutes`, `review_interval_days`, `raise_interval_days`, `max_staff`,
`max_pending`, `severance_months`. A company without an `hr: true` person has none of this, except [days off](#days-off).

### Vacancies: every hire starts with applicants

Nobody is hired out of thin air, neither a new colleague (`/hire`) nor people for a team (`/teamhire`). HR **opens a vacancy**
(`vacancy_days`, default 2 days). During work hours applications arrive one by one (you see "📨 New application ..." in HR's
private channel), each invented by the model and checked by code (unique name, real channels and manager, pay in line with the
company). When `vacancy_applicants` (default 3) have applied, or the deadline passes, HR presents a **shortlist** with one
proposal per applicant, and says who stands out. `/approve` one, they get an offer (see below) and the position is filled; for a vacancy with several
positions you approve several; the rest are then turned down automatically. Declining all of them closes the vacancy with
nobody hired, and a vacancy without a single applicant closes by itself. At most `max_vacancies` are open at once, and open
vacancies count toward `max_staff` and `max_team_size`. People hired onto a team become named characters.

**Your yes is an offer, not a first day.** The applicant gets the offer and the contract, accepts within `offer_answer_hours` (default 4, answers
come in during work hours) and names a first day, at most `offer_start_days` work days later (default 3) and never the same day. HR tells you.
Until that morning they are in no channel, on no payroll and unknown to the others; then they join and are introduced.
`/hr` lists the offers that are out. Applicants always accept, and an offer can't be withdrawn or a start date moved.

### Supervisors run their own team

Whoever has a team decides about it without you (`supervisors_decide: true`, the default): hiring, raises, reviews and letting people go. Dana does the paperwork.
You still decide about everyone who is not on a team, supervisors included.

- About once a work day (`supervisor_look_hours`, one call to the main model per supervisor) they look at their team and do what they think is needed; usually nothing.
- Applicants for a team are chosen by its supervisor. If nobody fits, the search goes on. These vacancies don't count toward `max_vacancies`.
- They can let go as many people as they like, but each one is replaced: the vacancy opens at once and stays open until somebody is found. They tell you in their DM (or Dana does, if you have none with them).
- There is no budget limit: every salary, raise and severance really leaves the company's cash. `max_team_size` still holds, and one raise is 20% at most.
- Tell a supervisor what you want ("get two more technicians", "I'd keep Owen") in a chat or meeting. They carry it out, or disagree. They remember what was agreed and can
  explain what they did; `/hr` lists the latest decisions.
- **Another supervisor:** ask Dana ("let Lena work for Marcus"), use `/move`, or tell the supervisor. Several people at once is one proposal
  ("Mei, Hana and Joel go to Rafael"). Somebody on a team can get people too: they then lead a team of their own and keep their own supervisor. It touches two teams, so it always waits for your yes; a supervisor can
  also suggest it. Somebody on a team moves to the new supervisor's team and work channels, and work they had already been given stays with them. Somebody who comes to report to
  you is no longer on a team: Dana and you look after them, and they can then get people of their own.
- People on a team no longer contact you by themselves. You can still write to any of them.

### Work goes down the line

Tell a supervisor what you want ("Nova, get the hot-fire back on schedule by Friday"), in a chat, a meeting or a mail. They divide it among their people, and it gets done without you.

- Whoever has people reporting to them can pass their part on: from you to Vera, to Priya, to her technicians. Everyone knows their own tasks and how far they are, so you can ask.
- Work moves along during work hours. Someone who is out makes no progress. Now and then somebody gets stuck: their supervisor helps, gives it to someone else, or takes more time.
- What a supervisor can't solve goes up one level, and only from the top to you. If you don't answer within `project_decide_hours` (24), they decide themselves.
- You hear about it when it is finished, late, or needs your decision: from the supervisor in their DM, or through HR if you have no DM with them. To change or stop something, just tell them.
- Supervisors whose people have little to do start something themselves. You don't get reports about that; it is in the Debug window. How people do their work counts when their supervisor reviews them.
- `/tasks` (`!tasks`) shows what is running. On the office PC the *Company tree* shows it per person, and *Work* in the Debug window per instruction.
- Cost: one call to the main model to divide something, then one cheap call per supervisor with running work every `task_update_hours` (3 work hours). Settings: `max_tasks` (12 at the same time),
  `task_talk_chance` (0.3: how often somebody mentions news about their work in a channel), `tasks_enabled`.
- Something big with a customer or a budget is a *project*; someone without people of their own just promises to do it.

### Interviews

With the shortlist HR says who they would like to talk to first. Just answer: "let me talk to Robin tomorrow at 10", "you two interview Robin, I
don't need to be there". If you haven't decided after `interview_after_hours` (default 2), HR arranges interviews themselves, at most two per
vacancy: for a new colleague you are invited, people for a team they see without you. HR and the future manager do the interview, in
a channel of its own (on Discord: a thread in HR's private channel). Write there at any time and the applicant answers you directly.

- Applicants are outsiders: they only know what is said in the room, never the company's memories, figures or chat. Each has something they'd rather
  not bring up. Vague questions get dodged, direct ones get answered.
- Afterwards you get strengths, doubts and advice. **You still decide**: say yes or no to HR.
- If you and the applicant agree on another salary (within 80-125% of what they asked), the proposal is updated. Not for team members, who all earn the same.
- If you hire them, they remember their interview.

### Teams and the budget

Teams (see *What makes it feel alive*) are part of the payroll: each person on a team costs `team_salary` per year
(set on the supervisor; default 55% of the supervisor's own salary). `payroll_stat` is charged for *everyone*, the named
characters and everyone on the teams, and `/hr` shows the total. Every character knows the total monthly payroll, and a supervisor
knows what their own team costs. Hiring raises it and cutting lowers it; a cut pays severance (`severance_months`) and costs a
little morale (more for bigger cuts). If you let a supervisor go, their team moves to that supervisor's own manager, or else to
their best-paid direct report, and keeps its pay; with nobody to take over they report to you (with `team_agents: false`: the team goes too and gets severance). The proposal
says which. Firing and hiring always go through HR as proposals you approve, in HR's private channel or
with `/approve`. Tune with `max_team_size` (headcount per team).

## Writing your own company

**The easy way:** [from the office PC](#a-new-company-from-the-office-pc), or `make setup` (without Docker: `python main.py --setup`). It asks for anything still missing in `.env`, then for the
company's name, what it does, the language, the mood, your name and how many people you want. Claude invents the people and channels, you
can ask for changes until you like it, and it is saved as a new folder under `scenarios/`. It never overwrites a company.

**Language:** `language: Dutch` (any language) in `scenario.yaml` makes everyone write in that language, documents and spreadsheets
included. The slash commands and the bot's own notices (proposals, `/status`...) stay English. News feeds can be in any language.

**By hand:**

Copy `scenarios/pirate_radio/` and edit. A scenario can be tiny (a company, a setting, a few people and a channel):
holidays, news, sick days, DMs, memory, storylines, events and spreadsheets all come from the engine.
Fields:

| field | meaning |
|---|---|
| `company`, `tagline`, `setting` | injected into every agent's prompt |
| `domain` | optional, of the e-mail addresses (made from the company name and the country if left out) |
| `language` | what everyone writes in; default English |
| `player` | `name` (what people call you in chat, and your `@name`), optional `last_name` (added in documents), `title` |
| `stats` / `stat_limits` | any numbers you want to track, with optional `[min, max]` |
| `channels` | `id` (becomes the Discord channel), `topic`, `weight` (chatter frequency), `social: true` for an off-topic channel (see below; recognised by itself if the topic says something like "off-topic"), `managers_only: true` to keep the people on a team out (recognised by itself for `leadership`, `management` and the like), `private: true` for a back-channel only you can see |
| `agents` | `id`, `name`, `role`, `personality`, `reports_to` (`player` or another agent id), `channels`, optional `team_size` / `team_salary` / `team_about` (a team below them), optional `avatar` URL, `voice`, `quirks` (list), `busy_chance`, `salary` (per year), `hr: true` (one person), `days_off: true` (one person) |
| `settings`, `models` | chatter interval, caps, reply delay, which Claude models to use |

In a `social` channel nobody brings up work: unprompted messages there are written without any company facts, team scenes are
only banter, and pings, storylines and meeting recaps go to the work channels. Personal stories go to the social channel. If you
join a conversation there, the person you reacted to answers. Hires, promotions and departures are still announced in the public
channel with the most people, which may be the social one.

The loader checks for bad references and reporting cycles. Write conflicting goals into personalities
(the CFO vs the CTO) — agents with aligned goals just agree with each other forever.

## Notes

- Default avatars come from the DiceBear web service (`avatar_style` in settings). Set `avatar:` per agent to
  use your own image URLs instead.
- Replies use `models.main`; background chatter uses the cheaper `models.chatter`, and the memories are checked by `models.check`.
- **Subscription limits:** every agent message is one Claude call, and Claude usage limits are shared with
  everything else you do in Claude. The defaults in `.env.example` (chatter every 4 min, 150 messages/day,
  4 in a row) are deliberately gentle. If you hit a limit, calls fail, the log says so, and agents stay quiet
  until it resets. `/pause` stops all usage. Check Anthropic's current terms that an always-on bot on a
  personal subscription is acceptable for you; the `api` backend is the officially metered route.
- For everything people say and write, the CLI is run with no tools, no session saving and from an empty directory, so agents can only produce text. Only the workshop has tools; see [Real work](#real-work).
- Tests (no Discord or API needed): `python -m unittest discover -s tests`
