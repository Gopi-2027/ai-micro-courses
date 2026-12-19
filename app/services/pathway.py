from app.models import LEVELS, ModuleCompletion, Quiz, QuizAttempt
from app.services.words import plural, stem, terms, tokenize

SESSION = {"Slow": 1, "Steady": 2, "Fast": 3}
WEAK = 50


def stepsUp(course, profile):
    if course.level not in LEVELS or profile.skillLevel not in LEVELS:
        return len(LEVELS)
    return LEVELS.index(course.level) - LEVELS.index(profile.skillLevel)


def levelBonus(course, profile):
    return max(0, 2 - abs(stepsUp(course, profile)))


def paceBonus(course, profile):
    if profile.pace == "Slow" and len(course.modules) <= 3:
        return 2
    if profile.pace == "Fast" and stepsUp(course, profile) == 1:
        return 2
    return 0


def sharedWords(course, profile):
    titles = " ".join(m.title for m in course.modules)
    offered = set(terms(f"{course.title} {course.description} {titles}"))
    wanted = {stem(w): w for w in tokenize(f"{profile.goals} {profile.topicInterest}")}
    return sorted(word for root, word in wanted.items() if root in offered)


def matchScore(course, profile):
    return (
        len(sharedWords(course, profile)) + levelBonus(course, profile) + paceBonus(course, profile)
    )


def plan(course, completed, profile):
    size = SESSION.get(profile.pace, 2)
    modules = [m for m in course.modules if m.id not in completed][:size]
    note = f" At a {profile.pace.lower()} pace, aim for {len(modules)} module{'s' if len(modules) != 1 else ''} this session."
    return modules, note


def matchNote(course, profile):
    shared = sharedWords(course, profile)
    if shared:
        return f" It matches your goals and interests on: {', '.join(shared)}."
    return " It does not mention your goals, so it is suggested on level and pace only."


def weakNote(learner, course):
    titles = {m.id: m.title for m in course.modules}
    attempts = (
        QuizAttempt.query.join(Quiz)
        .filter(QuizAttempt.userId == learner.id, Quiz.moduleId.in_(titles))
        .order_by(QuizAttempt.id)
        .with_entities(Quiz.moduleId, QuizAttempt.correctCount, QuizAttempt.totalCount)
    )
    latest = {moduleId: 100 * right / asked for moduleId, right, asked in attempts if asked}
    if not latest or min(latest.values()) >= WEAK:
        return ""
    moduleId = min(latest, key=latest.get)
    return f' Your last quiz score on "{titles[moduleId]}" was {round(latest[moduleId])}%, so look at it again first.'


def completedModuleIds(userId):
    rows = ModuleCompletion.query.filter_by(userId=userId).all()
    return {row.moduleId for row in rows}


def advice(reason, course=None, modules=()):
    return {
        "reason": reason,
        "course": course,
        "module": modules[0] if modules else None,
        "modules": list(modules),
    }


def recommend(learner, publishedCourses):
    profile = learner.profile
    if profile is None:
        return advice(
            "Set up your learner profile (goals, level, pace, topic interest) to get a suggested pathway."
        )
    if not publishedCourses:
        return advice("No published courses are available yet.")

    completed = completedModuleIds(learner.id)
    ranked = sorted(
        (c for c in publishedCourses if c.modules),
        key=lambda c: matchScore(c, profile),
        reverse=True,
    )
    if not ranked:
        return advice("No published courses currently have any modules to recommend.")

    left = {c.id: sum(m.id not in completed for m in c.modules) for c in ranked}
    started = next((c for c in ranked if 0 < left[c.id] < len(c.modules)), None)
    course = started or next((c for c in ranked if left[c.id]), None)
    if course is None:
        return advice(
            "You've completed every published course that's currently available - nice work."
        )

    modules, note = plan(course, completed, profile)
    if started:
        opening = f'You\'re partway through "{course.title}", so continuing keeps momentum.'
    else:
        opening = f'"{course.title}" ({course.level}, {plural(len(course.modules), "module")}) is the best fit among the courses you haven\'t started.'
    return advice(
        opening + matchNote(course, profile) + note + weakNote(learner, course), course, modules
    )
