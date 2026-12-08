"""WERA's Pydantic contracts. `EXPORTED` is what packages/schemas/json and the web app's
generated TypeScript types are built from (SCH-03)."""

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
    ShortlistMeta,
    SiteOption,
    SiteReviewIn,
    TestResult,
)
from .applications import Application, ApplicationListItem, ApplicationWithJob
from .cv import Contact, ContactProposal, CvLine, CvProposal, MasterCV, UpgradeIn, UpgradeProposal
from .cv_file import CvFile, CvFileIn, CvPreview
from .cv_insights import CvInsights, MasterCvPreview
from .cv_profile import CvProfile
from .cv_strength import CvReview, CvStrength
from .jobs import FitEvidence, FitReport, FitWeights, Job, ScoredJob
from .learning import SuggestionList
from .letter import MasterLetter, MasterLetterIn, MasterLetterParseIn
from .pack import AnswerItem, AtsCompare, AtsReport, CoverLetter, JobAnalysis, Pack, TailoredCV, WritingReport
from .persona import JobPreferences, PersonaOptions
from .profile import SavedProfile, SearchProfile
from .runs import ChannelSummary, Estimate, IntakeRun, PreviewReadTally, RunIds
from .settings import Settings, SettingsPatch, SettingsResponse
from .strategy import TargetMatrix
from .upskills import UpskillsAiSummary, UpskillsAiSummaryState, UpskillsLine, UpskillsLineIn, UpskillsReport, UpskillsVersion

# Responses describe what the web app receives; request bodies what it sends.
RESPONSES = [
    MasterCV,
    UpgradeProposal,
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
    ApiErrorBody,
]
REQUESTS = [
    UpgradeIn,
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
]
