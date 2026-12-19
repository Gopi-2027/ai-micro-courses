from flask_login import LoginManager
from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()
loginManager = LoginManager()
migrate = Migrate()
loginManager.login_view = "auth.login"
loginManager.login_message = "Please log in to access the prototype."
