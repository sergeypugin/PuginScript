# Инструментарий PuginScript

## Оглавление

- [Конфигурация](#конфигурация)
- [Python](#python)
  - [Установка зависимостей](#установка-зависимостей)
  - [Python 3.14](#python-314)
  - [pytest](#pytest)
    - [Golden-файлы](#golden-файлы)
  - [pyright](#pyright)
  - [ruff](#ruff)
- [Не Python](#не-python)
  - [.editorconfig](#editorconfig)
  - [rumdl](#rumdl)
  - [lychee](#lychee)
  - [pre-commit](#pre-commit)
  - [GitHub Actions](#github-actions)
- [Запуск](#запуск)

## Конфигурация

Центр настройки Python-проекта -- [pyproject.toml](../pyproject.toml): помимо сборки пакета, он содержит секции pytest, pyright и ruff.

Помимо этого:
- [.editorconfig](../.editorconfig) -- конфигурация редактора
- [.rumdl.toml](../.rumdl.toml) -- конфигурация линтера markdown
- [lychee.toml](../lychee.toml) -- проверки ссылок
- [.pre-commit-config.yaml](../.pre-commit-config.yaml) -- локальные проверки перед коммитом и push
- [.github/workflows/](../.github/workflows/) -- конфигурация GitHub Actions

## Python

Настройки -- в [pyproject.toml](../pyproject.toml).

### Установка зависимостей

> [!note]
> - Использование `python -m` -- страховка от нескольких версий на одной машине
> - Все зависимости -- внутри [pyproject.toml](../pyproject.toml)

Из корня проекта:
```bash
python -m pip install -e ".[dev]"
```
Непонятные флаги:
- `-e` -- editable-режим: вместо копии кода в site-packages pip оставляет ссылку на исходники, поэтому инструменты видят правки без переустановки
- `.` -- источником берётся текущая папка: pip читает её [pyproject.toml](../pyproject.toml) и делает модуль `src` импортируемым из этого окружения
- `[dev]` -- дополнительная группа зависимостей из `[project.optional-dependencies]`: pre-commit, pytest, pyright, ruff и rumdl

Отдельного файла зависимостей (по типу `requirements.txt`) у проекта нет. `pip` сам читает [pyproject.toml проекта](../pyproject.toml) и осуществляет сборку; подробности -- в [документации pip](https://pip.pypa.io/en/stable/reference/build-system/) и [документации по pyproject.toml](https://packaging.python.org/en/latest/guides/writing-pyproject-toml/).

### Python 3.14

Проект требует Python 3.14 или новее.

> Причина -- [PEP 649](https://peps.python.org/pep-0649/). PEP (Python Enhancement Proposal) -- официальный процесс предложений по развитию Python: каждый PEP описывает одно изменение языка или инфраструктуры. PEP 649 предлагает вычислять аннотации отложенно, и с Python 3.14 это поведение стало стандартным: выражения в аннотациях не вычисляются при объявлении класса или функции, а вычисляются только тогда, когда их кто-то запросил. В 3.13 и старше аннотации вычислялись сразу, поэтому ссылка на класс, объявленный ниже по файлу, роняла импорт с `NameError`.

### pytest

Запуск:
```bash
python -m pytest
```

Тесты лежат в [tests/](../tests/):
- [tests/frontend/tests/](../tests/frontend/tests/): лексер, парсер, семантика и golden-тесты AST
- [tests/backend/tests/](../tests/backend/tests/): кодоген, кодирование ISA и модель процессора

> Файлы из [examples/](../examples/) используются одновременно и как примеры, и как входы golden-тестов.

#### Golden-файлы

Эталоны -- зафиксированные в репозитории файлы, с которыми тесты сверяют вывод транслятора и модели:
- [AST](../tests/frontend/ast_goldens/)
- [машинные прогоны](../tests/backend/machine_goldens/) -- папка на программу: исходник (+ включаемые `.h`), `.bin`, `.lst` и `.journal.toml` с прогоном; сводка прогона -- в `.toml`

Пересобирает их один скрипт -- [tests/generate_goldens.py](../tests/generate_goldens.py), запуск вручную с корня проекта.

Для golden-файлов был выбран формат TOML, т.к.:
- есть комментарии и многострочный текст (`"""..."""`), а дубликаты ключей выдают ошибку, а не берутся молча, как в JSON (неизвестные поля парсер пропускает, поэтому тесты сверяют ключи явно)
- есть hex-литералы `0x...` -- удобно для машинных слов и статики
- чтение -- `tomllib` из stdlib; писателя в stdlib нет, поэтому [generate_goldens.py](../tests/generate_goldens.py) сериализует сам

### pyright

За типы отвечает pyright в режиме `strict`.

***Почему pyright?***
- [mypy](https://mypy-lang.org/) -- с его режимом `--strict` проверок довольно мало
- [basedpyright](https://docs.basedpyright.com/) -- форк `pyright`, строже всех; но его режим `recommended` запрещает сам `Any` (а он нужен для [src/translator/runtime_helpers.py](../src/translator/runtime_helpers.py), который работает с [src/translator/codegen.py](../src/translator/codegen.py)), а в режиме `standard` он практически не отличается от `pyright`
- [ty](https://docs.astral.sh/ty/) (авторы ruff) / [pyrefly](https://pyrefly.org) (Meta) -- невероятно быстрые, но слишком "молоды" + слабые проверки
- [pyright](https://microsoft.github.io/pyright/) -- 81 правило вида `report*`, все перечислены в [документации конфигурации](https://microsoft.github.io/pyright/#/configuration), `strict` включает почти все сразу. Среди них есть проверки, которых у mypy нет вовсе: `reportPrivateUsage` запрещает лезть в приватные поля чужих классов, `reportUnnecessaryIsInstance` ловит `isinstance` по типу, который и так известен:
  ```python
  class Codegen:
      def __init__(self) -> None:
          self._labels: list[str] = []

  cg = Codegen()
  print(cg._labels)
  ```

  `mypy --strict` отвечает:
  ```bash
  Success: no issues found in 1 source file
  ```
  `pyright` в том же режиме выдаёт:
  ```bash
  error: "_labels" is protected and used outside of the class in which it is declared (reportPrivateUsage)
  ```
  При этом строгость у `pyright` в меру: как уже было сказано выше, в коде есть применение `Any`. Этот тип он не запрещает -- там, где тип честно неизвестен, значение помечается `Any` руками, и проверка продолжается.

### ruff

Линтер, статический анализатор исходников.

Запуск:
```bash
python -m ruff check .
python -m ruff check . --fix
```

Набор правил -- `select = ["E", "F", "I", "UP", "B", "W"]`. Каждая буква -- префикс группы правил, унаследованной от классического линтера, который ruff переписал с нуля:

| Префикс | Откуда | Что ловит |
| --- | --- | --- |
| E | [pycodestyle](https://pycodestyle.pycqa.org/) | стиль по PEP 8 |
| W | [pycodestyle](https://pycodestyle.pycqa.org/) | стилевые предупреждения: пробелы в конце строк, лишние пустые строки |
| F | [pyflakes](https://github.com/PyCQA/pyflakes) | вероятные баги |
| I | [isort](https://pycqa.github.io/isort/) | порядок импортов |
| UP | [pyupgrade](https://github.com/asottile/pyupgrade) | устаревший синтаксис |
| B | [flake8-bugbear](https://github.com/PyCQA/flake8-bugbear) | частые грабли |

Это типовой стартовый набор: F и B ловят баги, E и W держат базовый стиль, I делает импорты одинаковыми, UP тянет синтаксис к целевой версии Python. Недопустимые escape-последовательности в строках ловит сам Python с `SyntaxWarning`, поэтому отдельная группа для них не нужна. Дефолтный набор ruff ещё скромнее -- только E4, E7, E9 и F; расширить наш список -- одна строка в конфиге. Полный каталог правил -- [docs.astral.sh/ruff/rules](https://docs.astral.sh/ruff/rules/).

## Не Python

### .editorconfig

Настройки -- в [.editorconfig](../.editorconfig).

Файл задаёт базовые соглашения редактора для всех файлов: UTF-8, перевод строки в конце файла, без пробелов в конце строк, в коде отступ в 4 пробела. CI проверяет его отдельным workflow [editorconfig.yml](../.github/workflows/editorconfig.yml).

Локально всё проверяет (и по возможности исправляет) тот же [editorconfig-checker](https://github.com/editorconfig-checker/editorconfig-checker), что и в CI; версия -- та же, что закреплена в workflow. `go run` скачивает и собирает инструмент на лету, отдельно ставить его не нужно. Запуск из корня проекта:
```bash
go run github.com/editorconfig-checker/editorconfig-checker/v4/cmd/editorconfig-checker@v4.0.2 --fix
```
Без `--fix` останется только проверка. Правит он сам немного: конечные пробелы, переводы строк и перевод строки в конце файла; отступы, длину строк и кодировку он только находит, их правят вручную.

### rumdl

Настройки -- в [.rumdl.toml](../.rumdl.toml).

[rumdl](https://github.com/rvben/rumdl) -- линтер и форматтер Markdown. Он проверяет Markdown-файлы и совместимые расширения, но не Python, YAML или произвольные текстовые файлы. Ставится вместе с остальными зависимостями -- входит в группу `[dev]` в [pyproject.toml](../pyproject.toml), хотя сам написан на Rust и к Python отношения не имеет.

В конфиге отключены MD007, MD013, MD031 и MD032; причины и примеры оставлены комментариями рядом с настройками. MD076 не отключён: он требует tight-стиль между пунктами списка и разрешает пустые строки между абзацами одного пункта. MD060 здесь не включён: это opt-in-правило для форматирования таблиц, поэтому оно выключено самим rumdl по умолчанию.

Идентификаторы правил не образуют последовательность от 1: rumdl сохраняет нумерацию семейства markdownlint, где правила добавлялись в разное время, а некоторые номера не заняты. Номер -- это стабильное имя правила, а не позиция в списке.

Запуск из корня проекта:
```bash
rumdl check .
rumdl check . --fix
```

`--fix` исправляет только нарушения, для которых у rumdl есть автофикс. Например, MD040 может добавить язык fenced code block, а alt-текст изображения по содержанию картинки инструмент надёжно вывести не может и его задаёт автор.

### lychee

Настройки -- в [lychee.toml](../lychee.toml).

[lychee](https://github.com/lycheeverse/lychee) -- асинхронный проверяльщик ссылок. Он извлекает ссылки из Markdown, HTML, CSS, XML и текстовых файлов, проверяет локальные пути и внешние URL. Для внешнего URL он проверяет фактический HTTP-ответ, а не только ссылки на GitHub; по умолчанию принимаются успешные ответы 2xx. Фрагменты `#section` проверяются как якоря, если целевой документ отдаёт такой заголовок. JavaScript lychee не выполняет, поэтому docsify-роуты вроде `#/configuration` из HTML проверить нельзя.

Ставится отдельно, в pip-зависимостях его нет. Для совпадения с CI локально нужен lychee v0.24.2. Список команд для установки есть на [странице установки](https://github.com/lycheeverse/lychee#installation), либо можно скачать конкретный файл со [страницы релизов](https://github.com/lycheeverse/lychee/releases).

Запуск из корня проекта:
```bash
lychee .
```

Для подробного отчёта:
```bash
lychee -vv --no-progress . # подробный вывод
lychee --format json --no-progress . > lychee-report.json # JSON-отчёт
```

`-vv` выводит результат по каждой ссылке и детали редиректов. JSON-отчёт группирует неуспешные результаты в `error_map`, `timeout_map`, `excluded_map` и другие поля, что удобно фильтровать.

### pre-commit

Настройки -- в [.pre-commit-config.yaml](../.pre-commit-config.yaml).

[pre-commit](https://pre-commit.com/) -- фреймворк для запуска локальных проверок из Git-хуков. Конфигурация повторяет инструменты из GitHub Actions, но разделяет их по времени запуска:
- перед каждым коммитом запускаются ruff, rumdl и editorconfig-checker
- перед `git push` запускаются pytest, pyright и lychee

Так быстрые проверки не задерживают каждый коммит, а тесты, строгая проверка типов и сетевые запросы выполняются перед отправкой изменений. GitHub Actions всё равно запускаются после push и остаются обязательной проверкой: локальные хуки можно пропустить через `--no-verify`, а результат lychee зависит от доступности внешних сайтов.

Установка вместе с остальными dev-зависимостями:
```bash
python -m pip install -e "[dev]"
python -m pre_commit install
```

`pre-commit install` устанавливает оба типа хуков, потому что они перечислены в `default_install_hook_types`. Для ручного запуска:
```bash
python -m pre_commit run --all-files
python -m pre_commit run --hook-stage pre-push --all-files
```

Хуки выполняют проверки без `--fix`, как и CI. Автоисправления остаются отдельными командами ruff и rumdl. Для локального запуска должны быть доступны `lychee` в `PATH` и `go`, который нужен хуку editorconfig-checker; сам editorconfig-checker запускается в закреплённой версии через `go run`.

### GitHub Actions

- Workflow [python.yml](../.github/workflows/python.yml) на каждый push и PR ставит Python 3.14 и по порядку запускает три проверки: `ruff check .`, `pytest`, `pyright`.
- Workflow [markdown.yml](../.github/workflows/markdown.yml) проверяет Markdown через rumdl и ссылки через lychee.

## Запуск

Три точки входа: `puginscript` из `[project.scripts]`, `python -m src.translator` и `python -m src.machine`:
```bash
puginscript program.ps               # трансляция + модель
python -m src.translator program.ps  # только трансляция
python -m src.machine program.bin    # только модель
```
