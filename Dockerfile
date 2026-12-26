# the pages of the panel; nothing of this stage but the built files gets into the image
FROM node:24-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202 AS panel
WORKDIR /panel
COPY panel/package.json panel/package-lock.json ./
# no install scripts of packages: the build works without them
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY panel ./
RUN npm run build

FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
# every package, transitive ones included, pinned with hashes: pip refuses anything else
COPY requirements.lock .
RUN pip install --no-cache-dir --require-hashes -r requirements.lock
COPY LICENSE NOTICE pyproject.toml ./
COPY schema ./schema
COPY reader ./reader
COPY --from=panel /panel/dist ./reader/web
RUN useradd --system --uid 10002 --no-create-home reader
USER reader
