from app.extensions import db
from app.models import Course, LearnerProfile, ModuleCompletion, Quiz, QuizAttempt, User
from app.services.pathway import recommend
from common import course, quiz, see, send, signin, uid


def recommendFor(app, pace):
    with app.app_context():
        learner = db.session.get(User, uid("learner"))
        learner.profile = LearnerProfile(goals="budgets", skillLevel="Beginner", pace=pace)
        db.session.commit()
        return recommend(learner, Course.query.all())


def advise(app, goals, level):
    with app.app_context():
        learner = db.session.get(User, uid("learner"))
        learner.profile = LearnerProfile(goals=goals, skillLevel=level, pace="Steady")
        db.session.commit()
        advice = recommend(learner, Course.query.all())
        return advice["course"].title, advice["reason"]


def testPaceChangesRecommendation(app):
    course(app, modules=2, level="Beginner", title="Short")
    course(app, modules=5, level="Intermediate", title="Long")
    steady = recommendFor(app, "Steady")
    assert steady["course"].title == "Short"
    assert len(steady["modules"]) == 2
    fast = recommendFor(app, "Fast")
    assert fast["course"].title == "Long"
    assert len(fast["modules"]) == 3
    assert len(recommendFor(app, "Slow")["modules"]) == 1


def testStartedCourseIsRecommendedFirst(app):
    course(app, title="Better")
    mids = course(app, title="Started", level="Advanced")[1]
    with app.app_context():
        db.session.add(ModuleCompletion(userId=uid("learner"), moduleId=mids[0]))
        db.session.commit()
    assert advise(app, "budgets", "Beginner")[0] == "Started"


def testGoalOfAiFindsTheAiCourse(app):
    course(app, title="Cooking")
    course(app, title="AI Leadership", modules=1)
    title, reason = advise(app, "AI", "Beginner")
    assert title == "AI Leadership" and ", 1 module) is the best fit" in reason


def testReasonDoesNotClaimAMatchWithoutOne(app):
    course(app, title="Cooking")
    assert "matches your goals" not in advise(app, "quantum chemistry", "Advanced")[1]


def testReasonNamesWhatMatched(app):
    cid, mids = course(app)
    quiz(app, mids[0])
    learner = signin(app, "learner")
    send(learner, "/profile/", goals="plan better budgets", skillLevel="Beginner", pace="Steady")
    assert "It matches your goals and interests on: budgets." in learner.get("/").get_data(
        as_text=True
    )
    send(learner, f"/courses/{cid}/modules/{mids[0]}/quiz/attempt", answer1="1")
    assert "was 0%, so look at it again first" in learner.get("/").get_data(as_text=True)
    send(learner, "/profile/", goals="cooking", skillLevel="Beginner", pace="Steady")
    page = learner.get("/").get_data(as_text=True)
    assert "does not mention your goals" in page
    assert "It matches" not in page


def testOldLevelsDoNotBreakAdvice(app):
    course(app, level="Expert")
    with app.app_context():
        learner = db.session.get(User, uid("learner"))
        learner.profile = LearnerProfile(goals="budgets", skillLevel="Guru", pace="Odd")
        db.session.commit()
        assert recommend(learner, Course.query.all())["course"].title == "Finance"


def testFewAttemptsAreMarkedAsEarly(app):
    cid, mids = course(app, modules=1)
    quiz(app, mids[0])
    learner = signin(app, "learner")
    for attempts in range(1, 6):
        send(learner, f"/courses/{cid}/modules/{mids[0]}/quiz/attempt", answer1="1")
        text = see(app, "sponsor", "/analytics/export")
        early = " (too few attempts to be sure)" * (attempts < 5)
        assert f"0% correct across {attempts} attempt{'s' * (attempts > 1)}{early}\n" in text
        assert ("too few attempts to be sure" in text) == (attempts < 5)


def testWeakScoreIsUnderHalf(app):
    mids = course(app)[1]
    with app.app_context():
        learner = db.session.get(User, uid("learner"))
        learner.profile = LearnerProfile(goals="budgets", skillLevel="Beginner", pace="Steady")
        db.session.add(Quiz(moduleId=mids[0], version=1))
        db.session.commit()
        for right, weak in [(1, False), (0, True), (2, False)]:
            db.session.add(
                QuizAttempt(
                    quizId=1,
                    userId=learner.id,
                    answersJson=[0, 0],
                    correctCount=right,
                    totalCount=2,
                )
            )
            db.session.commit()
            assert ("look at it again" in recommend(learner, Course.query.all())["reason"]) == weak


def testAdviceWithoutModulesOrWork(app):
    with app.app_context():
        learner = db.session.get(User, uid("learner"))
        assert "Set up your learner profile" in recommend(learner, [])["reason"]
        learner.profile = LearnerProfile(goals="budgets", skillLevel="Beginner", pace="Slow")
        db.session.commit()
        assert "No published courses are available" in recommend(learner, [])["reason"]
    cid, mids = course(app, modules=0)
    with app.app_context():
        learner = db.session.get(User, uid("learner"))
        assert "have any modules" in recommend(learner, Course.query.all())["reason"]
    cid, mids = course(app, title="Other")
    learner = signin(app, "learner")
    for mid in mids:
        assert "Finance" in learner.get("/").get_data(as_text=True)
        send(learner, f"/courses/{cid}/modules/{mid}/complete")
    assert "completed every published course" in learner.get("/").get_data(as_text=True).replace(
        "&#39;", "'"
    )


def testClosestLevelIsRecommended(app):
    for level in ["Beginner", "Intermediate", "Advanced"]:
        course(app, level=level, title=level)
    with app.app_context():
        learner = db.session.get(User, uid("learner"))
        learner.profile = LearnerProfile(goals="", pace="Steady")
        for level in ["Advanced", "Beginner", "Intermediate"]:
            learner.profile.skillLevel = level
            db.session.commit()
            assert recommend(learner, Course.query.all())["course"].title == level
