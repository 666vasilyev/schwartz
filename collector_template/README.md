# Шаблон клиента-сборщика

Сюда кладётся `collector-client.tar` — docker-образ клиента (`docker save`).
Папка смонтирована в контейнер `server` только на чтение; сервер отдаёт файл ручкой
`GET /api/v1/collectors/template/image`.

Сборка (в корне репозитория, на машине с docker):

    docker build -f client/Dockerfile -t schwartz-collector:latest .
    docker save schwartz-collector:latest -o collector_template/collector-client.tar

Сам `.tar` в git не коммитится (см. .gitignore).
