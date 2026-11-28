# AI-Powered-Document-Intelligence-System-

## Project overview

This repository is the development foundation for an AI-powered document intelligence system. The planned system will accept common document formats, extract useful information, validate the results, and expose them through a web application. This setup milestone creates only the project structure and documentation; it contains no processing or application behavior.

## Business problem

Information arrives in PDFs, images, spreadsheets, and CSV files. Reviewing and transferring that information by hand is slow and error-prone. The planned system aims to make document content easier to extract, check, and use. Specific extraction rules and acceptance criteria will be established as the assignment components are developed.

## Seven assignment tasks

| Task | Official assignment scope | Status |
| --- | --- | --- |
| 1 | Document Processing | Planned; develop and test in Google Colab before backend migration |
| 2 | AI Information Extraction | Planned; develop and test in Google Colab before backend migration |
| 3 | Data Validation | Planned; develop and test in Google Colab before backend migration |
| 4 | Backend API: document uploads, processing status, extracted results, document search, manual corrections, failed-job reprocessing and background processing | Planned; no implementation yet |
| 5 | Database and Search: document metadata, extracted text, structured results, validation errors, processing history, keyword filtering and semantic search | Planned; no implementation yet |
| 6 | Frontend: multiple-document uploads, processing progress, extracted information, validation errors, manual corrections and document search | Planned; no implementation yet |
| 7 | Testing and Evaluation: automated tests, labeled datasets, actual extraction accuracy, processing time, document success rate and failure rate | Planned; no implementation yet |

## Project architecture

```text
backend/
├── app/
│   ├── document_processing/
│   │   ├── pdf_processor.py
│   │   ├── image_processor.py
│   │   ├── excel_processor.py
│   │   ├── csv_processor.py
│   │   ├── ocr_service.py
│   │   ├── preprocessing.py
│   │   ├── models.py
│   │   ├── router.py
│   │   └── pipeline.py
│   ├── ai_extraction/
│   ├── validation/
│   ├── api/
│   ├── database/
│   ├── config.py
│   └── main.py
├── tests/
└── requirements.txt
frontend/
evaluation/
data/
docs/
colab/                  # Local only; ignored by Git
notebooks/              # Cleaned, verified submission notebooks
.env.example
.gitignore
AGENTS.md
AI_USAGE.md
README.md
```

Python packages contain `__init__.py` files. Empty directories intended for future tracked content contain `.gitkeep` files. `AI_USAGE.md` is a documentation placeholder; add usage entries only with explicit permission.

## Development strategy

The target backend framework is FastAPI, and the frontend framework will be React or Next.js. Python **3.11.9** is the target interpreter. Work is staged for a five-day assignment: verify components in notebooks, migrate confirmed code into the corresponding backend modules, then integrate and evaluate. Dependencies will be added to `backend/requirements.txt` only when needed and verified. No API, database, or frontend implementation is included in this milestone.

## Local environment setup (Windows, Git Bash, VS Code)

1. Open this repository root in VS Code and open a Git Bash terminal.
2. Confirm Python 3.11.9 is installed: `py -3.11 --version`.
3. Create a virtual environment: `py -3.11 -m venv .venv`.
4. Activate it in Git Bash: `source .venv/Scripts/activate`.
5. Confirm the environment: `python --version`.
6. Install verified dependencies when they are added: `python -m pip install -r backend/requirements.txt`.
7. Select `.venv/Scripts/python.exe` as the interpreter in VS Code.

The requirements file currently contains no packages, and `backend/app/main.py` is a placeholder. There is no application server to start yet. Copy `.env.example` to `.env` only when real configuration variables are introduced; never commit secrets.

## Google Colab to backend migration workflow

Tasks 1–3 begin in Google Colab. Manually download the latest notebooks into local `colab/` as `01_document_processing.ipynb`, `02_ai_extraction.ipynb`, and `03_data_validation.ipynb`. These local notebooks are ignored by Git and serve as development references containing code, Markdown notes, decisions, tests, and outputs. Do not treat their contents as verified backend behavior until reviewed.

After a component is verified, move the relevant code into the matching `backend/app/` package, add only its verified dependencies, and add appropriate backend tests. Place cleaned and verified notebooks intended for submission in `notebooks/`.

## Current implementation status

| Area | Status |
| --- | --- |
| Repository architecture and placeholders | Complete for this setup milestone |
| Local Colab workspace | Created; notebooks will be added manually |
| Document processing, extraction, and validation | Planned; no implementation yet |
| FastAPI endpoints and database connections | Planned; no implementation yet |
| Frontend and evaluation | Planned; no implementation yet |
| AI-assisted development record | Placeholder created; no usage entries recorded |
