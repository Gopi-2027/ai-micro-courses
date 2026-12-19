import sys

from flask_migrate import upgrade

from app import demo
from app.extensions import db
from app.factory import createApp
from app.models import Course, CourseStatus, Module, Role, User
from app.services.live import content


def main():
    app = createApp()
    with app.app_context():
        upgrade()
        if User.query.first() and "reset" not in sys.argv:
            raise SystemExit(
                "The database is not empty. To delete everything and start again, run: python seed.py reset"
            )
        for table in reversed(db.metadata.sorted_tables):
            db.session.execute(table.delete())

        users = {}
        for name, email, role in demo.ACCOUNTS:
            user = User(name=name, email=email, role=role)
            user.setPassword(demo.PASSWORD)
            db.session.add(user)
            users[role] = user
        db.session.flush()

        microMba = Course(
            title="Micro MBA",
            description="A short course covering core business fundamentals for aspiring managers.",
            level="Intermediate",
            status=CourseStatus.PUBLISHED,
            createdById=users[Role.DESIGNER].id,
        )
        microMba.modules = [
            Module(
                title="Introduction to Strategy",
                content="Overview of strategic thinking and frameworks.",
                orderIndex=0,
            ),
            Module(
                title="Finance Essentials",
                content="Reading a balance sheet and P&L statement.",
                orderIndex=1,
            ),
            Module(
                title="Leading Teams", content="Core people-management principles.", orderIndex=2
            ),
        ]

        aiLeadership = Course(
            title="AI Leadership",
            description="Practical grounding in leading AI adoption responsibly within an organisation.",
            level="Intermediate",
            status=CourseStatus.REVIEW,
            createdById=users[Role.DESIGNER].id,
        )
        aiLeadership.modules = [
            Module(
                title="What AI Can and Cannot Do",
                content="Capabilities, limits and common misconceptions.",
                orderIndex=0,
            ),
            Module(
                title="Responsible AI Adoption",
                content="Governance, human review and safety guardrails.",
                orderIndex=1,
            ),
        ]

        draftCourse = Course(
            title="Data Literacy for Programmers",
            description="A draft course idea, not yet submitted for review.",
            level="Beginner",
            status=CourseStatus.DRAFT,
            createdById=users[Role.DESIGNER].id,
        )

        db.session.add_all([microMba, aiLeadership, draftCourse])
        db.session.flush()
        microMba.live = content(microMba)
        db.session.commit()


main()
