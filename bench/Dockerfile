# The three servers of bench/README.md beside each other; from the root of the repository:
# docker build -f bench/Dockerfile -t tgr-bench --build-arg COMMIT=$(git rev-parse HEAD) . && docker run --rm --network none tgr-bench
FROM ghcr.io/astral-sh/uv:0.13.17@sha256:8378047194bd6f361220fb1a9af9cebb3f348ae967f2c7d5997d47fc3dd64fe9 AS uv

FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
# the two others: one commit each, and every package from the lock file of that commit
ARG GRAMGREP=c881f9a790a2453ca7542d2af2a8b359744ba651 CHIGWELL=61d8210fe87b1c19678bf3ba4fb80041133cf0ef
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONUTF8=1 UV_LINK_MODE=copy UV_NO_CACHE=1 UV_PYTHON_DOWNLOADS=never \
    TIKTOKEN_CACHE_DIR=/vocabulary GRAMGREP=$GRAMGREP CHIGWELL=$CHIGWELL
COPY --from=uv /uv /usr/local/bin/uv
ADD https://github.com/kxddry/gramgrep.git#$GRAMGREP /gramgrep
ADD https://github.com/chigwell/telegram-mcp.git#$CHIGWELL /chigwell
RUN for server in /gramgrep /chigwell; do uv sync --project $server --frozen --no-install-project --no-dev || exit 1; done
# ours, with the packages of the server's image, and the counting of tokens with its vocabulary
COPY requirements.lock /ours/
COPY bench/requirements.lock /bench/
RUN for own in /ours /bench; do uv venv -q $own/.venv && uv pip sync -q -p $own/.venv --require-hashes $own/requirements.lock || exit 1; done \
 && /bench/.venv/bin/python -c "import tiktoken; tiktoken.get_encoding('o200k_base')"
COPY reader /ours/reader
COPY tests /ours/tests
COPY bench /bench
RUN /ours/.venv/bin/python /bench/world.py /bench/prices-december.xlsx
ARG COMMIT=unknown
ENV COMMIT=$COMMIT
ENTRYPOINT ["/bench/.venv/bin/python", "/bench/run.py"]
