from datetime import datetime, timezone, timedelta

from sqlalchemy.orm import Session

from app.models.study_plan import StudyPlan
from app.models.study_plan_item import StudyPlanItem
from app.models.student_skill_progress import StudentSkillProgress
from app.models.content import Content
from app.models.content_level import ContentLevel
from app.models.quiz import Quiz, QuizLevel
from app.models.quiz_attempt import QuizAttempt
from app.models.content_progress import ContentProgress
from app.models.user import User
from sqlalchemy import and_, exists

from app.core.premium import user_has_active_subscription

def complete_old_active_plans(db: Session, student_id):
    old_plans = (
        db.query(StudyPlan)
        .filter(
            StudyPlan.student_id == student_id,
            StudyPlan.status == "ACTIVE",
        )
        .all()
    )

    for plan in old_plans:
        plan.status = "ARCHIVED"

    # Ne pas faire de commit ici.
    # La génération du nouveau plan doit rester dans
    # la même transaction.


def generate_study_plan(
    db: Session,
    student_id,
    title: str | None = None,
    language: str = "FR",
    duration_days: int = 7,
    max_items: int = 20,
    _locked_student=None,
):
    duration_days = max(1, min(int(duration_days), 90))
    max_items = max(1, min(int(max_items), 50))

    student = _locked_student

    if student is None:
        student = (
            db.query(User)
            .filter(User.id == student_id)
            .with_for_update()
            .first()
        )

    if not student:
        raise ValueError("Élève introuvable.")

    try:
        complete_old_active_plans(db, student_id)

        now = datetime.now(timezone.utc)

        has_premium = user_has_active_subscription(
            db,
            student_id,
        )

        plan = StudyPlan(
            student_id=student_id,
            title=title or "Plan de révision personnalisé",
            description=(
                "Plan généré automatiquement selon vos "
                "compétences, vos quiz et votre progression."
            ),
            language=language,
            duration_days=duration_days,
            status="ACTIVE",
            plan_type="PERSONALIZED",
            is_ai_generated=True,
            start_date=now,
            end_date=now + timedelta(days=duration_days),
        )

        db.add(plan)

        # On obtient l'identifiant sans valider prématurément
        # la transaction.
        db.flush()

        weaknesses_query = (
            db.query(StudentSkillProgress)
            .filter(
                StudentSkillProgress.student_id == student_id,
                StudentSkillProgress.status.in_(
                    ["WEAK", "IN_PROGRESS"]
                ),
            )
        )

        if student.level_id:
            weaknesses_query = weaknesses_query.filter(
                StudentSkillProgress.level_id == student.level_id
            )
        else:
            weaknesses_query = weaknesses_query.filter(False)

        weaknesses = (
            weaknesses_query
            .order_by(StudentSkillProgress.mastery_score.asc())
            .limit(max_items)
            .all()
        )

        items_created = 0
        day_offset = 0

        # ======================================================
        # TÂCHES PERSONNALISÉES
        # ======================================================

        for weakness in weaknesses:

            if items_created >= max_items:
                break

            # --------------------------------------------------
            # COURS ASSOCIÉ
            # --------------------------------------------------

            content_query = (
                db.query(Content)
                .join(
                    ContentLevel,
                    ContentLevel.content_id == Content.id,
                )
                .filter(
                    Content.subject_id == weakness.subject_id,
                    ContentLevel.level_id == weakness.level_id,
                    Content.content_type == "COURS",
                    Content.status.in_(
                        ["APPROVED", "PUBLISHED"]
                    ),
                )
            )

            if not has_premium:
                content_query = content_query.filter(
                    Content.is_premium.is_(False)
                )

            content = (
                content_query
                .order_by(Content.created_at.desc())
                .first()
            )

            # --------------------------------------------------
            # QUIZ ASSOCIÉ
            # --------------------------------------------------

            quiz_query = (
                db.query(Quiz)
                .join(
                    QuizLevel,
                    QuizLevel.quiz_id == Quiz.id,
                )
                .filter(
                    Quiz.subject_id == weakness.subject_id,
                    QuizLevel.level_id == weakness.level_id,
                    Quiz.status == "PUBLISHED",
                    Quiz.total_questions > 0,
                )
            )

            if not has_premium:
                quiz_query = quiz_query.filter(
                    Quiz.is_premium.is_(False)
                )

            quiz = (
                quiz_query
                .order_by(Quiz.created_at.desc())
                .first()
            )

            # Ne jamais créer une tâche impossible à réaliser.
            if not content and not quiz:
                continue

            if content and quiz:
                item_type = "MIXED"
                description = (
                    f"Votre maîtrise actuelle est de "
                    f"{weakness.mastery_score}%. "
                    "Étudiez le cours associé puis soumettez "
                    "le quiz pour renforcer cette compétence."
                )

            elif content:
                item_type = "CONTENT"
                description = (
                    f"Votre maîtrise actuelle est de "
                    f"{weakness.mastery_score}%. "
                    "Étudiez le cours recommandé pour renforcer "
                    "cette compétence."
                )

            else:
                item_type = "QUIZ"
                description = (
                    f"Votre maîtrise actuelle est de "
                    f"{weakness.mastery_score}%. "
                    "Soumettez le quiz recommandé pour évaluer "
                    "cette compétence."
                )

            priority = (
                "HIGH"
                if weakness.mastery_score < 40
                else "NORMAL"
            )

            item = StudyPlanItem(
                study_plan_id=plan.id,
                subject_id=weakness.subject_id,
                level_id=weakness.level_id,

                content_id=content.id if content else None,
                quiz_id=quiz.id if quiz else None,

                title=f"Renforcer : {weakness.skill_name}",
                description=description,

                item_type=item_type,
                skill_name=weakness.skill_name,

                priority=priority,
                estimated_minutes=30,
                order_index=items_created,

                scheduled_for=now + timedelta(days=day_offset),
            )

            db.add(item)

            items_created += 1
            day_offset = (day_offset + 1) % duration_days

        # ======================================================
        # DIAGNOSTIC SI AUCUNE FAIBLESSE EXPLOITABLE
        # ======================================================

        if items_created == 0:

            diagnostic_quiz = None

            if student.level_id:

                diagnostic_query = (
                    db.query(Quiz)
                    .join(
                        QuizLevel,
                        QuizLevel.quiz_id == Quiz.id,
                    )
                    .filter(
                        QuizLevel.level_id == student.level_id,
                        Quiz.status == "PUBLISHED",
                        Quiz.total_questions > 0,
                    )
                )

                if not has_premium:
                    diagnostic_query = diagnostic_query.filter(
                        Quiz.is_premium.is_(False)
                    )

                # Éviter de proposer systématiquement un quiz
                # déjà soumis par cet élève.
                diagnostic_query = diagnostic_query.filter(
                    ~exists().where(
                        and_(
                            QuizAttempt.quiz_id == Quiz.id,
                            QuizAttempt.student_id == student_id,
                            QuizAttempt.completed_at.isnot(None),
                        )
                    )
                )

                diagnostic_quiz = (
                    diagnostic_query
                    .order_by(Quiz.created_at.desc())
                    .first()
                )

            diagnostic_content = None

            # Si aucun quiz de diagnostic n'est disponible,
            # rechercher un cours encore non terminé.
            if not diagnostic_quiz and student.level_id:

                content_query = (
                    db.query(Content)
                    .join(
                        ContentLevel,
                        ContentLevel.content_id == Content.id,
                    )
                    .filter(
                        ContentLevel.level_id == student.level_id,
                        Content.content_type == "COURS",
                        Content.status.in_(
                            ["APPROVED", "PUBLISHED"]
                        ),
                    )
                    .filter(
                        ~exists().where(
                            and_(
                                ContentProgress.student_id == student_id,
                                ContentProgress.content_id == Content.id,
                                ContentProgress.is_completed.is_(True),
                            )
                        )
                    )
                )

                if not has_premium:
                    content_query = content_query.filter(
                        Content.is_premium.is_(False)
                    )

                diagnostic_content = (
                    content_query
                    .order_by(Content.created_at.desc())
                    .first()
                )

            if diagnostic_quiz:

                general_item = StudyPlanItem(
                    study_plan_id=plan.id,
                    subject_id=diagnostic_quiz.subject_id,
                    level_id=student.level_id,
                    quiz_id=diagnostic_quiz.id,

                    title="Faire un quiz de diagnostic",
                    description=(
                        "Soumettez ce quiz pour évaluer vos "
                        "connaissances et personnaliser "
                        "vos prochaines révisions."
                    ),

                    item_type="DIAGNOSTIC",
                    priority="NORMAL",
                    estimated_minutes=20,
                    order_index=0,
                    scheduled_for=now,
                )

            elif diagnostic_content:

                general_item = StudyPlanItem(
                    study_plan_id=plan.id,
                    subject_id=diagnostic_content.subject_id,
                    level_id=student.level_id,
                    content_id=diagnostic_content.id,

                    title="Réviser un cours",
                    description=(
                        "Étudiez ce cours pour commencer "
                        "à construire votre progression."
                    ),

                    item_type="CONTENT",
                    priority="NORMAL",
                    estimated_minutes=30,
                    order_index=0,
                    scheduled_for=now,
                )

            else:

                general_item = StudyPlanItem(
                    study_plan_id=plan.id,
                    level_id=student.level_id,

                    title="Ressources de diagnostic indisponibles",
                    description=(
                        "Aucun cours ou quiz publié et accessible "
                        "n'est actuellement disponible pour "
                        "votre niveau. Revenez après la publication "
                        "de nouvelles ressources."
                    ),

                    item_type="RESOURCE_UNAVAILABLE",
                    priority="NORMAL",
                    estimated_minutes=0,
                    order_index=0,
                    scheduled_for=now,
                )

            db.add(general_item)
            items_created = 1

        # ======================================================
        # FINALISATION
        # ======================================================

        plan.total_items = items_created

        # Un seul commit : plan et tâches sont enregistrés ensemble.
        db.commit()
        db.refresh(plan)

        return plan

    except Exception:
        db.rollback()
        raise


def get_active_plan(
    db: Session,
    student_id,
):
    return (
        db.query(StudyPlan)
        .filter(
            StudyPlan.student_id == student_id,
            StudyPlan.status == "ACTIVE",
        )
        .order_by(
            StudyPlan.created_at.desc()
        )
        .first()
    )


def get_or_create_active_plan(
    db: Session,
    student_id,
    language: str = "FR",
    duration_days: int = 7,
    max_items: int = 20,
):
    student = (
        db.query(User)
        .filter(User.id == student_id)
        .with_for_update()
        .first()
    )

    if not student:
        raise ValueError("Élève introuvable.")

    plan = get_active_plan(
        db=db,
        student_id=student_id,
    )

    if plan:
        return plan

    return generate_study_plan(
        db=db,
        student_id=student_id,
        language=language,
        duration_days=duration_days,
        max_items=max_items,
        _locked_student=student,
    )

def get_plan_items(
    db: Session,
    plan_id,
):
    return (
        db.query(StudyPlanItem)
        .filter(
            StudyPlanItem.study_plan_id
            == plan_id
        )
        .order_by(
            StudyPlanItem.order_index.asc()
        )
        .all()
    )


def refresh_plan_completion(db: Session, plan_id):
    plan = (
        db.query(StudyPlan)
        .filter(StudyPlan.id == plan_id)
        .first()
    )

    if not plan:
        return

    items = (
        db.query(StudyPlanItem)
        .filter(StudyPlanItem.study_plan_id == plan_id)
        .all()
    )

    plan.total_items = len(items)
    plan.completed_items = sum(
        1 for item in items if item.is_completed
    )

    if items and plan.completed_items == plan.total_items:
        plan.status = "COMPLETED"


def sync_plan_items_for_content(
    db: Session,
    student_id,
    content_id,
):
    """
    Vérifie les tâches liées à un cours après
    la validation effective de sa progression.
    """

    now = datetime.now(timezone.utc)

    items = (
        db.query(StudyPlanItem)
        .join(
            StudyPlan,
            StudyPlan.id == StudyPlanItem.study_plan_id,
        )
        .filter(
            StudyPlan.student_id == student_id,
            StudyPlan.status == "ACTIVE",
            StudyPlanItem.content_id == content_id,
            StudyPlanItem.is_completed.is_(False),
        )
        .all()
    )

    touched_plans = set()

    for item in items:
        content_done = (
            db.query(ContentProgress.id)
            .filter(
                ContentProgress.student_id == student_id,
                ContentProgress.content_id == item.content_id,
                ContentProgress.is_completed.is_(True),
            )
            .first()
            is not None
        )

        quiz_done = True

        if item.quiz_id:
            quiz_done = (
                db.query(QuizAttempt.id)
                .filter(
                    QuizAttempt.student_id == student_id,
                    QuizAttempt.quiz_id == item.quiz_id,
                    QuizAttempt.completed_at.isnot(None),
                )
                .first()
                is not None
            )

        if content_done and quiz_done:
            item.is_completed = True
            item.completed_at = now
            touched_plans.add(item.study_plan_id)

    for plan_id in touched_plans:
        refresh_plan_completion(db, plan_id)

    if touched_plans:
        db.commit()


def sync_plan_items_for_quiz(
    db: Session,
    student_id,
    quiz_id,
):
    """
    Vérifie les tâches liées à un quiz après
    sa soumission effective.
    """

    now = datetime.now(timezone.utc)

    items = (
        db.query(StudyPlanItem)
        .join(
            StudyPlan,
            StudyPlan.id == StudyPlanItem.study_plan_id,
        )
        .filter(
            StudyPlan.student_id == student_id,
            StudyPlan.status == "ACTIVE",
            StudyPlanItem.quiz_id == quiz_id,
            StudyPlanItem.is_completed.is_(False),
        )
        .all()
    )

    touched_plans = set()

    for item in items:
        quiz_done = (
            db.query(QuizAttempt.id)
            .filter(
                QuizAttempt.student_id == student_id,
                QuizAttempt.quiz_id == item.quiz_id,
                QuizAttempt.completed_at.isnot(None),
            )
            .first()
            is not None
        )

        content_done = True

        if item.content_id:
            content_done = (
                db.query(ContentProgress.id)
                .filter(
                    ContentProgress.student_id == student_id,
                    ContentProgress.content_id == item.content_id,
                    ContentProgress.is_completed.is_(True),
                )
                .first()
                is not None
            )

        if quiz_done and content_done:
            item.is_completed = True
            item.completed_at = now
            touched_plans.add(item.study_plan_id)

    for plan_id in touched_plans:
        refresh_plan_completion(db, plan_id)

    if touched_plans:
        db.commit()


def get_student_plan_history(
    db: Session,
    student_id,
):
    return (
        db.query(StudyPlan)
        .filter(
            StudyPlan.student_id
            == student_id
        )
        .order_by(
            StudyPlan.created_at.desc()
        )
        .all()
    )


def get_today_items(
    db: Session,
    student_id,
):
    plan = get_active_plan(
        db,
        student_id,
    )

    if not plan:
        return []

    now = datetime.now(timezone.utc)

    start_day = now.replace(
        hour=0,
        minute=0,
        second=0,
        microsecond=0,
    )

    end_day = (
        start_day
        + timedelta(days=1)
    )

    return (
        db.query(StudyPlanItem)
        .filter(
            StudyPlanItem.study_plan_id
            == plan.id,

            StudyPlanItem.scheduled_for
            >= start_day,

            StudyPlanItem.scheduled_for
            < end_day,
        )
        .order_by(
            StudyPlanItem.order_index.asc()
        )
        .all()
    )


def complete_item(db: Session, item_id, student_id):
    item = (
        db.query(StudyPlanItem)
        .join(
            StudyPlan,
            StudyPlanItem.study_plan_id == StudyPlan.id,
        )
        .filter(
            StudyPlanItem.id == item_id,
            StudyPlan.student_id == student_id,
        )
        .first()
    )

    if not item:
        return None

    if item.is_completed:
        return item

    content_done = True

    if item.content_id:
        content_done = (
            db.query(ContentProgress.id)
            .filter(
                ContentProgress.student_id == student_id,
                ContentProgress.content_id == item.content_id,
                ContentProgress.is_completed.is_(True),
            )
            .first()
            is not None
        )

    quiz_done = True

    if item.quiz_id:
        quiz_done = (
            db.query(QuizAttempt.id)
            .filter(
                QuizAttempt.student_id == student_id,
                QuizAttempt.quiz_id == item.quiz_id,
                QuizAttempt.completed_at.isnot(None),
            )
            .first()
            is not None
        )

    if (
        not (item.content_id or item.quiz_id)
        or not content_done
        or not quiz_done
    ):
        raise ValueError(
            "Cette tâche sera validée automatiquement "
            "après réalisation des activités associées."
        )

    item.is_completed = True
    item.completed_at = datetime.now(timezone.utc)

    refresh_plan_completion(db, item.study_plan_id)

    db.commit()
    db.refresh(item)

    return item
