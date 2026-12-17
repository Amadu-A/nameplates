# Обновление существующего сервиса

Цель: `/home/emelyanova/projects/nameplates`, ветка `main`, репозиторий `git@github.com:neo-term-it/nameplates.git`, контейнер `neoterm-nameplates-web-1`, LAN `http://192.168.55.3:8503`.

Git выполняется владельцем репозитория. Docker Compose автоматически читает серверный `.env` из каталога проекта. Перед пересборкой убедитесь, что он задаёт `NAMEPLATES_BIND_IP=192.168.55.3` и `NAMEPLATES_PORT=8503`. Команда проверки ниже показывает только публикацию контейнера.

```bash
ssh main@aistation
sudo -iu emelyanova
cd /home/emelyanova/projects/nameplates

# Остановиться при неожиданном владельце, ветке, remote или локальных изменениях.
test "$(id -un)" = emelyanova || exit 1
test "$(git branch --show-current)" = main || exit 1
test "$(git remote get-url origin)" = git@github.com:neo-term-it/nameplates.git || exit 1
git status --short
test -z "$(git status --porcelain)" || exit 1
git rev-parse HEAD | tee .git/nameplates-before-update

# Сохранить отображаемую публикацию; не менять .env, bind IP и порт.
docker port neoterm-nameplates-web-1
docker compose config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["services"]["web"]["ports"])'
git pull --ff-only origin main || exit 1
docker compose up -d --build --wait web || exit 1

docker compose ps
docker port neoterm-nameplates-web-1
docker compose exec -T web python scripts/smoke.py
python3 scripts/smoke.py --url http://192.168.55.3:8503
curl -fsS http://192.168.55.3:8503/health
docker compose logs --tail=100 web
```

`smoke.py` проверяет `/health`, страницу, доступность обоих файлов шрифтов, контрольный расчёт, автономный SVG, PDF и DXF. Он использует только стандартную библиотеку Python и ничего не сохраняет. Если контейнер ещё запускается, повторить smoke после его готовности. Проверить, что публикация до и после совпадает. Не подставлять localhost вместо LAN bind при внешнем curl.

С отдельного компьютера локальной сети открыть `http://192.168.55.3:8503`: изменить ширину, строки и порядок, скачать все три формата, открыть DXF в рабочем CAD, напечатать в масштабе 100%, проверить линейкой размеры и отсканировать QR. Для листа меньше шильда выбрать подходящий формат бумаги; автоматическое уменьшение выключить. Сторонние сервисы, общие сети и публикация в Интернет не меняются.

Если нужен откат, использовать записанный commit и пересобрать только этот проект. Рабочее дерево должно оставаться чистым:

```bash
cd /home/emelyanova/projects/nameplates
test -z "$(git status --porcelain)" || exit 1
git switch --detach "$(cat .git/nameplates-before-update)"
docker compose build web
docker compose up -d --no-deps web
curl --fail http://192.168.55.3:8503/health
# После устранения причины: git switch main, затем обычные проверки и пересборка.
```

Не выполнять глобальную очистку Docker, `down -v`, удаление чужих образов/сетей/volumes, перенос проекта или запуск второго опубликованного экземпляра. Серверный `.env` не перезаписывать. Проверочные Docker-образы не являются обновлением production.

## Пилот NEO-22

При разрешённом обновлении применять Compose из той же версии проекта, что и образ. Контейнеру требуется временный том /tmp. При пересоздании контейнера задания удаляются. Согласуйте окно с ПТО, чтобы пользователи успели сохранить черновики. Параметры публикации остаются прежними. См. [квоты и порядок проверки](AUTOFILL.md).
