"""
Шаблон клиента-сборщика: инструкция по сборке docker-образа и заготовка VPN-конфига.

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
