"""All models. Importing this package registers every table on Base.metadata.

This file is a shared registry (foundation). Module agents add columns or tables inside their own
models/<module>.py; a new class must also be imported here (ask the integrator).
"""

from cairn.models.core import (  # noqa: F401
    Agent,
    ApiToken,
    Attachment,
    Event,
    Follow,
    Link,
    Membership,
    Notification,
    Project,
    ProjectScopedMixin,
    Reaction,
    User,
    UserSession,
)
from cairn.models.data import Annotation, Dataset, Issue, Location, Pointer  # noqa: F401
from cairn.models.docs import Comment, Doc, DocVersion, Meeting  # noqa: F401
from cairn.models.ideas import Board, BoardNote, Idea, IdeaVote, Note  # noqa: F401
from cairn.models.lit import Paper, RadarQuery, Suggestion  # noqa: F401
from cairn.models.log import Finding, Run, Step  # noqa: F401
from cairn.models.talk import Post, Thread  # noqa: F401
from cairn.models.tasks import Decision, Task  # noqa: F401
