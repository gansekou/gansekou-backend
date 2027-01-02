from app.models.address import Address
from app.models.school import School
from app.models.education_cycle import EducationCycle
from app.models.level import Level
from app.models.specialty import Specialty
from app.models.subject import Subject
from app.models.user import User

from app.models.content import Content
from app.models.content_translation import ContentTranslation
from app.models.student_question import StudentQuestion
from app.models.ai_answer import AIAnswer
from app.models.teacher_answer import TeacherAnswer
from app.models.notification import Notification
from app.models.device_session import DeviceSession
from app.models.sync_log import SyncLog
from app.models.ai_cache import AICache
from app.models.ai_usage_log import AIUsageLog

from app.models.teacher_subject import TeacherSubject

from app.models.quiz import Quiz, QuizLevel
from app.models.quiz_question import QuizQuestion
from app.models.quiz_choice import QuizChoice
from app.models.quiz_attempt import QuizAttempt
from app.models.quiz_answer import QuizAnswer

from app.models.student_skill_progress import StudentSkillProgress

from app.models.badge import Badge
from app.models.student_gamification import StudentGamification
from app.models.student_badge import StudentBadge

from app.models.study_plan import StudyPlan
from app.models.study_plan_item import StudyPlanItem

from app.models.content_progress import ContentProgress
from app.models.content_favorite import ContentFavorite
from app.models.content_rating import ContentRating
from app.models.content_relation import ContentRelation

from app.models.subscription_plan import SubscriptionPlan
from app.models.user_subscription import UserSubscription
from app.models.payment_transaction import PaymentTransaction

from .chat_conversation import ChatConversation
from .chat_message import ChatMessage

from app.models.content_level import ContentLevel
from app.models.content_specialty import ContentSpecialty

from app.models.book_purchase_order import BookPurchaseOrder, BookEntitlement
from app.models.subscription_payment_request import SubscriptionPaymentRequest

from app.models.content_view_event import ContentViewEvent

from app.models.chariow_payment_order import ChariowPaymentOrder

# ============================================================
# GANSEKOU AI MARKETING
# ============================================================

from app.models.marketing_lead import (
    MarketingLead,
    MarketingTelegramUpdate,
    MarketingAction,
)
from app.models.marketing_campaign import (
    MarketingCampaign,
    MarketingChannel,
)

from app.models.marketing_channel import (
    MarketingChannelLead,
    MarketingChannelMessage,
)

from app.models.marketing_publication import MarketingPublication, MarketingConsent
