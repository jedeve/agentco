.PHONY: setup start stop restart logs check reset build

setup:    ## make a new company by answering a few questions
	@[ -f .env ] || cp .env.example .env
	docker compose build
	docker compose run --rm --no-deps --user "$$(id -u):$$(id -g)" -e HOME=/tmp -v "$(CURDIR):/work" agentco python main.py --setup --dir /work

start:    ## build if needed and run the company in the background
	@mkdir -p data
	docker compose up -d --build

stop:     ## stop it (chat history and stats are kept in ./data)
	docker compose down

restart:  ## apply an edited scenario.yaml or .env
	docker compose up -d --force-recreate   # a plain "restart" would keep the old .env

logs:     ## follow the log
	docker compose logs -f --tail=100

check:    ## validate the scenario in .env (or: make check S=pirate_radio)
	docker compose run --rm agentco python main.py --check $(if $(S),--scenario $(S))

reset:    ## wipe saved chat/stats of one company, then start fresh (with several in .env: make reset S=pirate_radio)
	@if [ -z "$(S)" ] && { grep -q '^SCENARIO=.*,' .env || [ -s data/companies.txt ]; }; then echo "You run several companies. Say which one to wipe: make reset S=<company>"; exit 1; fi
	docker compose down
	docker compose run --rm agentco python main.py --reset --check $(if $(S),--scenario $(S))
	docker compose up -d
