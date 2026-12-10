FROM node:22-bookworm-slim AS frontend
WORKDIR /app
COPY package*.json ./
RUN npm ci --no-audit --no-fund
COPY index.html tsconfig.json vite.config.ts ./
COPY public ./public
COPY src ./src
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TAVRENIQ_DB=/data/tavreniq.sqlite3
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt && useradd --uid 10001 --create-home tavreniq && mkdir /data && chown 10001 /data
COPY backend ./backend
COPY public ./public
COPY --from=frontend /app/dist ./dist
USER 10001
EXPOSE 8000
CMD ["sh","-c","exec uvicorn backend.app:create_app --factory --host 0.0.0.0 --port ${PORT:-8000}"]
