import shutil
import sqlite3

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from flask_migrate import upgrade
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.factory import createApp
from app.models import Course, MaterialChunk, Role, User
from common import run


def testSeedKeepsAnExistingDatabase(tmp_path):
    assert run("seed.py", tmp_path).returncode == 0
    with sqlite3.connect(tmp_path / "own.db") as own:
        own.execute("update user set name = 'Kept' where id = 1")
    stopped = run("seed.py", tmp_path)
    assert stopped.returncode == 1
    assert "seed.py reset" in stopped.stderr
    with sqlite3.connect(tmp_path / "own.db") as own:
        assert own.execute("select count(*) from user where name = 'Kept'").fetchone() == (1,)
    assert run("seed.py", tmp_path, "reset").returncode == 0
    with sqlite3.connect(tmp_path / "own.db") as own:
        assert own.execute("select count(*) from user where name = 'Kept'").fetchone() == (0,)


def testMigrationsBuildTheSameTablesAsTheModels(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/migrated.db")
    with createApp().app_context():
        upgrade()
        with db.engine.connect() as connection:
            assert compare_metadata(MigrationContext.configure(connection), db.metadata) == []


def testMigrationsCanRebuildALinkedTable(monkeypatch, tmp_path):
    folder = tmp_path / "migrations"
    shutil.copytree("migrations", folder)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/linked.db")
    with createApp().app_context():
        upgrade(directory=str(folder))
        head = db.session.execute(db.text("select version_num from alembic_version")).scalar()
        designer = User(name="Dee", email="dee@example.com", role=Role.DESIGNER)
        designer.setPassword("pw")
        db.session.add(Course(title="Linked", creator=designer))
        db.session.commit()
        (folder / "versions" / "rebuild.py").write_text(
            f"import sqlalchemy as sa\nfrom alembic import op\n\n"
            f"revision = 'rebuild'\ndown_revision = '{head}'\n\n\n"
            f"def upgrade():\n    with op.batch_alter_table('user') as batch:\n"
            f"        batch.alter_column('name', type_=sa.String(150))\n"
        )
        upgrade(directory=str(folder))
        assert Course.query.one().creator.email == "dee@example.com"
        db.session.add(MaterialChunk(materialId=999, courseId=999, chunkIndex=0, text="x"))
        with pytest.raises(IntegrityError):
            db.session.commit()


def testLinkedRecordsMustExist(app):
    with app.app_context():
        db.session.add(MaterialChunk(materialId=999, courseId=999, chunkIndex=0, text="x"))
        with pytest.raises(IntegrityError):
            db.session.commit()


def testLinkedColumnsAreIndexedAndRequired(app):
    for table in db.metadata.sorted_tables:
        indexed = {next(iter(i.columns)).name for i in table.indexes}
        for column in table.columns:
            if column.foreign_keys and not column.primary_key:
                assert column.name in indexed, (table.name, column.name)
    optional = {
        f"{table.name}.{c.name}"
        for table in db.metadata.sorted_tables
        for c in table.columns
        if c.foreign_keys and c.nullable
    }
    assert optional == {
        "course.createdById",
        "outline_draft.createdById",
        "quiz_draft.createdById",
        "quiz.sourceDraftId",
        "material.uploadedById",
        "audit_log.actorId",
    }
    assert {
        i.name
        for t in db.metadata.sorted_tables
        for i in t.indexes
        if i.unique and len(i.columns) == 2
    } == {
        "oneCompletion",
        "outlineVersion",
        "quizDraftVersion",
        "quizVersion",
    }
