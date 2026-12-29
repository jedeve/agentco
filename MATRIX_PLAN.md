# Plan: move agentco from Discord to Matrix + Element

Handover from an earlier chat, 2026-12-29. Nothing has been built or changed yet.

## Goal
- A self-hosted chat instead of Discord, where every character is a really separate user
  (member list, own profile, own DM, typing and reactions under their own name).
- Chat also available inside the office PC.

## Decisions
- **Matrix + Element.** Characters are virtual users controlled by an application service
  (https://spec.matrix.org/v1.18/application-service-api/). New hires get a user automatically.
- **Set up inside this project**, with server and Element as separate containers. planewatch stays separate.
- **Discord keeps working** until Matrix is good enough. A setting in `.env` picks one.
- **Office PC:** first embed Element web in a Chat window. Build an own chat window later only if that feels out of place.
- **No encryption** in the bot's rooms (own server, much simpler bot).

## Proposed layout
    engine/discord_bot.py   stays for now
    engine/matrix_bot.py    new
    engine/pc/              gets the Chat window
    matrix/                 server and Element settings
    docker-compose.yml      extended

## Order
1. Small test: server + Element, two characters, one DM, one reaction. Check the phone app and notifications.
2. Port the Discord layer.
3. Add the Chat window to the office PC.

## What the code looks like now
- `engine/world.py` doesn't use the Discord library. `Office` in `engine/discord_bot.py` passes it
  `say`, `send_file`, `roster_changed`, `put_reaction` and `start_thread`, and feeds your messages back in
  (`on_boss_message`, `open_thread`, `reactions.from_boss`).
- `discord_bot.py` is about 700 lines, roughly half of them 35 slash commands. These need a Matrix form
  (for example typed commands).
- Also to change: `main.py` and `engine/company_setup.py` (Discord tokens and IDs), the prompts that mention
  Discord (`world.py`, `mail.py`, `company_setup.py`), and `engine/web.py`, which checks `bot.is_ready()`.
- Message and thread IDs are treated as numbers; Matrix IDs are strings. Thread keys and stored data need care.
- Several tests are written against Discord.
- The office PC's Content-Security-Policy only allows its own content; embedding Element needs an exception for it.

## Watch out for
- Using it from other devices needs HTTPS for Element and the office PC.
- Keep the Matrix server's keys, passwords and database out of git.
- Needs a machine with Docker that stays on.

## Still open
- Which Matrix homeserver to run.
- Where it runs, and how to reach it away from home (a private VPN such as Tailscale was suggested).

## Rough time estimates (Claude writing and testing code, not your setup)
- Matrix port: about 1 hour. Embedded Element window: about 30 minutes more.
- Own chat window instead: 1-2 hours for the basics.

## Step 1: built 2026-12-29, waiting for the owner's own test
Homeserver: **Synapse** (v1.167.1) with Element web v1.12.38, in `matrix/` with its own compose file. Discord code unchanged;
only `matrix` was added to `.dockerignore`.

Run it (in `matrix/`):

    python3 setup.py          # prints the address, username and password
    docker compose up -d      # logs: docker compose logs -f testbot

For the phone (HTTPS needed), with Tailscale on this machine and the phone:

    tailscale serve --bg --https=443 http://127.0.0.1:8008
    tailscale serve --bg --https=8443 http://127.0.0.1:8081
    python3 setup.py --url https://<machine>.<tailnet>.ts.net --element-url https://<machine>.<tailnet>.ts.net:8443
    docker compose up -d --force-recreate

Throw the test away: `docker compose down`, then delete `matrix/data`.

Checked without Docker (Synapse from pip, Element in a headless browser): two separate users with avatars, a room and a DM
with no invites to accept, typing, reactions both ways, and a push for both chats containing no message text.
**Not checked:** the compose file itself, the phone app, real notifications, Tailscale.

For the port (step 2):
- The bot may act as `@boss` (non-exclusive namespace), which is how rooms appear without invites.
- A DM must have its canonical alias removed, or Element lists it under the alias.
- Element web still shows a "Back up your chats" popup and an "encryption isn't enabled" note. The popup needs a custom build.
- The server name `agentco.home` is permanent once real history exists: decide before step 2.

## Step 2: built 2026-12-29
The owner tried step 1 on their phone, liked it and asked for the port. Done: `engine/matrix_bot.py`, `matrix_api.py`, `matrix_commands.py`,
`CHAT=matrix` in `.env`, Synapse and Element in the main `docker-compose.yml` (profile `matrix`). README has the setup.
Discord code is unchanged apart from neutral wording in a few shared texts.

Checked against a real Synapse with a stand-in AI (not Docker, not the real model). **Not checked:** a run under Docker, meetings played out
to the end, pictures from the phone app.

The step 1 test (`matrix/testbot.py` and its own `docker-compose.yml`) has been removed; the commands under step 1 are history.

## Step 3: built 2026-12-29
The Chat window in the office PC shows Element in a frame. `engine/web.py` allows exactly that one address (`frame-src`).
