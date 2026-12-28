"""Run a company:  python main.py --scenario space_company
Switch company:   python main.py --scenario pirate_radio
Make a company:   python main.py --setup
Wipe a company's saved history and start over: add --reset"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

HERE = Path(__file__).parent


def main() -> int:
    load_dotenv(HERE / ".env")
    p = argparse.ArgumentParser(description="AI company roleplay in Discord")
    p.add_argument("--scenario", default=os.getenv("SCENARIO", "space_company"), help="folder name under scenarios/")
    p.add_argument("--reset", action="store_true", help="delete this scenario's saved chat and stats first")
    p.add_argument("--check", action="store_true", help="validate the scenario and exit")
    p.add_argument("--setup", action="store_true", help="answer a few questions and get a new company")
    p.add_argument("--dir", type=Path, default=HERE, help="with --setup: the project folder to write to")
    args = p.parse_args()
    if args.setup:
        from engine.company_setup import run

        return run(args.dir)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    from engine.scenario import ScenarioError, load_scenario

    try:
        scenario = load_scenario(HERE / "scenarios" / args.scenario)
    except ScenarioError as e:
        print(f"Scenario error: {e}", file=sys.stderr)
        return 2
    print(f"Loaded '{scenario.company}': {len(scenario.agents)} agents, {len(scenario.channels)} channels")
    db = HERE / "data" / f"{scenario.key}.db"
    if args.reset and db.exists():
        db.unlink()
        print(f"Reset: removed {db.name}")
    if args.check:
        return 0

    backend = os.getenv("LLM_BACKEND", "claude-cli")
    need = ["DISCORD_TOKEN", "DISCORD_GUILD_ID"] + (["ANTHROPIC_API_KEY"] if backend == "api" else [])
    missing = [k for k in need if not os.getenv(k)]
    if missing:
        print(f"Missing in .env: {', '.join(missing)} (see .env.example)", file=sys.stderr)
        return 2

    from engine.discord_bot import CompanyBot
    from engine.llm import make_llm
    from engine.state import State

    db.parent.mkdir(exist_ok=True)
    # Optional pacing overrides from .env (handy to stay inside subscription usage limits).
    if os.getenv("CHATTER_INTERVAL_SECONDS"):
        scenario.settings.chatter_interval_seconds = float(os.environ["CHATTER_INTERVAL_SECONDS"])
    if os.getenv("DAILY_MESSAGE_CAP"):
        scenario.settings.daily_message_cap = int(os.environ["DAILY_MESSAGE_CAP"])
    if os.getenv("DAILY_CALL_CAP"):
        scenario.settings.daily_call_cap = int(os.environ["DAILY_CALL_CAP"])
    if os.getenv("COUNTRY"):  # one setting for every company: whose public holidays to follow
        scenario.settings.country = os.environ["COUNTRY"].strip().upper()
    if os.getenv("MAX_AGENT_STREAK"):
        scenario.settings.max_agent_streak = int(os.environ["MAX_AGENT_STREAK"])
    print(f"LLM backend: {backend}")
    owner = os.getenv("OWNER_ID")
    bot = CompanyBot(
        scenario,
        State(str(db)),
        make_llm(backend, os.getenv("ANTHROPIC_API_KEY")),
        guild_id=int(os.environ["DISCORD_GUILD_ID"]),
        owner_id=int(owner) if owner else None,
    )
    bot.run(os.environ["DISCORD_TOKEN"], log_handler=None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
