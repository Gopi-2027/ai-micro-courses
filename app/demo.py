from app.models import Role

PASSWORD = "Test@123"

ACCOUNTS = [
    ("Learner", "learner@example.com", Role.LEARNER),
    ("Course Designer", "coursedesigner@example.com", Role.DESIGNER),
    ("Reviewer", "reviewer@example.com", Role.SPONSOR),
    ("Admin", "admin@example.com", Role.ADMIN),
]

HOSTS = ("127.0.0.1", "localhost")
