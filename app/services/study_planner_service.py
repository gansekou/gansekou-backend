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
):
    complete_old_active_plans(
        db,
        student_id,
    )

    now = datetime.now(timezone.utc)

    plan = StudyPlan(
        student_id=student_id,
        title=title or "Plan de révision personnalisé",
        description=(
            "Plan généré automatiquement selon vos faiblesses, "
            "vos quiz et votre progression."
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
    db.commit()
    db.refresh(plan)

    weaknesses = (
        db.query(StudentSkillProgress)
        .filter(
            StudentSkillProgress.student_id == student_id,
            StudentSkillProgress.status.in_(
                ["WEAK", "IN_PROGRESS"]
            ),
        )
        .order_by(
            StudentSkillProgress.mastery_score.asc()
        )
        .limit(max_items)
        .all()
    )

    items_created = 0
    day_offset = 0

    for weakness in weaknesses:

        if items_created >= max_items:
            break

        # ========================================================
        # CONTENU
        # ========================================================
        #
        # Un contenu peut maintenant être associé à plusieurs
        # niveaux via content_levels.
        #
        # On recherche donc le contenu correspondant au niveau
        # précis de la faiblesse.
        # ========================================================

        content = (
            db.query(Content)
            .join(
                ContentLevel,
                ContentLevel.content_id == Content.id,
            )
            .filter(
                Content.subject_id == weakness.subject_id,

                ContentLevel.level_id == weakness.level_id,

                Content.status.in_(
                    [
                        "APPROVED",
                        "PUBLISHED",
                    ]
                ),
            )
            .order_by(
                Content.created_at.desc()
            )
            .first()
        )

        # ========================================================
        # QUIZ
        # ========================================================
        #
        # Un quiz peut maintenant être associé à plusieurs
        # niveaux via quiz_levels.
        #
        # On recherche donc un quiz qui contient le niveau
        # de la faiblesse.
        # ========================================================

        quiz = (
            db.query(Quiz)
            .join(
                QuizLevel,
                QuizLevel.quiz_id == Quiz.id,
            )
            .filter(
                Quiz.subject_id == weakness.subject_id,

                QuizLevel.level_id == weakness.level_id,

                Quiz.status == "PUBLISHED",
            )
            .order_by(
                Quiz.created_at.desc()
            )
            .first()
        )

        # ========================================================
        # PRIORITÉ
        # ========================================================

        priority = (
            "HIGH"
            if weakness.mastery_score < 40
            else "NORMAL"
        )

        # ========================================================
        # ITEM DU PLAN
        # ========================================================

        item = StudyPlanItem(
            study_plan_id=plan.id,

            subject_id=weakness.subject_id,

            level_id=weakness.level_id,

            content_id=(
                content.id
                if content
                else None
            ),

            quiz_id=(
                quiz.id
                if quiz
                else None
            ),

            title=(
                f"Renforcer : "
                f"{weakness.skill_name}"
            ),

            description=(
                f"Votre maîtrise actuelle est de "
                f"{weakness.mastery_score}%. "
                f"Révisez cette compétence puis faites un quiz."
            ),

            item_type="MIXED",

            skill_name=weakness.skill_name,

            priority=priority,

            estimated_minutes=30,

            order_index=items_created,

            scheduled_for=(
                now
                + timedelta(days=day_offset)
            ),
        )

        db.add(item)

        items_created += 1

        day_offset = (
            day_offset + 1
        ) % duration_days

    # ============================================================
    # AUCUNE FAIBLESSE
    # ============================================================

    if items_created == 0:

        student = (
            db.query(User)
            .filter(User.id == student_id)
            .first()
        )
    
        diagnostic_quiz = None
    
        if student and student.level_id:
            diagnostic_quiz = (
                db.query(Quiz)
                .join(
                    QuizLevel,
                    QuizLevel.quiz_id == Quiz.id,
                )
                .filter(
                    QuizLevel.level_id == student.level_id,
                    Quiz.status == "PUBLISHED",
                    Quiz.is_premium.is_(False),
                )
                .order_by(Quiz.created_at.desc())
                .first()
            )
    
        general_item = StudyPlanItem(
            study_plan_id=plan.id,
    
            subject_id=(
                diagnostic_quiz.subject_id
                if diagnostic_quiz
                else None
            ),
    
            level_id=(
                student.level_id
                if student
                else None
            ),
    
            quiz_id=(
                diagnostic_quiz.id
                if diagnostic_quiz
                else None
            ),
    
            title=(
                "Faire un quiz de diagnostic"
                if diagnostic_quiz
                else "Quiz de diagnostic indisponible"
            ),
    
            description=(
                "Évaluez vos connaissances avec ce quiz "
                "pour personnaliser votre prochain plan."
                if diagnostic_quiz
                else
                "Aucun quiz publié et accessible n'est "
                "disponible pour votre niveau. "
                "Un quiz doit être publié pour permettre "
                "votre évaluation."
            ),
    
            item_type="DIAGNOSTIC",
    
            priority="NORMAL",
    
            estimated_minutes=20,
    
            order_index=0,
    
            scheduled_for=now,
        )
    
        db.add(general_item)
        items_created = 1

    # ============================================================
    # FINALISATION DU PLAN
    # ============================================================

    plan.total_items = items_created

    db.commit()
    db.refresh(plan)

    return plan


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
    """
    Récupère le plan actif ou génère un nouveau plan.

    Le verrouillage de la ligne utilisateur évite
    que plusieurs requêtes créent simultanément
    plusieurs plans pour le même élève.
    """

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
