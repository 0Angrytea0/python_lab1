# Отчёт по лабораторной работе № 1
## Приём работ и расширяемые анализаторы

Траектория — Python Core. Выполнены основной вариант и углубление: внешний анализатор через entry points и типизированный декоратор измерения времени.

Цель работы — разработать приём и валидацию сдач лабораторных, реализовать заменяемые анализаторы и проверить их общие контракты.

Входные данные программы представлены учебными примерами из лекции: 12 сдачами из ячейки 4, ошибочными вариантами из ячейки 33, смешанным импортом из ячейки 54 и заданием Assignment из ячейки 56. Файлы находятся в каталоге data/. Файл assignments.json содержит список с одним заданием. Значения полей соответствуют примерам лекции; происхождение данных указано в DATA_SOURCES.md.

## Реализация приёма и валидации

Программа оформлена как устанавливаемый пакет с src-layout. Модели размещены в models.py, разбор входных данных — в parsing.py, репозиторий — в repositories.py. Сервис приёма получает внешний объект, вызывает parse_submission и не работает с файлами или командной строкой. CLI использует ту же функцию parse_submission, что и прямой вызов из Python.

Submission и AIDeclaration реализованы как frozen dataclass со slots. Поля text и code сохраняются с исходными пробелами и переводами строк, чтобы evidence ссылались на первоначальное содержимое. Во вложенных моделях нет изменяемых коллекций. Это существенно: frozen запрещает присваивание полям, но не запрещает менять список внутри объекта. Коллекции отчёта представлены кортежами.

Обработка разделена на разбор JSON в decode_json и проверку схемы в parse_submission. Проверяются обязательные и неизвестные поля, типы, версия схемы, часовой пояс и AI-декларация. Для schema_version допускается int со значением 1, но не True. При used=true обязательны непустые tool и purpose. Значение verified_by_student сохраняется из входа. Контракт ai_declaration и примеры приведены в AI_USAGE.md.

Аннотации описывают ожидаемые типы, но сами не отклоняют неверные значения во время исполнения. Например, при code=123 parser возвращает ошибку схемы. Прямой вызов parse_submission на ошибочных примерах лекции даёт следующие результаты:

```jsonl
{"code": "schema_error", "field": "schema_version", "message": "Ожидается int; bool не допускается", "input_unchanged": true}
{"code": "unsupported_version", "field": "schema_version", "message": "Поддерживается версия 1", "input_unchanged": true}
{"code": "schema_error", "field": "code", "message": "Ожидается строка", "input_unchanged": true}
{"code": "schema_error", "field": "submitted_at", "message": "Часовой пояс обязателен", "input_unchanged": true}
{"code": "schema_error", "field": "student_id", "message": "Строка должна быть непустой", "input_unchanged": true}
{"code": "schema_error", "field": "unknown", "message": "Неизвестное поле", "input_unchanged": true}
{"code": "schema_error", "field": "text/code", "message": "Текст или код должны быть непустыми", "input_unchanged": true}
{"code": "schema_error", "field": "ai_declaration", "message": "При used=true нужны tool и purpose", "input_unchanged": true}
```

Во всех восьми случаях parser возвращает ожидаемую ошибку и сохраняет входной объект неизменным. Тест сравнивает исходный словарь с его deepcopy. Поверхностной копии для этой проверки недостаточно, поскольку ai_declaration содержит вложенный словарь.

Команда импорта корректного корпуса:

```powershell
.\.venv\Scripts\python.exe -m school_lab import data/submissions.jsonl
```

Результат импорта:

```json
{
  "accepted": [
    "sub-001",
    "sub-002",
    "sub-003",
    "sub-004",
    "sub-005",
    "sub-006",
    "sub-007",
    "sub-008",
    "sub-009",
    "sub-010",
    "sub-011",
    "sub-012"
  ],
  "duplicate": [],
  "errors": []
}
```

Для определения версии сдачи используется SHA-256 всей валидной модели. Перед хешированием JSON сериализуется с отсортированными ключами, компактными разделителями и кодировкой UTF-8. Порядок ключей входного словаря не меняет хеш. Изменение code или исходной строки submitted_at меняет его. Два строковых представления одного момента времени также различаются: нормализация даты перед хешированием не выполняется.

Проверка duplicate и conflict включает повторную передачу одной записи и передачу другого text с тем же submission_id:

```json
{
  "first_status": "accepted",
  "second_status": "duplicate",
  "same_saved_object": true,
  "repository_size": 1,
  "conflict": {
    "code": "conflict",
    "field": "submission_id",
    "message": "Для новой версии нужен новый submission_id"
  },
  "original_preserved": true,
  "input_unchanged": true
}
```

При duplicate возвращается сохранённый объект, что подтверждается same_saved_object=true. При conflict размер репозитория остаётся равен 1, исходный хеш сохраняется. Для новой версии требуется другой submission_id; её приём проверяет test_duplicate_returns_original_and_conflict_does_not_overwrite.

Команда повторного импорта всего корпуса в одном процессе:

```powershell
.\.venv\Scripts\python.exe -m school_lab import data/submissions.jsonl data/submissions.jsonl
```

Результат содержит 12 accepted и 12 duplicate без ошибок. В репозитории остаются 12 сдач. Между отдельными запусками CLI состояние не сохраняется, поскольку используется in-memory хранилище. Встроенный hash() для отпечатка версии не используется: он предназначен для контейнеров Python и не задаёт устойчивую межпроцессную сериализацию данных.

Команда проверки обработки ошибок отдельных строк на смешанном файле:

```powershell
.\.venv\Scripts\python.exe -m school_lab import data/mixed.jsonl
```

```json
{
  "accepted": [
    "sub-001",
    "sub-002"
  ],
  "duplicate": [
    "sub-001"
  ],
  "errors": [
    {
      "source": "data\\mixed.jsonl",
      "line_no": 2,
      "code": "invalid_json",
      "field": "json",
      "message": "Повреждённый JSON или слишком большая вложенность"
    },
    {
      "source": "data\\mixed.jsonl",
      "line_no": 4,
      "code": "conflict",
      "field": "submission_id",
      "message": "Для новой версии нужен новый submission_id"
    },
    {
      "source": "data\\mixed.jsonl",
      "line_no": 5,
      "code": "schema_error",
      "field": "student_id",
      "message": "Строка должна быть непустой"
    }
  ]
}
```

Повреждение JSON в строке 2 даёт invalid_json, строка 4 — conflict, строка 5 — schema_error. Импорт принимает последнюю корректную запись. Код завершения команды — 1: он указывает на ошибки отдельных записей при частично успешном импорте.

SubmissionError содержит code, field и message. Формат JSON, нарушение схемы, неподдерживаемая версия и конфликт различаются кодами invalid_json, schema_error, unsupported_version и conflict. Импортёр добавляет номер строки, поскольку parser не зависит от источника данных. Ошибку чтения файла CLI возвращает как io_error с кодом завершения 2.

Превышение ограничения JSON-декодера преобразуется в invalid_json. Недопустимая Unicode-последовательность в строковом поле отклоняется до хеширования с кодом schema_error и именем поля. В тестовом файле эти записи занимают строки 2 и 3 между двумя корректными сдачами. Импорт принимает обе корректные сдачи и возвращает ошибки с номерами строк; CLI выводит JSON с кодом завершения 1 без traceback. Сценарии проверяют тесты источников и test_bad_numeric_and_unicode_records_return_json_and_continue.

## Анализаторы и подключение расширения

Анализ выполняется синхронно. Метод analyze получает принятую Submission и AnalysisContext с требованиями Assignment, разрешённым шаблоном и версией конфигурации. Доступ к сохранённым сдачам сервис получает через интерфейс SubmissionRepository. Текущим анализаторам достаточно самой сдачи и задания.

Контракт анализатора описан через Protocol:

```python
class Analyzer(Protocol):
    @property
    def analyzer_id(self) -> str: ...

    @property
    def analyzer_version(self) -> str: ...

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport: ...
```

LengthAnalyzer и TemplateAnalyzer соответствуют Protocol по структуре: у них есть требуемые свойства и метод analyze. Наследоваться от Analyzer им не требуется. При наследовании класс явно связан с базовым классом и может использовать его реализацию. Здесь применена композиция: AnalysisService получает репозиторий и реестр фабрик через конструктор.

Одной совместимой сигнатуры недостаточно для корректного поведения. Поэтому после вызова анализатора сервис проверяет тип отчёта, связь со сдачей и конфигурацией, имя и версию анализатора, score и диапазоны evidence. Конкретная реализация выбирается по имени из реестра; условий для отдельных классов в сервисе нет.

Команда запуска двух основных анализаторов:

```powershell
.\.venv\Scripts\python.exe -m school_lab analyze data/submissions.jsonl --assignments data/assignments.json
```

Результат содержит 24 отчёта — по два на каждую сдачу. LengthAnalyzer подсчитывает непустые строки в text и code отдельно. Полный отчёт для sub-001:

```json
{
  "report_id": "95058027-ec6d-4958-ae48-356944ed4d3d",
  "submission_id": "sub-001",
  "submission_hash": "7608f657e205978dccc55617a6dacfb06295412a294506646f7608e45e720ec0",
  "analyzer_id": "length",
  "analyzer_version": "1.0",
  "config_hash": "8346c986098efb5a110f2d97727f146cb5191bde060f82351f7284a36314a224",
  "findings": [
    {
      "kind": "rubric_feedback",
      "score": null,
      "evidence": [
        {
          "submission_id": "sub-001",
          "field": "text",
          "start_line": 1,
          "end_line": 1
        },
        {
          "submission_id": "sub-001",
          "field": "code",
          "start_line": 1,
          "end_line": 1
        },
        {
          "submission_id": "sub-001",
          "field": "code",
          "start_line": 3,
          "end_line": 3
        },
        {
          "submission_id": "sub-001",
          "field": "code",
          "start_line": 4,
          "end_line": 4
        }
      ],
      "explanation": "Непустые строки: text=1, code=3. Длина не оценивает корректность решения."
    }
  ],
  "created_at": "2026-10-16T16:41:20.163839+00:00",
  "review_required": false
}
```

Исходный код записи sub-001:

```python
from typing import Iterable

def solve(values: Iterable[int]) -> int:
    return sum(x * x for x in values if x >= 0)
```

В code непустыми являются строки 1, 3 и 4. Пустая строка 2 не учитывается при подсчёте, но остаётся в исходнике. Значение score=null означает отсутствие оценки качества решения: число строк такой оценки не даёт.

TemplateAnalyzer ищет точные блоки полных строк с учётом пробелов. Шаблон задания содержит `from typing import Iterable`. Для sub-001 получено следующее наблюдение; полный отчёт сохранён в results/defense-demo.json:

```json
{
  "submission_id": "sub-001",
  "analyzer_id": "template",
  "analyzer_version": "1.0",
  "findings": [
    {
      "kind": "similarity",
      "score": null,
      "evidence": [
        {
          "submission_id": "sub-001",
          "field": "code",
          "start_line": 1,
          "end_line": 1
        }
      ],
      "explanation": "Найдено разрешённых блоков шаблона: 1. Совпадение разрешено и не доказывает плагиат."
    }
  ],
  "review_required": false
}
```

Совпадение находится на строке 1 исходника. Границы evidence включительные, нумерация начинается с 1. Пояснение указывает, что шаблон разрешён. В учебном корпусе совпадение присутствует в 9 сдачах. Тесты охватывают двухстрочный шаблон, изменение пробела, два совпадения, отсутствие совпадений, перекрывающиеся блоки и пустой шаблон. Последний не считается совпадением со всем файлом.

В test_sources_and_analyzers_share_contract один контракт проверяется для четырёх анализаторов на данных трёх источников. При повторном анализе findings и хеши совпадают, report_id различается. Исходная сдача остаётся неизменной; в демонстрации получено analysis_input_unchanged=true.

Для проверки расширяемости реализован DeclarationAnalyzer в отдельном пакете school-lab-declaration. Анализатор проверяет заполненность декларации при used=true и формирует rubric_feedback:

```python
class DeclarationAnalyzer:
    analyzer_id = "declaration"
    analyzer_version = "1.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        ai = submission.ai_declaration
        complete = bool(ai.tool and ai.tool.strip() and ai.purpose and ai.purpose.strip())
        if ai.used and not complete:
            text = "Заявлено применение ИИ, но инструмент или цель не заполнены. Нужна проверка."
        elif ai.used:
            text = f"Декларация заполнена: инструмент - {ai.tool}; цель - {ai.purpose}."
        else:
            text = "Использование ИИ не заявлено. Авторство автоматически не определялось."
        finding = Finding("rubric_feedback", None, (), text)
        return make_report(submission, context, self.analyzer_id, self.analyzer_version, (finding,),
                           review_required=ai.used and (not complete or not ai.verified_by_student))
```

В обычном потоке неполная декларация отклоняется parser до приёма. Анализатор повторно проверяет её заполненность в рамках своего контракта. Для принятой сдачи с used=true и verified_by_student=false устанавливается review_required=true. Декларация рассматривается как входные сведения и не устанавливает авторство текста.

Расширение объявлено в pyproject.toml внешнего пакета:

```toml
[project.entry-points."school_lab.analyzers"]
declaration = "school_declaration.plugin:DeclarationAnalyzer"
```

Загрузчик установленного пакета находит entry point, получает фабрику через entry.load() и регистрирует её вызовом registry.register(). Реестр позволяет подключать declaration к существующему экземпляру AnalysisService. Проверка контракта подтверждает, что зарегистрированная фабрика становится доступна этому экземпляру сервиса:

```json
{
  "before_registration": "Неизвестный анализатор: declaration",
  "registered": [
    "declaration"
  ],
  "same_service_instance": true,
  "service_source_unchanged": true
}
```

Загрузка расширения выполняется через реестр фабрик; AnalysisService зависит от контракта Analyzer. Entry point school_declaration.plugin:DeclarationAnalyzer принадлежит пакету school-lab-declaration. Проверка прямой регистрации app.registry.register("declaration", DeclarationAnalyzer) подтверждает возможность подключения к существующему сервису.

Декларация записи sub-003:

```json
{
  "used": true,
  "tool": "учебный помощник",
  "purpose": "обсуждение решения",
  "verified_by_student": true
}
```

Результат работы DeclarationAnalyzer:

```json
{
  "submission_id": "sub-003",
  "analyzer_id": "declaration",
  "analyzer_version": "1.0",
  "findings": [
    {
      "kind": "rubric_feedback",
      "score": null,
      "evidence": [],
      "explanation": "Декларация заполнена: инструмент - учебный помощник; цель - обсуждение решения."
    }
  ],
  "review_required": false
}
```

Запуск через CLI с подключением расширения:

```powershell
.\.venv\Scripts\python.exe -m school_lab analyze data/submissions.jsonl --assignments data/assignments.json --with-declaration
```

С расширением результат содержит 36 отчётов. Подключение анализатора выполняется установкой пакета и регистрацией фабрики в реестре. Тесты проверяют повтор имени и ошибку импорта расширения. Через entry points загружаются доверенные пакеты; содержимое code из сдач не импортируется.

В config_hash входят Assignment, mode и config_version. Контексты с config_version=1 и config_version=2 имеют разные хеши. Проверка отчёта версии конфигурации 1 с контекстом версии 2 даёт следующий результат:

```json
{
  "old_config_hash": "8346c986098efb5a110f2d97727f146cb5191bde060f82351f7284a36314a224",
  "new_config_hash": "3c2109f5ce6b9f137bc8d18f1eb2e6ce3187ffda94194275d7a38474ffe9d900",
  "error": "Отчёт относится к другой конфигурации"
}
```

Валидатор отклоняет отчёт, config_hash которого не соответствует контексту. Каждый отчёт относится к настройкам конкретного запуска.

## Проверка требований лекции

Тест test_missing_nested_unknown_and_types проверяет отсутствие вложенного ai_declaration.purpose, строку "false" вместо bool и template_id=" ". Для каждого случая тест сопоставляет фактические code и field с ожидаемыми значениями, проверяет непустое сообщение и неизменность исходного объекта. Эти сценарии соответствуют упражнению 1.

Тест test_new_code_version_preserves_both_submissions проверяет приём двух версий кода с разными submission_id и хешами. Обе модели сохраняются в репозитории. При занятом submission_id другое содержимое вызывает conflict без перезаписи исходника. Различие между новой версией и конфликтом соответствует упражнению 2.

MissingExplanationAnalyzer проверяет наличие пояснения к коду согласно упражнению 3. Фабрика зарегистрирована под именем missing-explanation в build_application. При непустом code и пустом после strip() text возвращается rubric_feedback со score=null и review_required=true. Evidence указывает на непустые строки исходного code. При наличии пояснения или отсутствии кода review_required=false. Анализатор входит в общие контрактные тесты.

Для запуска используется команда:

```powershell
.\.venv\Scripts\python.exe -m school_lab analyze data/submissions.jsonl --assignments data/assignments.json --analyzer missing-explanation
```

Для входа с пустым text и code="\nprint(1)\n" получен результат:

```json
{
  "analyzer_id": "missing-explanation",
  "analyzer_version": "1.0",
  "findings": [
    {
      "kind": "rubric_feedback",
      "score": null,
      "evidence": [
        {
          "submission_id": "sub-001",
          "field": "code",
          "start_line": 2,
          "end_line": 2
        }
      ],
      "explanation": "Код есть, пояснение в text отсутствует. Нужна проверка."
    }
  ],
  "review_required": true
}
```

Тест test_exact_multiline_template_cases проверяет разрешённый шаблон из двух строк: точное совпадение, изменение пробела, два совпадения и отсутствие совпадений. При пустой первой строке исходника evidence содержит диапазон 2–3. Набор сценариев соответствует упражнению 4.

StringIOSource предоставляет операцию open() для переданного io.StringIO согласно упражнению 5. Потоком владеет вызывающий код. Источник начинает каждый проход с начала и при выходе из контекста восстанавливает позицию входа, закрывая только выданный итератор. Поток остаётся открытым при полном проходе, break и исключении; закрывает его владелец. Общий контракт порядка, номеров строк, данных и повторного открытия применяется ко всем трём источникам. JSONLSource владеет файлом, StringIOSource использует поток вызывающего кода.

Результат проверки переданного потока:

```json
{
  "closed_by_source": false,
  "position_restored": true,
  "closed_by_owner": true
}
```

Тесты test_invalid_scores и test_invalid_evidence проверяют отказ для score=True, NaN и 1.5, а также для evidence со строкой 0 и отсутствующим полем. Валидатор отклоняет все варианты через AnalysisFailure согласно упражнению 6.

Тест test_config_changes_invalidate_previous_report проверяет контексты с разными config_version и allowed_template согласно упражнению 7. Для каждого контекста config_hash отчёта соответствует его конфигурации. Отчёт одного контекста отклоняется при проверке с другим через AnalysisFailure. Хеш фиксирует настройки запуска и позволяет различать результаты для разных конфигураций.

## Проверка ресурсов и измерение времени

JSONLSource, InMemorySource и StringIOSource реализуют общий контракт open(). Они выдают SourceRecord с номером записи, исходным объектом или ошибкой разбора. Результаты общей контрактной проверки трёх реализаций:

```json
{
  "InMemorySource": {
    "records": 12,
    "raw_matches": true,
    "line_numbers_match": true,
    "accepted": 12,
    "errors": 0
  },
  "JSONLSource": {
    "records": 12,
    "raw_matches": true,
    "line_numbers_match": true,
    "accepted": 12,
    "errors": 0
  },
  "StringIOSource": {
    "records": 12,
    "raw_matches": true,
    "line_numbers_match": true,
    "accepted": 12,
    "errors": 0
  }
}
```

InMemorySource копирует вложенные данные при сохранении и выдаче. Файл открывает JSONLSource, он же отвечает за закрытие. Обработка выполняется внутри with source.open() as records; внутри источника используется with handle. В finally сохраняется диагностическое значение handle.closed.

Проверка освобождения файла охватывает полный проход, выход из цикла после первой записи и исключение потребителя после первой записи:

```json
{
  "normal": {
    "records_read": 12,
    "file_closed": true,
    "error": null
  },
  "early_exit": {
    "records_read": 1,
    "file_closed": true,
    "error": null
  },
  "exception": {
    "records_read": 1,
    "file_closed": true,
    "error": "Ошибка потребителя"
  }
}
```

Во всех случаях файл закрыт после выхода из with. Сам break только прекращает цикл и не гарантирует закрытия произвольного генератора. После завершения контекста продолжение файлового итератора вызывает ValueError. Этот сценарий проверен в test_file_closed_after_break_and_exception.

На строку JSONL установлен настраиваемый предел 1 000 000 символов с учётом завершающего перевода строки. При превышении возвращается input_limit, остаток строки пропускается. Следующая запись сохраняет правильный физический номер. Пустая строка считается ошибкой JSON, null — ошибкой схемы.

Тестовый FailingAnalyzer выбрасывает RuntimeError. Сервис преобразует отказ в AnalysisFailure с исходной причиной в __cause__:

```json
{
  "exception": "AnalysisFailure",
  "message": "Ошибка анализатора failing: RuntimeError",
  "cause": "RuntimeError",
  "original_preserved": true
}
```

Исходная сдача после отказа сохранена. В CLI ошибка представляется как analysis_error. Для неизвестного анализатора получены 12 ошибок и ни одного отчёта. Перехват Exception ограничен границами стороннего анализатора и его фабрики; непредвиденная ошибка приложения не преобразуется в успешный результат.

Проверка отчёта с началом evidence на строке 0 даёт следующий результат:

```json
{
  "start_line": 0,
  "end_line": 1,
  "exception": "AnalysisFailure",
  "message": "Evidence выходит за границы исходного содержимого"
}
```

Валидатор отклоняет отчёт. Тесты также охватывают выход конца диапазона за исходник, обратный порядок границ, неизвестное поле и другую сдачу. Для score отклоняются True, NaN, бесконечность и значения вне 0–1. Неизменность входного объекта проверяется при ошибках валидации и анализа.

Для измерения времени реализован декоратор timed. ParamSpec сохраняет типы параметров, TypeVar — результата, functools.wraps переносит метаданные. Замер записывается в finally, в том числе при исключении. Приёмник измерений передаётся явно, глобального списка нет.

```python
from collections.abc import Callable
from dataclasses import dataclass
from functools import wraps
from time import perf_counter
from typing import ParamSpec, TypeVar

P = ParamSpec("P")
R = TypeVar("R")


@dataclass(frozen=True, slots=True)
class Measurement:
    function: str
    duration_ms: float


def timed(sink: Callable[[Measurement], None]) -> Callable[[Callable[P, R]], Callable[P, R]]:

    def decorate(function: Callable[P, R]) -> Callable[P, R]:
        @wraps(function)
        def wrapped(*args: P.args, **kwargs: P.kwargs) -> R:
            start = perf_counter()
            try:
                return function(*args, **kwargs)
            finally:
                sink(Measurement(function.__name__, (perf_counter() - start) * 1000))
        return wrapped
    return decorate
```

Проверка сохранения контракта функции:

```json
{
  "result": 3,
  "name_preserved": true,
  "doc_preserved": true,
  "signature_preserved": true,
  "annotations_preserved": true,
  "wrapped_points_to_original": true,
  "exception_preserved": "ValueError",
  "measurement_count": 2
}
```

Имя, описание, аннотации, сигнатура и ссылка __wrapped__ сохранены. При успешном вызове возвращён исходный результат, при неудачном — ValueError; оба вызова измерены. Значение __doc__ в тесте задано как данные для проверки переноса метаданных. Приёмник измерений по контракту не должен выбрасывать исключений.

Измерения выполнены на Python 3.12.14 под Windows 11. При импорте использован InMemorySource с 12 записями. В замер входят создание репозитория, копирование выдаваемых записей, валидация и хеширование; чтение файла и подготовка источника исключены. Для анализа измерены 24 вызова вместе с созданием и проверкой отчётов, без запуска отдельного процесса CLI.

| Операция | Повторы | Медиана |
|---|---|---|
| Импорт 12 сдач | 50 | 0.7725 мс |
| 24 анализа | 50 | 4.4636 мс |
| Подсчёт строк без обёртки | 7 серий по 10 000 вызовов | 1.250 мкс/вызов |
| Тот же подсчёт с timed | 7 серий по 10 000 вызовов | 3.034 мкс/вызов |

Медианное время одного вызова с timed увеличилось на 1.784 мкс. В разницу входят получение времени, создание Measurement и запись в список. Значения относятся к этому запуску на небольшом учебном корпусе; исходные измерения сохранены в results/verification.json.

Подсчёт строк линейный по размеру содержимого. При поиске шаблона сравниваются блоки строк: до O((n-m+1) * m) сравнений для n строк исходника и m строк шаблона. На время также влияет длина сравниваемых строк.

## Воспроизводимость и результаты проверки

Для установки локальных wheel и повторения проверок используются команды:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --no-index --no-deps dist/school_lab_core-1.0.0-py3-none-any.whl dist/school_lab_declaration-1.0.0-py3-none-any.whl
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe tools/verify.py
.\.venv\Scripts\python.exe tools/defense_demo.py
```

tools/verify.py сохраняет результаты CLI-проверок, тестов и измерений в results/. tools/defense_demo.py выполняет демонстрации, приведённые в отчёте. tools/reproduce_data.py восстанавливает четыре входных файла из примеров лекции; проверка подтверждает побайтное совпадение с файлами data/.

Установка проверена в изолированном окружении Python 3.12.14 без system-site-packages. Результаты находятся в results/clean-install.json и соседних clean-*.txt. Оба wheel устанавливаются без сети и editable-режима; их модули побайтно совпадают с исходниками. Проверка из каталога вне проекта охватывает тесты, консольную команду, entry points и демонстрации.

Результаты установки и тестов:

```text
Successfully installed school-lab-core-1.0.0 school-lab-declaration-1.0.0
No broken requirements found.
----------------------------------------------------------------------
Ran 45 tests in 4.508s

OK
```

Все 45 тестов завершились успешно. Набор проверок охватывает корректный импорт, повреждённый JSON, неверные типы и даты, обязательные и неизвестные поля, duplicate, conflict, отказ анализатора, закрытие файла, границы evidence и неизменность исходной сдачи. Контрактные тесты охватывают три источника и четыре анализатора. Сценарии всех семи упражнений общей части лекции включены в тесты.

Система принимает неизменяемые версии сдач и запускает анализаторы через общий интерфейс. Реестр фабрик обеспечивает подключение внешнего анализатора. Для каждого отчёта сохраняются версия анализатора, хеш сдачи и хеш конфигурации; корректность ссылок на исходные строки проверяется перед возвратом результата.

В комплект входят исходники, тесты, README, AI_USAGE.md с описанием ai_declaration и отчёт.

Реализация ограничена синхронной обработкой и хранением в памяти. Поиск шаблона точный и не обнаруживает переименование переменных. Содержимое code не исполняется: синтаксически неверный Python в sub-008 остаётся допустимой строкой входных данных. Требования Assignment передаются в контексте, но наличие функции solve отдельно не проверяется. template_id сохраняется как метаданные без каталога соответствий. Конструкторы внутренних dataclass предназначены для доверенного кода, внешние записи проходят parser. Постоянное хранение, конкурентный доступ и обработка больших корпусов выходят за границы этой работы.
