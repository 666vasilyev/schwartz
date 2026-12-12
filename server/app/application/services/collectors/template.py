"""
Шаблон клиента-сборщика: инструкции по сборке/развёртыванию docker-образа и заготовка VPN-конфига.

Образ клиента собирается вручную на машине с docker (`docker build` + `docker save`) и
кладётся в смонтированную папку `collector_template/` — сервер только отдаёт готовый файл.
VPN-конфиг здесь — ШАБЛОН (WireGuard) с плейсхолдерами: реальные ключи и адреса выдаёт
администратор сети, сервер их не генерирует.
"""
from __future__ import annotations

IMAGE_TAG = "schwartz-collector:latest"

BUILD_INSTRUCTIONS = f"""\
Сборка образа клиента (на машине с docker, в корне репозитория):

  docker build -f client/Dockerfile -t {IMAGE_TAG} .
  mkdir -p collector_template
  docker save {IMAGE_TAG} -o collector_template/collector-client.tar

Папка ./collector_template смонтирована в контейнер server (docker-compose.yml:
./collector_template:/app/collector_template:ro). После появления файла перезапуск не нужен —
GET /api/v1/collectors/template/image начнёт отдавать его сразу.
"""

DEPLOY_INSTRUCTIONS = f"""\
Развёртывание нового клиента на другой машине:

  1. Скачать образ: GET /api/v1/collectors/template/image  (файл collector-client.tar)
  2. docker load -i collector-client.tar
  3. (если клиент в другой сети) поднять VPN по шаблону GET /api/v1/collectors/template/vpn-config
  4. Создать .env по примеру из этого ответа (env_example) и запустить:
       docker run -d --name collector --env-file .env -p 8080:8080 {IMAGE_TAG}
  5. При старте клиент сам вызовет POST /api/v1/collectors/register и появится в GET /api/v1/collectors и в GET /api/v1/collection/workers (kind=remote)
     (online=true, пока идёт heartbeat). Регистрация требует общий секрет COLLECTOR_SHARED_SECRET.

Важно: пока что реестр носит информационный характер — шедулер сервера собирает через
COLLECTOR_BASE_URL; распределение задач между зарегистрированными клиентами не включено.
"""

ENV_EXAMPLE = """\
# Общий секрет — такой же, как COLLECTOR_SHARED_SECRET на сервере
COLLECTOR_SHARED_SECRET=change-me

# Регистрация на сервере (если SERVER_URL пуст — клиент работает автономно, как раньше)
SERVER_URL=http://<адрес-сервера-в-vpn>:8001
COLLECTOR_NAME=collector-02
# Адрес, по которому сервер достучится до ЭТОГО клиента
COLLECTOR_PUBLIC_URL=http://<vpn-адрес-клиента>:8080
COLLECTOR_VPN_ADDRESS=<vpn-адрес-клиента>
COLLECTOR_PLATFORMS=vk,rss,telegram

# Прокси для Telegram (если нужен)
PROXY=
TELEGRAM_API_ID=0
TELEGRAM_API_HASH=
TELEGRAM_SESSION_STRING=

# БД клиента (используется только VK-частью, адрес/пароль — свои)
POSTGRES_HOST=
POSTGRES_PORT=5432
POSTGRES_DB=
POSTGRES_USER=
POSTGRES_PASSWORD=
"""

VPN_TEMPLATE = """\
# ШАБЛОН VPN-конфига клиента-сборщика (WireGuard). Это заготовка: значения в <...> выдаёт
# администратор сети. Ключи сервером не генерируются и здесь не хранятся.
[Interface]
PrivateKey = <PRIVATE_KEY_КЛИЕНТА>
Address = <VPN_АДРЕС_КЛИЕНТА>/32
DNS = <DNS_В_VPN>

[Peer]
PublicKey = <PUBLIC_KEY_VPN_СЕРВЕРА>
PresharedKey = <PRESHARED_KEY_ОПЦИОНАЛЬНО>
Endpoint = <ВНЕШНИЙ_АДРЕС_VPN_СЕРВЕРА>:51820
AllowedIPs = <ПОДСЕТЬ_VPN>/24
PersistentKeepalive = 25
"""
