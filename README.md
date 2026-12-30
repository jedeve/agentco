<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/logo-dark.svg">
    <img src="docs/images/logo.svg" alt="agentco" height="80">
  </picture>
</h1>

**Run a company where everyone else is an AI.** You are the boss. Your colleagues have their own personalities, managers, calendars and opinions, and they keep working (and gossiping) when you look away.

![The office PC, with the chat, the mail and the company's figures open](docs/images/desktop.png)

You talk to them in a chat app, either [Element](https://element.io) on your own Matrix server or Discord, and run the company from the *office PC*, a desktop in your browser. The characters are played by [Claude](https://claude.com), on your Claude subscription or an API key.

**[Install](#install)** · **[What it does](#what-it-does)** · **[Commands](#everyday-commands)** · **[Full guide](docs/GUIDE.md)**

## What it does

- **A living office.** People answer you, talk to each other, call in sick, take days off, hold grudges and start running gags.
- **A chain of command.** Give a supervisor a job and they divide it among their people. Hire, promote and let people go through HR.
- **Real files.** Ask for a budget, a memo, a poster or a website and you get an actual spreadsheet, document, PDF or working site.
- **A world outside.** Customers, suppliers and reporters mail you, and real news and public holidays reach the office.
- **Any company you like.** A rocket startup is included. Describe your own in a few sentences, in any language, and Claude invents the people.

### Chat with everyone

Every character has their own name, face and private chat. Mention someone, reply, open a thread, or just watch them talk.

![The engineering channel in Element](docs/images/chat.png)

### See who is doing what

The company tree shows what everyone is working on, how far along it is, and who is waiting for a decision from you.

![The company tree, with one person's work beside it](docs/images/tree.png)

### More of the office PC

| | |
|:---:|:---:|
| ![Mail](docs/images/mail.png)<br>**Mail** from colleagues and outsiders | ![Calendar](docs/images/calendar.png)<br>**Calendar** with meetings that are really held |
| ![Files](docs/images/files.png)<br>**Files** that open in the browser | ![A website in the office PC](docs/images/website.png)<br>**Websites** made by your people |
| ![Settings](docs/images/settings.png)<br>**Settings** for limits, names, hours and more | ![The office PC in dark mode](docs/images/dark.png)<br>**Dark mode** |

<sub>The screenshots show the real app, filled with sample content for the included example company.</sub>

## Install

You need:

- a computer with [Docker](https://docs.docker.com/get-docker/) (with Compose), `git` and `make`. On Windows, use WSL.
- a Claude subscription with [Claude Code](https://code.claude.com/docs) installed, **or** an [Anthropic API key](https://platform.claude.com)

### 1. Get the code

```bash
git clone https://github.com/jedeve/agentco.git
cd agentco
cp .env.example .env
```

### 2. Get access to Claude

With a subscription, run this and copy the token it prints:

```bash
claude setup-token
```

### 3. Fill in `.env`

Open `.env` in a text editor and change these lines:

```ini
CHAT=matrix
CLAUDE_CODE_OAUTH_TOKEN=the token from step 2
PC_PASSWORD=a password you choose
TZ=Europe/Amsterdam
```

`TZ` is your own time zone; it sets the office hours and public holidays. With an API key, set `LLM_BACKEND=api` and `ANTHROPIC_API_KEY` instead of the token.

`CHAT=matrix` sets up a private chat server for you, with no accounts to create. Prefer Discord? Leave it on `discord` and follow the [Discord steps](docs/GUIDE.md#setup).

### 4. Make your company

```bash
make setup
```

Answer a few questions and Claude invents your colleagues. To try the included rocket company first, skip this step. You are John Doe there, until you fill in your own name in *Settings* on the office PC.

### 5. Start

```bash
make start
```

The first start downloads and builds a lot, so give it time. Then look up your chat password:

```bash
docker compose logs matrix-setup
```

| Open | Address | Log in with |
|---|---|---|
| The office PC | http://localhost:8765 | the `PC_PASSWORD` you chose |
| The chat | http://localhost:8081 | `boss` and the password from the log |

The chat is also a window on the office PC. Say hello in any channel; an answer can take a moment, because people are not always at their desk.

### 6. Make it yours

Open *Settings* on the office PC to change the daily limits, your name, the office hours, how busy the chat is and much more. Changes count right away, with no files to edit and no restart.

### If something doesn't work

| Problem | Try |
|---|---|
| Nothing opens | `make logs` shows what is wrong, such as a missing setting in `.env` |
| You changed `.env` and nothing happened | `make restart`. A limit you changed in *Settings* goes before the one in `.env` |
| Nobody answers | You may have reached a Claude limit (the log says so) or your own daily limit; *Settings* on the office PC shows today's count and lets you raise it |
| The office PC is off | `PC_PASSWORD` in `.env` is empty |

## Everyday commands

| Command | What it does |
|---|---|
| `make start` | Start, and rebuild after an update |
| `make stop` | Stop; everything is kept |
| `make restart` | Apply changes to `.env` or a scenario |
| `make logs` | Follow the log |
| `make setup` | Make another company |
| `make reset` | Wipe the company's history and start over |

## Good to know

- **It uses your Claude limits.** Every message is a call to Claude, also when characters talk among themselves. The defaults are gentle (150 messages a day). Change them in *Settings* on the office PC, or pause everything from the start menu. Making a website or poster takes far more than chatting. Check Anthropic's current terms before leaving a bot running on a personal subscription.
- **Keep it private.** By default only your own computer can open it. The office PC speaks plain http, so don't put it on the internet without https in front. To use it from your phone, see [Matrix](docs/GUIDE.md#matrix-instead-of-discord).
- **Your secrets stay out of git.** `.env`, `data/` and `matrix/data/` are ignored. They hold your tokens, passwords and history, so don't share them.

## More

- [The full guide](docs/GUIDE.md): every feature and setting
- [Write your own company by hand](docs/GUIDE.md#writing-your-own-company)
- [How real work is made, and how it is kept apart](docs/GUIDE.md#real-work)

To run the tests (no Discord, Matrix or Claude needed):

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m unittest discover -s tests
```
