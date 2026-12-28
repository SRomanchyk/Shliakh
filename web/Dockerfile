# Образ кабінетів Next.js для розробки (docker compose). Не для роботи в інтернеті.
FROM node:26-slim

ENV NEXT_TELEMETRY_DISABLED=1

WORKDIR /app

# Спершу лише списки пакетів — так Docker не перевстановлює їх при кожній зміні коду.
COPY package.json package-lock.json ./
RUN npm ci

COPY . .

EXPOSE 3000

# Режим розробки, доступний з комп'ютера (0.0.0.0), а не лише всередині контейнера.
CMD ["npm", "run", "dev", "--", "--hostname", "0.0.0.0", "--port", "3000"]
