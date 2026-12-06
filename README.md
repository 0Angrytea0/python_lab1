# Программирование на Python

В [первой лабораторной](REPORT.md) реализован приём сдач. Во [второй лабораторной](REPORT_LAB2.md) для принятой работы подбираются похожие решения других студентов. В отчёте приведены разбор совпавших строк, сравнение токенов с AST и результаты измерений.

## ЛР 3. Очередь анализа и SQLite

Команды выполняются из корня проекта в PowerShell с Python 3.12 или новее. Для сохранения истории используется файл `school_lab.sqlite3` в текущей папке. Каждая команда открывает базу заново.

```powershell
$env:PYTHONPATH = (Resolve-Path .\src).Path
python -m school_lab submit data/submissions.jsonl
$job = python -m school_lab analyze --submission-id sub-001 --assignments data/assignments.json --analyzer length --key first-length | ConvertFrom-Json
python -m school_lab status $job.job_id
python -m school_lab report $job.job_id
```

Другой файл базы указывается параметром `--db` при каждом вызове. Повтор с тем же ключом и теми же параметрами возвращает сохранённое задание. Для новой попытки после ошибки нужен новый ключ. Пакетный запуск с сохранением результатов выполняется так:

```powershell
python -m school_lab batch data/submissions.jsonl --assignments data/assignments.json --concurrency-limit 3 --queue-limit 20 --timeout 10 --db school_lab.sqlite3
python -m unittest discover -s tests -p "test_lab3*.py" -v
python tools/defense_lab3.py
python tools/benchmark_lab3.py
```

В [отчёте ЛР 3](REPORT_LAB3.md) приведены результаты отмены, записи с откатом, чтения из нового процесса и замеров на 20 заданиях.

## Запуск ЛР 2

Из корня проекта в PowerShell с Python 3.12:

```powershell
$env:PYTHONPATH = (Resolve-Path .\src).Path
python -m school_lab compare data/submissions.jsonl --assignments data/assignments.json --query sub-001 --top 1
python -m unittest discover -s tests -p "test_lab2*.py" -v
python tools/evaluate_lab2.py
python tools/benchmark_lab2.py
```

Разметка хранится в `data/lab2/`. Сценарии сохраняют [оценки пар](results/lab2/quality.json) и [замеры времени и памяти](results/lab2/benchmark.json). Для проверки обеих лабораторных в окружении с установленным расширением из `plugins/declaration` применяется `python -m unittest discover -s tests -v`.

## ЛР 1. Приём работ и расширяемые анализаторы

Траектория: **Python Core**. Выполнены этапы А и Б. Дополнительно: внешний анализатор через entry points и типизированный декоратор измерения времени.

Проект рассчитан на Python 3.12+. При выполнении не нужны сторонние библиотеки. Для запуска готовых wheel не нужен интернет.

## Быстрый запуск в Windows PowerShell

Команды выполняются в терминале из корня проекта. Для окружения `.venv` с установленными пакетами проекта проверка выполняется так:

```powershell
.\.venv\Scripts\python.exe tools\verify.py
```

На другом компьютере с Python 3.12+:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --no-index --no-deps dist/school_lab_core-1.0.0-py3-none-any.whl dist/school_lab_declaration-1.0.0-py3-none-any.whl
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe tools/verify.py
```

Альтернатива: `powershell -ExecutionPolicy Bypass -File .\RUN_LAB.ps1`. Скрипт создаёт окружение при необходимости, устанавливает оба локальных wheel и запускает проверки. Настройки системы не изменяются.

## Демонстрация

Успешный импорт 12 сдач:

```powershell
.\.venv\Scripts\python.exe -m school_lab import data/submissions.jsonl
```

Повторный импорт в тот же репозиторий в рамках одного процесса: 12 принятых и 12 дубликатов:

```powershell
.\.venv\Scripts\python.exe -m school_lab import data/submissions.jsonl data/submissions.jsonl
```

Частичный успех, повреждённый JSON и конфликт:

```powershell
.\.venv\Scripts\python.exe -m school_lab import data/mixed.jsonl
```

Результат: `accepted=["sub-001","sub-002"]`, `duplicate=["sub-001"]`, ошибки в строках 2, 4 и 5. Код завершения **1 ожидаем**: корректные строки при этом обработаны.

Два анализатора, 24 отчёта:

```powershell
.\.venv\Scripts\python.exe -m school_lab analyze data/submissions.jsonl --assignments data/assignments.json
```

Подключение внешнего анализатора декларации, всего 36 отчётов:

```powershell
.\.venv\Scripts\python.exe -m school_lab analyze data/submissions.jsonl --assignments data/assignments.json --with-declaration
```

Для выбора одного анализатора используется параметр `--analyzer template`. Команда `school-lab` после активации окружения эквивалентна `python -m school_lab`.

Проверка сдач с кодом без пояснения выполняется командой

```powershell
.\.venv\Scripts\python.exe -m school_lab analyze data/submissions.jsonl --assignments data/assignments.json --analyzer missing-explanation
```

MissingExplanationAnalyzer подключён регистрацией в build_application. При непустом code и пустом после strip() text возвращается rubric_feedback со score=null и review_required=true. Центральный сервис для его подключения не изменялся.

Коды завершения: 0 - успешно; 1 - есть ошибки отдельных записей или анализов; 2 - ошибка файла, конфигурации заданий или загрузки расширения. Ошибки данных выводятся в JSON, ошибки использования командной строки обрабатывает argparse.

## Структура

```text
src/school_lab/        модели, parser, сервисы, источники, анализаторы, CLI
plugins/declaration/   отдельный устанавливаемый пакет третьего анализатора
tests/                unit, контрактные и интеграционные проверки
data/                 учебные входные файлы
materials/            исходные примеры
results/              реальные выводы команд и измерения
tools/verify.py        воспроизводимый сквозной запуск
tools/defense_demo.py  демонстрации, включённые в отчёт
tools/reproduce_data.py подготовка входных файлов
REPORT.md             отчёт
DEFENSE.md            краткие команды для повторного запуска
AI_USAGE.md           контракт и обработка поля ai_declaration
dist/                 два готовых wheel
```

## Принятые правила

- Все поля Submission и вложенной декларации обязательны, неизвестные поля отклоняются. Версия схемы - строго `int` со значением 1; `True` не принимается как 1.
- Дата разбирается `datetime.fromisoformat`, наличие часового пояса обязательно. Оригинальная строка даты сохраняется.
- Идентификаторы проверяются через `strip()`, но не нормализуются; пробелы остаются значимыми для идентификатора и хеша. Исходные `text` и `code` сохраняются целиком.
- При `used=true` обязательны непустые `tool` и `purpose`. Значение `verified_by_student` из входа сохраняется без автоматического подтверждения.
- SHA-256 вычисляется по всей валидной сдаче: JSON с отсортированными ключами, UTF-8, без лишних разделителей. Совпадение идентификатора и хеша возвращает ранее принятый объект; другое содержимое вызывает `conflict`.
- Пустая физическая строка JSONL является ошибкой `invalid_json`; `null` - ошибкой схемы. Повтор ключа, NaN и Infinity запрещены.
- Число, превышающее ограничение JSON-декодера, даёт invalid_json для конкретной строки. Недопустимая Unicode-последовательность в строковом поле отклоняется как schema_error до хеширования. В обоих случаях импорт продолжается, исходные строки не переписываются.
- JSONLSource ограничивает строку 1 000 000 символов, включая завершающий перевод строки. Предел настраивается в конструкторе. Слишком длинная строка пропускается с `input_limit`, следующая сохраняет физический номер.
- JSONLSource владеет открытым файлом. Файл закрывается при выходе из `with`, включая исключение и выход после `break`. Сам `break` внутри `with` не закрывает файл немедленно.
- StringIOSource принимает готовый io.StringIO. Владельцем потока остаётся вызывающий код: источник его не закрывает. Каждый open() начинает чтение с начала; при завершении, раннем выходе и исключении восстанавливается позиция, сохранённая перед входом. Итератор после выхода из контекста закрыт.
- LengthAnalyzer считает непустые строки отдельно в `text` и `code`. TemplateAnalyzer ищет точные последовательности полных строк в `code`, включая перекрывающиеся совпадения. Пробелы учитываются; конечный перевод строки не добавляет строку. Пустой шаблон не совпадает со всем файлом.
- Разрешённый шаблон определяется заданием из контекста. `template_id` сохраняется вместе со сдачей. Для поиска совпадений используется `allowed_template` из задания.
- Оба основных анализатора возвращают `score=null`. Номера evidence начинаются с 1, обе границы включительны. Совпадение с разрешённым шаблоном явно объясняется как допустимое.
- Конструкторы dataclass предназначены для доверенного внутреннего кода. Внешние данные проходят `parse_submission`; сервис приёма не принимает произвольную готовую модель вместо проверки.
- Внешние расширения загружаются явно через `--with-declaration` из группы `school_lab.analyzers`. Plugin API 1 задаётся Protocol Analyzer; у поставляемого расширения зависимость от `school-lab-core==1.0.0`. Расширения являются доверенным Python-кодом.

## Сборка из исходников

Для сборки нужны setuptools и wheel; проверенные версии перечислены в `requirements-build.txt`.

```powershell
python -m pip install -r requirements-build.txt
python -m pip wheel --no-deps --no-build-isolation . ./plugins/declaration --wheel-dir dist
```

Для разработки можно установить оба пакета через `pip install -e . -e ./plugins/declaration` в отдельном окружении. Готовые wheel проверены обычной установкой без editable-режима.

Каталог dist/ исключён из Git. После клонирования репозитория wheel создаются приведённой выше командой сборки, затем используются в командах быстрого запуска.

