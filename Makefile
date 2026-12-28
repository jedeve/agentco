.PHONY: start stop restart logs check reset build

start:    ## build if needed and run the company in the background
	@mkdir -p data
	docker compose up -d --build

stop:     ## stop it (chat history and stats are kept in ./data)
	docker compose down

restart:  ## apply an edited scenario.yaml or .env
	docker compose restart

logs:     ## follow the log
	docker compose logs -f --tail=100

check:    ## validate the scenario in .env (or: make check S=pirate_radio)
	docker compose run --rm agentco python main.py --check $(if $(S),--scenario $(S))

reset:    ## wipe saved chat/stats for the company in .env, then start fresh
	docker compose down
	docker compose run --rm agentco python main.py --reset --check
	docker compose up -d
