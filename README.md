# Voxygen — обработка и публикация карты мира

Репозиторий обслуживает отдельный Worker статических ресурсов карты:

- Worker: `voxygen-map-assets`;
- публичный базовый адрес: `https://voxygen-map-assets.counterboard.workers.dev`;
- каталог публикации: `public/`;
- manifest: `/world-map/manifest.json`.

Исходник карты не хранится в этом репозитории. Основной Worker загружает его в GitHub Release репозитория `CounterBoard/Voxygen-map-storage`, после чего запускает workflow этого репозитория.

## Фактическая последовательность публикации

1. Главный инспектор выбирает квадратное изображение PNG, JPEG или WebP размером не более 90 000 000 байт.
2. Frontend отправляет файл в `POST /api/map` основного Worker, передаёт Telegram Init Data, MIME-тип и `X-Map-Size`, показывает прогресс XHR.
3. Основной Worker проверяет роль главного инспектора, MIME-тип, объявленный размер и наличие тела запроса. Файл потоково передаётся в GitHub Release `world-map` через `FixedLengthStream`.
4. Основной Worker запускает GitHub Actions API: workflow `.github/workflows/publish-map.yml`, событие `workflow_dispatch`, ref `main`, inputs `image_url` и `map_version`. Этап считается принятым только при HTTP 204.
5. Только после принятого dispatch основной Worker сохраняет URL исходного Release Asset и MIME-тип в D1 `app_settings` одной batch-операцией. Сама карта и тайлы в D1 не записываются.
6. После успешной D1 batch-записи основной Worker очищает старые image assets Release `world-map`, оставляя исходники моложе 48 часов и текущий asset.
7. Workflow проверяет адрес исходного Release Asset, скачивает его с ограничением 90 000 000 байт и разрешённым HTTPS redirect, не пересылая GitHub token на хост файла.
8. `tools/build_map.py` проверяет версию и изображение, применяет EXIF orientation, требует квадратный растр и генерирует preview и многоуровневые WebP-тайлы Deep Zoom.
9. Workflow публикует каталог `public/` в Cloudflare Worker `voxygen-map-assets` через Wrangler.
10. Frontend опрашивает manifest до 25 минут. Когда `mapVersion` совпадает с ожидаемой версией и preview успешно декодируется, новая карта показывается в приложении.

Загрузка исходника, принятие dispatch, сохранение указателя в D1 и публикация готовых тайлов — отдельные этапы. Успешный ответ основного Worker означает, что исходник сохранён, dispatch принят GitHub и метаданные записаны в D1; это не означает, что pipeline уже завершил генерацию и deploy.

Если upload прошёл, но dispatch не вернул HTTP 204, D1 pointer не обновляется; загруженный source asset может остаться в Release. Если GitHub вернул 204, но D1 batch-запись затем завершилась ошибкой, workflow уже может выполняться независимо от основного Worker и не считается отменённым. В таком случае найдите Actions run по `map_version` и не удаляйте исходный asset, пока workflow может его скачивать. Очистка старых assets выполняется только после успешной D1 batch-записи.

## Формат Deep Zoom

Текущий manifest расположен по адресу:

`GET /world-map/manifest.json`

Основные поля:

- `schemaVersion` — версия схемы manifest;
- `mapVersion` — уникальная версия карты;
- `source.type` — `deepzoom`;
- `source.width`, `source.height` — размеры исходного растра;
- `source.tileSize` — 512 пикселей;
- `source.minLevel` и `source.maxLevel` — границы уровней пирамиды;
- `source.format` — `webp`;
- `source.coordinateSystem` — фиксированные границы Minecraft-мира;
- `source.tileUrlTemplate` — шаблон URL с `{level}`, `{x}`, `{y}`;
- `source.previewUrl` — URL обзорного изображения;
- `generated.tileCount` — количество созданных тайлов.

Тайлы находятся в версионном каталоге:

`/world-map/versions/<mapVersion>/tiles/<level>/<x>_<y>.webp`

Preview:

`/world-map/versions/<mapVersion>/preview.webp`

Геометрия мира не выводится из размера растра. Используется фиксированная система координат блоков Minecraft: X и Z от -3008 до 3007 включительно. Поэтому исходный растр должен быть квадратным, но его разрешение может отличаться от 6016×6016.

## Генератор

Файл: `tools/build_map.py`

Параметры:

- размер тайла — 512×512 пикселей;
- максимальная сторона исходного растра — 8944 пикселя;
- общий предел растра — 80 000 000 пикселей; для квадратного растра это ограничение соответствует максимальной стороне 8944 пикселя и учитывает защитный лимит Pillow от decompression bomb;
- preview ограничивается стороной 1200 пикселей;
- WebP сохраняется без потерь (`lossless=True`);
- каждый уровень строится из исходного изображения с уменьшением в 2 раза на уровень;
- неполные крайние тайлы сохраняют фактический размер, а не дополняются до 512×512;
- версия ограничена символами ASCII: буквы, цифры, точка, подчёркивание и дефис.

Генератор сначала проверяет исходное изображение, затем строит preview и все тайлы во временном каталоге `.version.tmp-*`. Только после успешной генерации завершённый каталог переименовывается в `versions/<mapVersion>`, после чего временный manifest атомарно заменяет `manifest.json`. Поэтому manifest не начинает ссылаться на тайлы до окончания их генерации, а ошибка сборки не удаляет текущую опубликованную версию. Повторный запуск для уже опубликованной и полной версии идемпотентен; конфликт с существующей версией, на которую manifest не указывает, завершается ошибкой без удаления её файлов.

## Безопасная загрузка исходника

Файл `tools/download_release_asset.py` используется workflow перед генератором.

Он:
- принимает только HTTPS URL Release Asset из `CounterBoard/Voxygen-map-storage`;
- допускает только расширения PNG, JPG/JPEG и WebP;
- запрещает query/fragment, userinfo и произвольные пути;
- допускает только HTTPS redirect на allowlist GitHub asset hosts;
- не передаёт `MAP_SOURCE_GITHUB_TOKEN` на asset host;
- запрещает цепочку дополнительных redirect;
- проверяет `Content-Length`, если он присутствует;
- ограничивает фактически скачанные байты 90 000 000;
- удаляет частичный файл при ошибке и отклоняет пустой ответ.

Само содержимое изображения затем проверяет Pillow в генераторе: фактический формат должен быть PNG, JPEG или WebP; неподдерживаемый/повреждённый файл не может завершить сборку.

## Кэширование и HTTP

Файл `public/_headers` задаёт:

- `/world-map/versions/*`: CORS для чтения, `nosniff`, `Cache-Control: public, max-age=31536000, immutable`;
- `/world-map/manifest.json`: `Cache-Control: no-store` и CORS.

Manifest не кэшируется, чтобы клиент мог обнаружить новую версию. URL тайлов и preview содержат `mapVersion`, поэтому опубликованные ресурсы конкретной версии неизменяемы и могут долго храниться в браузерном/edge cache.

Worker использует Workers Static Assets (`assets.directory = ./public`, `run_worker_first = false`). Файл `src/index.js` является fallback для запросов, которые не соответствуют опубликованному статическому ресурсу; он возвращает 404.

## Секреты и конфигурация

Secrets репозитория:

- `CLOUDFLARE_API_TOKEN` — право публикации Worker;
- `CLOUDFLARE_ACCOUNT_ID` — Cloudflare Account ID;
- `MAP_SOURCE_GITHUB_TOKEN` — необязательный read token, нужен только если репозиторий исходников приватный.

Secrets основного Worker `voxygen`:

- `GITHUB_TOKEN` — загрузка Release Asset в `Voxygen-map-storage`;
- `MAP_PIPELINE_GITHUB_TOKEN` — запуск workflow в `Voxygen-map-assets`, разрешение Actions: read/write.

Обычные переменные основного Worker:

- `GITHUB_OWNER = CounterBoard`;
- `GITHUB_REPO = Voxygen-map-storage`;
- `GITHUB_RELEASE_TAG = world-map`.

Значения секретов не хранятся в коде и не должны попадать в логи или inputs workflow.

## Проверки

Workflow `.github/workflows/validate-map-pipeline.yml` запускается при push в `main`, при push в feature-ветку проверки геометрии и при pull request в `main`. Он выполняет:

```bash
python -m unittest discover -s tests -p 'test_*.py' -v
```

Тесты проверяют:
- фиксированную систему координат мира;
- генерацию manifest на квадратном изображении;
- отказ от неквадратного растра;
- наличие и декодируемость WebP-тайлов;
- ожидаемое количество тайлов и размеры preview;
- отказ от небезопасного идентификатора версии;
- сохранение текущего manifest и тайлов при ошибке нового исходника;
- отказ перезаписывать существующую версию, если manifest указывает на другую;
- идемпотентный повтор уже опубликованной полной версии;
- отказ от растра, превышающего общий pixel budget, до преобразования в RGBA;
- allowlist URL/redirect при скачивании Release Asset;
- запрет передачи токена на хост загрузки;
- ограничения объявленного и фактического размера;
- удаление неполного файла при ошибке.

Workflow `.github/workflows/publish-map.yml` — отдельный workflow публикации. Он запускается по `workflow_dispatch` и действительно развёртывает статические ресурсы в Cloudflare. Его успешное выполнение подтверждает завершение конкретного запуска публикации, но не заменяет проверку доступности ресурсов из пользовательского клиента.

## Исходные репозитории

- Основное приложение: https://github.com/CounterBoard/Voxygen
- Pipeline и статические ресурсы: https://github.com/CounterBoard/Voxygen-map-assets
- Исходники карт: https://github.com/CounterBoard/Voxygen-map-storage
- Release исходной карты: https://github.com/CounterBoard/Voxygen-map-storage/releases/tag/world-map


## Границы production/runtime-проверки (проверка исходников 4 декабря 2026)

4 декабря 2026 повторно сверены исходники генератора и загрузчика Release Asset, manifest contract, `public/_headers`, `wrangler.jsonc`, workflow проверки и workflow публикации. Эта проверка подтверждает согласованность описания с текущими файлами репозитория, но не является production runtime-аудитом. Статические тесты и source review не доказывают фактическое поведение Cloudflare edge.

Остаются отдельные runtime-проверки:

- GET manifest, preview и контрольных tiles непосредственно с production Worker;
- фактические `Content-Type`, `Cache-Control`, `Access-Control-Allow-Origin`, `X-Content-Type-Options` и conditional request/ETag;
- соответствие `mapVersion`, `tileCount`, уровней и URL реальным опубликованным файлам;
- поведение загрузчика в Telegram Android WebView при повороте, resize, pinch и pan;
- публикация после dispatch, принятого GitHub, но при сбое D1 commit или deploy;
- повторные и конкурентные dispatch с разными mapVersion.

Production deployment и загрузка новой карты не выполняются в рамках статического аудита. Успешный CI workflow подтверждает тесты и dry-run, но не является доказательством доступности production tiles.

Связанная документация основного приложения: [центральный каталог](https://github.com/CounterBoard/Voxygen/blob/main/docs/README.md), [архитектура](https://github.com/CounterBoard/Voxygen/blob/main/docs/ARCHITECTURE.md), [публикация карты](https://github.com/CounterBoard/Voxygen/blob/main/docs/features/WORLD_MAP_PUBLICATION.md) и [полная функциональная спецификация](https://github.com/CounterBoard/Voxygen/blob/main/Functional_System.txt). Основная матрица авторизации относится к API приложения; этот репозиторий отвечает за генерацию и публикацию map-assets и не хранит пользовательские роли или D1.
