# Repository Development Instructions

## Architecture
- Follow the existing project architecture and keep assignment Tasks 1–7 separate.
- Do not introduce new architectural layers without approval.
- Use Python 3.11.9 and Windows-compatible implementations.
- Avoid unnecessary dependencies and architectural complexity.

## Google Colab Development and Migration
- Develop and test Tasks 1–3 in Google Colab before migrating them to the backend.
- Before migrating a component, explicitly read its relevant notebook in `colab/`, including Markdown cells, code, tests, and execution outputs.
- Migrate only completed and verified notebook components.
- Never modify the original Colab notebooks.
- Exclude Colab-specific upload and visualization logic from backend modules.
- Preserve verified processing logic and existing functionality.
- Do not implement future milestones unless explicitly requested.

## Coding Standards
- Use type hints, meaningful names, and concise docstrings.
- Follow PEP 8 conventions.
- Keep functions modular, reusable, and readable.
- Avoid duplicated processing logic and unnecessary global variables.
- Use centralized configuration instead of hardcoded settings.
- Do not modify unrelated files.

## Testing and Verification
- Write automated tests for new functionality.
- Run relevant existing and newly added tests after each implementation.
- Never fabricate test results, extraction accuracy, or performance metrics.
- Report test failures and unresolved issues.

## Security
- Never hardcode API keys, passwords, or credentials.
- Never commit confidential documents or user-uploaded files.
- Treat uploaded documents as untrusted input.
- Respect the repository's `.gitignore` configuration.

## Git Workflow
- Verify the current branch before making changes.
- Do not switch branches, commit, push, or merge without explicit permission.
- Do not perform destructive Git operations.
- Keep changes limited to the current milestone.

## Documentation
- Do not create or update `AI_USAGE.md` without explicit permission.
- Distinguish implemented functionality from planned functionality.
- Document significant technical decisions and limitations.

## Implementation Report
After each implementation, report:
- Summary of completed work.
- Created and modified files.
- Technical decisions.
- Actual test results.
- Known limitations and outstanding issues.
- Git working tree status.