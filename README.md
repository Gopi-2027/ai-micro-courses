# AI Micro-Courses

A Flask web app for building short online courses with help from Google Gemini.

Course designers draft outlines and quizzes with AI, then edit and approve them. A sponsor reviews each course before it goes live. Learners take the courses, do the quizzes and ask a chatbot that only answers from the course material.

## Features

- Four roles: learner, course designer, sponsor (reviewer) and admin, each with its own dashboard
- AI drafts for course outlines and quizzes, which a person must approve. Built-in templates are used when no API key is set
- Review before publishing. Learners keep the last approved version while changes are reviewed
- Course material from .txt, .md or .pdf files, or pasted text
- A chatbot that answers from that material and names its source. It says so when the material does not cover the question. With an API key it also matches questions by meaning, not just by words
- Learner profiles and suggestions for what to study next
- Analytics, an admin audit log and a text export

## Running it locally

Needs Python 3.12 or newer. It has been tested on 3.14.

```
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
python seed.py
python run.py
```

Then open http://127.0.0.1:5000. The demo accounts all use the password `Test@123`:

| Email | Role |
|---|---|
| learner@example.com | Learner |
| coursedesigner@example.com | Course designer |
| reviewer@example.com | Sponsor |
| admin@example.com | Admin |

`seed.py` creates the database in `instance/app.db` and fills it with demo data. It won't touch a database that already has accounts. `python seed.py reset` wipes the data and starts again.

`run.py` is for local use only. It lists the demo accounts on the login page and only answers on this computer.

## Gemini

Set an API key from [Google AI Studio](https://aistudio.google.com) to use AI drafts and the chatbot's AI answers:

```
export ai_apikey=your-key
export model=gemini-3.5-flash-lite   # optional, this is the default
```

Without a key, outlines and quizzes come from templates and the chatbot matches words only.

With a key, uploaded material is sent to Google so it can be searched by meaning. Don't upload anything personal or confidential. Material that was added before the key was set can be prepared from the course's Materials page.

If Gemini is overloaded, drafts come from the templates instead and the page says so. If it doesn't reply at all, the app gives up after about 20 seconds and shows an error. The chatbot falls back to word matching in both cases.

## Deploying

Use `wsgi.py` with gunicorn, which is included in requirements.txt. Gunicorn runs on Linux and macOS, not Windows.

```
export SECRET_KEY=$(openssl rand -hex 32)
export DATABASE_URL=sqlite:////path/to/courses.db
export proxies=1                # only if the app sits behind one reverse proxy
python addadmin.py              # creates the tables and the first admin
gunicorn wsgi:app --workers 3 --threads 8 --timeout 60
```

- `SECRET_KEY` must be at least 32 characters. Keep it the same between restarts, or everyone is signed out.
- Put HTTPS in front, for example with nginx. The login cookie is only sent over HTTPS.
- Only set `proxies` when there really is a proxy, otherwise visitors could get around the login limits.
- Use at least 3 workers, since an AI request can hold a worker for up to about 30 seconds.
- The demo password `Test@123` is refused here, even for accounts created by `seed.py`.

After an update, run `flask --app app.factory:createApp db upgrade` with the same `DATABASE_URL` to bring the tables up to date.

## Database changes

The tables come from the migrations in `migrations/`. After changing a model, make a migration and apply it:

```
flask --app app.factory:createApp db migrate -m "what changed"
flask --app app.factory:createApp db upgrade
```

A database made before the migrations were added, such as an old `prototype.db`, already has the tables. Run `flask --app app.factory:createApp db stamp head` on it once, so the migrations know it is up to date.

Read the new file in `migrations/versions/` before committing it. Alembic can miss things such as renamed columns. A test checks that the migrations and the models match.

## Tests

```
python -m pytest
```

The tests use temporary databases and a fake Gemini server, so they don't need an API key or an internet connection. They take about four minutes.

## Layout

```
app/
  factory.py      builds the app
  extensions.py   database, login and migrations
  demo.py         demo accounts
  models/         users, courses and course material
  routes/         the pages, one file per area
  services/       AI calls, search, chatbot answers and study suggestions
  templates/      page templates, one folder per area
  static/         css, js and images
migrations/       database changes
tests/            pytest tests, one file per area
config.py         settings, read from environment variables
run.py            local demo server
wsgi.py           entry point for gunicorn
seed.py           demo accounts and courses
addadmin.py       creates the first admin on a server
```
