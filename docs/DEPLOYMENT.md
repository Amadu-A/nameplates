# Обновление существующего сервиса

Цель: `/home/emelyanova/projects/nameplates`, ветка `main`, репозиторий `git@github.com:neo-term-it/nameplates.git`, контейнер `neoterm-nameplates-web-1`, LAN `http://192.168.55.3:8503`.

Git выполняется владельцем репозитория. Во время проверки SSH под `main` работал, но `sudo -n -iu emelyanova` вернул `interactive authentication is required`; прямой SSH под `emelyanova` отклонён. Для обновления необходимо интерактивно аутентифицироваться в sudo. Пароль не следует записывать в команды или передавать в репозиторий.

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
previous_commit=$(git rev-parse HEAD)
printf '%s\n' "$previous_commit" | tee .git/nameplates-before-neo21

# Сохранить отображаемую публикацию; не менять .env, bind IP и порт.
docker inspect --format '{{json .HostConfig.PortBindings}}' neoterm-nameplates-web-1
docker compose config --quiet || exit 1
git pull --ff-only origin main || exit 1
docker compose config --quiet || exit 1
docker compose build web || exit 1
docker compose up -d --no-deps web || exit 1

docker compose ps
docker inspect --format '{{json .HostConfig.PortBindings}}' neoterm-nameplates-web-1
docker compose exec -T web python scripts/smoke.py
curl --fail http://192.168.55.3:8503/health
docker compose logs --tail=100 web
```

`smoke.py` проверяет `/health`, страницу, доступность обоих файлов шрифтов, контрольный расчёт, автономный SVG, PDF и DXF. Он использует только стандартную библиотеку Python и ничего не сохраняет. Если контейнер ещё запускается, повторить smoke после его готовности. Проверить, что публикация до и после совпадает. Не подставлять localhost вместо LAN bind при внешнем curl.

С отдельного компьютера локальной сети открыть `http://192.168.55.3:8503`: изменить ширину, строки и порядок, скачать все три формата, открыть DXF в рабочем CAD, напечатать в масштабе 100%, проверить линейкой размеры и отсканировать QR. Для листа меньше шильда выбрать подходящий формат бумаги; автоматическое уменьшение выключить. Сторонние сервисы, общие сети и публикация в Интернет не меняются.

Если нужен откат, использовать записанный commit и пересобрать только этот проект. Рабочее дерево должно оставаться чистым:

```bash
cd /home/emelyanova/projects/nameplates
test -z "$(git status --porcelain)" || exit 1
git switch --detach "$(cat .git/nameplates-before-neo21)"
docker compose build web
docker compose up -d --no-deps web
curl --fail http://192.168.55.3:8503/health
# После устранения причины: git switch main, затем обычные проверки и пересборка.
```

Не выполнять глобальную очистку Docker, `down -v`, удаление чужих образов/сетей/volumes, перенос проекта или запуск второго опубликованного экземпляра. Серверный `.env` не перезаписывать. Проверочные Docker-образы не являются обновлением production.
