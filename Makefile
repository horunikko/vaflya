.PHONY: logs
logs:
	docker compose logs -f


.PHONY: down
down:
	docker compose down


.PHONY: up
up:
	docker compose up -d --build


.PHONY: up-follow
up-follow:
	docker compose up -d --build
	@$(MAKE) logs


.PHONY: reload
reload:
	@$(MAKE) down
	@$(MAKE) up


.PHONY: reload-follow
reload-follow:
	@$(MAKE) down
	@$(MAKE) up-follow


.PHONY: rename
rename:
	test -f app/texts/instruction_android.txt || cp app/texts/instruction_android.txt.example app/texts/instruction_android.txt
	test -f app/texts/instruction_windows.txt || cp app/texts/instruction_windows.txt.example app/texts/instruction_windows.txt
	test -f app/texts/instruction_linux.txt || cp app/texts/instruction_linux.txt.example app/texts/instruction_linux.txt
	test -f app/texts/instruction_ios.txt || cp app/texts/instruction_ios.txt.example app/texts/instruction_ios.txt
	test -f app/texts/info.txt || cp app/texts/info.txt.example app/texts/info.txt
	test -f .env || cp .env.example .env


.PHONY: help
help:
	@grep '^[a-zA-Z_-]*:' Makefile | cut -d':' -f1