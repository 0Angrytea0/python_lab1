# Повторный запуск демонстраций

Защита оформлена в REPORT.md: в него включены команды, фактические результаты и объяснения.

Команда повторного запуска всех демонстраций:

```powershell
.\.venv\Scripts\python.exe tools/defense_demo.py
```

Команда повторного запуска CLI-проверок, тестов и измерений:

```powershell
.\.venv\Scripts\python.exe tools/verify.py
```

Демонстрации сохраняются в results/defense-demo.json, остальные проверки — в results/verification.json и соседних файлах.
