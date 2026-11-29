## Setup

1. Create a Neon project, find the "Connect" button, turn connection pooling off and copy the connection string.

2. Backend (in one terminal):

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```

Open `.env`, paste the Neon string after `DATABASE_URL=`, and put any random string after `SECRET_KEY=`. You can generate one with the following:

```bash
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

Then, to connect to the database and run the server:

```bash
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Until we have a shared production database, your choice of username and password doesn't matter. It just creates an account with full permissions in Django's admin site, where you can view and edit every table in the database.

3. Frontend (in a second terminal):

```bash
cd frontend
npm install
echo "NEXT_PUBLIC_API_URL=http://localhost:8000" > .env.local
npm run dev
```

4. Open http://localhost:3000. If it says "Backend status: ok", you're set.

## Loading the question bank

Download the sheet as .xlsx (File → Download → Microsoft Excel), then from `backend`:

```bash
python manage.py import_questions "Coding App Question Bank.xlsx" --sheet Advanced --course advanced
```

- `--dry-run` checks the file without saving. If any row has a problem, nothing is imported.
- Re-running updates questions in place and keeps Elo ratings once students have answered.
- `frq` rows are skipped; add code test cases in the admin.

## Tests

```bash
python manage.py test core
```

## API

All endpoints except register and login need `Authorization: Token <token>`.

| Method | URL | Body | Returns |
| --- | --- | --- | --- |
| POST | `/api/auth/register/` | `{username, password}` | `{token, user}` |
| POST | `/api/auth/login/` | `{username, password}` | `{token, user}` |
| POST | `/api/auth/logout/` | | 204 |
| GET | `/api/auth/me/` | | `{id, username}` |
| GET | `/api/courses/` | | courses with skills |
| GET | `/api/courses/<id>/progress/` | | level, mastery, answer count per skill |
| GET | `/api/courses/<id>/placement/` | | placement status + next question |
| POST | `/api/courses/<id>/placement/` | `{question_id, answer, passed?, seconds_taken?}` | result, status + next question |
| GET | `/api/skills/<id>/next/` | | next practice question |
| POST | `/api/answers/` | `{question_id, answer, passed?, seconds_taken?}` | `correct`, `correct_answer`, skill progress |

`answer` is the letter for mcq and the text for fill-in. Code questions run in the browser (Pyodide); send `passed: true/false`.
