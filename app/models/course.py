from datetime import datetime, timezone

from sqlalchemy import Index, func, select

from app.extensions import db

LEVELS = ["Beginner", "Intermediate", "Advanced"]


class CourseStatus:
    DRAFT = "draft"
    REVIEW = "review"
    PUBLISHED = "published"


class Course(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, default="")
    level = db.Column(db.String(50), default="Beginner")
    status = db.Column(db.String(20), default=CourseStatus.DRAFT)
    live = db.Column(db.JSON(none_as_null=True))
    createdById = db.Column(db.Integer, db.ForeignKey("user.id"), index=True)
    createdAt = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    updatedAt = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    creator = db.relationship("User")
    modules = db.relationship(
        "Module",
        back_populates="course",
        cascade="all, delete-orphan",
        primaryjoin="and_(Course.id == Module.courseId, Module.removed.isnot(True))",
        order_by="(Module.orderIndex, Module.id)",
    )
    reviewComments = db.relationship(
        "ReviewComment",
        backref="course",
        cascade="all, delete-orphan",
        order_by="ReviewComment.createdAt.desc()",
    )

    @property
    def statusLabel(self):
        return {
            CourseStatus.DRAFT: "Draft",
            CourseStatus.REVIEW: "In Review",
            CourseStatus.PUBLISHED: "Published",
        }.get(self.status, self.status)


class Module(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    courseId = db.Column(db.Integer, db.ForeignKey("course.id"), nullable=False, index=True)
    title = db.Column(db.String(200), nullable=False)
    content = db.Column(db.Text, default="")
    orderIndex = db.Column(db.Integer, default=0)
    removed = db.Column(db.Boolean, default=False)

    course = db.relationship("Course", back_populates="modules")
    quizzes = db.relationship(
        "Quiz", backref="module", cascade="all, delete-orphan", order_by="Quiz.version.desc()"
    )

    @property
    def quiz(self):
        return self.quizzes[0] if self.quizzes else None


class DraftStatus:
    DRAFT = "draft"
    APPROVED = "approved"
    REJECTED = "rejected"


class OutlineDraft(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    courseId = db.Column(db.Integer, db.ForeignKey("course.id"), nullable=False, index=True)
    version = db.Column(db.Integer, default=1)
    status = db.Column(db.String(20), default=DraftStatus.DRAFT)
    source = db.Column(db.String(20), default="template")
    inputTopic = db.Column(db.String(200), default="")
    inputGoals = db.Column(db.Text, default="")
    inputLevel = db.Column(db.String(50), default="")
    modulesJson = db.Column(db.JSON, default=list)
    createdById = db.Column(db.Integer, db.ForeignKey("user.id"), index=True)
    createdAt = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    course = db.relationship("Course")
    createdBy = db.relationship("User")


Index("outlineVersion", OutlineDraft.courseId, OutlineDraft.version, unique=True)


class QuizDraft(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    moduleId = db.Column(db.Integer, db.ForeignKey("module.id"), nullable=False, index=True)
    version = db.Column(db.Integer, default=1)
    status = db.Column(db.String(20), default=DraftStatus.DRAFT)
    source = db.Column(db.String(20), default="template")
    questionsJson = db.Column(db.JSON, default=list)
    createdById = db.Column(db.Integer, db.ForeignKey("user.id"), index=True)
    createdAt = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    module = db.relationship("Module")
    createdBy = db.relationship("User")


Index("quizDraftVersion", QuizDraft.moduleId, QuizDraft.version, unique=True)


class Quiz(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    moduleId = db.Column(db.Integer, db.ForeignKey("module.id"), nullable=False, index=True)
    version = db.Column(db.Integer, default=1)
    sourceDraftId = db.Column(db.Integer, db.ForeignKey("quiz_draft.id"), index=True)
    createdAt = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    questions = db.relationship(
        "QuizQuestion",
        backref="quiz",
        cascade="all, delete-orphan",
        order_by="QuizQuestion.orderIndex",
    )


Index("quizVersion", Quiz.moduleId, Quiz.version, unique=True)


class QuizQuestion(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    quizId = db.Column(db.Integer, db.ForeignKey("quiz.id"), nullable=False, index=True)
    questionText = db.Column(db.Text, nullable=False)
    optionsJson = db.Column(db.JSON, default=list)
    correctIndex = db.Column(db.Integer, default=0)
    orderIndex = db.Column(db.Integer, default=0)


class QuizAttempt(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    quizId = db.Column(db.Integer, db.ForeignKey("quiz.id"), nullable=False, index=True)
    userId = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    answersJson = db.Column(db.JSON, default=list)
    correctCount = db.Column(db.Integer, default=0)
    totalCount = db.Column(db.Integer, default=0)
    createdAt = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    quiz = db.relationship("Quiz", backref=db.backref("attempts", cascade="all, delete-orphan"))
    user = db.relationship("User")

    @property
    def scorePct(self):
        return round(100 * self.correctCount / self.totalCount) if self.totalCount else 0


class ModuleCompletion(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    userId = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    moduleId = db.Column(db.Integer, db.ForeignKey("module.id"), nullable=False, index=True)
    completedAt = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    module = db.relationship("Module")


Index("oneCompletion", ModuleCompletion.userId, ModuleCompletion.moduleId, unique=True)


class ReviewComment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    courseId = db.Column(db.Integer, db.ForeignKey("course.id"), nullable=False, index=True)
    authorId = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    comment = db.Column(db.Text, nullable=False)
    decision = db.Column(db.String(20), default="")
    createdAt = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    author = db.relationship("User")


def nextVersion(model, **owner):
    return (
        select(func.coalesce(func.max(model.version), 0) + 1).filter_by(**owner).scalar_subquery()
    )
