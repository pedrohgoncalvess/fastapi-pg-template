# Readme structure.

## Title

### Short description

### Explain the folder architecture

### Configurations to run tests/project

Use this default, modify with your needs:

Requires make installed.

```bash
make setup
```

Or using uv (requires Python 3.13.3 installed and UV). 
Create a virtual env.
```
uv init
```


## YoYo.

Generate new migration.
```
yoyo new --sql -m "message"
```

Run migration. 

*Configure yoyo.ini.*
```
yoyo apply
```

## Running application

Install Docker with the Compose plugin. Copy `.env.example` to `.env` if you
haven't created one yet. From the project root, start the API and PostgreSQL:

```bash
docker compose up --build -d
```

The API docs are at `http://localhost:8080/docs` by default. Copy
`yoyo.example.ini` to `yoyo.ini` and update its connection URL if you changed
the database settings. Apply migrations from the host with `uv run yoyo apply`.

`compose.yaml` defines the stack. The API image uses `docker/Dockerfile` and
`docker/Dockerfile.dockerignore` with the project root as its build context.

### Local development and database tests

Start PostgreSQL on its own and run the API or the database connectivity test
from the host:

```bash
docker compose up -d --wait template-db
uv run python main.py
```

```bash
uv run --with pytest-asyncio pytest tests/test_database.py
```

If you change `DB_EXPORT_PORT`, set `DB_PORT` and the YoYo connection URL to
the same port for host commands. Inside the stack the API connects to
`template-db:5432`.

### API with an external PostgreSQL instance

Set `DOCKER_DB_HOST`, `DOCKER_DB_PORT`, `DB_USER`, `DB_PASSWORD`, and
`DB_NAME` in `.env` to match the external database, then start only the API:

```bash
docker compose up --build -d --no-deps template-api
```
