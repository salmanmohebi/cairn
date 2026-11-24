"""All models. Importing this package registers every table on Base.metadata.

This file is a shared registry (foundation). Module agents add columns or tables inside their own
models/<module>.py; a new class must also be imported here (ask the integrator).
v2 (SPEC-V2) modules: github (K), sharing (L), story (M), submissions (O), vault (S).
Final round: account (calendar feeds), presentations (P, an index of the deck files).
"""

# Pro round, lane 5: the index of agent work sessions lives next to its logic (rebuilt from events)
from cairn.agent_sessions import AgentSession  # noqa: F401
from cairn.models.account import CalendarFeed  # noqa: F401
from cairn.models.core import (  # noqa: F401
    Agent,
    ApiToken,
    Attachment,
    ClientKeyMixin,
    Event,
    Follow,
    Link,
    MemberProgress,
    Membership,
    Notification,
    NotifyPrefs,
    Project,
    ProjectScopedMixin,
    Reaction,
    User,
    UserSession,
)
from cairn.models.data import Annotation, Dataset, Issue, Location, Pointer  # noqa: F401
from cairn.models.docs import Comment, Doc, DocVersion, Meeting  # noqa: F401
from cairn.models.github import GhCommit, GhItem, Repo, UserSecret  # noqa: F401
from cairn.models.ideas import Board, BoardNote, Idea, IdeaVote, Note  # noqa: F401
from cairn.models.lit import Paper, RadarQuery, Suggestion  # noqa: F401
from cairn.models.log import Finding, Run, Step  # noqa: F401
from cairn.models.presentations import Presentation  # noqa: F401
from cairn.models.sharing import Invite, ProjectPin, Share  # noqa: F401
from cairn.models.story import Chapter  # noqa: F401
from cairn.models.submissions import ReviewPoint, Submission  # noqa: F401
from cairn.models.talk import Post, Thread  # noqa: F401
from cairn.models.tasks import Decision, Task  # noqa: F401
from cairn.models.vault import VaultFile, VaultProblem  # noqa: F401
