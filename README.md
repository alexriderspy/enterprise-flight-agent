# Flight help agent

An AI agent for passengers whose flight was cancelled, built with LangGraph and MCP. The airline, flights and people are made up.

```
uv sync
sh make_keys.sh
ollama pull qwen2.5:7b
docker compose up --build     # then open http://localhost:8000
```

- `uv run pytest` runs the code tests (start the database first: `docker compose up -d db`)
- `uv run python -m evals.run` scores the agent with the real model
- `sh deploy.sh` puts it on Kubernetes, `sh evals/big_day.sh` sends 300 passengers and kills a server

The rules in `db/seed.sql` are short summaries of DGCA CAR Section 3, Series M, Part IV. Check the current text before real use.


This is a demo, so the login only asks for a name (`ananya`, `rahul`, `farah`, `dev`, or `meera` the manager). Put a real login in front of it before you let anyone else use it. The project has nothing to do with IndiGo or any other airline.
