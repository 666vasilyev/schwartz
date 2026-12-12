# Шаблон клиента-сборщика

Сюда кладётся `collector-client.tar` — docker-образ клиента (`docker save`).
Папка смонтирована в контейнер `server` только на чтение; сервер отдаёт файл ручкой
`GET /api/v1/collectors/template/image`. Шаблон VPN-конфига: `GET /api/v1/collectors/template/vpn-config`.

## Сборка (в корне репозитория, на машине с docker)

    docker build -f client/Dockerfile -t schwartz-collector:latest .
    docker save schwartz-collector:latest -o collector_template/collector-client.tar

Сам `.tar` в git не коммитится (см. .gitignore).

## Запуск нового клиента

    docker load -i collector-client.tar
    docker run -d --name collector --env-file .env -p 8080:8080 schwartz-collector:latest

Пример `.env` нового клиента:

    COLLECTOR_SHARED_SECRET=<как на сервере>
    SERVER_URL=http://<адрес-сервера-в-vpn>:8001
    COLLECTOR_NAME=collector-02
    COLLECTOR_PUBLIC_URL=http://<vpn-адрес-клиента>:8080
    COLLECTOR_VPN_ADDRESS=<vpn-адрес-клиента>
    COLLECTOR_PLATFORMS=vk,rss,telegram
    PROXY=
    TELEGRAM_API_ID=0
    TELEGRAM_API_HASH=
    TELEGRAM_SESSION_STRING=
    POSTGRES_HOST=
    POSTGRES_DB=
    POSTGRES_USER=
    POSTGRES_PASSWORD=

При старте клиент вызывает `POST /api/v1/collectors/register` и появляется в
`GET /api/v1/collection/workers` (`kind=remote`, `is_running=true`, пока идут регистрации раз в минуту).
Пока что это только видимость: шедулер собирает через `COLLECTOR_BASE_URL`.
