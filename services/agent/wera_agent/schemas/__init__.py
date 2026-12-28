"""WERA's Pydantic contracts. `EXPORTED` is what packages/schemas/json and the web app's
generated TypeScript types are built from (SCH-03)."""

from .account import AccountDeleteIn, AccountErased
from .admin import AdminAccount, AdminAudit, AdminBudgetIn, AdminOverview, AdminPlanIn, AdminProvider
from .api import (
    ApiErrorBody,
    ApplicationList,
    ApplicationPatchIn,
    CvFileSaved,
    CvImportIn,
    CvVersion,
    DecisionIn,
    DescriptionIn,
    DocumentPatchIn,
    EmailOffIn,
    ImportTextIn,
    ImportUrlIn,
    JobList,
    JobsCleared,
    JobTranslationOut,
    NavCounts,
    PlaceOption,
    PreviewRead,
    PreviewsReadIn,
    ProfileProposalResult,
    RegenerateIn,
    RunIn,
    ShortlistHead,
    ShortlistMeta,
    SiteOption,
    SiteReviewIn,
    TestResult,
)
from .applications import Application, ApplicationListItem, ApplicationWithJob
from .cv import (
    Contact,
    ContactProposal,
    CvLine,
    CvProposal,
    ImproveIn,
    ImproveKeywords,
    ImproveProposal,
    MasterCV,
    UpgradeIn,
    UpgradeProposal,
)
from .cv_file import CvFile, CvFileIn, CvPreview
from .cv_insights import CvInsights, MasterCvPreview
from .cv_profile import CvProfile
from .cv_strength import CvReview, CvStrength
from .feedback import AdminFeedback, AdminFeedbackList, FeedbackIn, FeedbackSaved
from .jobs import FitEvidence, FitReport, FitWeights, Job, ScoredJob
from .learning import SuggestionList
from .letter import MasterLetter, MasterLetterIn, MasterLetterParseIn
from .ops import AdminBalances, AdminForecast, BalanceRow, ForecastRow, KillIn, KillSwitches
from .pack import AnswerItem, AtsCompare, AtsReport, CoverLetter, JobAnalysis, Pack, TailoredCV, WritingReport
from .persona import FamilySuggestion, JobPreferences, PersonaOptions
from .plans import PlanUsage
from .profile import SavedProfile, SearchProfile
from .runs import ChannelSummary, Estimate, IntakeRun, PreviewReadTally, RunIds
from .settings import Settings, SettingsPatch, SettingsResponse
from .strategy import TargetMatrix
from .upskills import UpskillsAiSummary, UpskillsAiSummaryState, UpskillsLine, UpskillsLineIn, UpskillsReport, UpskillsVersion

# Responses describe what the web app receives; request bodies what it sends.
RESPONSES = [
    MasterCV,
    UpgradeProposal,
    # 15 Dec (M49): "Improve with Luna".
    ImproveKeywords,
    ImproveProposal,
    CvProposal,
    ContactProposal,
    MasterLetter,
    UpskillsReport,
    UpskillsVersion,
    UpskillsAiSummary,
    UpskillsAiSummaryState,
    UpskillsLine,
    SuggestionList,
    Contact,
    CvLine,
    CvVersion,
    CvProfile,
    TargetMatrix,
    SearchProfile,
    SavedProfile,
    ProfileProposalResult,
    JobPreferences,
    PersonaOptions,
    FamilySuggestion,
    Job,
    ScoredJob,
    FitEvidence,
    FitReport,
    FitWeights,
    TailoredCV,
    CoverLetter,
    AtsReport,
    AtsCompare,
    WritingReport,
    AnswerItem,
    JobAnalysis,
    Pack,
    Application,
    ApplicationWithJob,
    ApplicationListItem,
    IntakeRun,
    PreviewReadTally,
    ChannelSummary,
    Estimate,
    RunIds,
    Settings,
    SettingsResponse,
    NavCounts,
    ShortlistHead,
    ShortlistMeta,
    PlaceOption,
    SiteOption,
    JobList,
    ApplicationList,
    TestResult,
    JobsCleared,
    JobTranslationOut,
    PreviewRead,
    CvFile,
    CvPreview,
    CvFileSaved,
    CvInsights,
    CvStrength,
    CvReview,
    MasterCvPreview,
    # 15 Dec (M42): the /admin page.
    AdminOverview,
    AdminAccount,
    AdminProvider,
    AdminAudit,
    # 15 Dec (M43): what deleting an account removed.
    AccountErased,
    # 15 Dec (M47): the account's plan and what it has used.
    PlanUsage,
    # 15 Dec (M46): the Feedback button, and the admin page's list of it.
    FeedbackSaved,
    AdminFeedbackList,
    AdminFeedback,
    # 15 Dec (M45): the admin page's forecast, balances and kill switches.
    AdminForecast,
    ForecastRow,
    AdminBalances,
    BalanceRow,
    KillSwitches,
    ApiErrorBody,
]
REQUESTS = [
    UpgradeIn,
    ImproveIn,
    MasterLetterIn,
    MasterLetterParseIn,
    DecisionIn,
    DescriptionIn,
    ApplicationPatchIn,
    DocumentPatchIn,
    ImportUrlIn,
    ImportTextIn,
    RegenerateIn,
    CvFileIn,
    CvImportIn,
    RunIn,
    PreviewsReadIn,
    SiteReviewIn,
    SettingsPatch,
    UpskillsLineIn,
    EmailOffIn,
    AdminBudgetIn,
    AccountDeleteIn,
    AdminPlanIn,
    FeedbackIn,
    KillIn,
]
