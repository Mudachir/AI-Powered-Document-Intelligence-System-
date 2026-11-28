# Repository development instructions

- Follow the existing project architecture and keep assignment Tasks 1–7 separate.
- Use Python 3.11.9 and Windows-compatible implementations.
- Develop and test Tasks 1–3 in Google Colab before migrating them to the backend.
- Before migrating a component, explicitly read its relevant notebook in `colab/`, including Markdown cells, code, tests, and execution outputs.
- Migrate only completed and verified notebook components. Never modify the original Colab notebooks.
- Exclude Colab-specific upload and visualization logic from backend modules.
- Use type hints, meaningful names, and concise docstrings.
- Avoid unnecessary dependencies and architectural complexity.
- Write automated tests for new functionality. Never fabricate test results or performance metrics.
- Do not create or update `AI_USAGE.md` without explicit permission.
- Do not switch branches, commit, push, or merge without explicit permission.
- After each implementation, report modified files, actual test results, technical decisions, and limitations.
