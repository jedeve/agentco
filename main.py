"""Run a company (in Discord, or with CHAT=matrix in .env on your own Matrix server):
  python main.py --scenario space_company
Several at once:  python main.py --scenario space_company,pirate_radio
Make a company:   python main.py --setup
Wipe one company's saved history and start over: --scenario <company> --reset"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

HERE = Path(__file__).parent


def apply_env(scenario) -> None:
    """Optional pacing overrides from .env (handy to stay inside subscription usage limits)."""
    st = scenario.settings
    if os.getenv("CHATTER_INTERVAL_SECONDS"):
        st.chatter_interval_seconds = float(os.environ["CHATTER_INTERVAL_SECONDS"])
    if os.getenv("DAILY_MESSAGE_CAP"):
        st.daily_message_cap = int(os.environ["DAILY_MESSAGE_CAP"])
    if os.getenv("DAILY_CALL_CAP"):
        st.daily_call_cap = int(os.environ["DAILY_CALL_CAP"])
    if os.getenv("COUNTRY"):  # one setting for every company: whose public holidays to follow
        st.country = os.environ["COUNTRY"].strip().upper()
    if os.getenv("WORKSHOP_DAILY_CAP"):
        st.max_works_per_day = int(os.environ["WORKSHOP_DAILY_CAP"])
    if os.getenv("WORKSHOP_MODEL"):
        st.work_model = os.environ["WORKSHOP_MODEL"].strip()
    if os.getenv("MAX_AGENT_STREAK"):
        st.max_agent_streak = int(os.environ["MAX_AGENT_STREAK"])


def main() -> int:
    load_dotenv(HERE / ".env")
    p = argparse.ArgumentParser(description="AI company roleplay in Discord or Matrix")
    p.add_argument("--scenario", help="folder name under scenarios/, or several separated by commas (default: SCENARIO in .env, and those started from the office PC)")
    p.add_argument("--reset", action="store_true", help="delete this scenario's saved chat and stats first")
    p.add_argument("--check", action="store_true", help="validate the scenario and exit")
    p.add_argument("--setup", action="store_true", help="answer a few questions and get a new company")
    p.add_argument("--dir", type=Path, default=HERE, help="with --setup: the project folder to write to")
    args = p.parse_args()
    if args.setup:
        from engine.company_setup import run

        return run(args.dir)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    from engine.company_setup import added, without_deleted
    from engine.scenario import ScenarioError, load_companies

    try:
        scenarios = load_companies(HERE / "scenarios", args.scenario or ",".join([*without_deleted(HERE, os.getenv("SCENARIO", "space_company")), *added(HERE)]))
    except ScenarioError as e:
        print(f"Scenario error: {e}", file=sys.stderr)
        return 2
    if args.reset and len(scenarios) > 1:
        print("--reset wipes one company at a time. Say which one: --scenario <company> --reset (or: make reset S=<company>)", file=sys.stderr)
        return 2
    for scenario in scenarios:
        print(f"Loaded '{scenario.company}': {len(scenario.agents)} agents, {len(scenario.channels)} channels")
        db = HERE / "data" / f"{scenario.key}.db"
        if args.reset and db.exists():
            db.unlink()
            print(f"Reset: removed {db.name}")
    if args.check:
        return 0

    backend = os.getenv("LLM_BACKEND", "claude-cli")
    chat = (os.getenv("CHAT") or "discord").strip().lower()
    if chat not in ("discord", "matrix"):
        print(f"CHAT in .env must be discord or matrix, not '{chat}'", file=sys.stderr)
        return 2
    need = (["DISCORD_TOKEN", "DISCORD_GUILD_ID"] if chat == "discord" else []) + (["ANTHROPIC_API_KEY"] if backend == "api" else [])
    missing = [k for k in need if not os.getenv(k)]
    if missing:
        print(f"Missing in .env: {', '.join(missing)} (see .env.example)", file=sys.stderr)
        return 2

    from engine.llm import make_llm
    from engine.state import State

    (HERE / "data").mkdir(exist_ok=True)
    from engine.options import Options

    options = Options(HERE, apply_env)
    for scenario in scenarios:
        options.tune(scenario)
    print(f"LLM backend: {backend}")
    companies = [(s, State(str(HERE / "data" / f"{s.key}.db"))) for s in scenarios]
    llm = make_llm(backend, os.getenv("ANTHROPIC_API_KEY"))
    secret = os.getenv("ANTHROPIC_API_KEY" if backend == "api" else "CLAUDE_CODE_OAUTH_TOKEN", "").strip()
    if (workshop := os.getenv("WORKSHOP_URL", "").strip()) and secret:
        from engine.works import Works, Workshop

        Works.client = Workshop(workshop, secret)  # people here can really make things
    element = ""
    if chat == "matrix":
        from engine.matrix_api import Matrix, load_keys
        from engine.matrix_bot import MatrixBot

        keys = load_keys(Path(os.getenv("MATRIX_SECRETS") or HERE / "matrix" / "data" / "secrets.json"))
        element = keys["element_url"]
        bot = MatrixBot(companies, llm, Matrix(os.getenv("MATRIX_HOMESERVER") or "http://synapse:8008", keys))
    else:
        from engine.discord_bot import CompanyBot

        owner = os.getenv("OWNER_ID")
        bot = CompanyBot(companies, llm, guild_id=int(os.environ["DISCORD_GUILD_ID"]), owner_id=int(owner) if owner else None)
    if (password := os.getenv("PC_PASSWORD", "").strip()):
        from engine.founding import Founder
        from engine.web import OfficePC

        designer = make_llm(backend, os.getenv("ANTHROPIC_API_KEY"))  # one of its own, so the chat doesn't wait for it
        if hasattr(designer, "timeout"):
            designer.timeout = 400  # inventing a company takes much longer than a chat message
        founder = Founder(HERE, bot, designer, options.tune, options.forget)
        bot.pc = OfficePC(bot, password, os.getenv("PC_BIND") or "127.0.0.1", int(os.getenv("PC_PORT") or 8765), chat=element, founder=founder, options=options)
    else:
        print("The office PC is off (set PC_PASSWORD in .env to switch it on)")
    if chat == "matrix":
        bot.run()
    else:
        bot.run(os.environ["DISCORD_TOKEN"], log_handler=None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
